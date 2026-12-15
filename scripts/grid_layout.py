"""Chicago-style diagram: the line graph routed through an octilinear grid.

After Bast, Brosi and Storandt, "Metro Maps on Octilinear Grid Graphs" (EuroVis 2020). Every
shared edge of the line graph, busiest first, becomes a shortest path through a grid whose
edges run horizontally, vertically and diagonally. A path pays for its length, for each bend by
its angle, and for straying from where the edge runs on the NYC-style map. Edges are first cut at
waypoints wherever straightening them would lose a loop or detour, so straightening only goes
where it makes the diagram simpler. Grid edges another path uses, and the diagonal crossing a
used diagonal, are closed, so bundles never overlap.
Each junction takes the free grid node near it that its first edge finds cheapest. As on the
CTA 'L' diagram, lines are evenly spaced: junctions close together are pulled apart, and long
runs between them keep their length only roughly.
"""

from itertools import pairwise

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.sparse import csr_matrix, diags
from scipy.sparse.csgraph import dijkstra
from scipy.sparse.linalg import splu
from scipy.spatial import cKDTree
from shapely import STRtree
from shapely.geometry import LineString

STEPS = np.array([(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)])
LENGTH = np.hypot(*STEPS.T)
# Grid spacing in map units.
SPACING = 250.
# Costs, in units of one grid step: a bend of 45, 90 and 135 degrees; straying from the edge's
# course, per step and per grid spacing of distance; moving a junction from its position, per
# spacing; and passing through another path's grid node, where lines cross without meeting.
BEND = (3., 4., 8.)
STRAY, MOVE, CROSS = .25, 2., 6.
# Leaving or entering a junction this many 45-degree steps away from the edge's own course
# there costs this much per step, so edges keep their order around a junction.
PORT = 1.5
# Junctions closer than this many spacings along an edge are drawn as one, as on a diagram:
# the grid cannot hold them apart. They are drawn around their shared grid node at this
# fraction of their real spread.
MERGE, SPREAD = .7, .08
# Straying is charged per grid node a path visits, so a path that skips most of its course pays
# nothing for what it skips: a loop would collapse into a flag, and a detour between nearby
# junctions into one grid step. So edges are first cut at waypoints, as Douglas-Peucker does: an
# edge whose course strays more than DEVIATE spacings from the line between its ends, and encloses
# at least AREA square spacings with that line, is split at its farthest vertex, recursively. A
# loop is first split at its vertex farthest from its junction. The router then straightens only
# between points the course passes through, so loops and detours keep their size while a wiggle,
# whose lobes enclose little net area, is still drawn straight. Waypoints stay within HOLD
# spacings of their place; a piece that finds no path that way may move them as far as a junction.
DEVIATE, AREA, HOLD = 1., 1., 1.
# A junction may move up to this many spacings; the search keeps to this many spacings around
# an edge before trying the whole grid.
REACH, WINDOW = 2., 6
# Routing one edge at a time pulls junctions and waypoints toward whichever edge reaches them
# first, and rounds them toward the shorter path: the first edge into a junction may drag it a
# spacing off to save itself one bend, and every later edge follows. So afterwards, in up to
# SETTLE sweeps, each junction or waypoint tries moving one grid step back toward its place,
# alone or with the far end of one of its pieces, and its pieces are routed again. A move is kept
# if what it restores outweighs the bends it adds, counting turns along the lines through each
# end. What it restores is COURSE times the area between each piece and its course, plus LOOP
# times the error in each loop's area (|log| of drawn over course area) times its perimeter, in
# spacings; each unit of bend cost (as BEND) is priced at PRICE square spacings of that. Loops
# weigh most: a junction's place alone rarely earns a bend.
SETTLE, PRICE, LOOP, COURSE = 4, .3, 1., .25
# Before routing, as the CTA diagram gives the Loop more room than the outskirts, each axis is
# stretched where line ink is thick and shrunk where it is thin: room in each BAND across the
# axis follows its ink (smoothed over SMOOTH, relative to the mean, clipped to FLOOR..CAP) to
# this power, blended this far with the map as it is. Being separable, the stretch keeps
# horizontal and vertical alignments.
BAND, SMOOTH, FLOOR, CAP, POWER, EVEN = 50., 300., .25, 3., .5, .9
# Before that, wiggles shorter than about this many map units are faired out of the lines, so a
# winding street does not become a staircase of junctions on the grid.
FAIR = 150.
ROUTING_ROUNDS, CROSSING_COST = 6, 1000.

class Grid:
    """Grid nodes and every move between them: from a node entered in one direction to a
    neighbour in another, at its length plus the cost of the bend."""

    def __init__(self, lo, hi, spacing=None):
        self.spacing = spacing = spacing or SPACING
        self.lo = np.asarray(lo, dtype=float)-2*spacing
        self.nx, self.ny = (np.ceil((np.asarray(hi)-self.lo)/spacing).astype(int)+3)
        self.size = self.nx*self.ny
        n = np.arange(self.size)
        self.ij = np.column_stack((n % self.nx, n//self.nx))
        self.xy = self.lo+self.ij*spacing
        turn = np.abs((np.arange(8)[:, None]-np.arange(8)[None, :]+4) % 8-4)
        bend = np.r_[0., BEND, np.inf][turn]
        rows = []
        for din in range(8):
            for dout in range(8):
                if not np.isfinite(bend[din, dout]):
                    continue
                m = self.neighbour(n, dout)
                ok = m >= 0
                rows.append(np.column_stack((n[ok]*8+din, m[ok]*8+dout, n[ok], m[ok], np.full(ok.sum(), dout))))
        moves = np.vstack(rows)
        self.src, self.dst, self.node_from, self.node_to, self.dout = moves.T
        self.cost = LENGTH[self.dout]+bend[self.src % 8, self.dout]
        self.edge = self.edge_id(self.node_from, self.dout)
        # The diagonal crossing each diagonal grid edge.
        i, j = self.ij.T
        self.crossing = np.full(self.size*4, -1)
        has = (i+1 < self.nx) & (j+1 < self.ny)
        right = n[has]+1
        self.crossing[n[has]*4+1] = right*4+3
        self.crossing[right*4+3] = n[has]*4+1

    def neighbour(self, n, d):
        i, j = self.ij[n].T+STEPS[d][..., None] if np.ndim(d) == 0 else (self.ij[n]+STEPS[d]).T
        ok = (i >= 0) & (i < self.nx) & (j >= 0) & (j < self.ny)
        return np.where(ok, j*self.nx+i, -1)

    def edge_id(self, n, d):
        """Undirected grid edge from node ``n`` in direction ``d``."""
        d = np.asarray(d)
        forward = d < 4
        other = self.neighbour(n, d)
        return np.where(forward, n*4+d % 4, other*4+(d-4) % 4)


class Router:
    def __init__(self, grid, held=()):
        self.grid = grid
        self.used = np.zeros(grid.size*4, dtype=bool)
        self.uses = np.zeros(grid.size*4, dtype=int)
        # Per grid node: -1 free, -2 inside a routed path, else the junction placed there.
        self.owner = np.full(grid.size, -1)
        self.load = np.zeros(grid.size, dtype=int)
        self.placed = {}
        # Waypoints stay within HOLD spacings of their place unless relaxed.
        self.held = set(held)

    def candidates(self, junction, point, relax=False):
        if junction in self.placed:
            return np.array([self.placed[junction]]), np.zeros(1)
        g = self.grid
        d = np.linalg.norm(g.xy-point, axis=1)/g.spacing
        near = np.flatnonzero((d <= (HOLD if junction in self.held and not relax else REACH)) & (self.owner == -1))
        return near, MOVE*d[near]

    def route(self, a, b, course, pa, pb, crossing=False, relax=False):
        """Grid nodes from junction ``a`` to ``b``, following ``course`` (points) loosely."""
        g = self.grid
        starts, start_cost = self.candidates(a, pa, relax)
        ends, end_cost = self.candidates(b, pb, relax)
        if a != b and b not in self.placed and a not in self.placed:
            ends_set = set(ends.tolist())
            keep = np.array([s not in ends_set for s in starts], dtype=bool)
            starts, start_cost = starts[keep], start_cost[keep]
        if not len(starts) or not len(ends):
            return None
        ports = heading(course), heading(course[::-1]+0.)
        for window in (WINDOW, max(g.nx, g.ny)):
            lo = np.r_[course.min(axis=0), pa, pb].reshape(-1, 2).min(axis=0)-window*g.spacing
            hi = np.r_[course.max(axis=0), pa, pb].reshape(-1, 2).max(axis=0)+window*g.spacing
            inside = np.all((g.xy >= lo) & (g.xy <= hi), axis=1)
            path = self._search(starts, start_cost, ends, end_cost, course, inside, crossing, ports)
            if path is not None:
                return path
        return None

    def _search(self, starts, start_cost, ends, end_cost, course, inside, crossing, ports):
        g = self.grid
        leave, back = ports
        # Arriving in direction d means leaving the end, backwards along the course, in d+4.
        arrive = (back+4) % 8
        stray = np.full(g.size, np.inf)
        stray[inside] = STRAY*cKDTree(course).query(g.xy[inside])[0]/g.spacing
        free = self.owner == -1
        target = np.zeros(g.size, dtype=bool)
        target[ends] = True
        enter = free | target
        if crossing:
            enter = enter | (self.owner == -2)
        start = np.zeros(g.size, dtype=bool)
        start[starts] = True
        blocked = self.used | np.r_[self.used, False][g.crossing]
        ok = (inside[g.node_from] & inside[g.node_to] & enter[g.node_to] & ~start[g.node_to] &
              ~blocked[g.edge] & ~target[g.node_from])
        cost = g.cost[ok]+stray[g.node_to[ok]]+(CROSS*(self.owner[g.node_to[ok]] == -2) if crossing else 0)
        src, dst = g.src[ok], g.dst[ok]
        S, T = 8*g.size, 8*g.size+1
        # From the source: the first step out of each candidate start node.
        first_src, first_dst, first_cost = [], [], []
        for s, c in zip(starts, start_cost):
            for d in range(8):
                m = int(g.neighbour(np.array([s]), d)[0])
                if m < 0 or not inside[m] or not enter[m] or start[m]:
                    continue
                e = int(g.edge_id(np.array([s]), d)[0])
                if blocked[e]:
                    continue
                first_src.append(s)
                first_dst.append(m*8+d)
                first_cost.append(c+LENGTH[d]+stray[m]+PORT*steps(d, leave)+
                                  (CROSS if crossing and self.owner[m] == -2 else 0))
        if not first_dst:
            return None
        first_src, first_dst, first_cost = np.array(first_src), np.array(first_dst), np.array(first_cost)
        order = np.lexsort((first_cost, first_dst))
        first_src, first_dst, first_cost = first_src[order], first_dst[order], first_cost[order]
        unique = np.r_[True, first_dst[1:] != first_dst[:-1]]
        first_src, first_dst, first_cost = first_src[unique], first_dst[unique], first_cost[unique]
        last_src = (ends[:, None]*8+np.arange(8)).ravel()
        last_cost = np.repeat(end_cost, 8)+PORT*np.tile(steps(np.arange(8), arrive), len(ends))
        rows = np.r_[src, np.full(len(first_dst), S), last_src]
        cols = np.r_[dst, first_dst, np.full(len(last_src), T)]
        # Zero-cost moves would vanish from a sparse matrix.
        weights = np.maximum(np.r_[cost, first_cost, last_cost], 1e-6)
        graph = csr_matrix((weights, (rows, cols)), shape=(T+1, T+1))
        dist, pred = dijkstra(graph, indices=S, return_predecessors=True)
        if not np.isfinite(dist[T]):
            return None
        states, k = [], pred[T]
        while k != S:
            states.append(k)
            k = pred[k]
        states = states[::-1]
        begin = int(first_src[np.searchsorted(first_dst, states[0])])
        return [begin, *(s//8 for s in states)]

    def commit(self, a, b, path):
        _, edges = moves(self.grid, path)
        self.uses[edges] += 1
        self.used[edges] = True
        inner = np.asarray(path[1:-1], dtype=int)
        np.add.at(self.load, inner, 1)
        self.owner[inner[self.owner[inner] == -1]] = -2
        for junction, n in ((a, path[0]), (b, path[-1])):
            self.placed[junction] = n
            self.owner[n] = junction

    def release(self, path):
        _, edges = moves(self.grid, path)
        self.uses[edges] -= 1
        self.used[edges] = self.uses[edges] > 0
        inner = np.asarray(path[1:-1], dtype=int)
        np.subtract.at(self.load, inner, 1)
        self.owner[inner[(self.owner[inner] == -2) & (self.load[inner] == 0)]] = -1

    def move(self, places):
        """Put junctions at new grid nodes, ``{junction: node}``."""
        for junction in places:
            self.owner[self.placed[junction]] = -1
        for junction, n in places.items():
            self.placed[junction] = n
            self.owner[n] = junction


DIRECTION = np.full((3, 3), -1)
DIRECTION[STEPS[:, 0]+1, STEPS[:, 1]+1] = np.arange(8)
# Cost of turning by 0-4 45-degree steps; a reversal counts as two right angles.
TURN = np.r_[0., BEND, 2*BEND[1]]


def moves(grid, path):
    """Directions of a grid path's steps and the grid edges they use."""
    path = np.asarray(path, dtype=int)
    d = DIRECTION[tuple((np.diff(grid.ij[path], axis=0)+1).T)]
    return d, grid.edge_id(path[:-1], d)


def steps(a, b):
    """45-degree steps between octilinear directions."""
    return np.abs((np.asarray(a)-b+4) % 8-4)


def heading(course, reach=150.):
    """The octilinear direction closest to a course's heading over its first ``reach`` (or half)."""
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(course, axis=0), axis=1))]
    k = min(int(np.searchsorted(arc, min(reach, arc[-1]/2))), len(course)-1)
    d = course[max(k, 1)]-course[0]
    return int(np.round(np.arctan2(d[1], d[0])/(np.pi/4))) % 8


def fair(net, base):
    """``base`` smoothed along the lines over about ``FAIR``, with their termini held: one implicit
    step of arc-length-weighted Laplacian smoothing."""
    if FAIR <= 0:
        return base
    p, q = net.segments.T
    h = np.maximum(np.linalg.norm(base[q]-base[p], axis=1), 1.)
    n = len(base)
    W = csr_matrix((np.r_[1/h, 1/h], (np.r_[p, q], np.r_[q, p])), shape=(n, n))
    mass = np.maximum(np.bincount(np.r_[p, q], np.r_[h, h]/2, n), 1.)
    hold = np.where(np.bincount(np.r_[p, q], minlength=n) == 1, 1e6, 0.)
    A = diags(mass+hold+FAIR**2*np.asarray(W.sum(axis=1)).ravel())-FAIR**2*W
    solver = splu(A.tocsc())
    rhs = (mass+hold)[:, None]*base
    return np.column_stack([solver.solve(rhs[:, a]) for a in (0, 1)])


def even_out(net, base):
    """``base`` stretched separately along each axis by how much line ink crosses each band."""
    ink = np.zeros(len(base))
    for ids, groups in zip(net.edges, net.groups):
        ink[ids] = np.maximum(ink[ids], len(groups))
    out = base.copy()
    for axis in (0, 1):
        v = base[:, axis]
        edges = np.arange(v.min(), v.max()+BAND, BAND)
        room = gaussian_filter1d(np.histogram(v, edges, weights=ink)[0].astype(float), SMOOTH/BAND)
        room = np.clip(room/max(room.mean(), 1e-9), FLOOR, CAP)**POWER
        cumulative = np.r_[0., np.cumsum(room)]
        cumulative = v.min()+cumulative/cumulative[-1]*(edges[-1]-edges[0])
        out[:, axis] = (1-EVEN)*v+EVEN*np.interp(v, edges, cumulative)
    return out


def octilinear(net, base, strict=False, trips=None):
    """Positions of every line-graph vertex on the grid diagram, routed from layout ``base``, and
    how many edges found no free grid path; those run straight between their junctions.

    ``base`` is first faired and evened out (``fair``, ``even_out``). Junctions closer than
    ``MERGE`` spacings along an edge are routed as one, and drawn around their shared grid node at
    ``SPREAD`` of their real spread. Each edge is routed in pieces between waypoints where its course
    strays from a straight line (``DEVIATE``, ``AREA``); a loop is first split at its vertex farthest
    from its junction. So neither can be cut short. Junctions and waypoints then settle back toward
    their places where that adds no bend (``settle``); ``trips``, walks of ``(edge, direction)``,
    say which lines continue through a junction, else lines sharing a family are taken to. Within
    each edge, vertices keep their share of its length. The router retries up to six times,
    prioritizing detoured pieces and later-routed edges at new crossings at least half a grid
    spacing from a junction. It prefers fewer failed edges, then lower detour and crossing cost,
    and stops when no detour or new crossing can change the routing priorities."""
    base = even_out(net, fair(net, base))
    plain_crossings = _crossings(net, base)
    priority, best = {}, None
    for _ in range(ROUTING_ROUNDS):
        state = {}
        X, failed = _octilinear_once(net, base, trips, priority, state)
        detours = _detoured_jobs(state)
        crossings = _open_crossings(net, X, plain_crossings)
        score = failed, sum(detours.values())+CROSSING_COST*len(crossings)
        if best is None or score < best[0]:
            best = score, X
        if not detours and not crossings:
            break
        previous_priority = priority.copy()
        for k in detours:
            priority[k] = priority.get(k, 0)-1
        rank = {k: i for i, k in enumerate(state["order"])}
        by_edge = {}
        for k, job in enumerate(state["jobs"]):
            by_edge.setdefault(job[0], []).append(k)
        for a, b in crossings:
            candidates = [k for e in (a, b) for k in by_edge.get(e, ()) if k in rank]
            if candidates:
                late = max(candidates, key=rank.__getitem__)
                priority[late] = priority.get(late, 0)-1
        if priority == previous_priority:
            break
    (failed, _), X = best
    if strict and failed:
        raise RuntimeError(f"{failed} line-graph edges found no free grid path")
    return X, failed


def _crossings(net, X):
    """Pairs of different network edges whose drawn paths cross."""
    lines = [LineString(X[ids]) for ids in net.edges]
    if len(lines) < 2:
        return set()
    a, b = STRtree(lines).query(lines, predicate="crosses")
    return {(int(i), int(j)) for i, j in zip(a, b) if i < j}


def _open_crossings(net, X, plain_crossings):
    """New edge crossings at least half a grid spacing from every drawn junction."""
    lines = [LineString(X[ids]) for ids in net.edges]
    ends = sorted({int(v) for ids in net.edges for v in (ids[0], ids[-1])})
    if len(lines) < 2 or not ends:
        return set()
    junctions = cKDTree(X[ends])
    a, b = STRtree(lines).query(lines, predicate="crosses")
    open_pairs = set()
    for i, j in zip(a, b):
        pair = int(i), int(j)
        if pair[0] >= pair[1] or pair in plain_crossings:
            continue
        crossing = lines[pair[0]].intersection(lines[pair[1]])
        points = crossing.geoms if hasattr(crossing, "geoms") else (crossing,)
        if any(point.geom_type == "Point" and
               junctions.query(point.coords[0])[0] >= .5*SPACING for point in points):
            open_pairs.add(pair)
    return open_pairs


def _detoured_jobs(state):
    """Jobs whose grid route is over twice their course and at least three spacings longer."""
    found = {}
    grid, paths = state["grid"], state["paths"]
    for k, job in enumerate(state["jobs"]):
        if k not in paths:
            continue
        course = float(np.linalg.norm(np.diff(state["base"][job[1]], axis=0), axis=1).sum())
        drawn = float(np.linalg.norm(np.diff(grid.xy[paths[k]], axis=0), axis=1).sum())
        if drawn > 2*course and drawn-course > 3*grid.spacing:
            found[k] = drawn-course
    return found


def _octilinear_once(net, base, trips, priority, state):
    spacing = SPACING
    ends = [(int(ids[0]), int(ids[-1])) for ids in net.edges]
    length = [float(np.linalg.norm(np.diff(base[ids], axis=0), axis=1).sum()) for ids in net.edges]
    parent = list(range(net.nodes))
    members = {i: [i] for i in range(net.nodes)}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for e in sorted(range(len(ends)), key=lambda e: length[e]):
        if length[e] >= MERGE*spacing:
            break
        ra, rb = find(ends[e][0]), find(ends[e][1])
        if ra == rb:
            continue
        group = members[ra]+members[rb]
        P = base[group]
        if np.linalg.norm(P[:, None]-P[None], axis=2).max() < spacing:
            parent[rb] = ra
            members[ra] = group
            del members[rb]
    centre = {r: base[m].mean(axis=0) for r, m in members.items()}

    def split(ids, pa, pb):
        P = base[ids]
        d = pb-pa
        t = np.clip((P-pa)@d/max(float(d@d), 1e-9), 0, 1)
        off = np.linalg.norm(P-(pa+t[:, None]*d), axis=1)
        k = int(np.argmax(off[1:-1]))+1 if len(ids) > 2 else 0
        x, y = np.vstack([pa, P, pb]).T
        enclosed = abs(float(np.dot(x, np.roll(y, -1))-np.dot(y, np.roll(x, -1))))/2
        if not k or off[k] < DEVIATE*spacing or enclosed < AREA*spacing**2:
            return [(ids, pa, pb)]
        return split(ids[:k+1], pa, base[ids[k]])+split(ids[k:], base[ids[k]], pb)
    jobs, internal, held = [], [], set()
    for e, ids in enumerate(net.edges):
        ra, rb = find(ends[e][0]), find(ends[e][1])
        if ra == rb and length[e] < 2*spacing:
            internal.append(e)
            continue
        if ra == rb:
            k = int(np.argmax(np.linalg.norm(base[ids[1:-1]]-centre[ra], axis=1)))+1
            pieces = split(ids[:k+1], centre[ra], base[ids[k]])+split(ids[k:], base[ids[k]], centre[ra])
            held.update(int(piece[0]) for piece, _, _ in pieces[1:])
        else:
            pieces = split(ids, centre[ra], centre[rb])
            held.update(int(piece[0]) for piece, _, _ in pieces[1:])
        for k, (piece, pa, pb) in enumerate(pieces):
            jobs.append((e, piece, ra if k == 0 else int(piece[0]), rb if k == len(pieces)-1 else int(piece[-1]),
                         pa, pb))
    job_length = [np.linalg.norm(np.diff(base[job[1]], axis=0), axis=1).sum() for job in jobs]
    order = sorted(range(len(jobs)), key=lambda k: (priority.get(k, 0), -len(net.groups[jobs[k][0]]),
                                                     -job_length[k]))
    grid = Grid(base.min(axis=0), base.max(axis=0), spacing)
    router = Router(grid, held)

    def attempt(k):
        e, ids, a, b, pa, pb = jobs[k]
        for relax, crossing in ((False, False), (False, True), (True, False), (True, True)):
            path = router.route(a, b, base[ids], pa, pb, crossing=crossing, relax=relax)
            if path is not None:
                router.commit(a, b, path)
                return path
        return None
    paths = {}
    for k in order:
        path = attempt(k)
        if path is not None:
            paths[k] = path
    failed = len(jobs)-len(paths)
    if SETTLE:
        truth = {**centre, **{w: base[w] for w in held}}
        settle(router, attempt, jobs, paths, order, base, truth, links(net, jobs, trips))
    state.update(jobs=jobs, paths=paths, grid=grid, base=base, order=order)
    X = base.copy()
    node = {key: grid.xy[n] for key, n in router.placed.items()}
    for r, m in members.items():
        X[m] = node.get(r, centre[r])+SPREAD*(base[m]-centre[r])
    for k, (e, ids, a, b, pa, pb) in enumerate(jobs):
        if a not in members:
            X[ids[0]] = node.get(a, base[ids[0]])
        if b not in members:
            X[ids[-1]] = node.get(b, base[ids[-1]])
    for e in internal:
        ids, r = net.edges[e], find(ends[e][0])
        X[ids] = node.get(r, centre[r])+SPREAD*(base[ids]-centre[r])
    for k, (e, ids, a, b, pa, pb) in enumerate(jobs):
        P = np.vstack([X[ids[0]], *(grid.xy[paths[k]] if k in paths else []), X[ids[-1]]])
        keep = np.r_[True, np.linalg.norm(np.diff(P, axis=0), axis=1) > 1e-6]
        place(X, ids, base[ids], P[keep])
    return X, failed


def place(X, ids, course, P):
    """Spread an edge's vertices along the drawn path ``P`` by their share of its length."""
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
    share = np.r_[0., np.cumsum(np.linalg.norm(np.diff(course, axis=0), axis=1))]
    share = share/max(share[-1], 1e-9)*arc[-1]
    X[ids] = np.column_stack([np.interp(share, arc, P[:, axis]) for axis in (0, 1)])


def links(net, jobs, trips=None):
    """Pairs of job ends, ``((job, 0 start or 1 end), ...)``, where a line runs on from one job
    into the other: between pieces of an edge, and between edges along ``trips`` or, without
    them, between edges at a junction that share a family."""
    first, last = {}, {}
    for k, job in enumerate(jobs):
        first.setdefault(job[0], k)
        last[job[0]] = k
    pairs = {((k, 1), (k+1, 0)) for k in range(len(jobs)-1) if jobs[k][0] == jobs[k+1][0]}
    if trips is not None:
        for walk in trips:
            walk = [(e, d) for e, d in walk if e in first]
            for (e1, d1), (e2, d2) in zip(walk, walk[1:]):
                if e1 != e2:
                    pairs.add(tuple(sorted(((last[e1], 1) if d1 > 0 else (first[e1], 0),
                                            (first[e2], 0) if d2 > 0 else (last[e2], 1)))))
        return pairs
    at = {}
    for e in first:
        at.setdefault(jobs[first[e]][2], []).append((first[e], 0, e))
        at.setdefault(jobs[last[e]][3], []).append((last[e], 1, e))
    for ends in at.values():
        for i, (k1, s1, e1) in enumerate(ends):
            for k2, s2, e2 in ends[i+1:]:
                if e1 != e2 and set(net.groups[e1]) & set(net.groups[e2]):
                    pairs.add(((k1, s1), (k2, s2)))
    return pairs


def settle(router, attempt, jobs, paths, order, base, truth, pairs):
    """Move junctions and waypoints back toward ``truth`` one grid step at a time, re-routing their
    pieces with ``attempt``, where that adds no bend and brings the pieces closer to their course
    (see ``SETTLE``)."""
    g = router.grid
    rank = {k: i for i, k in enumerate(order)}
    at, touching, around = {}, {}, {}
    for k in paths:
        for v in jobs[k][2:4]:
            at.setdefault(v, set()).add(k)
    for pair in pairs:
        for k, _ in pair:
            touching.setdefault(k, []).append(pair)
    rings = faces(jobs, base)
    for i, (ring, _, _) in enumerate(rings):
        for k, _ in ring:
            around.setdefault(k, []).append(i)

    def score(K):
        bend, far, heading = 0., 0., {}
        for k in K:
            heading[k] = moves(g, paths[k])[0]
        for pair in {pair for k in K for pair in touching.get(k, ())}:
            if all(k in paths for k, _ in pair):
                (k1, s1), (k2, s2) = pair
                for k in (k1, k2):
                    if k not in heading:
                        heading[k] = moves(g, paths[k])[0]
                into = heading[k1][-1] if s1 else (heading[k1][0]+4) % 8
                bend += TURN[steps(into, heading[k2][0] if not s2 else (heading[k2][-1]+4) % 8)]
        for k in K:
            bend += TURN[steps(heading[k][:-1], heading[k][1:])].sum()
            far += COURSE*apart(base[jobs[k][1]], g.xy[paths[k]], g.spacing/5)
        for i in {i for k in K for i in around.get(k, ())}:
            ring, enclosed, perimeter = rings[i]
            if all(k in paths for k, _ in ring):
                drawn = shoelace(np.vstack([g.xy[paths[k]][::d] for k, d in ring]))
                far += LOOP*g.spacing*perimeter*abs(np.log(max(drawn, 1.)/enclosed))
        return bend, far

    def trial(places):
        K = sorted({k for v in places for k in at[v]}, key=rank.get)
        before = score(K)
        saved = {k: paths.pop(k) for k in K}
        for k in K:
            router.release(saved[k])
        old = {v: router.placed[v] for v in places}
        after = None
        if all(router.owner[n] == -1 or router.owner[n] in places for n in places.values()):
            router.move(places)
            for k in K:
                path = attempt(k)
                if path is None:
                    break
                paths[k] = path
            else:
                after = score(K)
        return K, saved, old, before, after

    def undo(K, saved, old):
        for k in K:
            if k in paths:
                router.release(paths.pop(k))
        router.move(old)
        for k in K:
            router.commit(jobs[k][2], jobs[k][3], saved[k])
            paths[k] = saved[k]

    def off(v, n):
        return float(np.linalg.norm(g.xy[n]-truth[v]))
    for _ in range(SETTLE):
        moved = False
        for v in sorted(at):
            here = router.placed[v]
            options = []
            for d in range(8):
                n = int(g.neighbour(np.array([here]), d)[0])
                if n < 0:
                    continue
                if off(v, n) < off(v, here)-1e-6:
                    options.append({v: n})
                for o in sorted({jobs[k][2] if jobs[k][3] == v else jobs[k][3] for k in at[v]}-{v}):
                    m = int(g.neighbour(np.array([router.placed[o]]), d)[0])
                    if m >= 0 and off(v, n)+off(o, m) < off(v, here)+off(o, router.placed[o])-1e-6:
                        options.append({v: n, o: m})
            best, gain = None, .01*g.spacing**2
            for places in options:
                K, saved, old, before, after = trial(places)
                undo(K, saved, old)
                if after is None:
                    continue
                change = before[1]-after[1]-PRICE*g.spacing**2*(after[0]-before[0])
                if change > gain:
                    best, gain = places, change
            if best is not None:
                trial(best)
                moved = True
        if not moved:
            break


def faces(jobs, base, smallest=1e4):
    """The line graph's loops as rings of ``(job, 1 forward or -1 backward)``, each with the area
    its course encloses and its length: a minimum cycle basis by course length. Rings enclosing
    less than ``smallest`` are left out."""
    import networkx as nx
    G = nx.Graph()
    # Nodes are (0, vertex) and (1, job): integers hash alike in every process, unlike strings, so
    # ties between equal loops break the same way on every build.
    for k, (e, ids, a, b, pa, pb) in enumerate(jobs):
        w = float(np.linalg.norm(np.diff(base[ids], axis=0), axis=1).sum())/2
        G.add_edge((0, a), (1, k), weight=w)
        G.add_edge((1, k), (0, b), weight=w)
    rings = []
    for cycle in minimum_cycle_basis(G):
        H = G.subgraph(cycle)
        if any(d != 2 for _, d in H.degree()):
            continue
        order = [n for n, _ in nx.find_cycle(H)]
        k = next(i for i, n in enumerate(order) if n[0] == 0)
        order = order[k:]+order[:k]
        ring = [(order[i+1][1], 1 if jobs[order[i+1][1]][2] == order[i][1] else -1) for i in range(0, len(order), 2)]
        course = np.vstack([base[jobs[k][1]][::d] for k, d in ring])
        enclosed = shoelace(course)
        if enclosed >= smallest:
            rings.append((ring, enclosed, float(np.linalg.norm(np.diff(course, axis=0), axis=1).sum())))
    return rings


def minimum_cycle_basis(G):
    """``networkx.minimum_cycle_basis(G, weight="weight")``, the same cycles in the same order, each
    listed from the same node, in a fraction of the time; ``faces`` measures each loop from a node
    that depends on how it is listed, so any other listing could change the diagram.

    These are NetworkX's own steps (de Pina 1995): for each vector orthogonal to the cycles found so
    far, the lightest cycle not orthogonal to it is found in a graph with two copies of each node, as
    the shortest path from the first node nearest its own copy. NetworkX measures each node's path in
    turn, which takes nearly all its time. Here SciPy measures them together: from the ends of the
    vector's edges, which every such cycle passes, and then from every node, only as far as the
    shortest of those. Both libraries add the same floats along the same paths, so the lengths, the
    node and the cycle are NetworkX's. Graphs with self-loops, with weights that are not floats, or
    with a node ``(u, 1)`` beside a node ``u``, which NetworkX would take for ``u``'s copy, go to
    NetworkX."""
    import networkx as nx
    if (G.is_directed() or G.is_multigraph() or nx.number_of_selfloops(G) or any((u, 1) in G for u in G) or
            not all(isinstance(w, float) and 0 <= w < np.inf for _, _, w in G.edges(data="weight", default=1))):
        return nx.minimum_cycle_basis(G, weight="weight")
    cycles = []
    for component in nx.connected_components(G):
        H = G.subgraph(component)
        tree = list(nx.minimum_spanning_edges(H, weight=None, data=False))
        chords = H.edges - tree - {(v, u) for u, v in tree}
        if not chords:
            continue
        nodes, links = list(H), list(H.edges(data="weight"))
        index = {node: i for i, node in enumerate(nodes)}
        bit = {}
        for k, (u, v, _) in enumerate(links):
            bit[u, v] = bit[v, u] = 1 << k
        n = len(nodes)
        a, b = (np.array([index[link[i]] for link in links]) for i in (0, 1))
        w = np.array([link[2] for link in links])
        orth = [bit[e] for e in chords]
        while orth:
            base = orth.pop()
            # Node i's copy is i+n; an edge in base joins each end to the other's copy.
            crossed = np.array([base >> k & 1 for k in range(len(links))], dtype=bool)
            A = csr_matrix((np.r_[w, w], (np.r_[a, a+n], np.r_[b+n*crossed, b+n*~crossed])), shape=(2*n, 2*n))
            ends = np.unique(np.r_[a[crossed], b[crossed]])
            bound = dijkstra(A, directed=False, indices=ends)[np.arange(len(ends)), ends+n].min()
            lift = dijkstra(A, directed=False, indices=np.arange(n), limit=bound)
            start = nodes[int(np.argmin(lift[np.arange(n), np.arange(n)+n]))]
            Gi = nx.Graph()
            Gi.add_edges_from((x, y, {"Gi_weight": wt}) for u, v, wt in links for x, y in (
                ((u, (v, 1)), ((u, 1), v)) if bit[u, v] & base else ((u, v), ((u, 1), (v, 1)))))
            path = [x if x in H else x[0] for x in nx.shortest_path(Gi, start, (start, 1), weight="Gi_weight")]
            # As NetworkX does: edges the path takes twice cancel, and the rest keep their first place.
            edges, odd = list(pairwise(path)), set()
            for e in edges:
                if e in odd:
                    odd.remove(e)
                elif e[::-1] in odd:
                    odd.remove(e[::-1])
                else:
                    odd.add(e)
            kept = []
            for e in edges:
                if e in odd:
                    kept.append(e)
                    odd.remove(e)
                elif e[::-1] in odd:
                    kept.append(e[::-1])
                    odd.remove(e[::-1])
            cycles.append([v for _, v in kept])
            cycle = 0
            for e in kept:
                cycle |= bit[e]
            orth = [o ^ base if (cycle & o).bit_count() % 2 else o for o in orth]
    return cycles


def shoelace(P):
    x, y = P.T
    return abs(float(np.dot(x, np.roll(y, -1))-np.dot(y, np.roll(x, -1))))/2


def resample(P, step):
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
    t = np.linspace(0., arc[-1], max(2, int(np.ceil(arc[-1]/step))+1))
    return np.column_stack([np.interp(t, arc, P[:, axis]) for axis in (0, 1)]), arc[-1]


def near(points, line):
    """Distance from each point to polyline ``line``."""
    a, ab = line[:-1], np.diff(line, axis=0)
    t = np.clip(np.einsum("pij,ij->pi", points[:, None]-a[None], ab)/np.maximum((ab**2).sum(axis=1), 1e-9), 0, 1)
    return np.linalg.norm(points[:, None]-(a+t[..., None]*ab), axis=2).min(axis=1)


def apart(course, drawn, step):
    """Roughly the area between a course and its drawn path: the mean distance from each to the
    other, times its length, averaged."""
    C, lc = resample(course, step)
    D, ld = resample(drawn, step)
    return (near(C, drawn).mean()*lc+near(D, course).mean()*ld)/2


def octilinear_share(net, X, tolerance=2.):
    """Share of the drawn line length within ``tolerance`` degrees of an octilinear direction."""
    p, q = net.segments.T
    d = X[q]-X[p]
    h = np.linalg.norm(d, axis=1)
    off = np.degrees(np.abs((np.arctan2(d[:, 1], d[:, 0])+np.pi/8) % (np.pi/4)-np.pi/8))
    return float(h[off <= tolerance].sum()/max(h.sum(), 1e-9))

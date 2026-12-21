"""Lay out the bus network and the map distortion together, in one pass.

The line graph (``map_layout.line_graph``) is what gets laid out, together with a coarse mesh
that carries the city: streets, land and labels. There is no prior warp of the city. One
energy places every vertex of every shared edge and every mesh node, balancing:

* geography, held by the mesh: it resists changes of local scale and rotation, changes of
  those from cell to cell, and changes of shape (it stays nearly conformal). The mesh extends
  past the map frame, which is fixed. Empty land distorts more cheaply than built-up land, so
  it absorbs most of it;
* enlargement: as the NYC map enlarges Manhattan, each neighbourhood is drawn larger in
  proportion to its density of overview ink and stops relative to the city's median. Sparser
  neighbourhoods keep their scale;
* the lines ride on the mesh: their departure from it is loosely bounded and bends only
  gently, so where a bundle needs room the neighbourhood moves with it, while small wiggles
  can still straighten out;
* straightness: the bending at every vertex along every trip, measured robustly. Its cost
  grows with the size of the bend for small wiggles but only with the angle for real turns
  (a Charbonnier penalty, nearly total turning), so gratuitous back-and-forth turns are
  removed while corners, loops and long monotone bends keep their geographic shape. The
  renderer rounds the corners that remain;
* clearance: corridors that are not adjacent in the network keep their bundles apart:
  strictly at street-zoom lane widths and, softly, at the wider overview lanes with white
  space between them. The same rule keeps terminal loops and hairpins open, because their
  sides are far apart along the network although close on the ground.

Because every route sharing a street shares its vertices, the result is one consistent shape
per street. The energy is minimized by iteratively reweighted least squares, one sparse
linear solve per coordinate per step. Stops are attached to the solved lines; every other
layer follows the mesh, corrected to meet the lines exactly. Streets, rail and their labels
are pegged to the lines where they meet them (``Pegs``).
"""

import base64
from collections import defaultdict
from itertools import pairwise

import numpy as np
from scipy.ndimage import gaussian_filter
from scipy.sparse import csr_matrix, diags, hstack, identity
from scipy.sparse.csgraph import dijkstra
from scipy.sparse.linalg import splu
from scipy.spatial import cKDTree
from shapely.geometry import LineString

from scripts.grid_layout import octilinear, octilinear_share
from scripts.map_layout import Field, excess_length

STEP = 14.
PITCH, STROKE = 6.5, 4.8
# Overview lanes as the browser draws them below street zoom (``LEVELS.overview`` in map.js).
OVERVIEW_PITCH, OVERVIEW_STROKE = 32., 26.
# White space between unrelated bundles at street zoom and in the overview.
GAP, OVERVIEW_GAP = 6., 24.
# Corridors closer along the network than this many clearances may meet, as at a fork.
NEAR = 4.
# Along one line, no turn is tighter than this radius, so loops and hairpins have round heads.
HEAD, OVERVIEW_HEAD = 30., 60.
# Tolerances in map units: departure from the background mesh, and clearance shortfall,
# strict at street zoom and soft in the overview.
TIE, CLEAR, OVERVIEW_CLEAR = 40., .5, 3.
# Per vertex, a line's departure from the mesh may change direction by about this much
# (metres of deflection), so departures are smooth swings, not kinks.
DEPARTURE = 8.
# Background mesh spacing; tolerated local strain (change of scale or rotation), its change
# from one cell to the next, and departure from conformality (change of shape). Distortion of
# empty land costs this fraction as much.
MESH = 128.
STRAIN, STRAIN_CHANGE, SHAPE, EMPTY = .5, .1, .07, .05
# As Manhattan is on the NYC Hertz map, a neighbourhood is drawn larger in proportion to how much
# there is to read in it: the geometric mean of its overview-lane ink and its stop count, each
# averaged over about this radius and divided by the median over the city's built-up land, up
# to this linear factor. The mesh stretches it at least that much, with this tolerance.
CROWD_RADIUS, ENLARGE_CAP, EXPAND = 300., 2., .05
# The mesh extends this far past the map frame, so enlarged districts can push outward into
# empty margin; the browser fits the drawn network, not the frame.
ROOM = 1500.
# Bending costs this much per metre of deflection at full strength. With it, the 60% NYC
# preset sits past mid-slider and full strength removes about two thirds of the excess length.
# The cost is nearly linear in the deflection (total turning), with a quadratic core this wide,
# so concentrating or spreading a real turn costs the same.
TURN, CORE = 4., .05
# The browser blends between layouts solved at these strengths and enlargements (scales of how
# much larger crowded neighbourhoods are drawn); other layers follow fields of this grid spacing.
STRENGTHS = (0., .25, .5, .75, 1.)
ENLARGEMENTS = (0., .5, 1.)
FIELD_STEP = 48.
# Streets and their labels within this distance of a line ride it (``Pegs``); others ease back
# to the background field over about this distance along the street network.
PEG_REACH, PEG_DECAY = 18., 500.
# Solver: reweighting steps, how often clearance pairs are searched for, and how close pairs
# must come to be tracked before they collide.
ITERATIONS, REFRESH, MARGIN = 24, 3, 15.


class Network:
    """Graph edges resampled at a uniform spacing; edge ends are shared junction vertices."""

    def __init__(self, edges, step=STEP):
        index, points = {}, []

        def node(p):
            p = tuple(map(float, p))
            if p not in index:
                index[p] = len(points)
                points.append(p)
            return index[p]

        ends = [(node(v[0]), node(v[-1])) for v, _ in edges]
        self.nodes = len(points)
        self.edges = []
        for (verts, _), (a, b) in zip(edges, ends):
            line = LineString(verts)
            n = max(3 if a == b else 1, int(round(line.length/step)))
            inner = [line.interpolate(k/n, normalized=True).coords[0] for k in range(1, n)]
            self.edges.append(np.array([a, *range(len(points), len(points)+len(inner)), b]))
            points.extend(inner)
        self.raw = np.array(points, dtype=float)
        self.groups = [list(g) for _, g in edges]

        def widths(pitch, stroke):
            half = np.array([((len(g)-1)*pitch+stroke)/2 for g in self.groups])
            out = np.zeros(len(points))
            for ids, h in zip(self.edges, half):
                np.maximum.at(out, ids, h)
            return out
        self.half = widths(PITCH, STROKE)
        self.overview = widths(OVERVIEW_PITCH, OVERVIEW_STROKE)
        self.segments = np.vstack([np.column_stack((ids[:-1], ids[1:])) for ids in self.edges])
        self.segment_edge = np.concatenate([np.full(len(ids)-1, e) for e, ids in enumerate(self.edges)])

    def sequence(self, steps):
        out = []
        for e, d in steps:
            ids = self.edges[e] if d > 0 else self.edges[e][::-1]
            if out and out[-1] != ids[0]:
                raise ValueError("A trip's consecutive edges do not share a junction")
            out.extend(ids[1:] if out else ids)
        return np.array(out)

    def distances(self, c, trips):
        """Shortest network distance between vertices, and whether a trip runs along that path.

        Points close along a trip are one line bending; points close only through a junction
        that no trip turns through are separate branches of a fork.
        """
        lengths = [np.r_[0., np.linalg.norm(np.diff(c[ids], axis=0), axis=1).cumsum()] for ids in self.edges]
        a = np.array([ids[0] for ids in self.edges])
        b = np.array([ids[-1] for ids in self.edges])
        total = np.array([arc[-1] for arc in lengths])
        graph = np.full((self.nodes, self.nodes), np.inf)
        np.minimum.at(graph, (a, b), np.maximum(total, 1e-3))
        graph = np.minimum(graph, graph.T)
        between = dijkstra(np.where(np.isfinite(graph), graph, 0), directed=False)
        owner = np.zeros(len(c), dtype=int)
        arc = np.zeros(len(c))
        for e in range(len(self.edges)-1, -1, -1):
            owner[self.edges[e]] = e
            arc[self.edges[e]] = lengths[e]
        E = len(self.edges)

        def code(e1, e2, node):
            return (np.minimum(e1, e2)*E+np.maximum(e1, e2))*self.nodes+node
        turns = np.unique([code(e1, e2, self.edges[e1][-1] if d1 > 0 else self.edges[e1][0])
                           for steps in trips for (e1, d1), (e2, _) in zip(steps, steps[1:])])

        def measure(u, v):
            eu, ev = owner[u], owner[v]
            near = [(a[eu], arc[u]), (b[eu], total[eu]-arc[u])]
            far = [(a[ev], arc[v]), (b[ev], total[ev]-arc[v])]
            best = np.where(eu == ev, np.abs(arc[u]-arc[v]), np.inf)
            inside = eu == ev
            along = inside.copy()
            for p, dp in near:
                for q, dq in far:
                    d = dp+between[p, q]+dq
                    better = d < best
                    best = np.where(better, d, best)
                    along = np.where(better, (p == q) & np.isin(code(eu, ev, p), turns), along)
                    inside &= ~better
            return best, along, inside
        return measure


def bends(net, trips):
    """Every distinct triple of consecutive vertices along a trip, end vertices in canonical order."""
    rows = []
    for steps in trips:
        seq = net.sequence(steps)
        a, b, c = seq[:-2], seq[1:-1], seq[2:]
        # A turn-back on the same street is drawn as a reversal, not a bend.
        keep = a != c
        rows.append(np.column_stack((np.minimum(a, c), b, np.maximum(a, c)))[keep])
    return np.unique(np.vstack(rows), axis=0)


class Mesh:
    """A regular grid over the map frame; its node displacements carry the background."""

    def __init__(self, bounds, step=MESH):
        self.lo = np.array(bounds[:2], dtype=float)
        self.hi = np.array(bounds[2:], dtype=float)
        self.nx, self.ny = np.maximum(3, np.ceil((self.hi-self.lo)/step).astype(int)+1)
        self.step = (self.hi-self.lo)/[self.nx-1, self.ny-1]
        self.grid = np.arange(self.nx*self.ny).reshape(self.ny, self.nx)
        self.size = self.grid.size

    def interpolate(self, points):
        """Bilinear weights of the mesh nodes at ``points``."""
        g = (np.asarray(points, dtype=float)-self.lo)/self.step
        i = np.clip(np.floor(g[:, 0]).astype(int), 0, self.nx-2)
        j = np.clip(np.floor(g[:, 1]).astype(int), 0, self.ny-2)
        u, v = np.clip(g[:, 0]-i, 0, 1), np.clip(g[:, 1]-j, 0, 1)
        k = j*self.nx+i
        return csr_matrix((np.column_stack(((1-u)*(1-v), u*(1-v), (1-u)*v, u*v)).ravel(),
                           (np.repeat(np.arange(len(g)), 4),
                            np.column_stack((k, k+1, k+self.nx, k+self.nx+1)).ravel())), shape=(len(g), self.size))

    def operators(self):
        """Per cell, the x and y derivatives of a nodal value; and the changes of those slopes
        from one cell to the next, per cell width."""
        dx, dy = self.step
        g = self.grid

        def stencil(nodes, weights):
            rows = np.arange(nodes[0].size)
            return csr_matrix((np.concatenate([np.full(rows.size, w) for w in weights]),
                               (np.tile(rows, len(nodes)), np.concatenate([n.ravel() for n in nodes]))),
                              shape=(rows.size, self.size))
        corners = [g[:-1, :-1], g[:-1, 1:], g[1:, :-1], g[1:, 1:]]
        gx = stencil(corners, np.array([-1, 1, -1, 1])/(2*dx))
        gy = stencil(corners, np.array([-1, -1, 1, 1])/(2*dy))
        change = [stencil(corners, np.array([1, -1, -1, 1])/np.sqrt(dx*dy)),
                  stencil([g[:, :-2], g[:, 1:-1], g[:, 2:]], np.array([1, -2, 1])/dx),
                  stencil([g[:-2], g[1:-1], g[2:]], np.array([1, -2, 1])/dy)]
        return gx, gy, change

    def warp(self, displacement):
        return lambda points: np.asarray(points, dtype=float)+self.interpolate(points)@displacement

    def distortion(self, displacement):
        """Per cell, the local linear scale and the ratio of the largest to the smallest stretch."""
        gx, gy, _ = self.operators()
        a, b = 1+gx@displacement[:, 0], gy@displacement[:, 0]
        c, d = gx@displacement[:, 1], 1+gy@displacement[:, 1]
        conformal, anticonformal = np.hypot((a+d)/2, (c-b)/2), np.hypot((a-d)/2, (c+b)/2)
        return np.sqrt(np.maximum(a*d-b*c, 0)), (conformal+anticonformal)/np.maximum(conformal-anticonformal, 1e-9)


def built_up(mesh, points):
    """Per mesh cell, how much distortion there matters: little on empty land, fully where lines run."""
    cells = np.floor((points-mesh.lo)/mesh.step).astype(int)
    count = np.zeros((mesh.ny-1, mesh.nx-1))
    np.add.at(count, (np.clip(cells[:, 1], 0, mesh.ny-2), np.clip(cells[:, 0], 0, mesh.nx-2)), 1)
    count = gaussian_filter(count, 144/mesh.step.mean())
    busy = count[count > .5]
    return (EMPTY+(1-EMPTY)*np.clip(count/(np.median(busy) if busy.size else 1), 0, 1)).ravel()


def enlargement(mesh, net, stops, busy):
    """Per mesh cell, how much its neighbourhood must stretch (linearly, beyond 1): its density of
    overview ink and of stops, relative to the median built-up cell."""
    def density(points, weights):
        grid = np.zeros((mesh.ny-1, mesh.nx-1))
        cells = np.floor((points-mesh.lo)/mesh.step).astype(int)
        np.add.at(grid, (np.clip(cells[:, 1], 0, mesh.ny-2), np.clip(cells[:, 0], 0, mesh.nx-2)), weights)
        grid = gaussian_filter(grid, CROWD_RADIUS/mesh.step.mean()).ravel()
        return grid/max(np.median(grid[busy]), 1e-12)
    middles, ink = [], []
    for ids, groups in zip(net.edges, net.groups):
        P = net.raw[ids]
        middles.append((P[1:]+P[:-1])/2)
        ink.append(np.linalg.norm(np.diff(P, axis=0), axis=1)*((len(groups)-1)*OVERVIEW_PITCH+OVERVIEW_STROKE))
    read = np.sqrt(density(np.vstack(middles), np.concatenate(ink))*density(np.asarray(stops, dtype=float), 1.))
    return np.clip(read, 1, ENLARGE_CAP)-1


def clearance(X, measure, half, gap, head, subset=None, margin=0.):
    """Vertex pairs closer than their bundles need, with the distance they need.

    With a ``margin``, pairs nearly that close are returned too, so they are tracked before
    they collide.
    """
    idx = np.arange(len(X)) if subset is None else subset
    u, v = cKDTree(X[idx]).query_pairs(r=max(2*half[idx].max()+gap, 2*head)+margin, output_type="ndarray").T
    u, v = idx[u], idx[v]
    D = half[u]+half[v]+gap
    R = np.maximum(D/2, head)
    dist = np.linalg.norm(X[u]-X[v], axis=1)
    keep = dist < np.maximum(2*R, D)+margin
    u, v, D, R, dist = u[keep], v[keep], D[keep], R[keep], dist[keep]
    s, along, inside = measure(u, v)
    # Where a line turns back on itself (its course between two points over twice their
    # distance), the turn may be no tighter than a circle: within one street of radius R, so
    # a hairpin or a terminal loop keeps a round, open head whose sides may close to D beyond
    # half a turn; through a junction of diameter D. Ordinary corners are left to the
    # renderer. The branches of a fork may meet near their junction.
    R = np.where(inside, R, D/2)
    turn = np.where(s < np.pi*R, 2*R*np.sin(np.minimum(s/(2*R), np.pi/2)), D)
    need = np.where(along, np.where(s > 2*dist, turn, 0.), np.where(s > NEAR*D, D, 0.))
    keep = (need > 0) & (dist < need+margin)
    return u[keep], v[keep], need[keep]


def clearance_rules(net):
    """Clearance at street zoom and, softly, at the wider overview lanes: (half-widths, gap, head
    radius, vertices searched, tolerance)."""
    # Overview bundles are wide, so every third vertex finds their conflicts.
    sparse = np.unique(np.concatenate([ids[::3] for ids in net.edges]+[[ids[0], ids[-1]] for ids in net.edges]))
    return ((net.half, GAP, HEAD, None, CLEAR), (net.overview, OVERVIEW_GAP, OVERVIEW_HEAD, sparse, OVERVIEW_CLEAR))


def track(tracked, rules, X, measure):
    """Add the vertex pairs now close to those already tracked under each clearance rule."""
    out = []
    for previous, (half, gap, head, subset, _) in zip(tracked, rules):
        found = clearance(X, measure, half, gap, head, subset, MARGIN)
        if previous is not None:
            found = tuple(np.r_[a, b] for a, b in zip(previous, found))
        first = np.unique(np.column_stack(found[:2]), axis=0, return_index=True)[1]
        out.append(tuple(a[first] for a in found))
    return out


def separate(tracked, rules, X, raw, Q, rhs):
    """Add least-squares terms pushing tracked pairs that are (nearly) too close apart; the
    unknowns are displacements from ``raw``, line vertices first."""
    for (u, v, D), (*_, tolerance) in zip(tracked, rules):
        d = X[u]-X[v]
        dist = np.maximum(np.linalg.norm(d, axis=1), 1e-9)
        # Only pairs (nearly) too close push apart; pairs already clear are free to move.
        on = dist < D+.5
        u, v, D, d, dist = u[on], v[on], D[on], d[on], dist[on]
        pair = np.arange(len(u))
        B = csr_matrix((np.r_[np.ones(len(u)), -np.ones(len(u))], (np.r_[pair, pair], np.r_[u, v])),
                       shape=(len(u), Q.shape[0]))
        Q = Q+B.T@B/tolerance**2
        # Apart by at least D along the current direction.
        rhs = rhs+B.T@(d/dist[:, None]*np.maximum(dist, D)[:, None]-(raw[u]-raw[v]))/tolerance**2
    return Q, rhs


def report(X, measure, rules):
    """Clearance conflicts remaining at street zoom and in the overview."""
    out = {}
    for name, (half, gap, head, subset, _) in zip(("detail", "overview"), rules):
        u, v, D = clearance(X, measure, half, gap, head, subset)
        short = D-np.linalg.norm(X[u]-X[v], axis=1)
        out[name] = dict(violations=int(np.sum(short > (1 if name == "detail" else 10))),
                         worst=float(short.max(initial=0)))
    return out


class Problem:
    """The joint energy at one straightening strength.

    Per coordinate, the unknowns are the line vertices' displacements from geography followed
    by the mesh nodes' displacements; x and y share one matrix.
    """

    def __init__(self, net, mesh, triples, strength, content, expand):
        raw = net.raw
        N, M = len(raw), mesh.size
        self.net, self.N = net, N
        a, b, k = triples.T
        h1 = np.maximum(np.linalg.norm(raw[b]-raw[a], axis=1), 1e-6)
        h2 = np.maximum(np.linalg.norm(raw[k]-raw[b], axis=1), 1e-6)
        span = (h1+h2)/2
        rows = np.arange(len(a))
        # Change of direction at b, scaled to metres of deflection: zero on any straight line.
        self.K = csr_matrix((np.r_[span/h1, -span/h1-span/h2, span/h2], (np.r_[rows, rows, rows], np.r_[a, b, k])),
                            shape=(len(a), N))
        self.weight = strength*TURN
        self.bending = hstack([self.K, csr_matrix((len(a), M))]).tocsr()
        self.straight = self.K@raw
        # How far a line runs from where the mesh carries its street, and how that bends.
        departure = hstack([identity(N), -mesh.interpolate(raw)]).tocsr()
        swing = self.K@departure
        gx, gy, change = mesh.operators()

        def on_mesh(op):
            return hstack([csr_matrix((op.shape[0], N)), op]).tocsr()
        self.gx, self.gy = gx, gy
        self.slopes = on_mesh(gx), on_mesh(gy)
        W = diags(content)
        strain = (self.slopes[0].T@W@self.slopes[0]+self.slopes[1].T@W@self.slopes[1])/STRAIN**2
        smooth = on_mesh(change[0]).T@on_mesh(change[0])
        for op in change[1:]:
            smooth = smooth+on_mesh(op).T@on_mesh(op)
        smooth = smooth/STRAIN_CHANGE**2
        # Conformality, (dx/dx - dy/dy)^2 + (dx/dy + dy/dx)^2, couples x and y; each coordinate is
        # solved with the other's latest value through ``twist``.
        conformal = (self.slopes[0].T@W@self.slopes[0]+self.slopes[1].T@W@self.slopes[1])/SHAPE**2
        self.twist = ((self.slopes[0].T@W@self.slopes[1]-self.slopes[1].T@W@self.slopes[0])/SHAPE**2).tocsr()
        frame = np.zeros(M)
        frame[np.r_[mesh.grid[0], mesh.grid[-1], mesh.grid[:, 0], mesh.grid[:, -1]]] = 1e6
        self.fixed = (diags(np.r_[np.zeros(N), frame])+departure.T@departure/TIE**2+swing.T@swing/DEPARTURE**2
                      +strain+smooth+conformal).tocsr()
        self.expand = expand
        self.rules = clearance_rules(net)

    def solve(self, measure, X, dU, iterations=ITERATIONS):
        net, N = self.net, self.N
        raw = net.raw
        tracked = [None]*len(self.rules)
        for it in range(iterations):
            if it % REFRESH == 0:
                tracked = track(tracked, self.rules, X, measure)
            r = np.linalg.norm(self.K@X, axis=1)
            omega = self.weight/np.sqrt(r*r+CORE**2)
            Q = self.fixed+self.bending.T@diags(omega)@self.bending
            rhs = -(self.bending.T@(omega[:, None]*self.straight))
            Q, rhs = separate(tracked, self.rules, X, raw, Q, rhs)
            previous = np.vstack((np.zeros((N, 2)), dU))
            rhs = rhs+np.column_stack((self.twist@previous[:, 1], -(self.twist@previous[:, 0])))
            z = np.empty_like(rhs)
            for axis, (slope, g) in enumerate(zip(self.slopes, (self.gx, self.gy))):
                # Crowded cells stretch by at least their expansion along this axis; cells with a
                # negative target shrink by at least as much.
                strain = g@dU[:, axis]
                short = diags((((self.expand > 0) & (strain < self.expand+.01)) |
                               ((self.expand < 0) & (strain > self.expand-.01)))/EXPAND**2)
                z[:, axis] = splu((Q+slope.T@short@slope).tocsc()).solve(rhs[:, axis]+slope.T@(short@self.expand))
            X, dU = raw+z[:N], z[N:]
        return X, dU

    def report(self, X, measure):
        return report(X, measure, self.rules)


def layout_network(net, bounds, trips, strengths, stops, enlargements=(1.,)):
    """Line positions and the background warp at each enlargement and straightening strength.
    An enlargement scales how much larger crowded neighbourhoods are drawn: at 0 none is. At each,
    the solves run through the strengths, each starting from the previous one."""
    mesh = Mesh((bounds[0]-ROOM, bounds[1]-ROOM, bounds[2]+ROOM, bounds[3]+ROOM))
    measure = net.distances(net.raw, trips)
    triples = bends(net, trips)
    content = built_up(mesh, net.raw)
    busy = content > .5
    crowd = enlargement(mesh, net, stops, busy)
    for enlarge in enlargements:
        expand = enlarge*crowd
        X, dU = net.raw, np.zeros((mesh.size, 2))
        for i, strength in enumerate(strengths):
            problem = Problem(net, mesh, triples, strength, content, expand)
            # The first solve starts from geography and has the most to move.
            X, dU = problem.solve(measure, X, dU, ITERATIONS*(2 if i == 0 else 1))
            scale, stretch = (d[busy] for d in mesh.distortion(dU))
            yield enlarge, strength, X, mesh.warp(dU), dict(
                **problem.report(X, measure), scale=(float(np.percentile(scale, 5)), float(np.percentile(scale, 95))),
                stretch=float(np.percentile(stretch, 95)), expansion=1+float(expand.max(initial=0)))

def nearest_segments(net, c, points, allowed, reach=150.):
    """Per point, the nearest segment of an allowed edge within ``reach`` at positions ``c`` (-1 if
    none), how far along it the point lies (0-1), and its signed distance to the side."""
    p, q = net.segments.T
    A, B = c[p], c[q]
    tree = cKDTree((A+B)/2)
    seg, along, side = np.full(len(points), -1), np.zeros(len(points)), np.zeros(len(points))
    for k, (point, edges) in enumerate(zip(points, allowed)):
        idx = np.array(tree.query_ball_point(point, reach), dtype=int)
        idx = idx[np.isin(net.segment_edge[idx], list(edges))] if len(idx) else idx
        if not len(idx):
            continue
        d = B[idx]-A[idx]
        length2 = np.maximum(np.sum(d*d, axis=1), 1e-9)
        t = np.clip(np.sum((point-A[idx])*d, axis=1)/length2, 0, 1)
        foot = A[idx]+t[:, None]*d
        i = np.argmin(np.linalg.norm(point-foot, axis=1))
        w = point-foot[i]
        seg[k], along[k], side[k] = idx[i], t[i], (d[i, 0]*w[1]-d[i, 1]*w[0])/np.sqrt(length2[i])
    return seg, along, side


def attach(net, c, X, points, allowed, reach=150., cap=30.):
    """Carry points (stops) with the nearest allowed edge: same position along it, same side."""
    return carry(net, X, *nearest_segments(net, c, points, allowed, reach), cap)


def carry(net, X, seg, along, side, cap=30.):
    """Positions at layout ``X`` of points found by ``nearest_segments`` (NaN where none).
    ``cap`` limits how far each sits beside its line: one value, or one per point."""
    out = np.full((len(seg), 2), np.nan)
    on = seg >= 0
    p, q = net.segments[seg[on]].T
    e = X[q]-X[p]
    normal = np.column_stack((-e[:, 1], e[:, 0]))/np.maximum(np.linalg.norm(e, axis=1), 1e-9)[:, None]
    limit = np.broadcast_to(np.asarray(cap, dtype=float), side.shape)[on]
    out[on] = X[p]+along[on, None]*e+np.clip(side[on], -limit, limit)[:, None]*normal
    return out


class Pegs:
    """Background points that follow the solved lines: streets, rail and their labels.

    A point within ``reach`` of a line rides it as a stop does, at the same place along it and on
    the same side, so a street meets a line on the map where it meets it on the ground. Every other
    point is displaced from the background field by the harmonic interpolation of those
    displacements along ``links`` (point pairs, such as consecutive points of a street), easing
    back to the field over about ``decay``. A side street therefore moves with the line it leaves,
    and streets that meet stay joined.
    """

    def __init__(self, net, points, links, reach=PEG_REACH, decay=PEG_DECAY):
        self.net, self.points = net, np.asarray(points, dtype=float).reshape(-1, 2)
        n = len(self.points)
        everything = set(range(len(net.edges)))
        self.found = nearest_segments(net, net.raw, self.points, [everything]*n, reach)
        self.anchored = self.found[0] >= 0
        links = np.asarray(links, dtype=int).reshape(-1, 2)
        i, j = links.T
        length = np.maximum(np.linalg.norm(self.points[i]-self.points[j], axis=1), 1.)
        weight = 1/length
        L = csr_matrix((np.r_[weight, weight], (np.r_[i, j], np.r_[j, i])), shape=(n, n))
        mass = np.maximum(np.bincount(np.r_[i, j], np.r_[length, length]/2, n), 1.)
        A = (diags(np.asarray(L.sum(axis=1)).ravel()+mass/decay**2)-L).tocsr()
        free = ~self.anchored
        self.couple = A[free][:, self.anchored]
        self.solver = splu(A[free][:, free].tocsc()) if free.any() else None

    def place(self, X, warp):
        """Positions at layout ``X``, whose background field is ``warp``."""
        base = warp(self.points)
        d = np.zeros_like(base)
        d[self.anchored] = carry(self.net, X, *self.found, PEG_REACH)[self.anchored]-base[self.anchored]
        if self.solver is not None:
            rhs = -(self.couple@d[self.anchored])
            d[~self.anchored] = np.column_stack([self.solver.solve(rhs[:, a]) for a in (0, 1)])
        return base+d


def fit_field(bounds, src, dst, base, step=40., smooth=.6):
    """A smooth field taking ``src`` to ``dst``: ``base`` plus a harmonic correction, with fixed edges."""
    field = Field(bounds, step)
    ny, nx = field.nodes.shape[:2]
    nodes = field.nodes.reshape(-1, 2)
    g = (np.asarray(src)-field.lo)/field.step
    i = np.clip(np.floor(g[:, 0]).astype(int), 0, nx-2)
    j = np.clip(np.floor(g[:, 1]).astype(int), 0, ny-2)
    u, v = np.clip(g[:, 0]-i, 0, 1), np.clip(g[:, 1]-j, 0, 1)
    k = j*nx+i
    B = csr_matrix((np.column_stack(((1-u)*(1-v), u*(1-v), (1-u)*v, u*v)).ravel(),
                    (np.repeat(np.arange(len(g)), 4), np.column_stack((k, k+1, k+nx, k+nx+1)).ravel())),
                   shape=(len(g), nx*ny))
    grid = np.arange(nx*ny).reshape(ny, nx)
    pairs = np.vstack((np.column_stack((grid[:, :-1].ravel(), grid[:, 1:].ravel())),
                       np.column_stack((grid[:-1].ravel(), grid[1:].ravel()))))
    G = csr_matrix((np.tile([1., -1.], len(pairs)), (np.repeat(np.arange(len(pairs)), 2), pairs.ravel())),
                   shape=(len(pairs), nx*ny))
    edge = np.zeros((ny, nx))
    edge[[0, -1]] = edge[:, [0, -1]] = 1
    solver = splu((B.T@B+smooth*(G.T@G)+diags(1e3*edge.ravel())+1e-6*identity(nx*ny)).tocsc())
    residual = np.asarray(dst)-base(np.asarray(src))
    correction = np.column_stack([solver.solve(B.T@residual[:, a]) for a in (0, 1)])
    start = Field(bounds, step)
    start.delta = (base(nodes)-nodes).reshape(field.nodes.shape)
    field.delta = start.delta+correction.reshape(field.nodes.shape)
    # Ease only the correction where it squeezes the background hardest; scaling all of it
    # down would pull the background away from the bus lines everywhere.
    field.limit_distortion(start, rescale=False)
    return field


def _quarters(values, dtype):
    values = np.rint(np.asarray(values)*4)
    limits = np.iinfo(dtype)
    if values.size and (values.min() < limits.min or values.max() > limits.max):
        raise ValueError(f"Layout offsets exceed {dtype}")
    return base64.b64encode(values.astype(dtype).tobytes()).decode("ascii")


def build_layout(edges, trips, bounds, stops, stop_edges, pegs=None, ends=None, skip=(), strengths=STRENGTHS,
                 enlargements=ENLARGEMENTS, grid=True, align=0.):
    """Positions for the browser over a matrix of layouts, one per enlargement and straightening
    strength, which it blends bilinearly; with ``grid``, each of them also routed on an octilinear
    grid (``grid_layout``), which it shows one at a time.

    ``edges, trips`` come from ``line_graph``. ``stops`` are raw stop positions and ``stop_edges``
    the edges each may sit on, those of the trips calling there; a stop with none follows the
    background field. A stop flagged in ``ends``, where a line ends, sits on its line rather than
    beside it, so the line ends at it. ``pegs`` are optional ``(points, links)`` for ``Pegs``. Edges
    in ``skip``, the roads out of the city, follow its lines rather than being solved with them.
    Positions are quarter units: raw vertices unsigned, raw pegs signed 32-bit, everything else
    as signed offsets from raw.
    ``strengths`` and ``enlargements`` each run evenly from 0 to 1, so a slider at t sits at level
    t*(n-1); the levels run through the strengths at each enlargement in turn. With neither, the
    lines keep their true positions except where bundles must move apart to keep clear. The grid
    levels, in the same order, go in ``layout["grid"]`` with their bend-excess reduction, octilinear
    share and edges left off the grid. The presets are the actual geography, the NYC map, at full
    enlargement and the strength calibrated to its target reduction, and with ``grid`` the Chicago
    diagram, routed from half strength at full enlargement. With ``grid`` and ``align``, the grid
    levels are also routed with the map turned anticlockwise by ``align`` degrees, its best alignment,
    in ``layout["grid"]["aligned"]``; their report entries carry ``align``.
    """
    net = Network(edges)
    stops = np.asarray(stops, dtype=float)
    allowed = [set(e) for e in stop_edges]
    trips = list(trips.values())
    pegged = Pegs(net, *pegs) if pegs is not None else None
    # The roads out of the city are not solved with its lines, which they would pull out of shape:
    # they follow them as streets do, riding a line where they run along it and easing back to the
    # background further out. Where a road out leaves a city edge, that edge is solved whole, as it
    # would be with no road out there, and the vertex where it leaves is placed along it.
    chains = city_chains(net, skip)
    city = net
    if skip:
        def polyline(parts):
            out = []
            for e, sign in parts:
                verts = np.asarray(edges[e][0], dtype=float)[::sign]
                out.extend(verts if not out else verts[1:])
            return np.array(out)
        city = Network([(polyline(parts), groups) for parts, groups in chains])
        arc = lambda P: (lambda c: c/max(c[-1], 1e-9))(np.concatenate(([0.], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1)))))
        dst, lo, hi, w = [], [], [], []
        for k, (parts, _) in enumerate(chains):
            nid, cid = chain_ids(net, parts), city.edges[k]
            s_net, s_city = arc(net.raw[nid]), arc(city.raw[cid])
            j = np.clip(np.searchsorted(s_city, s_net, side="right")-1, 0, len(cid)-2)
            dst.append(nid)
            lo.append(cid[j])
            hi.append(cid[j+1])
            w.append(np.clip((s_net-s_city[j])/np.maximum(s_city[j+1]-s_city[j], 1e-9), 0, 1))
        dst, lo, hi, w = (np.concatenate(a) for a in (dst, lo, hi, w))
    # Each trip's runs over the city's edges: a run ends where the trip leaves them or walks only
    # part of a joined edge, as a road out's route does where its road leaves the city's lines.
    where = {e: (k, i, sign) for k, (parts, _) in enumerate(chains) for i, (e, sign) in enumerate(parts)}
    runs = []
    for steps in trips:
        steps, run, j = list(steps), [], 0
        while j < len(steps):
            e, d = steps[j]
            if e in where:
                k, i, sign = where[e]
                parts = chains[k][0] if d*sign > 0 else chains[k][0][::-1]
                if i == (0 if d*sign > 0 else len(parts)-1) and [s[0] for s in steps[j:j+len(parts)]] == [p[0] for p in parts]:
                    run.append((k, d*sign))
                    j += len(parts)
                    continue
            if run:
                runs.append(run)
                run = []
            j += 1
        if run:
            runs.append(run)
    out = np.unique(np.concatenate([net.edges[e] for e in skip])) if skip else np.empty(0, dtype=int)
    local = {v: i for i, v in enumerate(out)}
    roads = Pegs(city, net.raw[out], [(local[a], local[b]) for e in skip
                                      for a, b in zip(net.edges[e][:-1], net.edges[e][1:])]) if skip else None
    solved = layout_network(city, bounds, runs, strengths, stops, enlargements)
    cap = np.where(ends, 0., 30.) if ends is not None else 30.

    def place(solution, warp, turn=None):
        """All the vertices, the browser's level and its fit, for the city's lines at ``solution``;
        with ``turn``, the level is shown turned by it."""
        X = net.raw.copy()
        if roads is not None:
            X[out] = roads.place(solution, warp)
            X[dst] = (1-w)[:, None]*solution[lo]+w[:, None]*solution[hi]
        else:
            X = solution.copy()
        placed = attach(net, net.raw, X, stops, allowed, cap=cap)
        on = ~np.isnan(placed[:, 0])
        field = fit_field(bounds, np.vstack((net.raw, stops[on])), np.vstack((X, placed[on])), warp, FIELD_STEP)
        placed[~on] = field.warp(stops[~on])
        fit = {"background": float(np.percentile(np.linalg.norm(field.warp(net.raw)-X, axis=1), 95)),
               "moved": [float(np.percentile(np.linalg.norm(X-net.raw, axis=1), q)) for q in (50, 95, 100)]}
        pegs_at = pegged.place(X, field.warp) if pegged is not None else None
        if turn is not None:
            # A bilinear field turned stays bilinear, so turning its nodes turns it exactly.
            field.delta = turn(field.nodes+field.delta)-field.nodes
            X, placed = turn(X), turn(placed)
            pegs_at = turn(pegs_at) if pegs_at is not None else None
        level = {"vertices": _quarters(X-net.raw, "<i2"), "stops": _quarters(placed-stops, "<i2"), "field": field.pack()}
        if pegged is not None:
            level["pegs"] = _quarters(pegs_at-pegged.points, "<i2")
            fit["pegged"] = int(pegged.anchored.sum())
        return X, level, fit

    levels, positions, report, bases = [], [], [], []
    for enlarge, strength, solution, warp, info in solved:
        X, level, fit = place(solution, warp)
        levels.append(level)
        positions.append(X)
        bases.append((solution, warp))
        report.append(dict(enlarge=enlarge, strength=strength, grid=False, **fit, **info))
    reduction, sample = bend_reduction(net, net.raw, chains)
    straight, nyc, reductions = calibrate(reduction, positions, (len(enlargements), len(strengths)))
    presets = {"geography": {"straight": 0., "enlarge": 0., "grid": False, "reduction": reductions[0][0]},
               "nyc": {"straight": straight, "enlarge": 1., "grid": False, "reduction": nyc}}
    # Vertices fit in 16 bits up to 16 km across; a wider map, as with routes passing through, takes 32.
    wide = bool(len(net.raw)) and float(np.max(net.raw)) * 4 > np.iinfo("<u2").max
    layout = dict(vertices=_quarters(net.raw, "<i4" if wide else "<u2"), edges=[[ids.tolist(), groups]
                                                             for ids, groups in zip(net.edges, net.groups)],
                  levels=levels, segmentLength=FIELD_STEP, strengths=list(strengths),
                  enlargements=list(enlargements), sample=sample, reductions=reductions,
                  presets=presets)
    if wide:
        layout["wideVertices"] = True
    if grid:
        variants = {"levels": [], "reductions": [], "octilinear": [], "failed": []}
        for (solution, warp), plain in zip(bases, report[:len(bases)]):
            diagram, failed = octilinear(city, solution, trips=runs)
            X, level, fit = place(diagram, warp)
            variants["levels"].append(level)
            variants["reductions"].append(reduction(X))
            variants["octilinear"].append(octilinear_share(city, diagram))
            variants["failed"].append(failed)
            report.append(dict(plain, grid=True, **fit, octilinear=variants["octilinear"][-1], failed=failed))
        layout["grid"] = variants
        chicago = len(strengths)*(len(enlargements)-1)+int(.5*(len(strengths)-1)+.5)
        presets["chicago"] = {"straight": .5, "enlarge": 1., "grid": True,
                              "reduction": variants["reductions"][chicago]}
        if align:
            # The best alignment: each grid level routed with the map turned anticlockwise by ``align``
            # degrees about its middle, and shown turned, so lines and land, stops, streets and labels
            # all turn with it.
            t = np.radians(align)
            centre = np.array([(bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2])
            rotate = lambda P, s=1: (np.asarray(P, dtype=float)-centre)@np.array(
                [[np.cos(t), -s*np.sin(t)], [s*np.sin(t), np.cos(t)]])+centre
            aligned = {"angle": float(align), "levels": [], "reductions": [], "octilinear": [], "failed": []}
            for (solution, warp), plain in zip(bases, report[:len(bases)]):
                diagram, failed = octilinear(city, rotate(solution), trips=runs)
                X, level, fit = place(rotate(diagram, -1), warp, turn=rotate)
                aligned["levels"].append(level)
                aligned["reductions"].append(reduction(X))
                aligned["octilinear"].append(octilinear_share(city, diagram))
                aligned["failed"].append(failed)
                report.append(dict(plain, grid=True, align=float(align), **fit,
                                   octilinear=aligned["octilinear"][-1], failed=failed))
            variants["aligned"] = aligned
    if pegged is not None:
        layout["pegs"] = _quarters(pegged.points, "<i4")
    return layout, report


def bend_reduction(net, c, chains=None):
    """The median reduction in excess length over long local edges, as a function of positions,
    and how many edges it measures. With ``chains`` from ``city_chains``, an edge split only where
    a road out leaves it counts whole."""
    runs = ([chain_ids(net, parts) for parts, groups in chains if groups] if chains is not None
            else [ids for ids, groups in zip(net.edges, net.groups) if groups])
    runs = [ids for ids in runs if np.linalg.norm(np.diff(c[ids], axis=0), axis=1).sum() >= 350 and
            .025 <= excess_length(c[ids]) <= .65]
    base = np.array([excess_length(c[ids]) for ids in runs])

    def reduction(X):
        return float(np.median(1-np.array([excess_length(X[ids]) for ids in runs])/base)) if runs else 0.
    return reduction, len(runs)


def calibrate(reduction, positions, shape, target=.60):
    """``reduction`` (``bend_reduction``) along both blended sliders, every tenth of a level, for
    ``positions`` solved at ``shape`` (enlargements, strengths), the strengths at each enlargement
    in turn; and the strength at full enlargement that gives the ``target``, with its reduction."""
    rows = [positions[i:i+shape[1]] for i in range(0, len(positions), shape[1])]

    def blend(levels, t):
        if len(levels) == 1:
            return levels[0]
        s = t*(len(levels)-1)
        k = min(int(s), len(levels)-2)
        return levels[k]+(s-k)*(levels[k+1]-levels[k])
    across, along = (np.linspace(0, 1, 10*(n-1)+1) for n in shape)
    reductions = [[reduction(blend([blend(row, t) for row in rows], u)) for t in along] for u in across]
    top = reductions[-1]
    strength = float(along[np.argmin(np.abs(np.asarray(top)-target))])
    for i, (low, high) in enumerate(pairwise(top)):
        if low <= target <= high and low < high:
            strength = float(np.interp(target, [low, high], along[i:i+2]))
            break
    strength = round(strength, 3)
    return strength, reduction(blend(rows[-1], strength)), reductions


def city_chains(net, skip=()):
    """The city's edges for solving its layout, each as ``([(edge, ±1), ...], groups)``: every edge
    not in ``skip`` (the roads out), joined end to end with the next where a road out leaving there
    is all that splits them, with the groups they have in common. -1 walks an edge backwards."""
    kept = [e for e in range(len(net.edges)) if e not in skip]
    at, leaving = defaultdict(list), defaultdict(set)
    for e in kept:
        for v in {int(net.edges[e][0]), int(net.edges[e][-1])}:
            at[v].append(e)
    for e in skip:
        for v in (int(net.edges[e][0]), int(net.edges[e][-1])):
            leaving[v].update(net.groups[e])

    def joins(v):
        pair = at[v]
        if v not in leaving or len(pair) != 2:
            return False
        a, b = (set(net.groups[e]) for e in pair)
        return bool(a & b) and a-leaving[v] == b-leaving[v]

    seen, chains = set(), []
    for e in kept:
        if e in seen:
            continue
        seen.add(e)
        parts = [(e, 1)]
        for forward in (True, False):
            while True:
                last, sign = parts[-1] if forward else parts[0]
                ids = net.edges[last][::sign]
                v = int(ids[-1] if forward else ids[0])
                f = next((f for f in at[v] if f not in seen), None) if joins(v) else None
                if f is None:
                    break
                seen.add(f)
                if forward:
                    parts.append((f, 1 if int(net.edges[f][0]) == v else -1))
                else:
                    parts.insert(0, (f, 1 if int(net.edges[f][-1]) == v else -1))
        chains.append((parts, [g for g in net.groups[e] if all(g in net.groups[f] for f, _ in parts)]))
    return chains


def chain_ids(net, parts):
    """The vertex ids along a chain of ``city_chains``."""
    ids = []
    for e, sign in parts:
        part = net.edges[e][::sign]
        ids.extend(part if not ids else part[1:])
    return np.array(ids)

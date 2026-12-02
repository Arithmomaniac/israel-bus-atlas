"""Common cartographic fields and the shared line graph of the bus network."""

import base64
from collections import defaultdict

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
from shapely.geometry import LineString


class Field:
    def __init__(self, bounds, step):
        self.lo = np.array(bounds[:2], dtype=float)
        self.hi = np.array(bounds[2:], dtype=float)
        nx, ny = np.maximum(3, np.ceil((self.hi - self.lo) / step).astype(int) + 1)
        self.step = (self.hi-self.lo) / [nx-1, ny-1]
        self.nodes = np.stack(np.meshgrid(np.linspace(self.lo[0], self.hi[0], nx),
                                          np.linspace(self.lo[1], self.hi[1], ny)), axis=-1)
        self.delta = np.zeros_like(self.nodes)

    def sample(self, values, points):
        ij = ((np.asarray(points) - self.lo) / self.step).T[::-1]
        return map_coordinates(values, ij, order=1, mode="nearest", prefilter=False)

    def warp(self, points, strength=1.):
        points = np.asarray(points, dtype=float)
        return points + strength * np.column_stack([self.sample(self.delta[..., i], points) for i in (0, 1)])

    def limit_distortion(self, start=None, rescale=True):
        # For bilinear cells the Jacobian determinant is affine in position, so
        # its minimum is at a corner; along the slider it is quadratic in strength.
        # Without ``rescale``, cells still too compressed after local smoothing are left as
        # they are instead of scaling down the whole change from ``start``.
        base = np.zeros_like(self.delta) if start is None else start.delta
        x = np.diff(base, axis=1)/self.step[0]+[1, 0]
        y = np.diff(base, axis=0)/self.step[1]+[0, 1]
        def derivatives():
            change = self.delta-base
            return np.diff(change, axis=1)/self.step[0], np.diff(change, axis=0)/self.step[1]
        u, v = derivatives()
        def minimum(t):
            result = np.ones(u[:-1].shape[:2])
            for a, ex in ((u[:-1], x[:-1]), (u[1:], x[1:])):
                for b, ey in ((v[:,:-1], y[:,:-1]), (v[:,1:], y[:,1:])):
                    initial = ex[...,0]*ey[...,1]-ex[...,1]*ey[...,0]
                    trace = a[...,0]*ey[...,1]-a[...,1]*ey[...,0]+ex[...,0]*b[...,1]-ex[...,1]*b[...,0]
                    det = a[...,0]*b[...,1]-a[...,1]*b[...,0]
                    peak = np.clip(-trace/(2*np.maximum(det, 1e-12)), 0, t)
                    result = np.minimum(result, initial+np.minimum(t*(trace+t*det), peak*(trace+peak*det)))
            return result
        for _ in range(12):
            bad = minimum(1) < .16
            if not bad.any():
                return
            mask = np.pad(bad, ((0,1),(0,1)))
            weight = np.clip(gaussian_filter(mask.astype(float), 2)*12, 0, 1)[...,None]
            self.delta += weight*(gaussian_filter(self.delta, (1.5,1.5,0))-self.delta)
            self.delta[:, [0,-1], 0] = self.delta[[0,-1], :, 1] = 0
            u, v = derivatives()
        if rescale and minimum(1).min() < .15:
            lo, hi = 0., 1.
            for _ in range(16):
                mid = (lo+hi)/2
                if minimum(mid).min() >= .15:
                    lo = mid
                else:
                    hi = mid
            self.delta = base+lo*(self.delta-base)

    def pack(self):
        # Quarter-metre signed offsets keep the offline HTML small without visible quantization.
        return dict(nx=self.nodes.shape[1], ny=self.nodes.shape[0], step=self.step.tolist(),
                    offsets=base64.b64encode(np.rint(self.delta*4).astype("<i2").tobytes()).decode("ascii"))


def excess_length(points):
    points = np.asarray(points)
    chord = np.linalg.norm(points[-1] - points[0])
    return np.linalg.norm(np.diff(points, axis=0), axis=1).sum() / chord - 1 if chord > 0 else np.inf


def _network(paths, ranks):
    """Chains of spans with one set of groups, between junctions, trip ends and U-turns."""
    walks, usage, incident, stops = {}, defaultdict(set), defaultdict(set), set()
    for key, points in paths.items():
        walk = []
        for a, b in zip(points, points[1:]):
            a, b = tuple(a), tuple(b)
            if a == b:
                continue
            span, sign = ((a, b), 1) if a < b else ((b, a), -1)
            usage[span].add(ranks[key[0]])
            incident[a].add(span)
            incident[b].add(span)
            if walk and walk[-1][0] == span:  # A U-turn ends an edge.
                stops.add(a)
            walk.append((span, sign))
        if not walk:
            raise ValueError(f"Zero-length shape for {key}")
        walks[key] = walk
        first, last = walk[0], walk[-1]
        stops.update((first[0][0 if first[1] == 1 else 1], last[0][1 if last[1] == 1 else 0]))

    def junction(v):
        spans = incident[v]
        return v in stops or len(spans) != 2 or len({frozenset(usage[s]) for s in spans}) > 1

    edges, along = [], {}

    def chain(v, span):
        verts = [v]
        while True:
            along[span] = (len(edges), 1 if span[0] == v else -1)
            v = span[1] if span[0] == v else span[0]
            verts.append(v)
            if v == verts[0] or junction(v):
                break
            span = next(s for s in incident[v] if s != span)
        edges.append((verts, sorted(usage[span])))

    for v in sorted(v for v in incident if junction(v)):
        for span in sorted(incident[v]):
            if span not in along:
                chain(v, span)
    for span in sorted(usage):
        if span not in along:  # A closed loop with no junction.
            chain(span[0], span)
    return edges, along, walks, junction


def merge_close_junctions(paths, ranks, reach):
    """Contract edges shorter than ``reach`` and fold close parallel edges between two nodes.

    Matching leaves near-duplicate junctions a few metres apart, for example where some trips
    use a collapsed roundabout's centre and others its approach. Each tiny edge would get
    its own lane order and connecting curves, tying the lines into a knot. This is the
    topology clean-up step of LOOM (Bast, Brosi and Storandt). A merged cluster is kept
    within ``reach`` across, so a street of short edges does not collapse to a point.
    """
    paths = {k: [tuple(map(float, p)) for p in v] for k, v in paths.items()}
    for _ in range(10):
        edges = _network(paths, ranks)[0]
        members = {}

        def cluster(v):
            return members.setdefault(v, [v])

        drop = set()
        for verts, _ in sorted(edges, key=lambda e: LineString(e[0]).length):
            if LineString(verts).length >= reach:
                break
            a, b = cluster(verts[0]), cluster(verts[-1])
            if a is not b:
                if max(np.hypot(p[0]-q[0], p[1]-q[1]) for p in a for q in b) > reach:
                    continue
                a.extend(b)
                for v in b:
                    members[v] = a
            drop.update(verts[1:-1])
        where = {}
        for group in {id(g): g for g in members.values()}.values():
            centre = tuple(np.round(np.mean(group, axis=0), 2))
            where.update(dict.fromkeys(group, centre))

        def place(v):
            return where.get(v, v)

        between = defaultdict(list)
        for verts, groups in edges:
            a, b = place(verts[0]), place(verts[-1])
            if a != b and not drop.intersection(verts[1:-1]):
                between[frozenset((a, b))].append((verts if a < b else verts[::-1], len(groups)))
        inserts = {}
        for options in between.values():
            options.sort(key=lambda o: (-o[1], LineString(o[0]).length))
            keeper = LineString([place(v) for v in options[0][0]])
            for verts, _ in options[1:]:
                if keeper.hausdorff_distance(LineString([place(v) for v in verts])) < reach:
                    drop.update(verts[1:-1])
                    a, b = place(options[0][0][0]), place(options[0][0][-1])
                    inserts[a, b] = options[0][0][1:-1]
                    inserts[b, a] = options[0][0][-2:0:-1]
        if not drop and all(where[v] == v for v in where):
            return paths
        result = {}
        for key, points in paths.items():
            walk = []
            for v in points:
                if v in drop:
                    continue
                v = place(v)
                if walk and v == walk[-1]:
                    continue
                if walk and (walk[-1], v) in inserts:
                    walk.extend(inserts[walk[-1], v])
                walk.append(v)
            result[key] = walk
        paths = result
    return paths


def join_ends(paths, ends, stops, reach=40., near=50.):
    """Line ends at one place meet at one point.

    Lines that end a few metres apart, such as the arrivals and departures of a terminus, would
    otherwise be separate lines to the layout, which keeps separate lines apart and so pulls the
    terminus into loose ends. ``ends`` maps each end that may join, ``(key, 0)`` for a path's start
    or ``(key, -1)`` for its end, to the position of its stop; ``stops`` maps each key to the
    positions of the stops its trip serves. Ends within ``reach`` of each other whose stops are
    within ``near`` meet at their mean. An end then within ``reach`` of another line serving a
    stop within ``near`` of its own, as at a terminal with separate set-down and pick-up
    platforms, runs on to that line's nearest vertex. Returns new paths.
    """
    paths = {k: [tuple(map(float, p)) for p in v] for k, v in paths.items()}
    items = list(ends.items())
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def gap(p, q):
        return float(np.hypot(p[0]-q[0], p[1]-q[1]))

    for a, ((ka, ia), sa) in enumerate(items):
        for b in range(a+1, len(items)):
            (kb, ib), sb = items[b]
            if gap(paths[ka][ia], paths[kb][ib]) < reach and gap(sa, sb) < near:
                parent[find(a)] = find(b)
    clusters = defaultdict(list)
    for i, item in enumerate(items):
        clusters[find(i)].append(item)
    for members in clusters.values():
        if len(members) > 1:
            centre = tuple(np.round(np.mean([paths[k][i] for (k, i), _ in members], axis=0), 2))
            for (k, i), _ in members:
                paths[k][i] = centre
        (k0, i0), s0 = members[0]
        here, own = paths[k0][i0], {k for (k, _), _ in members}
        best = None
        for k, points in paths.items():
            if k in own or not np.any(np.hypot(*(np.asarray(stops[k], dtype=float)-s0).T) < near):
                continue
            V = np.asarray(points)
            d = np.hypot(*(V-here).T)
            j = int(d.argmin())
            if d[j] < reach and (best is None or d[j] < best[0]):
                best = (d[j], tuple(V[j]))
        if best and best[0] > .01:
            for (k, i), _ in members:
                paths[k] = paths[k]+[best[1]] if i == -1 else [best[1]]+paths[k]
    return paths


def line_graph(paths, ranks, reach=0, chains=()):
    """Shared edges of the bus network, each with one lane order, and each trip's edge walk.

    Spans used by the same groups form one edge, ordered left to right along the edge's
    vertex order. The renderer smooths an edge once and offsets every lane from it, so
    routes sharing a street cannot weave. At junctions, where groups join, leave or turn,
    each edge's order is chosen to minimize line crossings (metro-line crossing
    minimization). A single left/right side per street cannot do this: at a T where lines
    go straight, left and right, any consistent orientation forces one pair to swap.
    Junctions closer than ``reach`` are first merged (see ``merge_close_junctions``).
    ``chains`` lists paths one bus runs in turn, each a sequence of ``(key, reversed)``, such as
    the road it comes in by, reversed as it is stored running outwards, its city section and the
    road it leaves by: crossings are counted along the whole chain, so a line takes the side of
    its bundle its way on leaves by.

    Returns ``(edges, trips)``: ``edges`` is a list of ``(vertices, groups)`` and ``trips``
    maps each path key to its ``(edge index, +1 or -1)`` traversals in travel order.
    """
    if reach:
        paths = merge_close_junctions(paths, ranks, reach)
    edges, along, walks, junction = _network(paths, ranks)

    def heading(verts):
        start = np.asarray(verts[0])
        for p in verts[1:]:
            delta = np.asarray(p)-start
            if np.hypot(*delta) >= 36:
                break
        return np.arctan2(delta[1], delta[0])

    # Edge ends in angular order around each node. A lane at a larger offset along the
    # outward left normal sits at a larger angle, so (arc, rank) gives the circular order.
    arcs = defaultdict(list)
    for e, (verts, _) in enumerate(edges):
        arcs[verts[0]].append((heading(verts), (e, 0)))
        arcs[verts[-1]].append((heading(verts[::-1]), (e, 1)))
    arc = {v: {end: i for i, (_, end) in enumerate(sorted(items))} for v, items in arcs.items()}
    chords = defaultdict(lambda: defaultdict(set))
    chained = {key for chain in chains for key, _ in chain}
    runs = [(key[0], walk) for key, walk in walks.items() if key not in chained]
    runs += [(chain[0][0][0], [step for key, back in chain for step in
                               ([(span, -g) for span, g in reversed(walks[key])] if back else walks[key])])
             for chain in chains]
    for number, walk in runs:
        group = ranks[number]
        for (s1, g1), (s2, g2) in zip(walk, walk[1:]):
            (e1, d1), (e2, d2) = along[s1], along[s2]
            node = s1[1] if g1 == 1 else s1[0]
            if node not in arc or (e1, 1 if g1*d1 == 1 else 0) not in arc[node]:
                continue
            ends = (e1, 1 if g1*d1 == 1 else 0), (e2, 0 if g2*d2 == 1 else 1)
            if ends[0] != ends[1]:
                chords[node][group].add(tuple(sorted(ends)))

    order = [list(members) for _, members in edges]
    index = [{g: i for i, g in enumerate(o)} for o in order]

    def position(node, end, group, trial):
        e, side = end
        i, k = (trial[group], 2) if e == trial[None] else (index[e][group], len(order[e]))
        return arc[node][end], (i if side == 0 else k-1-i)

    def crosses(p, q):
        a, b = sorted(p)
        c, d = sorted(q)
        return (a < c < b) != (a < d < b)

    def pair_cost(e, first, second):
        trial = {None: e, first: 0, second: 1}
        verts = edges[e][0]
        total = 0
        for node in {verts[0], verts[-1]}:
            mine = [c for c in chords[node].get(first, ()) if e in (c[0][0], c[1][0])]
            theirs = [c for c in chords[node].get(second, ()) if e in (c[0][0], c[1][0])]
            for p in mine:
                for q in theirs:
                    total += crosses([position(node, x, first, trial) for x in p],
                                     [position(node, x, second, trial) for x in q])
        return total

    def cost(sequence, C):
        return sum(C[a][b] for i, a in enumerate(sequence) for b in sequence[i+1:])

    def best(members, C):
        k = len(members)
        if k <= 9:
            # Exact order for this edge given its neighbours: DP over prefixes.
            table = {0: (0, ())}
            for subset in range(1, 1 << k):
                table[subset] = min((table[subset & ~(1 << j)][0] +
                                     sum(C[members[i]][members[j]] for i in range(k) if subset >> i & 1 and i != j),
                                     table[subset & ~(1 << j)][1] + (members[j],))
                                    for j in range(k) if subset >> j & 1)
            return list(table[(1 << k)-1][1])
        sequence = list(members)
        while True:
            options = []
            for g in sequence:
                rest = [h for h in sequence if h != g]
                options += [rest[:i]+[g]+rest[i:] for i in range(len(rest)+1)]
            candidate = min(options, key=lambda s: cost(s, C))
            if cost(candidate, C) >= cost(sequence, C):
                return sequence
            sequence = candidate

    # Coordinate descent: each step optimizes one edge with its neighbours fixed, so the
    # total number of crossings never increases.
    busy = sorted((e for e in range(len(edges)) if len(order[e]) > 1), key=lambda e: (-len(order[e]), e))
    for _ in range(30):
        changed = False
        for e in busy:
            members = order[e]
            C = {a: {b: pair_cost(e, a, b) for b in members if b != a} for a in members}
            candidate = best(members, C)
            if cost(candidate, C) < cost(members, C):
                order[e], index[e], changed = candidate, {g: i for i, g in enumerate(candidate)}, True
        if not changed:
            break

    trips = {}
    for key, walk in walks.items():
        steps = []
        for span, sign in walk:
            e, direction = along[span]
            if not steps or steps[-1][0] != e or junction(span[0 if sign == 1 else 1]):
                steps.append((e, sign*direction))
        trips[key] = steps
    return [(verts, order[e]) for e, (verts, _) in enumerate(edges)], trips

"""Street-scale drawing geometry. Never used to calculate the atlas deformation."""

from collections import defaultdict
from itertools import groupby

import numpy as np
from scipy.spatial import cKDTree
from shapely import (LineString, MultiLineString, Point, Polygon, STRtree, get_coordinates,
                     line_interpolate_point, line_merge, linestrings, points)


def samples(line, fraction):
    return get_coordinates(line_interpolate_point(line, fraction, normalized=True))


class RoadSpines:
    def __init__(self, roads):
        self.strokes = []
        owner = np.full(len(roads), -1)
        joints = {}

        def add(ids, spine):
            owner[ids] = len(self.strokes)
            self.strokes.append((ids, spine))

        divided, circles = defaultdict(list), defaultdict(list)
        for i, (tags, _) in enumerate(roads):
            level = (tags.get("layer", "0"), tags.get("bridge", "no"), tags.get("tunnel", "no"))
            name = tags.get("name") or tags.get("ref")
            if tags.get("junction") == "roundabout":
                circles[level].append(i)
            elif name and tags.get("oneway") in {"yes", "1", "-1"}:
                divided[name, tags["highway"], level].append(i)

        # OSM often splits one traffic circle into a separate way at every arm.
        rings, ring_owners = [], []
        for ids in circles.values():
            edges = {frozenset(roads[i][1].coords[:2]): i for i in ids}
            joined = line_merge(MultiLineString([roads[i][1] for i in ids]))
            for ring in getattr(joined, "geoms", [joined]):
                if ring.is_ring and ring.length <= 180:
                    nodes = list(ring.coords)
                    members = [edges[key] for a, b in zip(nodes, nodes[1:]) if (key := frozenset((a, b))) in edges]
                    polygon = Polygon(ring)
                    center = tuple(np.round(polygon.centroid.coords[0], 2))
                    joints.update(dict.fromkeys(nodes, center))
                    ring_owners.append(len(self.strokes))
                    rings.append(polygon)
                    add(members, Point(center))
        self.rings, self.ring_owners = STRtree(rings), ring_owners

        self.pair_count = 0
        for ids in divided.values():
            # GEOS' directed merge joins fragmented ways without reversing traffic.
            # Split back at a median nose where two opposing arms form a U.
            directed = [roads[i][1].reverse() if roads[i][0].get("oneway") == "-1" else roads[i][1] for i in ids]
            first_edges = {tuple(line.coords[:2]): i for i, line in zip(ids, directed)}
            joined = line_merge(MultiLineString(directed), directed=True)
            chains = []
            for line in getattr(joined, "geoms", [joined]):
                coords = np.asarray(line.coords)
                delta = np.diff(coords, axis=0)
                cuts = np.where(np.sum(delta[1:]*delta[:-1], axis=1) < 0)[0] + 1
                for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(coords)-1]):
                    nodes = list(map(tuple, coords[a:b+1]))
                    members = [first_edges[e] for e in zip(nodes, nodes[1:]) if e in first_edges]
                    if members and sum(len(roads[i][1].coords)-1 for i in members) == b-a:
                        chains.append((LineString(nodes), members))
            pairs = []
            for i, (a, _) in enumerate(chains):
                for j in range(i):
                    b = chains[j][0]
                    short, long = sorted((a.length, b.length))
                    if short < 20 or short < .70*long:
                        continue
                    ends = np.linalg.norm(np.asarray(a.coords)[[0,-1]]-np.asarray(b.coords)[[-1,0]], axis=1)
                    if ends.max() > 45 or ends.mean() > .55*short:
                        continue
                    f = np.linspace(0, 1, max(5, int(long/16)+1))
                    gap = np.linalg.norm(samples(a, f)-samples(b, 1-f), axis=1)
                    if gap.max() <= 45:
                        pairs.append((gap.mean(), i, j))
            for _, i, j in sorted(pairs):
                a, ai = chains[i]
                b, bi = chains[j]
                if np.any(owner[ai+bi] >= 0):
                    continue
                f = np.linspace(0, 1, max(3, int(max(a.length, b.length)/12)+1))
                spine = (samples(a, f)+samples(b, 1-f))/2
                for end in (0, -1):
                    anchors = [joints[p] for p in (a.coords[end], b.coords[-1-end]) if p in joints]
                    if anchors:
                        spine[end] = np.mean(anchors, axis=0)
                line = LineString(spine.round(2))
                for road in (a, b):
                    for p in road.coords:
                        if p not in joints:
                            joints[p] = line.interpolate(line.project(Point(p))).coords[0]
                add(ai+bi, line)
                self.pair_count += 1

        for i, (_, line) in enumerate(roads):
            if owner[i] < 0:
                add([i], LineString([joints.get(p, p) for p in line.coords]))

        # Match the heading as well as the location of each bus span against the
        # original road segments, not the midpoint of the divided street.
        segments, owners, oneway = [], [], []
        for i, (tags, line) in enumerate(roads):
            p = np.asarray(line.coords)
            spans = np.stack((p[:-1], p[1:]), axis=1)
            spans = spans[np.any(spans[:, 0] != spans[:, 1], axis=1)]
            segments.extend(spans)
            owners.extend([owner[i]]*len(spans))
            sign = tags.get("oneway")
            oneway.extend([1 if sign in {"yes", "1"} else -1 if sign == "-1" else 0]*len(spans))
        spans = np.asarray(segments).reshape(-1, 2, 2)
        self.tree = STRtree(linestrings(spans))
        self.starts = spans[:, 0]
        self.vectors = spans[:, 1]-self.starts
        self.lengths = np.linalg.norm(self.vectors, axis=1)
        self.unit = self.vectors/self.lengths[:, None]
        self.owner, self.oneway = np.asarray(owners, dtype=int), np.asarray(oneway)
        self.nodes = [np.asarray(s.segmentize(12).coords).round(2) for _, s in self.strokes]
        self.nearest = [cKDTree(p) for p in self.nodes]

    def trace(self, path):
        raw = np.asarray(LineString(path).segmentize(14).coords)
        delta = np.diff(raw, axis=0)
        middle = raw[:-1]+delta/2
        heading = delta/np.maximum(np.linalg.norm(delta, axis=1)[:, None], 1e-9)
        probes = points(middle)
        row, col = self.tree.query(probes, predicate="dwithin", distance=9)
        cosine = np.sum(heading[row]*self.unit[col], axis=1)
        ok = np.where(self.oneway[col], cosine*self.oneway[col], abs(cosine)) > .78
        row, col, cosine = row[ok], col[ok], cosine[ok]
        offset = middle[row]-self.starts[col]
        along = np.clip(np.sum(offset*self.unit[col], axis=1), 0, self.lengths[col])
        cost = np.linalg.norm(offset-along[:, None]*self.unit[col], axis=1)+8*(1-abs(cosine))
        order = np.argsort(cost, kind="stable")
        _, first = np.unique(row[order], return_index=True)
        best = order[first]
        match = np.full(len(middle), -1)
        match[row[best]] = self.owner[col[best]]
        # Traffic shapes often cut across an island instead of tracing its rim.
        # Require a matched rim within this visit so an overpass stays untouched.
        inside, rings = self.rings.query(probes, predicate="dwithin", distance=4)
        for ring in np.unique(rings):
            hit = inside[rings == ring]
            for visit in np.split(hit, np.flatnonzero(np.diff(hit) != 1)+1):
                owner = self.ring_owners[ring]
                if np.any(match[visit] == owner):
                    match[visit] = owner
        result = [raw[0]]
        start = 0
        for idx, group in groupby(match):
            end = start+sum(1 for _ in group)
            nodes = self.nodes[idx] if idx >= 0 else None
            if idx < 0:
                result.extend(raw[start:end+1])
            elif len(nodes) == 1:
                result.append(nodes[0])
            else:
                # A common vertex grid gives both trip directions the same spans
                # and hence the same lane order, even with different GTFS sampling.
                indexes = self.nearest[idx].query(raw[start:end+1])[1]
                closed = np.array_equal(nodes[0], nodes[-1])
                period = len(nodes)-1
                if closed:
                    indexes %= period
                else:
                    for k, p in ((0, raw[start]), (-1, raw[end])):
                        edge = 0 if indexes[k] < period/2 else period
                        if abs(indexes[k]-edge) <= 2 and np.linalg.norm(nodes[edge]-p) < 17:
                            indexes[k] = edge
                result.append(nodes[indexes[0]])
                for a, b in zip(indexes, indexes[1:]):
                    step = b-a
                    if closed and abs(step) > period/2:
                        step -= int(np.sign(step))*period
                    if step:
                        ix = np.arange(a+np.sign(step), a+step+np.sign(step), np.sign(step))
                        result.extend(nodes[ix % period if closed else ix])
            start = end
        result.append(raw[-1])
        coords = np.round(result, 2)
        coords = coords[np.r_[True, np.any(np.diff(coords, axis=0), axis=1)]]
        return coords if len(coords) > 1 else np.asarray(path)

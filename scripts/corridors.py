"""Build reviewable street matches and a preliminary corridor graph."""

import argparse
import csv
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
from pyproj import Transformer
from shapely import transform
from shapely.geometry import LineString, Point
from shapely.ops import substring
from shapely.strtree import STRtree

from scripts.cities import CITIES, DEFAULT, LIMITED_TRIPS, REAL_STOPS, city_argument

PALETTE = ("#0039a6", "#ff6319", "#6cbe45", "#996633", "#fccc0a", "#b933ad", "#ee352e", "#00933c")
ITM = Transformer.from_crs(4326, 2039, always_xy=True)
# A stop named for a school: בית ספר, בית הספר, בי"ס, בי''ס, ביה"ס.
SCHOOL = r"בית (?:ה)?ספר|ביה?(?:\"|''|״)ס"


@dataclass(frozen=True)
class RoadSegment:
    id: str
    geometry: LineString
    name: str
    name_en: str
    ref: str = ""


@dataclass(frozen=True)
class Sample:
    start: float
    length: float
    road_id: str | None
    direction: int
    distance: float | None
    disconnected: bool = False
    unresolved: bool = False


@dataclass(frozen=True)
class Candidate:
    road_index: int
    offset: float
    distance: float
    direction: int
    score: float


class RoadNetwork:
    def __init__(self, roads):
        self.roads = roads
        self.graph = nx.Graph()
        self.ends = []
        for road in roads:
            a, b = road.geometry.coords[0], road.geometry.coords[-1]
            ends = (tuple(round(x, 2) for x in a), tuple(round(x, 2) for x in b))
            self.ends.append(ends)
            self.graph.add_edge(*ends, weight=road.geometry.length)
        self.components = {
            node: component
            for component, nodes in enumerate(nx.connected_components(self.graph))
            for node in nodes
        }

    @lru_cache(maxsize=8192)
    def distances(self, node):
        return nx.single_source_dijkstra_path_length(self.graph, node, cutoff=100, weight="weight")

    def distance(self, previous, current):
        a = self.roads[previous.road_index]
        b = self.roads[current.road_index]
        if previous.road_index == current.road_index:
            return abs(previous.offset - current.offset)
        a_costs = (previous.offset, a.geometry.length - previous.offset)
        b_costs = (current.offset, b.geometry.length - current.offset)
        best = math.inf
        for node_a, cost_a in zip(self.ends[previous.road_index], a_costs):
            distances = self.distances(node_a)
            for node_b, cost_b in zip(self.ends[current.road_index], b_costs):
                best = min(best, cost_a + distances.get(node_b, math.inf) + cost_b)
        return best

    def connected(self, previous, current):
        return (self.components[self.ends[previous.road_index][0]]
                == self.components[self.ends[current.road_index][0]])


def classify_routes(routes, stops, city=DEFAULT):
    """Mark a route-direction local ("urban") if its representative trip makes at least
    ``REAL_STOPS`` stops in the city at which riders may both board and alight, not counting stops
    on the city's highways, unless it is a school run ("school"): limited service starting or
    ending at a stop named for a school.

    ``from_city`` and ``to_city`` name where a trip starts or ends outside the city (empty when
    inside); ``section_first`` and ``section_last`` are the stop sequences of its first and last
    stops in the city.
    """
    stops = stops.copy()
    stops["stop_sequence"] = pd.to_numeric(stops["stop_sequence"], errors="raise")
    stops = stops.sort_values(["trip_id", "stop_sequence"])
    for column in ("pickup_type", "drop_off_type", "stop_name", "street"):
        if column not in stops:
            stops[column] = ""
    stops["inside"] = [city.contains(c, n) for c, n in zip(stops["city"], stops["stop_name"])]
    stops["real"] = (stops["inside"] & ~stops["street"].isin(city.highways) &
                     stops["pickup_type"].isin(["", "0"]) & stops["drop_off_type"].isin(["", "0"]))
    trips = {}
    for trip, group in stops.groupby("trip_id"):
        inside = group.loc[group["inside"], "stop_sequence"]
        trips[trip] = {
            "first_city": group["city"].iloc[0], "last_city": group["city"].iloc[-1],
            "real_stops": int(group["real"].sum()),
            "from_city": "" if group["inside"].iloc[0] else group["city"].iloc[0],
            "to_city": "" if group["inside"].iloc[-1] else group["city"].iloc[-1],
            "section_first": int(inside.iloc[0]) if len(inside) else -1,
            "section_last": int(inside.iloc[-1]) if len(inside) else -1,
            "first_stop": group["stop_name"].iloc[0], "last_stop": group["stop_name"].iloc[-1],
        }
    result = routes.copy()
    if result["rep_trip"].duplicated().any():
        raise ValueError("Representative trip IDs must be unique")
    result = result.join(pd.DataFrame.from_dict(trips, orient="index"), on="rep_trip")
    if result[["first_city", "last_city"]].fillna("").eq("").any().any():
        raise ValueError("A representative trip has missing terminal city data")
    result["limited_service"] = (pd.to_numeric(result["trips_day"], errors="raise") <= LIMITED_TRIPS
                                 if "trips_day" in result else False)
    # A school run: limited service that starts or ends at a school, for its pupils.
    school = result["limited_service"] & (result["first_stop"].fillna("").str.contains(SCHOOL) |
                                          result["last_stop"].fillna("").str.contains(SCHOOL))
    urban = (result["real_stops"] >= REAL_STOPS) & ~school
    leaves = (result["from_city"] != "") | (result["to_city"] != "")
    result["kind"] = np.where(urban, "urban", np.where(school, "school", "intercity"))
    result["classification_note"] = np.where(urban & leaves, "leaves the city", "")
    return result


def section_stops(trip_stops, row):
    """A local route-direction's stops from its first to its last stop in the city."""
    sequence = pd.to_numeric(trip_stops["stop_sequence"])
    return trip_stops[(sequence >= int(row.section_first)) & (sequence <= int(row.section_last))]


def city_section(coords, trip_stops, row):
    """A local route-direction's shape (longitude, latitude) within the city: all of it when both
    termini are there, else from its first to its last stop there."""
    if not row.from_city and not row.to_city:
        return coords
    return city_section_with_offsets(coords, trip_stops, row)[0]


def city_section_with_offsets(coords, trip_stops, row):
    """The city section and its first and last distances along the trip's original shape."""
    line = LineString(np.column_stack(ITM.transform(*np.asarray(coords, dtype=float).T)))
    by_sequence = {int(float(s.stop_sequence)): s for s in trip_stops.itertuples(index=False)}

    def offset(sequence):
        stop = by_sequence[int(sequence)]
        along = getattr(stop, "shape_dist_traveled", "")
        if along not in ("", None) and not pd.isna(along):
            return min(float(along), line.length)
        return line.project(Point(ITM.transform(float(stop.stop_lon), float(stop.stop_lat))))
    start, end = offset(row.section_first), offset(row.section_last)
    part = substring(line, start, end)
    return np.column_stack(ITM.transform(*np.asarray(part.coords).T, direction="INVERSE")).tolist(), start, end


def match_shape(shape, roads, interval=15, max_distance=30, tree=None, network=None):
    if shape.length <= 0:
        raise ValueError("Route shape has zero length")
    if not roads:
        raise ValueError("No roads available for matching")
    if interval <= 0 or max_distance <= 0:
        raise ValueError("Interval and maximum distance must be positive")
    tree = tree if tree is not None else STRtree([road.geometry for road in roads])
    network = network if network is not None else RoadNetwork(roads)
    layers = []
    start = 0.0
    while start < shape.length:
        length = min(interval, shape.length - start)
        p = shape.interpolate(start + length / 2)
        a = shape.interpolate(start)
        b = shape.interpolate(start + length)
        dx, dy = b.x - a.x, b.y - a.y
        route_len = math.hypot(dx, dy)
        candidates = []
        for index in tree.query(p.buffer(max_distance)):
            index = int(index)
            road = roads[index]
            distance = p.distance(road.geometry)
            if distance > max_distance:
                continue
            x1, y1 = road.geometry.coords[0]
            x2, y2 = road.geometry.coords[-1]
            rx, ry = x2 - x1, y2 - y1
            dot = (dx * rx + dy * ry) / (route_len * math.hypot(rx, ry)) if route_len else 0
            score = distance + 12 * (1 - abs(dot))
            candidates.append(Candidate(index, road.geometry.project(p), distance, 1 if dot >= 0 else -1, score))
        candidates.sort(key=lambda c: (c.score, roads[c.road_index].id))
        candidates = candidates[:8] or [None]
        layer = []
        for candidate in candidates:
            emission = candidate.score if candidate else max_distance + 12
            if not layers:
                layer.append((candidate, emission, None, False, False))
                continue
            best = None
            for index, (previous, cost, _, _, _) in enumerate(layers[-1][2]):
                disconnected = False
                unresolved = False
                penalty = 0.0
                if previous is not None and candidate is not None:
                    distance = network.distance(previous, candidate)
                    if math.isinf(distance):
                        disconnected = not network.connected(previous, candidate)
                        unresolved = not disconnected
                    penalty = 35 if math.isinf(distance) else max(0, distance - interval - 8) * 0.4
                    if previous.road_index != candidate.road_index:
                        penalty += 2
                possibility = (cost + emission + penalty, index, disconnected, unresolved)
                if best is None or possibility < best:
                    best = possibility
            layer.append((candidate, best[0], best[1], best[2], best[3]))
        layers.append((start, length, layer))
        start += length
    selected = min(range(len(layers[-1][2])), key=lambda i: layers[-1][2][i][1])
    samples = []
    for start, length, layer in reversed(layers):
        candidate, _, previous, disconnected, unresolved = layer[selected]
        samples.append(Sample(start, length, roads[candidate.road_index].id if candidate else None,
                              candidate.direction if candidate else 0, candidate.distance if candidate else None,
                              disconnected, unresolved))
        selected = previous
    samples.reverse()
    return samples


def road_usage(matched):
    usage = defaultdict(lambda: {"forward": set(), "backward": set()})
    for route, _direction_id, samples in matched:
        for sample in samples:
            if sample.road_id is not None:
                usage[sample.road_id]["forward" if sample.direction > 0 else "backward"].add(route)
    return dict(usage)


def consolidate_corridors(roads, usage):
    graph = nx.MultiGraph()
    ends = {}
    for road_id in sorted(usage):
        road = roads[road_id]
        ends[road_id] = tuple(tuple(round(value, 2) for value in point)
                              for point in (road.geometry.coords[0], road.geometry.coords[-1]))
        graph.add_edge(*ends[road_id], key=road_id)

    def oriented(road_id, node):
        direction = usage[road_id]
        if node == ends[road_id][0]:
            return frozenset(direction["forward"]), frozenset(direction["backward"])
        return frozenset(direction["backward"]), frozenset(direction["forward"])

    def mergeable(node):
        edges = list(graph.edges(node, keys=True))
        if len(edges) != 2 or graph.degree(node) != 2:
            return False
        first, second = edges[0][2], edges[1][2]
        a, b = roads[first], roads[second]
        return ((a.name, a.name_en, a.ref) == (b.name, b.name_en, b.ref)
                and oriented(first, node) == tuple(reversed(oriented(second, node))))

    visited = set()
    corridors = []

    def walk(start, road_id):
        node = start
        coordinates, road_ids = [], []
        forward, backward = oriented(road_id, node)
        first_road = roads[road_id]
        while road_id not in visited:
            visited.add(road_id)
            road_ids.append(road_id)
            road = roads[road_id]
            is_forward = node == ends[road_id][0]
            points = list(road.geometry.coords)
            if not is_forward:
                points.reverse()
            coordinates.extend(points if not coordinates else points[1:])
            node = ends[road_id][1 if is_forward else 0]
            if not mergeable(node):
                break
            remaining = [edge[2] for edge in graph.edges(node, keys=True) if edge[2] not in visited]
            if not remaining:
                break
            road_id = remaining[0]
        corridors.append({
            "geometry": LineString(coordinates), "road_ids": road_ids,
            "start_node": start, "end_node": node,
            "street_he": first_road.name, "street_en": first_road.name_en, "road_ref": first_road.ref,
            "forward": sorted(forward), "backward": sorted(backward),
        })

    for node in sorted(graph.nodes):
        if not mergeable(node):
            for _, _, road_id in sorted(graph.edges(node, keys=True), key=lambda edge: edge[2]):
                if road_id not in visited:
                    walk(node, road_id)
    for road_id in sorted(usage):
        if road_id not in visited:
            walk(ends[road_id][0], road_id)
    return corridors


def load_roads(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    project = Transformer.from_crs(4326, 2039, always_xy=True).transform
    roads = []
    for element in data["elements"]:
        tags = element.get("tags", {})
        if element.get("type") != "way" or "highway" not in tags:
            continue
        geometry = element.get("geometry", [])
        for index, (first, last) in enumerate(zip(geometry, geometry[1:])):
            a = project(first["lon"], first["lat"])
            b = project(last["lon"], last["lat"])
            if a != b:
                roads.append(RoadSegment(
                    f"{element['id']}:{index}", LineString([a, b]), tags.get("name", ""),
                    tags.get("name:en", ""), tags.get("ref", ""),
                ))
    if not roads:
        raise ValueError("No OSM road segments found")
    return roads


def families(matched, road_by_id, limit=8):
    route_roads = defaultdict(set)
    for route, _, samples in matched:
        route_roads[route].update(s.road_id for s in samples if s.road_id is not None)
    clusters = [{route} for route in sorted(route_roads)]

    def route_similarity(a, b):
        ar, br = route_roads[a], route_roads[b]
        shared = sum(road_by_id[x].geometry.length for x in ar & br)
        total = sum(road_by_id[x].geometry.length for x in ar | br)
        return shared / total if total else 0

    def similarity(a, b):
        return sum(route_similarity(x, y) for x in a for y in b) / (len(a) * len(b))

    while len(clusters) > limit:
        candidates = [
            (similarity(a, b), i, j)
            for i, a in enumerate(clusters)
            for j, b in enumerate(clusters) if i < j
        ]
        score, i, j = max(candidates)
        if score == 0:
            break
        clusters[i] |= clusters[j]
        clusters.pop(j)
    clusters.sort(key=lambda c: (-len(c), sorted(c)))
    return clusters


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def compare_stops(shape, samples, roads, route, stops, project):
    coords = list(shape.coords)
    segments, starts = [], []
    length = 0.0
    for a, b in zip(coords, coords[1:]):
        segment = LineString([a, b])
        if segment.length:
            starts.append(length)
            segments.append(segment)
            length += segment.length
    tree = STRtree(segments)
    states = [(0.0, (0, 0.0), None, None)]
    ordered_stops = list(stops.sort_values("stop_sequence", key=pd.to_numeric).itertuples(index=False))
    for stop in ordered_stops:
        x, y = project(float(stop.stop_lon), float(stop.stop_lat))
        point = Point(x, y)
        candidates = set()
        for index in tree.query(point.buffer(50)):
            index = int(index)
            segment = segments[index]
            distance = segment.distance(point)
            if distance > 50:
                continue
            position = starts[index] + segment.project(point)
            candidates.add((position, distance))
        previous = sorted(states, key=lambda state: state[0])
        next_states = {}

        def retain(state):
            key = state[0]
            if key not in next_states or state[1] < next_states[key][1]:
                next_states[key] = state

        for state in previous:
            retain((state[0], (state[1][0] + 1, state[1][1]), state, None))
        best, index = None, 0
        for position, distance in sorted(candidates):
            while index < len(previous) and previous[index][0] <= position:
                state = previous[index]
                if best is None or state[1] < best[1]:
                    best = state
                index += 1
            if best is not None:
                retain((position, (best[1][0], best[1][1] + distance), best, (distance, position)))
            for state in previous[index:]:
                if state[0] > position + 25:
                    break
                retain((state[0], (state[1][0], state[1][1] + distance), state, (distance, position)))
        states = []
        best_score = None
        for state in sorted(next_states.values(), key=lambda value: value[0]):
            if best_score is None or state[1] < best_score:
                states.append(state)
                best_score = state[1]
    state = min(states, key=lambda value: value[1])
    selected = []
    for _ in ordered_stops:
        selected.append(state[3])
        state = state[2]
    selected.reverse()
    rows = []
    for stop, candidate in zip(ordered_stops, selected):
        x, y = project(float(stop.stop_lon), float(stop.stop_lat))
        point = Point(x, y)
        if candidate:
            distance, position = candidate
            sample = samples[min(int(position // 15), len(samples) - 1)]
            road = roads.get(sample.road_id)
            status = "candidate" if road else "unmatched"
        else:
            distance, position, road = shape.distance(point), None, None
            status = "off_shape_or_out_of_order"
        rows.append({
            "route": route.short_name, "route_id": route.route_id, "direction": route.direction_id,
            "stop_id": stop.stop_id, "stop_sequence": stop.stop_sequence, "stop_name_he": stop.stop_name,
            "stop_name_en": stop.stop_name_en, "gtfs_street": stop.street,
            "matched_street_he": road.name if road else "", "matched_street_en": road.name_en if road else "",
            "road_ref": road.ref if road else "", "shape_offset_m": round(position) if position is not None else "",
            "distance_to_shape_m": round(distance, 1), "status": status,
        })
    return rows


def load_approved_families(path, urban):
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    declared = [route for row in rows for route in row["routes"].split()]
    actual = set(urban["short_name"])
    if set(declared) != actual or len(declared) != len(set(declared)):
        raise ValueError(f"Approved families do not match selected routes: missing={sorted(actual - set(declared))}; "
                         f"extra={sorted(set(declared) - actual)}; duplicates={len(declared) - len(set(declared))}")
    for row in rows:
        row["status"] = row.get("status") or "user-approved for the 2026-12-01 snapshot"
    return rows


def build(processed, osm_path, output, classify_only=False, approved_families=None, city=DEFAULT):
    output.mkdir(parents=True, exist_ok=True)
    routes = pd.read_csv(processed / "route_directions.csv", dtype=str, keep_default_na=False)
    stops = pd.read_csv(processed / "route_stops.csv", dtype=str, keep_default_na=False)
    routes = classify_routes(routes, stops, city)
    routes.to_csv(output / "classified_routes.csv", index=False, encoding="utf-8-sig")
    urban = routes[routes["kind"] == "urban"]
    if urban.empty:
        raise ValueError("No urban routes were found")
    if classify_only:
        print(f"Classified {len(urban)} urban route-directions.")
        return
    reviewed_families = load_approved_families(approved_families, urban) if approved_families else None
    features = json.loads((processed / "route_shapes.geojson").read_text(encoding="utf-8"))["features"]
    shapes = {(f["properties"]["route_id"], f["properties"]["direction_id"]): f for f in features}
    roads = load_roads(osm_path)
    road_by_id = {r.id: r for r in roads}
    tree = STRtree([r.geometry for r in roads])
    network = RoadNetwork(roads)
    project = Transformer.from_crs(4326, 2039, always_xy=True).transform
    unproject = Transformer.from_crs(2039, 4326, always_xy=True).transform
    matched, street_runs, coverage, street_checks = [], [], [], []

    for row in urban.itertuples(index=False):
        key = (row.route_id, row.direction_id)
        if key not in shapes:
            raise ValueError(f"Missing shape for {key}")
        trip_stops = stops[stops["trip_id"] == row.rep_trip]
        section = city_section(shapes[key]["geometry"]["coordinates"], trip_stops, row)
        shape = transform(LineString(section), project, interleaved=False)
        samples = match_shape(shape, roads, tree=tree, network=network)
        matched.append((row.short_name, row.direction_id, samples))
        street_checks.extend(compare_stops(shape, samples, road_by_id, row, section_stops(trip_stops, row), project))
        named = sum(s.length for s in samples if s.road_id and road_by_id[s.road_id].name)
        identified = sum(s.length for s in samples if s.road_id and (
            road_by_id[s.road_id].name or road_by_id[s.road_id].ref
        ))
        found = sum(s.length for s in samples if s.road_id)
        coverage.append({
            "route": row.short_name, "route_id": row.route_id, "direction": row.direction_id,
            "shape_km": round(shape.length / 1000, 3), "matched_pct": round(100 * found / shape.length, 1),
            "named_pct": round(100 * named / shape.length, 1),
            "identified_pct": round(100 * identified / shape.length, 1),
            "disconnected_transitions": sum(s.disconnected for s in samples),
            "unresolved_transitions": sum(s.unresolved for s in samples),
            "meets_named_95_pct": named / shape.length >= 0.95,
        })
        current = None
        for sample in samples:
            road = road_by_id.get(sample.road_id)
            name = road.name if road else ""
            name_en = road.name_en if road else ""
            ref = road.ref if road else ""
            status = "named" if name else ("reference" if ref else ("unnamed" if road else "unmatched"))
            group = (name, name_en, ref, status)
            if current is None or current["group"] != group:
                if current is not None:
                    street_runs.append(current["row"])
                current = {"group": group, "row": {
                    "route": row.short_name, "route_id": row.route_id, "direction": row.direction_id,
                    "start_m": round(sample.start), "end_m": round(sample.start + sample.length),
                    "street_he": name, "street_en": name_en, "road_ref": ref, "status": status,
                }}
            else:
                current["row"]["end_m"] = round(sample.start + sample.length)
        if current:
            street_runs.append(current["row"])

    write_csv(output / "street_runs.csv", street_runs,
              ["route", "route_id", "direction", "start_m", "end_m", "street_he", "street_en", "road_ref", "status"])
    write_csv(output / "match_coverage.csv", coverage,
              ["route", "route_id", "direction", "shape_km", "matched_pct", "named_pct", "identified_pct",
               "disconnected_transitions", "unresolved_transitions",
               "meets_named_95_pct"])
    write_csv(output / "street_checks.csv", street_checks,
              ["route", "route_id", "direction", "stop_id", "stop_sequence", "stop_name_he", "stop_name_en",
               "gtfs_street", "matched_street_he", "matched_street_en", "road_ref", "shape_offset_m",
               "distance_to_shape_m", "status"])

    usage = road_usage(matched)
    edges = []
    for road_id, directions in usage.items():
        road = road_by_id[road_id]
        geographic = transform(road.geometry, unproject, interleaved=False)
        edges.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": list(geographic.coords)},
            "properties": {"road_id": road_id, "street_he": road.name, "street_en": road.name_en, "road_ref": road.ref,
                           "forward": sorted(directions["forward"]), "backward": sorted(directions["backward"])},
        })
    (output / "corridor_edges.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": edges}, ensure_ascii=False), encoding="utf-8"
    )
    corridors = consolidate_corridors(road_by_id, usage)
    features = []
    for corridor in corridors:
        geometry = transform(corridor["geometry"], unproject, interleaved=False)
        properties = {key: value for key, value in corridor.items() if key != "geometry"}
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": list(geometry.coords)},
            "properties": properties,
        })
    (output / "corridor_graph.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8"
    )
    if reviewed_families is not None:
        family_rows = reviewed_families
        family_output = "applied_families.csv"
    else:
        clusters = families(matched, road_by_id)
        family_rows = [
            {"family": index + 1, "color": PALETTE[index] if index < len(PALETTE) else "",
             "routes": " ".join(sorted(cluster)), "status": "proposed - requires review"}
            for index, cluster in enumerate(clusters)
        ]
        family_output = "proposed_families.csv"
    write_csv(output / family_output, family_rows, ["family", "color", "routes", "status"])
    print(f"Classified {len(urban)} urban route-directions; matched {len(edges)} road segments.")
    print(f"{sum(row['meets_named_95_pct'] for row in coverage)}/{len(coverage)} route-directions meet 95% named-street coverage.")
    print(f"Wrote {len(family_rows)} corridor families to {family_output}. Street matches require review.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    city_argument(parser)
    parser.add_argument("--processed", type=Path, help="Default: data/processed/<city>")
    parser.add_argument("--osm", type=Path, help="Default: data/raw/osm-<city>.json")
    parser.add_argument("--output", type=Path, help="Default: output/<city>")
    parser.add_argument("--classify-only", action="store_true", help="Classify routes without matching streets")
    parser.add_argument("--families", type=Path, help="Apply a reviewed route-family CSV")
    args = parser.parse_args()
    city = CITIES[args.city]
    build(args.processed or city.processed, args.osm or city.osm, args.output or city.review, args.classify_only,
          args.families, city)


if __name__ == "__main__":
    main()

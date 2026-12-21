"""Build a bilingual bus atlas of one city from dated GTFS and OSM.

Every city shares one page, ``index.html``; each map is a data file beside it, under ``maps/``,
which the page loads by script tag, so the atlas works offline from the file system. A map holds
every layout the page's controls blend between; its octilinear layouts are a second file, loaded
when the grid is first switched on.
"""

import argparse
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely import STRtree
from shapely.geometry import LineString, Point
from shapely.ops import substring

from scripts.cities import CITIES, DEFAULT, DEFAULT_PRESET, LIMITED_TRIPS, PRESETS, REAL_STOPS, city_argument
from scripts.corridors import (SKIPPED_STOPS, city_section_with_offsets, classify_routes, load_approved_families, pale_spans,
                               section_stops, serving_stops)
from scripts.map_layout import join_ends, line_graph
from scripts.network_layout import Network, build_layout
from scripts.road_spines import RoadSpines

# Only these roads are drawn, and only where buses do not already run along them: the bus
# network covers the main roads by definition, so minor streets would only add clutter.
MAIN_ROADS = {"trunk", "primary", "secondary", "tertiary", "trunk_link", "primary_link", "secondary_link",
              "tertiary_link"}
# Roads are drawn within this distance of a local stop, and count as bus-covered within this
# distance of a bus line; a street name is shown this close to a bus line.
PERIMETER, COVERED, LABELLED = 450., 6., 15.
# A route leaving the city runs on along its own road, past its last stop in the city, until it is
# ``BEYOND`` from the city's lines, near where the map's background ends.
BEYOND = 1000.
# Streets and rail follow the lines (``network_layout.Pegs``) through points this far apart; a
# street ending this close to another joins it. A place name follows up to this many points on
# the nearest lines within this distance.
PEG_STEP, PEG_SNAP, PLACE_LINKS, PLACE_REACH = 16., 15., 4, 600.
# Route ends a rider is told the same place (the headsign) are one terminus within this distance;
# a nearby terminus whose name contains another's (קנה בושם חפציבה, קנה בושם) joins it within the
# second. A landmark is shown within this distance of a bus line.
TERMINUS_REACH, TERMINUS_MERGE, LANDMARK_REACH = 600., 400., 120.
PLACES = Path("config/places.csv")
# Routes making too few stops in the city to serve it, drawn only when asked for, share one grey
# line. One whose stops in its city section are ever farther than this from a stop of a route
# serving the city leaves the city and comes back, as on a round trip to another town, and is left out.
SPARSE_COLOR = "#808183"
PASSING_REACH = 3000.
ITM_PROJECT = Transformer.from_crs(4326, 2039, always_xy=True).transform
# A line's street, for its tooltip, is the named or numbered road within this distance of it and
# running within this angle of it; a different street for at most this many line segments between
# stretches of one street is that street's junction.
STREET_REACH, STREET_ANGLE, STREET_BLIP = 22., 35., 2


# The map is in Hebrew and English only: an OSM name in Arabic script is never shown.
ARABIC = re.compile("[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")


def osm_names(tags):
    """A feature's Hebrew and English names: its Hebrew name, or its name unless that is in Arabic
    script, and failing those its English name in its place; empty where it has none of them."""
    he = next((n for n in (tags.get("name:he"), tags.get("name")) if n and not ARABIC.search(n)), "")
    en = "" if ARABIC.search(tags.get("name:en", "")) else tags.get("name:en", "")
    return (he, en) if he else (en, "")


def road_name(tags):
    """A road's Hebrew and English names, or its number as a road's."""
    he, en = osm_names(tags)
    ref = tags.get("ref", "").split(";")[0].strip()
    return (he, en) if he else (f"כביש {ref}", f"Road {ref}") if ref else None


def street_runs(raw, edges, roads):
    """The streets along each line-graph edge (vertex ids into ``raw``), as runs of ``[segments,
    name]``, with name an index into the returned names or -1 where no street runs with the line."""
    named = [(name, line) for name, line in ((road_name(tags), line) for tags, line in roads) if name]
    names = sorted({name for name, _ in named})
    which = {name: i for i, name in enumerate(names)}
    lines = np.array([line for _, line in named], dtype=object)
    P = [raw[ids] for ids in edges]
    mids = np.vstack([(p[:-1]+p[1:])/2 for p in P])
    heading = np.vstack([np.diff(p, axis=0) for p in P])
    pick = np.full(len(mids), -1)
    if len(lines):
        points = shapely.points(mids)
        q, r = STRtree(lines).query(points, predicate="dwithin", distance=STREET_REACH)
        at = shapely.line_locate_point(lines[r], points[q])
        a, b = (shapely.get_coordinates(shapely.line_interpolate_point(lines[r], at+k)) for k in (-6, 6))
        road = b-a
        cos = np.abs(np.sum(road*heading[q], axis=1))/(np.linalg.norm(road, axis=1)*np.linalg.norm(heading[q], axis=1)+1e-9)
        ok = cos >= np.cos(np.radians(STREET_ANGLE))
        dist = np.where(ok, shapely.distance(points[q], lines[r]), np.inf)
        best = np.full(len(mids), np.inf)
        for i, j, d in zip(q, r, dist):
            if d < best[i]:
                best[i], pick[i] = d, which[named[j][0]]
    runs, start = [], 0
    for p in P:
        seq = pick[start:start+len(p)-1].copy()
        start += len(p)-1
        bounds = np.flatnonzero(np.diff(seq))+1
        pieces = np.split(seq, bounds)
        for k in range(1, len(pieces)-1):
            if len(pieces[k]) <= STREET_BLIP and pieces[k-1][0] == pieces[k+1][0]:
                pieces[k][:] = pieces[k-1][0]
        seq = np.concatenate(pieces) if pieces else seq
        edge = []
        for value in seq.tolist():
            if edge and edge[-1][1] == value:
                edge[-1][0] += 1
            else:
                edge.append([1, value])
        runs.append(edge)
    return [list(name) for name in names], runs


def number_key(number):
    return [int(s) if s.isdecimal() else s for s in re.split(r"(\d+)", number)]


def drawing_order(directions, family):
    """Route-directions ``(number, trip)`` from the bottom of the drawing to the top. Where lines
    cross, the colour family with more trips a day goes over, as a main road over a side road; in a
    family, full service over limited, then busier directions over quieter ones. Lines on a shared
    street never overlap: they keep their own lanes, in the order that crosses least."""
    service = Counter()
    for (number, _), d in directions.items():
        service[family[number]] += d["trips"]
    return sorted(directions, key=lambda k: (service[family[k[0]]], -family[k[0]], not directions[k]["limited"],
                                             directions[k]["trips"], number_key(k[0]), k[1]))


def headsign_place(headsign, city):
    """The place a headsign names: GTFS prefixes places outside a trip's start town with their
    town (כרמיאל_תחנת הרכבת), which in the city goes without saying."""
    town, _, place = headsign.partition("_")
    return place if place and (town == city.he or town in city.areas) else headsign


def termini(ends, where):
    """Group route ends ``(place, stop_id, number)`` into termini, each named for the place the
    routes ending there show on their headsign. ``where`` maps a stop to its point."""
    def apart(a, b):
        return min(np.hypot(*np.subtract(where[s], where[t])) for s in a for t in b)

    found = []
    for place in sorted({p for p, _, _ in ends}):
        members = [(s, n) for p, s, n in ends if p == place]
        clusters = []
        for stop, _ in Counter(s for s, _ in members).most_common():
            cluster = next((c for c in clusters if apart(c["stops"], [stop]) < TERMINUS_REACH), None)
            if cluster:
                cluster["stops"].append(stop)
            else:
                clusters.append({"place": place, "stops": [stop]})
        for c in clusters:
            c["routes"] = {n for s, n in members if s in c["stops"]}
        found += clusters
    found.sort(key=lambda c: (-len(c["routes"]), len(c["place"]), c["place"]))
    kept = []
    for c in found:
        host = next((k for k in kept if (k["place"] in c["place"] or c["place"] in k["place"]) and
                     apart(k["stops"], c["stops"]) < TERMINUS_MERGE), None)
        if host:
            host["stops"] += c["stops"]
            host["routes"] |= c["routes"]
        else:
            kept.append(c)
    return kept


def landmark_kind(tags):
    if tags.get("amenity") in {"college", "university"}:
        return "college"
    if tags.get("amenity") == "school":
        return "school"
    if tags.get("amenity") in {"hospital", "clinic"} or "healthcare" in tags:
        return "health"
    return "shopping"


def outward(line, at, forward, reach=None):
    """A route's shape ``line`` beyond distance ``at`` along it, running outwards from there for up
    to ``reach`` if given: forwards towards its end, or backwards towards its start. None if nothing is beyond."""
    reach = line.length if reach is None else reach
    part = substring(line, at, min(line.length, at+reach)) if forward else substring(line, max(0., at-reach), at)
    if part.geom_type != "LineString" or part.length < 1:
        return None
    coords = np.asarray(part.coords, dtype=float)
    return coords if forward else coords[::-1]


def trace_outward(spines, coords, inbound):
    """Snap an outward road in the direction its buses travel."""
    traced = np.asarray(spines.trace(coords[::-1] if inbound else coords), dtype=float)
    return traced[::-1] if inbound else traced


def leave(coords, distance, frame):
    """A line running out of the city, ``coords``, up to where it is first ``frame`` from the city's
    lines; ``distance`` gives points' distances from them. Lines on one road end at one point.
    Returns the line and whether it was cut short."""
    d = distance(coords)
    beyond = np.flatnonzero(d >= frame)
    if not len(beyond) or beyond[0] == 0:
        return coords, False
    k = beyond[0]
    a, b = coords[k-1], coords[k]
    lo, hi = 0., 1.
    for _ in range(24):
        mid = (lo+hi)/2
        lo, hi = (lo, mid) if distance((a+(b-a)*mid)[None])[0] >= frame else (mid, hi)
    return np.vstack([coords[:k], a+(b-a)*hi]), True


def end_together(roads, cut, reach=15.):
    """Roads out along one road end where the first of them is cut short (keys in ``cut``): any
    other passing within ``reach`` of that end stops there too, so they share one arrowhead. A road
    ending at its route's own terminus stops no other. Changes ``roads`` and ``cut`` in place."""
    for _ in range(50):
        changed = False
        for a in sorted(cut):
            end = Point(roads[a][-1])
            for b, road in roads.items():
                line = LineString(road)
                if b == a or np.array_equal(road[-1], roads[a][-1]) or line.distance(end) >= reach:
                    continue
                at = line.project(end)
                keep = np.asarray(substring(line, 0, at).coords)[:-1] if at < line.length-1 else road[:-1]
                roads[b] = np.vstack([keep, roads[a][-1]])
                cut.add(b)
                changed = True
        if not changed:
            break


def stop_lines(directions, walks, stop_ids):
    """The line-graph edges each stop may sit on: those of the lines calling there, not merely of
    one of their colour passing nearby. Where a line ends at a stop, only that line's end, so the
    line ends at its marker however the layout stretches the street before it."""
    edges, ends = defaultdict(set), defaultdict(set)
    for key, d in directions.items():
        for sid in d["stops"]:
            edges[sid].update(e for e, _ in walks[key])
        if walks[key]:
            ends[d["start"]].update([walks[key][0][0]] if "from" not in d else [])
            ends[d["end"]].update([walks[key][-1][0]] if "to" not in d else [])
    return [ends[sid] or edges[sid] for sid in stop_ids]


def peg_background(outlines, stations, labels, edges):
    """Points and links for ``network_layout.Pegs``: streets and rail (``outlines``, each an element
    and its polylines), rail station markers and the labels of streets, places, stations and landmarks.
    Marks each element and label with its points; returns ``(points, links)`` and each element's parts."""
    points, index, links = [], {}, []

    def peg(p):
        key = (round(float(p[0]), 1), round(float(p[1]), 1))
        if key not in index:
            index[key] = len(points)
            points.append(key)
        return index[key]

    def polyline(coords):
        coords = np.asarray(coords, dtype=float)
        ids = [peg(coords[0])]
        for a, b in zip(coords[:-1], coords[1:]):
            n = max(1, int(np.ceil(np.hypot(*(b-a))/PEG_STEP)))
            ids += [peg(a+(b-a)*k/n) for k in range(1, n+1)]
        ids = [i for k, i in enumerate(ids) if not k or i != ids[k-1]]
        links.extend(zip(ids, ids[1:]))
        return ids

    parts = []
    for el, polylines in outlines:
        el.set("data-peg", str(len(parts)))
        parts.append([polyline(c) for c in polylines if len(c) > 1])
    # A street that ends beside another (a side street at a paired carriageway's spine) joins it.
    owner = np.full(len(points), -1)
    lines = [ids for element_parts in parts for ids in element_parts]
    for k, ids in enumerate(lines):
        owner[ids] = k
    if points:
        tree = cKDTree(points)
        for k, ids in enumerate(lines):
            for end in (ids[0], ids[-1]):
                near = [j for j in tree.query_ball_point(points[end], PEG_SNAP) if owner[j] != k]
                if near:
                    links.append((end, min(near, key=lambda j: np.hypot(*np.subtract(points[j], points[end])))))
    tree = cKDTree(points) if points else None
    samples = np.vstack([LineString(verts).segmentize(PLACE_REACH/10).coords for verts, _ in edges])
    on_lines = cKDTree(samples)

    def follow_street(i, reach):
        if tree is None:
            return
        for d, j in zip(*tree.query(points[i], k=2, distance_upper_bound=reach)):
            if np.isfinite(d) and j != i:
                links.append((i, int(j)))
                return

    for el, point in stations:
        el.set("data-peg", str(peg(point)))
    for l in labels:
        if l["kind"] == "street":
            rad = np.radians(l["angle"])
            l["peg"], l["tangent"] = peg((l["x"], l["y"])), peg((l["x"]+8*np.cos(rad), l["y"]+8*np.sin(rad)))
            links.append((l["peg"], l["tangent"]))
            for i in (l["peg"], l["tangent"]):
                follow_street(i, 2*PEG_SNAP)
        elif l["kind"] in ("place", "station", "landmark"):
            l["peg"] = peg((l["x"], l["y"]))
            if l["kind"] != "place":
                follow_street(l["peg"], 80.)
            for d, j in zip(*on_lines.query(points[l["peg"]], k=PLACE_LINKS, distance_upper_bound=PLACE_REACH)):
                if np.isfinite(d):
                    links.append((l["peg"], peg(samples[j])))
    return (np.array(points), np.array(links, dtype=int).reshape(-1, 2)), parts


# Israeli Transverse Mercator, in which the map is drawn east and south of ``origin``.
ITM = 2039


def georeference(origin, size, boundary=None, spacing=.005, margin=2000.):
    """What the page needs to find a rider: a lon/lat mesh of map positions, ``spacing`` degrees
    apart, for bilinear lookup, over the map's frame and the city's boundary, ``margin`` metres
    wider; and the boundary's rings (a GeoJSON geometry) in map coordinates, as flat [x, y, ...] lists."""
    to_map = Transformer.from_crs(4326, ITM, always_xy=True).transform
    to_lonlat = Transformer.from_crs(ITM, 4326, always_xy=True).transform

    def screen(lon, lat):
        east, north = to_map(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
        return np.column_stack((east - origin[0], -np.asarray(north) - origin[1]))

    w, h = size
    corners = np.array([(-margin, -margin), (w+margin, -margin), (-margin, h+margin), (w+margin, h+margin)])
    lon, lat = to_lonlat(corners[:, 0] + origin[0], -(corners[:, 1] + origin[1]))
    rings = []
    if boundary is not None:
        polygons = [boundary["coordinates"]] if boundary["type"] == "Polygon" else boundary["coordinates"]
        for polygon in polygons:
            for ring in polygon:
                rings.append(np.round(screen(*np.asarray(ring).T), 1).ravel().tolist())
        points = np.vstack([np.asarray(r) for p in polygons for r in p])
        lon = np.r_[lon, points[:, 0] - .02, points[:, 0] + .02]
        lat = np.r_[lat, points[:, 1] - .02, points[:, 1] + .02]
    lon0, lat0 = np.floor(np.min(lon)/spacing)*spacing, np.floor(np.min(lat)/spacing)*spacing
    nx, ny = (int(np.ceil((np.max(v) - v0)/spacing)) + 1 for v, v0 in ((lon, lon0), (lat, lat0)))
    grid_lon, grid_lat = np.meshgrid(lon0 + spacing*np.arange(nx), lat0 + spacing*np.arange(ny))
    nodes = np.round(screen(grid_lon.ravel(), grid_lat.ravel()), 1)
    return dict(lon=round(float(lon0), 6), lat=round(float(lat0), 6), step=spacing, nx=nx, ny=ny,
                mesh=nodes.ravel().tolist(), boundary=rings)


def mesh_point(geo, lon, lat):
    """The page's bilinear lookup of ``georeference``'s mesh, for testing it."""
    gx, gy = (lon - geo["lon"])/geo["step"], (lat - geo["lat"])/geo["step"]
    i, j = min(int(gx), geo["nx"]-2), min(int(gy), geo["ny"]-2)
    u, v = gx - i, gy - j
    mesh = np.asarray(geo["mesh"]).reshape(geo["ny"], geo["nx"], 2)
    return (1-v)*((1-u)*mesh[j, i] + u*mesh[j, i+1]) + v*((1-u)*mesh[j+1, i] + u*mesh[j+1, i+1])


def walk_line(edges, walk):
    """A walk of line-graph edges (each its vertices) as one line, with each step's length."""
    pieces = [np.asarray(edges[e], dtype=float)[::d] for e, d in walk]
    lengths = np.array([np.hypot(*np.diff(p, axis=0).T).sum() for p in pieces])
    return LineString(np.vstack([pieces[0], *(p[1:] for p in pieces[1:])])), lengths


def walk_step(start, lengths, x):
    """Distance ``x`` along a walk whose steps begin at ``start`` and are ``lengths`` long, as a
    position on the walk: step i runs from i to i+1."""
    i = int(np.clip(np.searchsorted(start, x, side="right")-1, 0, len(lengths)-1))
    return round(float(i + min(1., (x-start[i])/lengths[i]) if lengths[i] else i), 4)


def pale_steps(edges, walks, directions, serving, where, sources, reach=20., aligned=.7):
    """Each direction's pale stretches (``corridors.pale_spans``) under each stop rule, as ``[from,
    to]`` positions along its walk of line-graph edges, where step i's edge runs from i to i+1.
    ``serving`` flags its stops under each rule and ``where`` maps a stop to its point. A stop of a
    direction in ``sources`` is passed by another route running within ``reach`` of it the way that
    direction runs there."""
    lines = {key: walk_line(edges, walks[key]) for key in directions}

    def passes(line, p):
        """Where along ``line`` each of its segments comes nearest ``p``, how near, and its heading."""
        P = np.asarray(line.coords)
        a, d = P[:-1], np.diff(P, axis=0)
        length = np.hypot(*d.T)
        t = np.clip(np.sum((np.asarray(p)-a)*d, axis=1)/np.maximum(length**2, 1e-12), 0, 1)
        gap = np.hypot(*(a+t[:, None]*d-np.asarray(p)).T)
        start = np.concatenate([[0.], np.cumsum(length)[:-1]])
        return start+t*length, gap, d/np.maximum(length, 1e-12)[:, None]

    def along(line, points):
        # Each stop is found after the one before it, at the first pass of the line near it, so
        # a line that passes a stop twice, out and back along one street, keeps its stops in order.
        out, at = [], 0.
        for p in points:
            pos, gap, _ = passes(line, p)
            ahead = pos >= at-1e-6
            if ahead.any():
                at = float(pos[ahead & (gap <= gap[ahead].min()+25.)].min())
            out.append(at)
        return np.array(out)

    positions = {key: along(lines[key][0], [where[s] for s in d["stops"]]) for key, d in directions.items()}
    # A city section starts and ends at its first and last stops, or its trip's termini.
    for key in directions:
        positions[key][0], positions[key][-1] = 0., max(positions[key][-1], lines[key][0].length)
    # Each call of a source direction where, under a stop rule, it serves riders.
    calls = []
    for key in sources:
        line = lines[key][0]
        for k, (s, at) in enumerate(zip(directions[key]["stops"], positions[key])):
            pos, _, heading = passes(line, where[s])
            calls.append((s, where[s], heading[np.argmin(np.abs(pos-at))], key[0],
                          {rule: flags[k] for rule, flags in serving[key].items()}))
    result = {}
    for key in directions:
        line, lengths = lines[key]
        # Every distance along this direction where another route serving a stop passes it, its
        # way, by rule and stop, from all the routes serving it; within 50 m they are one passage.
        # A stop it calls at on one lap still counts where it passes it on another.
        at = {rule: defaultdict(list) for rule in serving[key]}
        for s, point, h, number, ok in calls:
            if number == key[0]:
                continue
            pos, gap, heading = passes(line, point)
            near = pos[(gap <= reach) & (heading @ h >= aligned)]
            for rule in at:
                if ok[rule] and len(near):
                    at[rule][s].extend(near.tolist())

        def passages(found):
            found = np.sort(found)
            return found[np.r_[True, np.diff(found) > 50.]].tolist()
        passed = {rule: [x for found in stops.values() for x in passages(found)] for rule, stops in at.items()}
        start = np.concatenate([[0.], np.cumsum(lengths)])

        result[key] = {rule: [[walk_step(start, lengths, a), walk_step(start, lengths, b)] for a, b in
                              pale_spans(positions[key], flags, passed[rule], line.length)]
                       for rule, flags in serving[key].items()}
    return result


def element(parent, tag, **attributes):
    return ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attributes.items()})


def path_data(coords, tolerance):
    line = LineString(coords).simplify(tolerance, preserve_topology=False)
    return "M" + " ".join(f"{x:.1f},{y:.1f}" for x, y in line.coords)


def build(processed, osm, families, site, city=DEFAULT):
    """Write the map of ``city`` and its grid layouts to ``site/maps/`` and the page for every map, ``site/index.html``.
    The map lays out the routes serving the city with those making too few stops in it ("sparse"),
    which the page hides until asked; a route that is sparse both ways is in one grey family."""
    def table(name):
        return pd.read_csv(processed / name, dtype=str, keep_default_na=False)

    sequence = table("route_stops.csv").sort_values("stop_sequence", key=pd.to_numeric)
    features = json.loads((processed / "route_shapes.geojson").read_text(encoding="utf-8"))["features"]
    shapes = {(f["properties"]["route_id"], f["properties"]["direction_id"]): f["geometry"]["coordinates"]
              for f in features}
    classified = classify_routes(table("route_directions.csv"), sequence, city, shapes)
    dates = classified["service_date"].unique()
    if len(dates) != 1:
        raise ValueError("Expected one service date in route_directions.csv")
    service_date = dates[0]
    urban = classified[classified["kind"] == "urban"]
    family_rows = load_approved_families(families, urban)
    # A sparse route is drawn from its first to its last stop in the city: it needs two.
    sparse = classified[(classified["kind"] == "sparse") & (classified["section_last"] > classified["section_first"])]
    # Not one that leaves the city and comes back, such as a round trip to another town.
    trip_stops = {trip: group for trip, group in sequence.groupby("trip_id")}

    def stop_points(rows):
        return np.column_stack(ITM_PROJECT(pd.to_numeric(rows["stop_lon"]).to_numpy(),
                                           pd.to_numeric(rows["stop_lat"]).to_numpy()))
    served = cKDTree(np.vstack([stop_points(section_stops(trip_stops[r.rep_trip], r))
                                for r in urban.itertuples(index=False)]))
    near = [served.query(stop_points(section_stops(trip_stops[r.rep_trip], r)))[0].max() <= PASSING_REACH
            for r in sparse.itertuples(index=False)]
    sparse = sparse[np.array(near, dtype=bool)]
    local = pd.concat([urban, sparse])
    extra = sorted(set(sparse["short_name"]) - set(urban["short_name"]), key=number_key)
    if extra:
        family_rows = [*family_rows, {"color": SPARSE_COLOR, "routes": " ".join(extra),
                                      "status": family_rows[0]["status"], "sparse": True}]
    colors = [row["color"] for row in family_rows]
    if not all(re.fullmatch(r"#[a-fA-F0-9]{6}", c) for c in colors):
        raise ValueError("Family colors must be six-digit hex colors")
    family = {r: i for i, row in enumerate(family_rows) for r in row["routes"].split()}
    numbers = sorted(family, key=number_key)
    trips = trip_stops
    project = Transformer.from_crs(4326, ITM, always_xy=True).transform
    stop_table = table("stops.csv")
    city_en = dict(zip(stop_table["city"], stop_table["city_en"]))

    def xy(coords):
        lon, lat = np.asarray(coords, dtype=float).T
        east, north = project(lon, lat)
        return np.column_stack((east, -np.asarray(north)))

    paths = {}
    serving = {}
    directions = {}
    beyond = {}
    terminals = set()
    heads = {}
    turns = defaultdict(lambda: defaultdict(set))
    local_ids = set()
    local_routes = defaultdict(set)
    for row in local.itertuples(index=False):
        key = (row.short_name, row.rep_trip)
        shape = shapes[row.route_id, row.direction_id]
        if row.from_city or row.to_city:
            section, start, end_at = city_section_with_offsets(shape, trips[row.rep_trip], row)
            paths[key] = xy(section).round(2)
            whole = LineString(xy(shape))
            beyond[key] = {"from": outward(whole, start, False) if row.from_city else None,
                           "to": outward(whole, end_at, True) if row.to_city else None}
        else:
            paths[key] = xy(shape).round(2)
        stop_ids = list(section_stops(trips[row.rep_trip], row)["stop_id"])
        rules = serving_stops(trips[row.rep_trip], city)
        within = pd.to_numeric(trips[row.rep_trip]["stop_sequence"]).between(
            int(row.section_first), int(row.section_last)).to_numpy()
        serving[key] = {rule: flags[within].tolist() for rule, flags in rules.items()}
        local_ids.update(stop_ids)
        for stop_id in stop_ids:
            local_routes[stop_id].add(row.short_name)
        for a, b, c in zip(stop_ids, stop_ids[1:], stop_ids[2:]):
            turns[b]["from", a].add(c)
            turns[b]["to", c].add(a)
        terminals.update(stop for stop, outside in ((stop_ids[0], row.from_city), (stop_ids[-1], row.to_city))
                         if not outside)
        heads[key] = headsign_place(row.headsign, city)
        directions[key] = {
            "id": row.rep_trip, "dir": row.direction_id, "start": stop_ids[0], "end": stop_ids[-1],
            "trips": int(row.trips_day), "peak": int(row.trips_07_09), "first": row.first[:5], "last": row.last[:5],
            "limited": bool(row.limited_service), "stops": stop_ids,
            **{end: dict(he=place, en=city_en.get(place, "")) for end, place in (("from", row.from_city),
                                                                                 ("to", row.to_city)) if place},
        }
    # Name each place a route leaves the city by where its buses heading out there end: an inbound
    # trip's outside start takes the name of the nearest outbound end of the route's other direction,
    # so both directions share one destination even where they start and end at different stops.
    signed = defaultdict(list)
    for (number, trip), direction in directions.items():
        if "to" in direction:
            signed[number].append((direction["dir"], paths[number, trip][-1], direction["to"]))
    for (number, trip), direction in directions.items():
        start = paths[number, trip][0]
        outbound = [(np.hypot(*(point - start)), place) for d, point, place in signed[number] if d != direction["dir"]]
        if "from" in direction and outbound:
            direction["from"] = min(outbound, key=lambda o: o[0])[1]
    # Each road out runs from the line's end in the city; the map has room for it.
    city_lines = cKDTree(np.vstack([LineString(p).segmentize(5).coords for p in paths.values()]))
    capped = set()
    for key, ends in beyond.items():
        for end, coords in ends.items():
            if coords is not None:
                coords[0] = paths[key][-1 if end == "to" else 0]
                ends[end], short = leave(coords, lambda q: city_lines.query(q)[0], BEYOND+150)
                if short:
                    capped.add((*key, end))
    stations = [s for s in stop_table.itertuples(index=False) if s.stop_id in local_ids]
    station_xy = xy([(s.stop_lon, s.stop_lat) for s in stations])
    extent = np.vstack([*paths.values(), station_xy, *(c for ends in beyond.values() for c in ends.values()
                                                         if c is not None)])
    origin = np.floor(extent.min(axis=0) - 350)
    width, height = np.ceil(extent.max(axis=0) + 350 - origin).astype(int)
    bounds = (0, 0, width, height)

    def screen(points):
        return (points - origin).round(2)

    svg = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg", "id": "atlas", "tabindex": "0",
                             "viewBox": f"0 0 {width} {height}", "aria-label": f"{city.en} bus map / מפת קווי {city.he}"})
    world = element(svg, "g", id="world")
    land, streets, rails = (element(world, "g", id=k) for k in ("land", "streets", "rail"))
    osm_data = json.loads(osm.read_text(encoding="utf-8"))
    labels = []
    roads = []
    place_en = {}
    # Streets and rail, with the polylines that follow the lines (pegs) in layout mode.
    outlines, stations_drawn = [], []

    def label(kind, point, he, en="", **extra):
        labels.append(dict(kind=kind, x=round(point[0], 1), y=round(point[1], 1), he=he, en=en, **extra))

    for feature in osm_data["elements"]:
        tags = feature.get("tags", {})
        he, en = osm_names(tags)
        if feature["type"] == "node":
            if he and ("place" in tags or tags.get("railway") == "station"):
                point = screen(xy([(feature["lon"], feature["lat"])]))[0]
                station = tags.get("railway") == "station"
                if station:
                    stations_drawn.append((element(rails, "circle", cx=point[0], cy=point[1], r=18), point))
                elif en:
                    place_en.setdefault(he, en)
                label("station" if station else "place", point, he if not station else he + " · רכבת",
                      en if not station else (en + " · Rail").strip(" ·"),
                      major=station or any(name in he for name in city.major))
            continue
        vertices = feature.get("geometry", [])
        if len(vertices) < 2:
            continue
        coords = screen(xy([(p["lon"], p["lat"]) for p in vertices]))
        if "highway" in tags:
            line = LineString(coords)
            roads.append((tags, line))
            if he or tags.get("ref"):
                if line.length >= 55:
                    for offset in np.linspace(0, line.length, max(2, int(line.length / 400) + 2) * 2 - 1)[1::2]:
                        point = line.interpolate(offset)
                        a, b = (line.interpolate(offset + i) for i in (-25, 25))
                        angle = (np.degrees(np.arctan2(b.y - a.y, b.x - a.x)) + 90) % 180 - 90
                        label("street", point.coords[0], he or tags["ref"], en, angle=round(angle, 1),
                              major=tags["highway"] in {"primary", "secondary", "tertiary", "trunk"},
                              road=len(roads)-1)
        elif tags.get("railway") == "rail":
            outlines.append((element(rails, "path", d=path_data(coords, 2)), [coords]))
        elif np.array_equal(coords[0], coords[-1]) and len(coords) > 3:
            kind = ("water" if tags.get("natural") == "water" else "built" if tags.get("landuse")
                    in {"commercial", "industrial"} else "park")
            element(land, "path", d=path_data(coords, 3) + "Z", **{"class": kind})
        elif "waterway" in tags:
            element(land, "path", d=path_data(coords, 3), **{"class": "stream"})

    # Termini, as on the official city maps: where routes end, named as their buses' headsigns name
    # it, with the routes ending there. Each direction is named by where it goes and comes from.
    english = {**place_en, **(pd.read_csv(PLACES, dtype=str, keep_default_na=False).set_index("he")["en"].to_dict()
                              if PLACES.exists() else {})}
    stop_point = dict(zip((s.stop_id for s in stations), screen(station_xy)))
    found = termini([(heads[key], d["end"], key[0]) for key, d in directions.items() if "to" not in d], stop_point)
    for c in found:
        c["name"] = dict(he=c["place"], en=english.get(c["place"], ""))
        label("terminus", stop_point[c["stops"][0]], c["place"], c["name"]["en"], stop=c["stops"][0],
              routes=sorted(c["routes"], key=number_key))

    def terminus_at(stop):
        here = stop_point[stop]
        near = [(min(np.hypot(*np.subtract(stop_point[s], here)) for s in c["stops"]), i) for i, c in enumerate(found)]
        reach, i = min(near, default=(np.inf, None))
        return found[i]["name"] if reach < TERMINUS_REACH else dict(he=stops_by_id[stop].stop_name,
                                                                    en=stops_by_id[stop].stop_name_en)

    stops_by_id = {s.stop_id: s for s in stations}
    for d in directions.values():
        d["head"], d["origin"] = d.get("to") or terminus_at(d["end"]), d.get("from") or terminus_at(d["start"])
    spines = RoadSpines(roads)
    print(f"Single road strokes: {spines.pair_count} paired carriageway sections.")

    paths = {key: screen(points) for key, points in paths.items()}
    sites = screen(station_xy)
    # Where a route ends in the city, its line meets the others ending at the same place.
    drawn_paths = join_ends({key: spines.trace(p) for key, p in paths.items()},
                            {(key, i): stop_point[d["start" if i == 0 else "end"]]
                             for key, d in directions.items() for i, end in ((0, "from"), (-1, "to")) if end not in d},
                            {key: [stop_point[s] for s in d["stops"]] for key, d in directions.items()})
    # Each road out follows the road the buses take, snapped to the road's centre line as the city's
    # lines are, so routes on one road share it, until it is BEYOND from the city's lines.
    near_city = cKDTree(np.vstack([LineString(p).segmentize(5).coords for p in drawn_paths.values()]))
    roads_out = {}
    for key, ends in beyond.items():
        for end, coords in ends.items():
            if coords is None:
                continue
            traced = trace_outward(spines, screen(coords), end == "from")
            traced[0] = drawn_paths[key][-1 if end == "to" else 0]
            road, short = leave(traced, lambda q: near_city.query(q)[0], BEYOND)
            if len(road) > 1 and LineString(road).length > 1:
                roads_out[(*key, end)] = road.round(2)
                if short:
                    capped.add((*key, end))
    end_together(roads_out, capped & set(roads_out))
    destinations = defaultdict(set)
    for (number, _), direction in directions.items():
        for end in ("from", "to"):
            if end in direction:
                destinations[direction[end]["he"]].add(number)
    # Streets: main roads near the city's stops, where no bus line already runs along them.
    # A street name is kept where its street is drawn or where a bus line runs along it.
    bus = cKDTree(np.vstack([LineString(p).segmentize(4).coords for p in [*drawn_paths.values(), *roads_out.values()]]))
    city_bus = cKDTree(np.vstack([LineString(p).segmentize(4).coords for p in drawn_paths.values()]))
    local_sites = cKDTree(sites)
    drawn = set()
    for (ids, spine), samples in zip(spines.strokes, spines.nodes):
        covered = np.mean(bus.query(samples, distance_upper_bound=COVERED)[0] < COVERED)
        near = np.any(local_sites.query(samples, distance_upper_bound=PERIMETER)[0] < PERIMETER)
        if near and covered < .8 and any(roads[i][0]["highway"] in MAIN_ROADS for i in ids):
            path = element(streets, "path", d="".join(path_data(roads[i][1].coords, 2) for i in ids))
            # Paired carriageways are drawn as their shared spine except in actual geography.
            single = len(ids) == 1 and spine.equals_exact(roads[ids[0]][1], .01)
            outlines.append((path, [roads[ids[0]][1].coords] if single else
                             [spine.coords] if spine.geom_type == "LineString" else []))
            drawn.update(ids)
    on_bus = bus.query([(l["x"], l["y"]) for l in labels], distance_upper_bound=LABELLED)[0] < LABELLED
    labels[:] = [l for l, near in zip(labels, on_bus) if l.pop("road", None) in drawn | {None} or near]
    print(f"Streets: {len(drawn)} of {len(roads)} roads drawn.")
    # Landmarks near the lines, kept apart from the street extract: one per name within 150 m.
    landmarks = osm.with_name(f"{osm.stem}-landmarks.json")
    seen = []
    for feature in json.loads(landmarks.read_text(encoding="utf-8"))["elements"] if landmarks.exists() else []:
        tags, at = feature.get("tags", {}), feature.get("center", feature)
        he, en = osm_names(tags)
        if not he or "lat" not in at:
            continue
        point = screen(xy([(at["lon"], at["lat"])]))[0]
        if city_bus.query(point)[0] > LANDMARK_REACH or any(n == he and np.hypot(*(point-p)) < 150 for n, p in seen):
            continue
        seen.append((he, point))
        kind = landmark_kind(tags)
        label("landmark", point, he, en, icon=kind,
              major=kind == "college" or tags.get("amenity") == "hospital" or tags.get("shop") == "mall")
    print(f"Landmarks: {len(seen)} near the lines.")

    # One line graph for the whole network. As on the NYC map, routes of one colour share a
    # single line where they run together; route bullets, arrows and stop lists still identify
    # each route. Each road out is a line of its own, run in turn with its route's city section,
    # so routes on one road out share it and part where their roads do.
    chains = [[*([((*key, "from"), True)] if (*key, "from") in roads_out else []), (key, False),
               *([((*key, "to"), False)] if (*key, "to") in roads_out else [])] for key in directions]
    edges, walks = line_graph({**drawn_paths, **roads_out}, family, reach=45, chains=[c for c in chains if len(c) > 1])

    def backwards(walk):
        return [(e, -d) for e, d in reversed(walk)]

    # The city's layout is solved from each direction's city section only; its roads out follow.
    out_only = {e for k in roads_out for e, _ in walks[k]} - {e for k in directions for e, _ in walks[k]}
    stop_edges = stop_lines(directions, walks, [s.stop_id for s in stations])
    pegs, peg_paths = peg_background(outlines, stations_drawn, labels, edges)
    layout, report = build_layout(edges, {key: walks[key] for key in directions}, bounds, sites, stop_edges, pegs,
                                  ends=[s.stop_id in terminals for s in stations], skip=out_only, align=city.align)
    layout["stopIds"] = [s.stop_id for s in stations]
    net = Network(edges)
    street_names, street_edges = street_runs(net.raw, net.edges, roads)
    # A road out ends in an arrowhead, named for each place the routes there go: one head where routes
    # on one road out leave the map together, a fork where their roads part.
    ids = [ids for ids, _ in layout["edges"]]
    heads_out = defaultdict(list)
    for (number, trip, end) in roads_out:
        e, d = walks[number, trip, end][-1]
        heads_out[directions[number, trip][end]["he"], ids[e][-1] if d > 0 else ids[e][0]].append((number, trip, end))
    for (place, vertex), members in heads_out.items():
        label("exit", net.raw[vertex], place, city_en.get(place, ""), vertex=vertex,
              routes=sorted({m[0] for m in members}, key=number_key), trips=[[trip, end] for _, trip, end in members])
    presets, plain = layout["presets"], [r for r in report if not r["grid"]]
    geo = plain[0]
    nyc = min((r for r in plain if r["enlarge"] == presets["nyc"]["enlarge"]),
              key=lambda r: abs(r["strength"]-presets["nyc"]["straight"]))
    print(f"Network: {len(edges)} shared edges in {len(plain)} layouts; worst clearance shortfall "
          f"{max(r['detail']['worst'] for r in plain):.1f}. Actual geography moves the lines {geo['moved'][0]:.0f} m "
          f"(median), {geo['moved'][1]:.0f} m (95th percentile) and {geo['moved'][2]:.0f} m at most to keep bundles "
          f"apart, with {geo['overview']['violations']} overview conflicts over 10 m. The NYC preset, strength "
          f"{presets['nyc']['straight']:.3f}, gives {presets['nyc']['reduction']:.1%} median bend-excess reduction on "
          f"{layout['sample']} local runs; near it, {nyc['overview']['violations']} overview conflicts over 10 m and "
          f"local scale {nyc['scale'][0]:.2f}-{nyc['scale'][1]:.2f}x (stretch p95 {nyc['stretch']:.2f}); full "
          f"straightening and enlargement give {layout['reductions'][-1][-1]:.1%}.")
    grid = layout.pop("grid", None)
    fits = [("in actual geography", geo), ("near the NYC preset", nyc)]
    if grid is not None:
        chicago = min((r for r in report if r["grid"] and "align" not in r), key=lambda r: (
            r["enlarge"] != presets["chicago"]["enlarge"], abs(r["strength"]-presets["chicago"]["straight"])))
        print(f"Grid: {len(grid['levels'])} octilinear layouts, {min(grid['octilinear']):.0%}-"
              f"{max(grid['octilinear']):.0%} of line length on the grid ({max(grid['failed'])} edges off it at most); "
              f"the Chicago preset has {chicago['octilinear']:.0%} and {presets['chicago']['reduction']:.1%} median "
              f"bend-excess reduction.")
        fits.append(("on the Chicago preset", chicago))
        if "aligned" in grid:
            turned = next(r for r in report if "align" in r and (r["enlarge"], r["strength"]) ==
                          (chicago["enlarge"], chicago["strength"]))
            print(f"Best alignment, turned {city.align:g}°: the Chicago preset has {turned['octilinear']:.0%} of line "
                  f"length on the grid ({turned['failed']} edges off it).")
            fits.append(("on the aligned Chicago preset", turned))
    print("Fit: 95% of the background within this distance of the lines: "
          + ", ".join(f"{r['background']:.0f} m {where}" for where, r in fits)
          + f" ({max(r['background'] for r in report):.0f} m in the worst layout); "
          f"{report[0]['pegged']} street and label points on them.")
    sources = [key for key in directions if key[1] in set(urban["rep_trip"])]
    pale = pale_steps([verts for verts, _ in edges], walks, directions, serving, stop_point, sources)
    for key, direction in directions.items():
        direction["path"] = [(e+1)*d for e, d in walks[key]]
        if any(pale[key].values()):
            direction["pale"] = {rule: spans for rule, spans in pale[key].items() if spans}
        direction["beyond"] = {end: [(e+1)*d for e, d in (backwards(walks[(*key, end)]) if end == "from" else
                                                          walks[(*key, end)])]
                               for end in ("from", "to") if (*key, end) in walks}
    for level in ("overview", "detail"):
        group = element(world, "g", id=level)
        for key in drawing_order(directions, family):
            number, trip = key
            direction = directions[key]
            path = element(group, "path", data_route=number, data_trip=trip,
                           **{"class": f"f{family[number]}" + (" limited" if direction["limited"] else "")})
            if level == "detail":
                path.set("d", "M" + " ".join(f"{x:.2f},{y:.2f}" for x, y in paths[key]))
            end = direction.get("to", {}).get("he") or trips[trip]["stop_name"].iloc[-1]
            element(path, "title").text = f"{number} · {end}"
    stop_layer = element(world, "g", id="stops")
    manifest = {}
    for s, point in zip(stations, screen(station_xy)):
        sid = s.stop_id
        routes = sorted(local_routes[sid], key=number_key)
        transfer = len({family[n] for n in routes}) > 1 and any(len(v) > 1 for v in turns[sid].values())
        key = sid in terminals or transfer
        x, y = map(lambda v: round(v, 1), point)
        manifest[sid] = dict(he=s.stop_name, en=s.stop_name_en, code=s.stop_code, platform=s.platform, routes=routes,
                             x=x, y=y, kind="terminal" if sid in terminals else "junction" if transfer else "stop")
        g = element(stop_layer, "g", data_stop=sid, transform=f"translate({x} {y})",
                    **{"class": manifest[sid]["kind"]})
        element(g, "circle" if key else "path", **({"r": 5} if key else {"d": "M-3,4 3,-4"}))
        element(g, "circle", r=10, **{"class": "target"})
        element(g, "title").text = f"{s.stop_name} · {s.stop_name_en} · {', '.join(routes)}"
        if key:
            label("terminal" if sid in terminals else "junction", point, s.stop_name, s.stop_name_en, stop=sid)
    element(svg, "g", id="annotations", **{"aria-hidden": "true"})
    data = dict(date=service_date, w=int(width), h=int(height), colors=colors, family=family, numbers=numbers,
                lines={n: [v for (r, _), v in directions.items() if r == n] for n in numbers},
                stops=manifest, labels=labels, layout=layout, pegPaths=peg_paths,
                streets=dict(names=street_names, edges=street_edges),
                rules=dict(stops=REAL_STOPS, limited=LIMITED_TRIPS, skipped=SKIPPED_STOPS, extent=list(city.extent), edge=city.edge,
                           city=dict(he=city.he, en=city.en),
                           approved=all(row["status"].startswith("user-approved") for row in family_rows)),
                destinations={place: dict(en=city_en.get(place, ""), routes=sorted(routes, key=number_key))
                              for place, routes in sorted(destinations.items())},
                sparse={"routes": [n for row in family_rows if row.get("sparse") for n in row["routes"].split()],
                        "trips": sorted(sparse["rep_trip"])})
    boundary = json.loads(city.boundary_file.read_text(encoding="utf-8")) if city.boundary_file.exists() else None
    data["geo"] = georeference(origin, (width, height), boundary and boundary["geometry"])
    if boundary:
        data["geo"]["source"] = {k: boundary["properties"][k] for k in ("relation", "version", "timestamp")}
    # The family colours are this city's; the rest of the page is shared.
    css = ":root{" + "".join(f"--cp-family-{i}:{color};" for i, color in enumerate(colors)) + "}"
    css += "".join(f".f{i}{{--line:var(--cp-family-{i})}}" for i in range(len(colors)))
    target = Path(site)/city.map_file
    target.parent.mkdir(parents=True, exist_ok=True)
    page = dict(css=css, svg=ET.tostring(svg, encoding="unicode"), data=data)
    target.write_text("window.atlasPage=" + json.dumps(page, ensure_ascii=False, separators=(",", ":")) + ";\n",
                      encoding="utf-8")
    if grid is not None:
        (Path(site)/city.grid_file).write_text(
            "window.atlasGrid=" + json.dumps(grid, separators=(",", ":")) + ";\n", encoding="utf-8")
    write_page(site)
    print(f"{target}: {len(set(urban['short_name']))} routes serving the city and {len(extra)} sparse, "
          f"{len(paths)} directions ({len(sparse)} sparse), {len(manifest)} stops, "
          f"{len(destinations)} destinations beyond the city; service date {service_date}.")


def write_page(site):
    """The one page for every map, ``site/index.html``. Its query names the city and the layout, as in
    ``index.html?city=karmiel&style=chicago``, then the selection; it loads that city's data file."""
    base = Path(__file__).with_name("atlas")
    config = {"city": DEFAULT.slug, "preset": DEFAULT_PRESET,
              "cities": [{"slug": c.slug, "he": c.he, "en": c.en} for c in CITIES.values()],
              "presets": [{"slug": s, "he": he, "en": en} for s, (he, en) in PRESETS.items()],
              "maps": {c.slug: {"map": c.map_file.as_posix(), "grid": c.grid_file.as_posix(),
                                **({"align": c.align} if c.align else {})} for c in CITIES.values()}}
    parts = dict(STYLE=(base / "style.css").read_text(encoding="utf-8"),
                 SCRIPT="\n".join((base / name).read_text(encoding="utf-8") for name in ("network.js", "map.js", "loader.js")),
                 CONFIG=json.dumps(config, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))
    text = re.sub(r"<!--([A-Z_]+)-->", lambda m: parts[m[1]], (base / "page.html").read_text(encoding="utf-8"))
    page = Path(site)/"index.html"
    # Builds of several maps at once all write the same page.
    if not page.exists() or page.read_text(encoding="utf-8") != text:
        page.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    city_argument(parser)
    parser.add_argument("--processed", type=Path, help="Default: data/processed/<city>")
    parser.add_argument("--osm", type=Path, help="Default: data/raw/osm-<city>.json")
    parser.add_argument("--families", type=Path, help="Default: config/families/<city>.csv")
    parser.add_argument("--site", type=Path, default=Path("output"),
                        help="Where index.html, maps/<city>.js and maps/<city>-grid.js are written (default: output)")
    parser.add_argument("--align", type=float,
                        help="Turn for the best alignment, in degrees anticlockwise, to try instead of the city's own")
    args = parser.parse_args()
    city = CITIES[args.city]
    if args.align is not None:
        city = replace(city, align=args.align)
    build(args.processed or city.processed, args.osm or city.osm, args.families or city.families, args.site, city)

"""Build a standalone, bilingual bus atlas of one city from dated GTFS and OSM."""

import argparse
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from html import escape
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely.geometry import LineString, Point
from shapely.ops import substring

from scripts.cities import CITIES, DEFAULT, STYLES, city_argument
from scripts.corridors import city_section, classify_routes, load_approved_families, section_stops
from scripts.map_layout import line_graph
from scripts.network_layout import build_layout
from scripts.road_spines import RoadSpines

# Only these roads are drawn, and only where buses do not already run along them: the bus
# network covers the main roads by definition, so minor streets would only add clutter.
MAIN_ROADS = {"trunk", "primary", "secondary", "tertiary", "trunk_link", "primary_link", "secondary_link",
              "tertiary_link"}
# Roads are drawn within this distance of a local stop, and count as bus-covered within this
# distance of a bus line; a street name is shown this close to a bus line.
PERIMETER, COVERED, LABELLED = 450., 6., 15.
# Local routes leaving the city towards one destination share an exit arrow within this distance;
# it points from where the route leaves towards where it ends, and where that is behind the route,
# turns the way the route does from its course over this distance.
EXIT_REACH, COURSE = 400., 150.
# Streets and rail follow the lines (``network_layout.Pegs``) through points this far apart; a
# street ending this close to another joins it. A place name follows up to this many points on
# the nearest lines within this distance.
PEG_STEP, PEG_SNAP, PLACE_LINKS, PLACE_REACH = 16., 15., 4, 600.


def number_key(number):
    return [int(s) if s.isdecimal() else s for s in re.split(r"(\d+)", number)]


def continuation(line, at, forward):
    """Heading in degrees (map coordinates) from distance ``at`` along a route's shape ``line``
    towards where it ends beyond that point, forwards or backwards to where it starts, and how far
    that turns, clockwise, from the route's own course over its last ``COURSE`` into that point.
    None if there is nothing beyond."""
    part = substring(line, at, line.length) if forward else substring(line, 0, at)
    coords = np.asarray(part.coords) if part.geom_type == "LineString" else np.empty((0, 2))
    if len(coords) < 2:
        return None
    d = (coords[-1]-coords[0])*(1 if forward else -1)
    heading = float(np.degrees(np.arctan2(d[1], d[0])))
    here, back = line.interpolate(at), line.interpolate(at - COURSE if forward else at + COURSE)
    course = np.degrees(np.arctan2(here.y-back.y, here.x-back.x))
    return heading, float((heading - course + 180) % 360 - 180)


def peg_background(outlines, stations, labels, edges):
    """Points and links for ``network_layout.Pegs``: streets and rail (``outlines``, each an element
    and its polylines), rail station markers and the labels of streets, places and stations. Marks
    each element and label with its points; returns ``(points, links)`` and each element's parts."""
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
        elif l["kind"] in ("place", "station"):
            l["peg"] = peg((l["x"], l["y"]))
            if l["kind"] == "station":
                follow_street(l["peg"], 80.)
            for d, j in zip(*on_lines.query(points[l["peg"]], k=PLACE_LINKS, distance_upper_bound=PLACE_REACH)):
                if np.isfinite(d):
                    links.append((l["peg"], peg(samples[j])))
    return (np.array(points), np.array(links, dtype=int).reshape(-1, 2)), parts


def element(parent, tag, **attributes):
    return ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attributes.items()})


def path_data(coords, tolerance):
    line = LineString(coords).simplify(tolerance, preserve_topology=False)
    return "M" + " ".join(f"{x:.1f},{y:.1f}" for x, y in line.coords)


def build(processed, osm, families, output, city=DEFAULT, style="nyc"):
    def table(name):
        return pd.read_csv(processed / name, dtype=str, keep_default_na=False)

    sequence = table("route_stops.csv").sort_values("stop_sequence", key=pd.to_numeric)
    classified = classify_routes(table("route_directions.csv"), sequence, city)
    dates = classified["service_date"].unique()
    if len(dates) != 1:
        raise ValueError("Expected one service date in route_directions.csv")
    service_date = dates[0]
    local = classified[classified["kind"] == "urban"]
    family_rows = load_approved_families(families, local)
    colors = [row["color"] for row in family_rows]
    if not all(re.fullmatch(r"#[a-fA-F0-9]{6}", c) for c in colors):
        raise ValueError("Family colors must be six-digit hex colors")
    family = {r: i for i, row in enumerate(family_rows) for r in row["routes"].split()}
    numbers = sorted(family, key=number_key)
    trips = {trip: group for trip, group in sequence.groupby("trip_id")}
    features = json.loads((processed / "route_shapes.geojson").read_text(encoding="utf-8"))["features"]
    shapes = {(f["properties"]["route_id"], f["properties"]["direction_id"]): f["geometry"]["coordinates"]
              for f in features}
    project = Transformer.from_crs(4326, 2039, always_xy=True).transform
    stop_table = table("stops.csv")
    city_en = dict(zip(stop_table["city"], stop_table["city_en"]))

    def xy(coords):
        lon, lat = np.asarray(coords, dtype=float).T
        east, north = project(lon, lat)
        return np.column_stack((east, -np.asarray(north)))

    paths = {}
    directions = {}
    beyond = {}
    terminals = set()
    turns = defaultdict(lambda: defaultdict(set))
    local_ids = set()
    local_routes = defaultdict(set)
    for row in local.itertuples(index=False):
        key = (row.short_name, row.rep_trip)
        paths[key] = xy(city_section(shapes[row.route_id, row.direction_id], trips[row.rep_trip], row)).round(2)
        if row.from_city or row.to_city:
            whole = LineString(xy(shapes[row.route_id, row.direction_id]))
            start = whole.project(Point(paths[key][0]))
            beyond[key] = {"from": continuation(whole, start, False),
                           "to": continuation(whole, min(whole.length, start+LineString(paths[key]).length), True)}
        stop_ids = list(section_stops(trips[row.rep_trip], row)["stop_id"])
        local_ids.update(stop_ids)
        for stop_id in stop_ids:
            local_routes[stop_id].add(row.short_name)
        for a, b, c in zip(stop_ids, stop_ids[1:], stop_ids[2:]):
            turns[b]["from", a].add(c)
            turns[b]["to", c].add(a)
        terminals.update(stop for stop, outside in ((stop_ids[0], row.from_city), (stop_ids[-1], row.to_city))
                         if not outside)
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
    exits = defaultdict(lambda: defaultdict(list))
    for (number, trip), direction in directions.items():
        start = paths[number, trip][0]
        outbound = [(np.hypot(*(point - start)), place) for d, point, place in signed[number] if d != direction["dir"]]
        if "from" in direction and outbound:
            direction["from"] = min(outbound, key=lambda o: o[0])[1]
        for end, point in (("from", start), ("to", paths[number, trip][-1])):
            if end in direction:
                exits[direction[end]["he"]][tuple(point.round(1))].append((number, trip, end))
    stations = [s for s in stop_table.itertuples(index=False) if s.stop_id in local_ids]
    station_xy = xy([(s.stop_lon, s.stop_lat) for s in stations])
    extent = np.vstack([*paths.values(), station_xy])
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
    # Streets and rail, with the polylines that follow the lines (pegs) in layout mode.
    outlines, stations_drawn = [], []

    def label(kind, point, he, en="", **extra):
        labels.append(dict(kind=kind, x=round(point[0], 1), y=round(point[1], 1), he=he, en=en, **extra))

    for feature in osm_data["elements"]:
        tags = feature.get("tags", {})
        he, en = tags.get("name:he") or tags.get("name", ""), tags.get("name:en", "")
        if feature["type"] == "node":
            if he and ("place" in tags or tags.get("railway") == "station"):
                point = screen(xy([(feature["lon"], feature["lat"])]))[0]
                station = tags.get("railway") == "station"
                if station:
                    stations_drawn.append((element(rails, "circle", cx=point[0], cy=point[1], r=18), point))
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

    spines = RoadSpines(roads)
    print(f"Single road strokes: {spines.pair_count} paired carriageway sections.")

    paths = {key: screen(points) for key, points in paths.items()}
    drawn_paths = {key: spines.trace(p) for key, p in paths.items()}
    sites = screen(station_xy)
    # One arrow per destination and exit: section ends this close together share it.
    destinations = defaultdict(set)
    for place, ends in exits.items():
        gates = []
        for point, members in sorted(ends.items(), key=lambda item: -len({m[0] for m in item[1]})):
            gate = next((g for g in gates if np.hypot(*(np.subtract(g[0], point))) < EXIT_REACH), None)
            if gate:
                gate[1].extend(members)
            else:
                gates.append((point, list(members)))
            destinations[place].update(m[0] for m in members)
        for point, members in gates:
            courses = [c for c in (beyond[n, t][end] for n, t, end in members) if c is not None]
            angles = [np.radians(a) for a, _ in courses]
            heading = np.degrees(np.arctan2(sum(map(np.sin, angles)), sum(map(np.cos, angles)))) if angles else 0.
            turn = np.mean([t for _, t in courses]) if courses else 0.
            label("exit", screen(np.array(point)), place, city_en.get(place, ""), heading=round(float(heading), 1),
                  turn=round(float(turn), 1), routes=sorted({m[0] for m in members}, key=number_key), members=members)

    # Streets: main roads near the city's stops, where no bus line already runs along them.
    # A street name is kept where its street is drawn or where a bus line runs along it.
    bus = cKDTree(np.vstack([LineString(p).segmentize(4).coords for p in drawn_paths.values()]))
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

    # One line graph for the whole network. As on the NYC map, routes of one colour share a
    # single line where they run together; route bullets, arrows and stop lists still identify
    # each route. Lines take the side of the exit arrow they go on into.
    going = {key: tuple((direction[end]["he"], beyond[key][end][0]) if end in direction and beyond[key][end] else None
                        for end in ("from", "to")) for key, direction in directions.items() if key in beyond}
    edges, walks = line_graph(drawn_paths, family, reach=45, exits=going)
    stop_groups = [{family[n] for n in local_routes[s.stop_id]} for s in stations]
    pegs, peg_paths = peg_background(outlines, stations_drawn, labels, edges)
    layout, report = build_layout(edges, walks, bounds, sites, stop_groups, style, pegs)
    layout["stopIds"] = [s.stop_id for s in stations]
    # Exit arrows start where their routes' lines end in the line graph, and continue those trips' lines.
    ids = [ids for ids, _ in layout["edges"]]
    for l in labels:
        if l["kind"] == "exit":
            ends, at = Counter(), []
            for number, trip, end in l.pop("members"):
                e, d = walks[number, trip][0 if end == "from" else -1]
                vertex = ids[e][0] if (d > 0) == (end == "from") else ids[e][-1]
                ends[vertex] += 1
                at.append((vertex, trip, int(end == "to")))
            l["vertex"] = ends.most_common(1)[0][0]
            l["trips"] = [[trip, last] for vertex, trip, last in at if vertex == l["vertex"]]
    background = (f"background within {max(r['background'] for r in report):.0f} of the lines (95th percentile), "
                  f"{report[-1]['pegged']} street and label points on them.")
    if style == "chicago":
        grid = report[-1]
        print(f"Network: {len(edges)} shared edges; Chicago diagram has {grid['octilinear']:.0%} of line length "
              f"octilinear ({grid['failed']} edges off the grid) and {layout['reduction']:.1%} median bend-excess "
              f"reduction on {layout['sample']} local runs; {background}")
    else:
        worst = max(r["detail"]["worst"] for r in report)
        preset = min(report, key=lambda r: abs(r["strength"]-layout["straight"]))
        print(f"Network: {len(edges)} shared edges; preset {layout['straight']:.3f} gives {layout['reduction']:.1%} "
              f"median bend-excess reduction on {layout['sample']} local runs; worst clearance shortfall {worst:.1f}; "
              f"near the preset, {preset['overview']['violations']} overview conflicts over 10 m and local scale "
              f"{preset['scale'][0]:.2f}-{preset['scale'][1]:.2f}x (stretch p95 {preset['stretch']:.2f}); {background}")
    for key, walk in walks.items():
        directions[key]["path"] = [(e+1)*d for e, d in walk]
    for level in ("overview", "detail"):
        group = element(world, "g", id=level)
        for key in directions:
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
                destinations={place: dict(en=city_en.get(place, ""), routes=sorted(routes, key=number_key))
                              for place, routes in sorted(destinations.items())})
    base = Path(__file__).with_name("atlas")
    template = (base / "page.html").read_text(encoding="utf-8")
    css = (base / "style.css").read_text(encoding="utf-8")
    css += ":root{" + "".join(f"--cp-family-{i}:{color};" for i, color in enumerate(colors)) + "}"
    css += "".join(f".f{i}{{--line:var(--cp-family-{i})}}" for i in range(len(colors)))
    script = "\n".join((base / name).read_text(encoding="utf-8") for name in ("network.js", "map.js"))
    options = "".join(f'<option value="{other.page_for(style).name}"{" selected" if other == city else ""}>'
                      f'{escape(other.he)} · {escape(other.en)}</option>' for other in CITIES.values())
    styles = "".join(f'<option value="{city.page_for(s).name}"{" selected" if s == style else ""}>{escape(he)} · '
                     f'{escape(en)}</option>' for s, (he, en) in STYLES.items())
    parts = dict(STYLE=css, MAP=ET.tostring(svg, encoding="unicode"), SCRIPT=script, CITY_HE=escape(city.he),
                 CITY_EN=escape(city.en), MARK=escape(city.he[0]), CITIES=options, STYLES=styles,
                 DATA=json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(re.sub(r"<!--([A-Z_]+)-->", lambda m: parts[m[1]], template), encoding="utf-8")
    print(f"{output}: {len(numbers)} local routes, {len(paths)} directions, {len(manifest)} stops, "
          f"{len(destinations)} destinations beyond the city; service date {service_date}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    city_argument(parser)
    parser.add_argument("--processed", type=Path, help="Default: data/processed/<city>")
    parser.add_argument("--osm", type=Path, help="Default: data/raw/osm-<city>.json")
    parser.add_argument("--families", type=Path, help="Default: config/families/<city>.csv")
    parser.add_argument("--output", type=Path, help="Default: output/<city>.html, or output/<city>-chicago.html")
    parser.add_argument("--style", choices=sorted(STYLES), default="nyc",
                        help="nyc: geographic, after the NYC subway map; chicago: octilinear, after the CTA 'L' diagram")
    args = parser.parse_args()
    city = CITIES[args.city]
    build(args.processed or city.processed, args.osm or city.osm, args.families or city.families,
          args.output or city.page_for(args.style), city, args.style)

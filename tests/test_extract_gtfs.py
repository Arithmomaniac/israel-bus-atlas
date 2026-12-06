import base64
import csv
import io
import json
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from html.parser import HTMLParser
from itertools import pairwise
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import LineString, Point


def table(rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=rows[0])
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


class ExtractTests(unittest.TestCase):
    def test_calendar_exceptions_control_trips_and_stop_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            feed = root / "feed.zip"
            files = {
                "agency.txt": [{"agency_id": "a", "agency_name": "בית שמש אקספרס"}],
                "routes.txt": [{"route_id": route, "agency_id": "a", "route_short_name": number,
                                "route_long_name": route, "route_desc": "", "route_type": "3"}
                               for route, number in (("r", "1"), ("leaving", "60"), ("regional", "600"))],
                "stops.txt": [
                    {"stop_id": "s1", "stop_code": "1", "stop_name": "first", "stop_lat": "31.7", "stop_lon": "35",
                     "stop_desc": "רחוב: א עיר: בית שמש רציף: 4 קומה: "},
                    {"stop_id": "s4", "stop_code": "4", "stop_name": "middle", "stop_lat": "31.705", "stop_lon": "35",
                     "stop_desc": "רחוב: א עיר: בית שמש רציף: "},
                    {"stop_id": "s2", "stop_code": "2", "stop_name": "last", "stop_lat": "31.71", "stop_lon": "35",
                     "stop_desc": "רחוב: ב עיר: בית שמש רציף: 1"},
                    {"stop_id": "s3", "stop_code": "3", "stop_name": "outside", "stop_lat": "31.9", "stop_lon": "35",
                     "stop_desc": "רחוב: ג עיר: ירושלים רציף: "},
                    {"stop_id": "s5", "stop_code": "5", "stop_name": "suburb", "stop_lat": "31.95", "stop_lon": "35",
                     "stop_desc": "רחוב: ד עיר: מבשרת ציון רציף: "},
                ],
                "translations.txt": [{"trans_id": "first", "lang": "EN", "translation": "First"},
                                     {"trans_id": "ירושלים", "lang": "EN", "translation": "Jerusalem"}],
                "calendar.txt": [
                    {"service_id": "regular", "tuesday": "1", "start_date": "20260101", "end_date": "20261231"},
                    {"service_id": "added", "tuesday": "0", "start_date": "20260101", "end_date": "20261231"},
                ],
                "calendar_dates.txt": [
                    {"service_id": "regular", "date": "20261201", "exception_type": "2"},
                    {"service_id": "added", "date": "20261201", "exception_type": "1"},
                ],
                "trips.txt": [
                    {"trip_id": "removed", "route_id": "r", "service_id": "regular", "direction_id": "0",
                     "shape_id": "shape", "trip_headsign": "last"},
                    {"trip_id": "active", "route_id": "r", "service_id": "added", "direction_id": "0",
                     "shape_id": "shape", "trip_headsign": "last"},
                    {"trip_id": "outbound", "route_id": "regional", "service_id": "added", "direction_id": "0",
                     "shape_id": "outer", "trip_headsign": "outside"},
                    {"trip_id": "to-jerusalem", "route_id": "leaving", "service_id": "added", "direction_id": "0",
                     "shape_id": "outer", "trip_headsign": "outside"},
                    {"trip_id": "from-suburb", "route_id": "leaving", "service_id": "added", "direction_id": "1",
                     "shape_id": "inner", "trip_headsign": "first"},
                ],
                # Route 1 runs within the city; 60 makes three city stops and continues to Jerusalem,
                # and back from a suburb beyond it; 600 calls at one city stop.
                "stop_times.txt": [
                    {"trip_id": trip, "stop_id": stop, "departure_time": f"08:0{seq}:00", "stop_sequence": str(seq)}
                    for trip, calls in (("removed", "s1 s4 s2"), ("active", "s1 s4 s2"),
                                        ("to-jerusalem", "s1 s4 s2 s3"), ("from-suburb", "s5 s2 s4 s1"),
                                        ("outbound", "s1 s3"))
                    for seq, stop in enumerate(calls.split(), start=1)
                ],
                "shapes.txt": [
                    {"shape_id": shape, "shape_pt_lat": lat, "shape_pt_lon": "35", "shape_pt_sequence": str(seq)}
                    for shape, points in (("shape", ("31.7", "31.71")), ("outer", ("31.7", "31.71", "31.9")),
                                          ("inner", ("31.95", "31.71", "31.7")))
                    for seq, lat in enumerate(points, start=1)
                ],
            }
            with zipfile.ZipFile(feed, "w") as archive:
                for name, rows in files.items():
                    archive.writestr(name, table(rows))
            output = root / "output"
            subprocess.run(
                [sys.executable, "-m", "scripts.extract_gtfs", str(feed), str(output), "20261201"],
                check=True, capture_output=True, text=True, encoding="utf-8",
            )
            with (output / "route_directions.csv").open(encoding="utf-8-sig", newline="") as file:
                directions = list(csv.DictReader(file))
            self.assertEqual({d["rep_trip"] for d in directions}, {"active", "outbound", "to-jerusalem", "from-suburb"})
            [route_1] = [d for d in directions if d["short_name"] == "1"]
            self.assertEqual(route_1["rep_trip"], "active")
            self.assertEqual(route_1["service_date"], "2026-12-01")
            with (output / "route_stops.csv").open(encoding="utf-8-sig", newline="") as file:
                stops = list(csv.DictReader(file))
            self.assertEqual([stop["stop_id"] for stop in stops if stop["trip_id"] == "active"], ["s1", "s4", "s2"])
            osm = root / "osm.json"
            osm.write_text(json.dumps({
                "elements": [{
                    "type": "way", "id": 1, "tags": {"highway": "residential", "name": "Main"},
                    "geometry": [{"lat": 31.7, "lon": 35}, {"lat": 31.71, "lon": 35}],
                }],
            }), encoding="utf-8")
            review = root / "review"
            subprocess.run(
                [sys.executable, "-m", "scripts.corridors", "--processed", str(output),
                 "--output", str(review), "--classify-only"],
                check=True, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertTrue((review / "classified_routes.csv").exists())
            subprocess.run(
                [sys.executable, "-m", "scripts.corridors", "--processed", str(output),
                 "--osm", str(osm), "--output", str(review)],
                check=True, capture_output=True, text=True, encoding="utf-8",
            )
            with (review / "match_coverage.csv").open(encoding="utf-8-sig", newline="") as file:
                coverage = {row["route"]: row for row in csv.DictReader(file)}
            self.assertEqual(float(coverage["1"]["named_pct"]), 100)
            with (review / "street_checks.csv").open(encoding="utf-8-sig", newline="") as file:
                checks = list(csv.DictReader(file))
            # Route 60 is checked within the city only.
            for route in ("1", "60"):
                self.assertEqual([row["stop_id"] for row in checks if row["route"] == route and row["direction"] == "0"],
                                 ["s1", "s4", "s2"])
            self.assertEqual(checks[0]["matched_street_he"], "Main")
            graph = json.loads((review / "corridor_edges.geojson").read_text(encoding="utf-8"))
            self.assertEqual(graph["features"][0]["properties"]["forward"], ["1", "60"])
            corridors = json.loads((review / "corridor_graph.geojson").read_text(encoding="utf-8"))
            self.assertEqual(len(corridors["features"]), 1)
            self.assertEqual(corridors["features"][0]["properties"]["forward"], ["1", "60"])
            family = root / "families.csv"
            family.write_text("family,color,routes\n1,#0039a6,1 60\n", encoding="utf-8")
            # A school beside the line is shown; a clinic a kilometre off it is not.
            (root / "osm-landmarks.json").write_text(json.dumps({"elements": [
                {"type": "node", "id": 7, "lat": 31.705, "lon": 35.0004, "tags": {"amenity": "school", "name": "Seminary"}},
                {"type": "way", "id": 8, "center": {"lat": 31.705, "lon": 35.01},
                 "tags": {"amenity": "clinic", "name": "Clinic"}}]}), encoding="utf-8")
            site = root / "site"
            subprocess.run(
                [sys.executable, "-m", "scripts.render_map", "--processed", str(output),
                 "--osm", str(osm), "--families", str(family), "--site", str(site)], check=True,
            )

            class MapElements(HTMLParser):
                def handle_starttag(self, tag, attrs):
                    elements.append((tag, dict(attrs)))

            # One page for every map: its query names the city and the layout, and it loads that city's file.
            page = (site / "index.html").read_text(encoding="utf-8")
            config = json.loads(re.search(r'<script type="application/json" id="atlas-config">(.*?)</script>', page, re.S)[1])
            self.assertEqual([c["slug"] for c in config["cities"]], ["beit-shemesh", "harish", "karmiel"])
            self.assertEqual([s["slug"] for s in config["presets"]], ["geography", "nyc", "chicago"])
            self.assertEqual((config["city"], config["preset"]), ("beit-shemesh", "nyc"))
            self.assertIn("openstreetmap.org/copyright", page)

            def load(path, prefix):
                script = (site / path).read_text(encoding="utf-8")
                self.assertTrue(script.startswith(prefix))
                return json.loads(script.removeprefix(prefix).rstrip().removesuffix(";"))

            def load_map():
                return load(config["maps"]["beit-shemesh"]["map"], "window.atlasPage=")
            built = load_map()
            # Every layout the controls blend between is in the map; the grid's, one per layout, beside it.
            layout = built["data"]["layout"]
            self.assertEqual(len(layout["levels"]), len(layout["strengths"])*len(layout["enlargements"]))
            self.assertEqual(set(layout["presets"]), {"geography", "nyc", "chicago"})
            grid = load(config["maps"]["beit-shemesh"]["grid"], "window.atlasGrid=")
            self.assertEqual(len(grid["levels"]), len(layout["levels"]))
            self.assertNotIn("grid", layout)
            elements = []
            MapElements().feed(built["svg"])
            self.assertEqual({a["data-stop"] for _, a in elements if "data-stop" in a}, {"s1", "s4", "s2"})
            self.assertEqual({a["data-route"] for t, a in elements if t == "path" and "data-route" in a}, {"1", "60"})
            manifest = built["data"]
            self.assertEqual(manifest["date"], "2026-12-01")
            self.assertEqual(manifest["stops"]["s1"]["platform"], "4")
            # Intercity route 600 also calls at s1, but the map shows local routes only.
            self.assertEqual(manifest["stops"]["s1"]["routes"], ["1", "60"])
            # Route 60 is drawn to its last city stop, where a label says where it goes. The trip
            # back starts beyond Jerusalem but is named by where the route goes, so both share one label.
            jerusalem = {"he": "ירושלים", "en": "Jerusalem"}
            out, back = sorted(manifest["lines"]["60"], key=lambda line: line["dir"])
            self.assertEqual((out["to"], back["from"]), (jerusalem, jerusalem))
            self.assertEqual(out["stops"], ["s1", "s4", "s2"])
            self.assertEqual(manifest["destinations"], {"ירושלים": {"en": "Jerusalem", "routes": ["60"]}})
            # A families file without a status column is taken as approved, and the page says so.
            self.assertTrue(manifest["rules"]["approved"])
            [exit_label] = [label for label in manifest["labels"] if label["kind"] == "exit"]
            self.assertEqual((exit_label["he"], exit_label["en"], exit_label["routes"]), (*jerusalem.values(), ["60"]))
            # Both directions' road runs on north past s2, the city's last stop, until 1 km from its lines.
            # Israel's grid leans the 35°E meridian about 1.9 m east per km north.
            self.assertAlmostEqual(exit_label["x"], manifest["stops"]["s2"]["x"]+1.9, delta=0.5)
            self.assertAlmostEqual(manifest["stops"]["s2"]["y"]-exit_label["y"], 1000, delta=5)
            self.assertEqual(sorted(end for _, end in exit_label["trips"]), ["from", "to"])
            # Each terminus in the city is named by the headsign of the routes ending there, and each
            # direction by the places it runs between.
            termini = {l["he"]: (l["stop"], l["routes"]) for l in manifest["labels"] if l["kind"] == "terminus"}
            self.assertEqual(termini, {"last": ("s2", ["1"]), "first": ("s1", ["60"])})
            [route_1] = manifest["lines"]["1"]
            self.assertEqual((route_1["origin"]["he"], route_1["head"]["he"]), ("first", "last"))
            self.assertEqual((out["origin"]["he"], out["head"], back["head"]["he"]), ("first", jerusalem, "first"))
            [school] = [l for l in manifest["labels"] if l["kind"] == "landmark"]
            self.assertEqual((school["he"], school["icon"]), ("Seminary", "school"))

            data = json.loads(osm.read_text(encoding="utf-8"))
            # A bending arterial with both ends at bus stops is still not a bus path.
            data["elements"].append({
                "type": "way", "id": 2, "tags": {"highway": "primary", "name": "Bypass"},
                "geometry": [{"lat": 31.7, "lon": 35}, {"lat": 31.705, "lon": 35.002},
                             {"lat": 31.71, "lon": 35}],
            })
            osm.write_text(json.dumps(data), encoding="utf-8")
            subprocess.run(
                [sys.executable, "-m", "scripts.render_map", "--processed", str(output),
                 "--osm", str(osm), "--families", str(family), "--site", str(site)], check=True,
            )
            updated = load_map()["data"]
            self.assertTrue(any(label["he"] == "Bypass" for label in updated["labels"]))

            def lines(layout):
                """The layout without the streets pegged to it."""
                return {**{k: v for k, v in layout.items() if k not in ("pegs", "levels")},
                        "levels": [{k: v for k, v in level.items() if k != "pegs"} for level in layout["levels"]]}
            self.assertEqual(lines(updated["layout"]), lines(manifest["layout"]))

            data["elements"].pop()
            data["elements"][0]["tags"] = {"highway": "trunk", "ref": "38"}
            osm.write_text(json.dumps(data), encoding="utf-8")
            subprocess.run(
                [sys.executable, "-m", "scripts.corridors", "--processed", str(output),
                 "--osm", str(osm), "--output", str(review)],
                check=True, capture_output=True, text=True, encoding="utf-8",
            )
            with (review / "match_coverage.csv").open(encoding="utf-8-sig", newline="") as file:
                ref_coverage = next(csv.DictReader(file))
            self.assertEqual(float(ref_coverage["named_pct"]), 0)
            self.assertEqual(float(ref_coverage["identified_pct"]), 100)

            # The highway doubles back alongside the city before it finally heads away.
            shapes_path = output / "route_shapes.geojson"
            shapes = json.loads(shapes_path.read_text(encoding="utf-8"))
            for feature in shapes["features"]:
                if feature["properties"]["route_id"] == "leaving" and feature["properties"]["direction_id"] == "0":
                    feature["geometry"]["coordinates"] = [
                        [35, 31.7], [35, 31.71], [35.003, 31.71], [35.003, 31.7],
                        [35.006, 31.7], [35.006, 31.71], [35.006, 31.9],
                    ]
            shapes_path.write_text(json.dumps(shapes), encoding="utf-8")
            subprocess.run(
                [sys.executable, "-m", "scripts.render_map", "--processed", str(output),
                 "--osm", str(osm), "--families", str(family), "--site", str(site)], check=True,
                capture_output=True, text=True, encoding="utf-8",
            )
            rebuilt = load_map()["data"]
            layout = rebuilt["layout"]
            vertices = [complex(x/4, y/4) for x, y in struct.iter_unpack("<HH", base64.b64decode(layout["vertices"]))]
            outbound = next(line for line in rebuilt["lines"]["60"] if line["dir"] == out["dir"])
            road_length = sum(
                sum(abs(vertices[b]-vertices[a]) for a, b in pairwise(ids))
                for step in outbound["beyond"]["to"]
                for ids, _ in [layout["edges"][abs(step)-1]]
            )
            self.assertGreater(road_length, 3000)

            # The first city stop is visited twice; its GTFS distance selects the second visit.
            loop = [[35, 31.7], [35.006, 31.7], [35.006, 31.706], [35, 31.706], [35, 31.7],
                    [35, 31.705], [35, 31.71], [35.006, 31.71], [35.006, 31.72],
                    [35.012, 31.72], [35.012, 31.9]]
            for feature in shapes["features"]:
                if feature["properties"]["route_id"] == "leaving" and feature["properties"]["direction_id"] == "0":
                    feature["geometry"]["coordinates"] = loop
            shapes_path.write_text(json.dumps(shapes), encoding="utf-8")
            project = Transformer.from_crs(4326, 2039, always_xy=True).transform
            projected = [project(point[0], point[1]) for point in loop]
            start = LineString(projected[:5]).length
            distances = {"s1": start, "s4": start+LineString(projected[4:6]).length,
                         "s2": start+LineString(projected[4:7]).length}
            stops_path = output / "route_stops.csv"
            with stops_path.open(encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)
                fields = reader.fieldnames
                assert fields is not None
                stops = list(reader)
            for stop in stops:
                if stop["trip_id"] == "to-jerusalem" and stop["stop_id"] in distances:
                    stop["shape_dist_traveled"] = str(distances[stop["stop_id"]])
            with stops_path.open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=fields)
                writer.writeheader()
                writer.writerows(stops)
            subprocess.run(
                [sys.executable, "-m", "scripts.render_map", "--processed", str(output),
                 "--osm", str(osm), "--families", str(family), "--site", str(site)], check=True,
                capture_output=True, text=True, encoding="utf-8",
            )
            rebuilt = load_map()["data"]
            layout = rebuilt["layout"]
            vertices = [complex(x/4, y/4) for x, y in struct.iter_unpack("<HH", base64.b64decode(layout["vertices"]))]
            outbound = next(line for line in rebuilt["lines"]["60"] if line["dir"] == out["dir"])
            points = []
            for step in outbound["beyond"]["to"]:
                ids = layout["edges"][abs(step)-1][0]
                points.extend(vertices[i] for i in (ids if step > 0 else reversed(ids)))
            road = LineString([(p.real, p.imag) for p in points])
            east, north = projected[0]
            origin = complex(east-rebuilt["stops"]["s1"]["x"], -north-rebuilt["stops"]["s1"]["y"])
            expected = [complex(east, -north)-origin for east, north in projected[6:]]
            highway = LineString([(p.real, p.imag) for p in expected])
            self.assertLess(max(highway.distance(Point(p)) for p in road.segmentize(20).coords), 40)

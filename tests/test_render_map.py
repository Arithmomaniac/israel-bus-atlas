import unittest

import numpy as np
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely.geometry import LineString

from scripts import render_map
from scripts.cities import CITIES
from scripts.render_map import (
    ITM,
    drawing_order,
    end_together,
    georeference,
    headsign_place,
    leave,
    mesh_point,
    osm_names,
    outward,
    pale_steps,
    road_name,
    stop_lines,
    street_runs,
    termini,
)
from scripts.road_spines import RoadSpines


class StopLineTests(unittest.TestCase):
    def test_a_stop_where_a_line_ends_sits_on_its_end_and_others_on_the_lines_calling(self):
        # Route 1 ends at "big", where routes 2 and 3, from and to beyond the city, call too.
        directions = {("1", "a"): {"stops": ["x", "big"], "start": "x", "end": "big"},
                      ("2", "a"): {"stops": ["y", "mid", "big", "z"], "start": "y", "end": "z", "from": {}, "to": {}},
                      ("3", "a"): {"stops": ["big", "mid"], "start": "big", "end": "mid", "from": {}, "to": {}}}
        walks = {("1", "a"): [(0, 1), (1, 1)], ("2", "a"): [(2, 1), (1, -1), (3, 1)], ("3", "a"): [(1, 1), (2, -1)]}
        self.assertEqual(stop_lines(directions, walks, ["big", "mid", "x"]), [{1}, {1, 2, 3}, {0}])


class PaleStepTests(unittest.TestCase):
    def test_an_express_is_pale_where_it_passes_the_stops_of_the_local_on_its_road(self):
        # Two edges east along one street, 1 km each; the local calls every 200 m, the express only at
        # 0, 200 m, 1 km and 2 km. The local running west passes the same points the other way.
        edges = [[(0, 0), (1000, 0)], [(1000, 0), (2000, 0)]]
        stops = {f"s{k}": (200.*k, 0.) for k in range(11)}
        stops.update({f"w{k}": (200.*k, 0.) for k in range(11)})
        directions = {("1", "east"): {"stops": [f"s{k}" for k in range(11)]},
                      ("2", "west"): {"stops": [f"w{k}" for k in reversed(range(11))]},
                      ("9", "express"): {"stops": ["s0", "s1", "s5", "s10"], "from": {}}}
        walks = {("1", "east"): [(0, 1), (1, 1)], ("2", "west"): [(1, -1), (0, -1)], ("9", "express"): [(0, 1), (1, 1)]}
        serving = {key: {"strict": [True]*len(d["stops"]), "all": [True]*len(d["stops"])}
                   for key, d in directions.items()}
        serving["9", "express"]["strict"][0] = False
        pale = pale_steps(edges, walks, directions, serving, stops, list(directions))
        # It passes three stops of the local running its way, then four; its first stop serves the
        # city only under "all".
        self.assertEqual(pale["9", "express"], {"strict": [[0., 2.]], "all": [[.2, 2.]]})
        self.assertEqual(pale["1", "east"], {"strict": [], "all": []})

    def test_only_stops_other_routes_serve_count_as_passed(self):
        edges = [[(0, 0), (1000, 0)], [(1000, 0), (2000, 0)]]
        stops = {f"s{k}": (200.*k, 0.) for k in range(11)}
        directions = {("1", "east"): {"stops": [f"s{k}" for k in range(11)]},
                      ("9", "express"): {"stops": ["s0", "s1", "s5", "s10"]}}
        walks = {key: [(0, 1), (1, 1)] for key in directions}
        # Route 1 only drops off at s2-s4 under the strict rule, so passing them is not express there.
        local = [k not in (2, 3, 4) for k in range(11)]
        serving = {("1", "east"): {"strict": local, "all": [True]*11},
                   ("9", "express"): {"strict": [True]*4, "all": [True]*4}}
        pale = pale_steps(edges, walks, directions, serving, stops, [("1", "east")])
        self.assertEqual(pale["9", "express"], {"strict": [[1., 2.]], "all": [[.2, 2.]]})

    def test_a_stop_two_routes_serve_counts_once_when_passed_once(self):
        edges = [[(0, 0), (1000, 0)]]
        # Routes 1 and 2 both serve s1 and s2, which 9 passes once each between its own stops.
        stops = {"a": (0., 0.), "b": (1000., 0.), "s1": (380., 5.), "s2": (620., 5.)}
        directions = {("1", "x"): {"stops": ["a", "s1", "s2", "b"]}, ("2", "x"): {"stops": ["a", "s1", "s2", "b"]},
                      ("9", "x"): {"stops": ["a", "b"]}}
        walks = {key: [(0, 1)] for key in directions}
        serving = {key: {"strict": [True]*len(d["stops"]), "all": [True]*len(d["stops"])} for key, d in directions.items()}
        pale = pale_steps(edges, walks, directions, serving, stops, [("1", "x"), ("2", "x")])
        self.assertEqual(pale["9", "x"], {"strict": [], "all": []})

    def test_a_stop_served_on_one_lap_is_passed_on_another(self):
        # Out along a street calling at every stop, back along it in the same direction on a second
        # lap without stopping: the local serves the street both times.
        lap = [(0, 0), (1000, 0)]
        edges = [lap, [(1000, 0), (1000, 300)], [(1000, 300), (0, 300)], [(0, 300), (0, 0)]]
        stops = {f"s{k}": (250.*k, 0.) for k in range(5)}
        stops["end"] = (1000., 0.)
        directions = {("1", "local"): {"stops": [f"s{k}" for k in range(5)]},
                      ("9", "loop"): {"stops": ["s0", "s1", "s2", "s3", "end"]}}
        walks = {("1", "local"): [(0, 1)], ("9", "loop"): [(0, 1), (1, 1), (2, 1), (3, 1), (0, 1)]}
        serving = {key: {"strict": [True]*len(d["stops"]), "all": [True]*len(d["stops"])} for key, d in directions.items()}
        pale = pale_steps(edges, walks, directions, serving, stops, [("1", "local")])
        self.assertTrue(pale["9", "loop"]["strict"] and pale["9", "loop"]["strict"][0][0] >= .75)


class RoadOutTests(unittest.TestCase):
    def test_outbound_and_inbound_roads_snap_in_the_direction_of_travel(self):
        tags = {"name": "Highway", "highway": "primary", "oneway": "yes"}
        spines = RoadSpines([(tags, LineString([(0, -7), (200, -7)])),
                             (tags, LineString([(200, 7), (0, 7)]))])
        for inbound, points in ((False, [(0, -7), (200, -7)]), (True, [(0, 7), (200, 7)])):
            traced = render_map.trace_outward(spines, np.asarray(points, dtype=float), inbound)
            np.testing.assert_array_equal(traced[1:-1, 1], 0)

    def test_a_road_follows_the_highway_past_two_km_before_leaving_the_city(self):
        shape = LineString([(0, 0), (0, 5000), (-3000, 5000)])
        city = cKDTree([(100, y) for y in range(0, 5001, 5)])
        road, cut = leave(outward(shape, 0, True), lambda q: city.query(q)[0], 1000)
        self.assertTrue(cut)
        self.assertGreater(LineString(road).length, 5000)
        np.testing.assert_allclose(road, [(0, 0), (0, 5000), (-900, 5000)], atol=.01)
        back, _ = leave(outward(LineString(list(shape.coords)[::-1]), shape.length, False),
                        lambda q: city.query(q)[0], 1000)
        np.testing.assert_allclose(back, road)

    def test_a_road_out_runs_outwards_from_either_end_of_the_city_section(self):
        shape = LineString([(0, 0), (1000, 0), (1000, 3000)])
        out = outward(shape, 1000, True, 2000)
        self.assertEqual(out[0].tolist(), [1000, 0])
        self.assertAlmostEqual(LineString(out).length, 2000)
        back = outward(shape, 1000, False, 500)
        self.assertEqual((back[0].tolist(), back[-1].tolist()), ([1000, 0], [500, 0]))
        self.assertIsNone(outward(shape, shape.length, True, 2000))

    def test_a_road_out_ends_where_it_is_a_frame_from_the_city(self):
        city = cKDTree([(x, 0) for x in range(0, 1001, 5)])
        distance = lambda q: city.query(q)[0]
        road, short = leave(np.array([(1000, 0), (1000, 400), (1000, 2000)], dtype=float), distance, 1000)
        self.assertTrue(short)
        np.testing.assert_allclose(road[-1], (1000, 1000), atol=.01)
        self.assertFalse(leave(np.array([(1000, 0), (1000, 400)], dtype=float), distance, 1000)[1])

    def test_roads_on_one_road_end_where_the_first_leaves_the_map_but_a_terminus_stops_none(self):
        roads = {"cut": np.array([(0, 0), (900, 0)], dtype=float), "on": np.array([(0, 5), (1500, 5)], dtype=float),
                 "beside": np.array([(0, -8), (901, 2)], dtype=float), "terminus": np.array([(0, -5), (300, -5)], dtype=float),
                 "away": np.array([(0, 0), (0, 900)], dtype=float)}
        cut = {"cut"}
        end_together(roads, cut)
        for key in ("on", "beside"):
            self.assertEqual(roads[key][-1].tolist(), [900, 0])
        self.assertEqual(roads["on"][0].tolist(), [0, 5])
        self.assertEqual(roads["terminus"][-1].tolist(), [300, -5])
        self.assertEqual(roads["away"][-1].tolist(), [0, 900])
        self.assertEqual(cut, {"cut", "on", "beside"})


class NameTests(unittest.TestCase):
    def test_names_are_hebrew_or_english_never_arabic(self):
        self.assertEqual(osm_names({"name": "שדרות נשיאי ישראל", "name:en": "Nesi'ei Israel"}),
                         ("שדרות נשיאי ישראל", "Nesi'ei Israel"))
        self.assertEqual(osm_names({"name": "شارع الشاغور", "name:he": "רחוב השאגור"}), ("רחוב השאגור", ""))
        self.assertEqual(osm_names({"name": "شارع 1", "name:en": "Street 1"}), ("Street 1", ""))
        self.assertEqual(osm_names({"name": "شارع 1"}), ("", ""))
        self.assertEqual(road_name({"name": "شارع 1", "ref": "784"}), ("כביש 784", "Road 784"))
        self.assertIsNone(road_name({"name": "شارع 1"}))

class TerminusTests(unittest.TestCase):
    def test_a_headsign_drops_the_town_only_inside_the_city(self):
        karmiel = CITIES["karmiel"]
        self.assertEqual(headsign_place("כרמיאל_תחנת הרכבת", karmiel), "תחנת הרכבת")
        self.assertEqual(headsign_place("רמת נבון", karmiel), "רמת נבון")
        self.assertEqual(headsign_place("עפולה_תחנה מרכזית", karmiel), "עפולה_תחנה מרכזית")
        self.assertEqual(headsign_place('מפעלי נחם הר טוב_א"ת הרטוב א', CITIES["beit-shemesh"]), 'א"ת הרטוב א')

    def test_ends_named_alike_share_a_terminus_but_neighbours_keep_their_names(self):
        where = {"a": (0, 0), "b": (300, 0), "c": (0, 250), "d": (5000, 0), "e": (0, 350)}
        found = termini([("קנה בושם", "a", "11"), ("קנה בושם", "a", "16"), ("קנה בושם חפציבה", "b", "6"),
                         ("רמת אבי עזרי", "c", "5"), ("קנה בושם", "d", "1"), ("רמת בית שמש ד", "e", "2")], where)
        self.assertEqual(sorted((c["place"], c["stops"][0], sorted(c["routes"])) for c in found), [
            ("קנה בושם", "a", ["11", "16", "6"]), ("קנה בושם", "d", ["1"]),
            ("רמת אבי עזרי", "c", ["5"]), ("רמת בית שמש ד", "e", ["2"])])


class StreetTests(unittest.TestCase):
    def test_each_stretch_of_line_is_named_for_the_road_running_with_it(self):
        import numpy as np
        east = [(14.*k, 0.) for k in range(11)]
        north = [(200., 14.*k) for k in range(6)]
        alone = [(0., 300.), (14., 300.), (28., 300.)]
        raw = np.array(east+north+alone)
        edges = [np.arange(11), np.arange(11, 17), np.arange(17, 20)]
        roads = [({"name": "Main", "name:en": "Main St"}, LineString([(-10, 5), (210, 5)])),
                 # A cross street is not the line's street, even where it is nearer.
                 ({"name": "Cross"}, LineString([(70, -50), (70, 50)])),
                 # Nor is a spur the line runs along for two segments, between stretches of Main.
                 ({"name": "Spur"}, LineString([(56, 0), (80, 0)])),
                 ({"highway": "service"}, LineString([(-10, 1), (210, 1)])),
                 ({"ref": "38;3855"}, LineString([(203, -20), (203, 100)]))]
        names, runs = street_runs(raw, edges, roads)
        named = [[(n, names[i] if i >= 0 else None) for n, i in edge] for edge in runs]
        self.assertEqual(named, [[(10, ["Main", "Main St"])], [(5, ["כביש 38", "Road 38"])], [(2, None)]])


class DrawingOrderTests(unittest.TestCase):
    def test_busier_family_goes_over_and_full_service_over_limited(self):
        directions = {("1", "a"): {"trips": 40, "limited": False}, ("1", "b"): {"trips": 38, "limited": False},
                      ("2", "c"): {"trips": 30, "limited": False}, ("12", "d"): {"trips": 30, "limited": False},
                      ("5", "e"): {"trips": 60, "limited": False}, ("7", "f"): {"trips": 90, "limited": True}}
        family = {"1": 0, "2": 1, "12": 1, "5": 2, "7": 2}
        # Families by trips a day: 0 has 78, 1 has 60, 2 has 150; route 7 is limited, though busier.
        self.assertEqual(drawing_order(directions, family),
                         [("2", "c"), ("12", "d"), ("1", "b"), ("1", "a"), ("7", "f"), ("5", "e")])


class GeoreferenceTests(unittest.TestCase):
    # Harish's centre, and a map origin with ITM's northing inverted, as render_map draws it.
    to_itm = Transformer.from_crs(4326, ITM, always_xy=True).transform
    east, north = to_itm(35.045, 32.46)
    origin = np.floor([east - 3000, -north - 2500])

    def screen(self, lon, lat):
        east, north = self.to_itm(lon, lat)
        return np.array([east - self.origin[0], -north - self.origin[1]])

    def test_the_mesh_finds_a_rider_on_the_map_within_a_metre(self):
        geo = georeference(self.origin, (6000, 5000))
        rng = np.random.default_rng(1)
        for lon, lat in zip(rng.uniform(35.02, 35.07, 40), rng.uniform(32.44, 32.48, 40)):
            self.assertLess(np.hypot(*(mesh_point(geo, lon, lat) - self.screen(lon, lat))), 1)
        np.testing.assert_allclose(mesh_point(geo, 35.045, 32.46), [3000, 2500], atol=1)

    def test_the_boundary_is_in_map_coordinates_and_the_mesh_covers_it(self):
        square = [[35.0, 32.4], [35.1, 32.4], [35.1, 32.5], [35.0, 32.5], [35.0, 32.4]]
        hole = [[35.04, 32.45], [35.05, 32.45], [35.05, 32.46], [35.04, 32.45]]
        geo = georeference(self.origin, (6000, 5000), {"type": "Polygon", "coordinates": [square, hole]})
        self.assertEqual(len(geo["boundary"]), 2)
        np.testing.assert_allclose(geo["boundary"][0][:2], self.screen(35.0, 32.4), atol=.1)
        # North is up: the northern edge has the smaller y.
        self.assertLess(geo["boundary"][0][5], geo["boundary"][0][3])
        self.assertLessEqual(geo["lon"], 35.0 - .02)
        self.assertGreaterEqual(geo["lat"] + geo["step"]*(geo["ny"]-1), 32.5 + .02)


if __name__ == "__main__":
    unittest.main()
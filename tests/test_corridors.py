import unittest
from types import SimpleNamespace

import pandas as pd
from shapely.geometry import LineString

from scripts.cities import CITIES
from scripts.corridors import (
    ITM, RoadSegment, Sample, city_section, classify_routes, compare_stops, consolidate_corridors, families,
    match_shape, road_usage,
)


class RouteClassificationTests(unittest.TestCase):
    def test_a_route_is_local_where_riders_can_board_and_alight_at_three_city_stops(self):
        board, real, alight = ("0", "1"), ("", ""), ("1", "0")
        trips = {
            # The Nesher stop and the Har Tuv industrial area count as Beit Shemesh.
            "whole": [("בית שמש", "", board), ("בית שמש", "", real), ("בית שמש", "", real),
                      ("נחם", "איזור התעשיה נשר", real), ("מפעלי נחם הר טוב", "", alight)],
            "leaving": [("בית שמש", "", board), ("בית שמש", "", real), ("בית שמש", "", ("0", "0")),
                        ("בית שמש", "", real), ("ירושלים", "", alight)],
            "express": [("בית שמש", "", board), ("בית שמש", "", board), ("בית שמש", "", board),
                        ("ירושלים", "", alight)],
        }
        routes = pd.DataFrame([{"rep_trip": trip, "short_name": trip, "trips_day": "20"} for trip in trips])
        stops = pd.DataFrame([
            {"trip_id": trip, "stop_sequence": sequence, "city": city, "stop_name": name,
             "pickup_type": pickup, "drop_off_type": drop_off}
            for trip, calls in trips.items() for sequence, (city, name, (pickup, drop_off)) in enumerate(calls)
        ])
        result = classify_routes(routes, stops).set_index("rep_trip")
        self.assertEqual(result["kind"].to_dict(), {"whole": "urban", "leaving": "urban", "express": "intercity"})
        self.assertEqual(result.loc["whole", "to_city"], "")
        self.assertEqual(result.loc["leaving", ["from_city", "to_city", "section_first", "section_last"]].tolist(),
                         ["", "ירושלים", 0, 3])

    def test_stops_on_a_highway_through_the_city_do_not_make_a_route_local(self):
        real, rail = ("", ""), "ת. רכבת כרמיאל/רציפים"
        trips = {
            # Highway 85 junctions and two stops in town: an intercity route passing by.
            "passing": [("85", ""), ("85", ""), ("85", ""), ("", rail), ("דרור", ""), (None, "")],
            # Junction stops do not stop three in town, the rail station among them, from counting;
            # the line still runs to them.
            "through": [("85", ""), ("", rail), ("החרושת", ""), ("הנפח", ""), ("85", ""), (None, "")],
        }
        routes = pd.DataFrame([{"rep_trip": trip, "short_name": trip, "trips_day": "20"} for trip in trips])
        stops = pd.DataFrame([
            {"trip_id": trip, "stop_sequence": sequence, "city": "כרמיאל" if street is not None else "צפת",
             "street": street or "", "stop_name": name, "pickup_type": real[0], "drop_off_type": real[1]}
            for trip, calls in trips.items() for sequence, (street, name) in enumerate(calls)
        ])
        result = classify_routes(routes, stops, CITIES["karmiel"]).set_index("rep_trip")
        self.assertEqual(result["kind"].to_dict(), {"passing": "intercity", "through": "urban"})
        self.assertEqual(result.loc["through", ["section_first", "section_last"]].tolist(), [0, 4])

    def test_a_limited_run_to_or_from_a_school_is_left_out(self):
        real = ("", "")
        trips = {
            # Once a day from a school, and once a day to one: school runs.
            "from-school": (1, ["בי''ס הדקל/הברושים", "a", "b", "c"]),
            "to-school": (2, ["a", "b", "c", "הגליל/בית ספר מוריה"]),
            # A full-service route ending at a school stop, and a limited one elsewhere, stay.
            "busy": (32, ["a", "b", "c", "בית ספר מאר אליאס"]),
            "quiet": (1, ["a", "b", "c", "d"]),
        }
        routes = pd.DataFrame([{"rep_trip": trip, "short_name": trip, "trips_day": str(n)} for trip, (n, _) in trips.items()])
        stops = pd.DataFrame([
            {"trip_id": trip, "stop_sequence": sequence, "city": "כרמיאל", "stop_name": name,
             "pickup_type": real[0], "drop_off_type": real[1]}
            for trip, (_, names) in trips.items() for sequence, name in enumerate(names)
        ])
        result = classify_routes(routes, stops, CITIES["karmiel"]).set_index("rep_trip")
        self.assertEqual(result["kind"].to_dict(),
                         {"from-school": "school", "to-school": "school", "busy": "urban", "quiet": "urban"})

    def test_a_leaving_route_is_cut_at_its_last_city_stop_even_where_it_doubles_back(self):
        # Out along a street and back along it, then away north; the last city stop is on the way back,
        # nearer the outbound side of the street.
        x, y = [200000, 201000, 201000, 200000, 200000], [700000, 700000, 700020, 700020, 702020]
        shape = list(zip(*ITM.transform(x, y, direction="INVERSE")))
        calls = [((200000, 700000), 0), ((201000, 700010), 1010), ((200200, 700005), 1820), ((200000, 702000), 4000)]
        lon, lat = ITM.transform(*zip(*(point for point, _ in calls)), direction="INVERSE")
        trip_stops = pd.DataFrame({"stop_sequence": ["1", "2", "3", "4"], "stop_lon": lon, "stop_lat": lat,
                                   "shape_dist_traveled": [str(along) for _, along in calls]})
        row = SimpleNamespace(from_city="", to_city="ירושלים", section_first=1, section_last=3)
        section = LineString(zip(*ITM.transform(*zip(*city_section(shape, trip_stops, row)))))
        self.assertAlmostEqual(section.length, 1820, delta=1)


class MatchingTests(unittest.TestCase):
    def test_matches_parallel_road_not_cross_street_and_reports_unmatched(self):
        roads = [
            RoadSegment("along", LineString([(0, 0), (100, 0)]), "Main", "Main"),
            RoadSegment("cross", LineString([(50, -30), (50, 30)]), "Cross", "Cross"),
        ]
        points = LineString([(0, 2), (100, 2), (160, 2)])
        samples = match_shape(points, roads, interval=10, max_distance=15)
        self.assertEqual(samples[4].road_id, "along")
        self.assertIsNone(samples[-1].road_id)
        self.assertEqual(sum(s.length for s in samples), points.length)

    def test_usage_tracks_both_directions_on_same_road(self):
        road = RoadSegment("1", LineString([(0, 0), (100, 0)]), "Main", "Main")
        forward = match_shape(LineString([(0, 1), (100, 1)]), [road])
        backward = match_shape(LineString([(100, 1), (0, 1)]), [road])
        result = road_usage([("12", "0", forward), ("14", "1", backward)])
        self.assertEqual(result["1"]["forward"], {"12"})
        self.assertEqual(result["1"]["backward"], {"14"})

    def test_corridor_graph_merges_consistent_segments_but_preserves_junctions(self):
        roads = {
            "a": RoadSegment("a", LineString([(0, 0), (10, 0)]), "Main", "Main"),
            "b": RoadSegment("b", LineString([(20, 0), (10, 0)]), "Main", "Main"),
            "c": RoadSegment("c", LineString([(20, 0), (30, 0)]), "Main", "Main"),
            "d": RoadSegment("d", LineString([(20, 0), (20, 10)]), "Side", "Side"),
        }
        usage = {
            "a": {"forward": {"1"}, "backward": {"2"}},
            "b": {"forward": {"2"}, "backward": {"1"}},
            "c": {"forward": {"1"}, "backward": {"2"}},
            "d": {"forward": {"3"}, "backward": set()},
        }
        corridors = consolidate_corridors(roads, usage)
        self.assertEqual({frozenset(c["road_ids"]) for c in corridors},
                         {frozenset(("a", "b")), frozenset(("c",)), frozenset(("d",))})
        merged = next(c for c in corridors if len(c["road_ids"]) == 2)
        self.assertEqual(set(merged["forward"]) | set(merged["backward"]), {"1", "2"})
        self.assertNotEqual(merged["forward"], merged["backward"])

    def test_corridor_graph_preserves_route_set_changes_and_closed_loops(self):
        roads = {
            "a": RoadSegment("a", LineString([(0, 0), (10, 0)]), "Loop", "Loop"),
            "b": RoadSegment("b", LineString([(10, 0), (10, 10)]), "Loop", "Loop"),
            "c": RoadSegment("c", LineString([(10, 10), (0, 0)]), "Loop", "Loop"),
        }
        usage = {key: {"forward": {"1"}, "backward": set()} for key in roads}
        corridors = consolidate_corridors(roads, usage)
        self.assertEqual(len(corridors), 1)
        self.assertEqual(corridors[0]["geometry"].coords[0], corridors[0]["geometry"].coords[-1])
        usage["b"]["forward"].add("2")
        corridors = consolidate_corridors(roads, usage)
        self.assertEqual({frozenset(c["road_ids"]) for c in corridors},
                         {frozenset(("a", "c")), frozenset(("b",))})

    def test_matching_does_not_jump_to_a_disconnected_parallel_road(self):
        roads = [
            RoadSegment("first", LineString([(0, 0), (100, 0)]), "First", "First"),
            RoadSegment("second", LineString([(0, 4), (100, 4)]), "Second", "Second"),
        ]
        shape = LineString([(0, 1), (70, 1), (100, 3)])
        samples = match_shape(shape, roads, interval=10, max_distance=10)
        self.assertEqual({sample.road_id for sample in samples}, {"first"})

    def test_long_connected_detour_is_not_reported_as_disconnected(self):
        first = RoadSegment("first", LineString([(0, 0), (200, 0)]), "First", "First")
        second = RoadSegment("second", LineString([(0, 5), (200, 5)]), "Second", "Second")
        connector = RoadSegment("connector", LineString([(200, 0), (350, 0), (350, 5), (200, 5)]), "", "")
        shape = LineString([(0, 0), (0, 5)])
        connected = match_shape(shape, [first, second, connector], interval=2.5, max_distance=2)
        disconnected = match_shape(shape, [first, second], interval=2.5, max_distance=2)
        self.assertTrue(connected[-1].unresolved)
        self.assertFalse(connected[-1].disconnected)
        self.assertTrue(disconnected[-1].disconnected)

    def test_families_prefer_routes_sharing_most_of_their_paths(self):
        roads = {
            key: RoadSegment(key, LineString([(0, 0), (length, 0)]), key, key)
            for key, length in (("shared", 80), ("other", 20), ("branch", 80))
        }
        def samples(*keys):
            return [Sample(0, 1, key, 1, 0) for key in keys]

        matched = [
            ("1", "0", samples("shared", "other")),
            ("2", "0", samples("shared", "other")),
            ("3", "0", samples("other", "branch")),
        ]
        self.assertIn({"1", "2"}, families(matched, roads, limit=2))

    def test_stop_alignment_respects_order_on_overlapping_loop(self):
        shape = LineString([(0, 0), (100, 0), (100, 2), (0, 2)])
        road = RoadSegment("r", LineString([(0, 0), (100, 0)]), "Main", "Main")
        samples = [Sample(i, min(15, shape.length - i), "r", 1, 0)
                   for i in range(0, int(shape.length), 15)]
        stops = pd.DataFrame([
            {"stop_id": str(i), "stop_sequence": i, "stop_lon": x, "stop_lat": y,
             "stop_name": str(i), "stop_name_en": "", "street": ""}
            for i, (x, y) in enumerate([(1, 1.1), (99, 0), (0, 2)])
        ])
        route = SimpleNamespace(short_name="1", route_id="r", direction_id="0")
        checks = compare_stops(shape, samples, {"r": road}, route, stops, lambda x, y: (x, y))
        self.assertEqual([row["status"] for row in checks], ["candidate"] * 3)
        self.assertEqual([row["shape_offset_m"] for row in checks], [1, 99, 202])

    def test_stop_alignment_reports_off_shape_stop_without_losing_later_stops(self):
        shape = LineString([(0, 0), (100, 0)])
        road = RoadSegment("r", shape, "Main", "Main")
        samples = [Sample(i, min(15, shape.length - i), "r", 1, 0)
                   for i in range(0, int(shape.length), 15)]
        stops = pd.DataFrame([
            {"stop_id": str(i), "stop_sequence": i, "stop_lon": x, "stop_lat": y,
             "stop_name": str(i), "stop_name_en": "", "street": ""}
            for i, (x, y) in enumerate([(0, 0), (50, 80), (100, 0)])
        ])
        route = SimpleNamespace(short_name="1", route_id="r", direction_id="0")
        checks = compare_stops(shape, samples, {"r": road}, route, stops, lambda x, y: (x, y))
        self.assertEqual([row["status"] for row in checks],
                         ["candidate", "off_shape_or_out_of_order", "candidate"])
        self.assertEqual(checks[1]["distance_to_shape_m"], 80)


if __name__ == "__main__":
    unittest.main()

import dataclasses
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from shapely.geometry import LineString, box

from scripts.cities import CITIES
from scripts.corridors import (
    ITM, RoadSegment, Sample, city_section, classify_routes, compare_stops, consolidate_corridors, edge_stops, families,
    match_shape, pale_spans, road_usage, serving_stops,
)


# City limits for tests: a 4 km square, and a stop's position (``stop_lon``, ``stop_lat``) this many metres
# inside its western edge, or outside where negative.
LIMITS = box(200000, 700000, 204000, 704000)


def limits():
    return patch("scripts.corridors.city_limits", return_value=LIMITS)


def at_depth(depth):
    lon, lat = ITM.transform(200000+depth, 702000, direction="INVERSE")
    return {"stop_lon": str(lon), "stop_lat": str(lat)}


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
        self.assertEqual(result["kind"].to_dict(), {"whole": "urban", "leaving": "urban", "express": "sparse"})
        self.assertEqual(result.loc["whole", "to_city"], "")
        self.assertEqual(result.loc["leaving", ["from_city", "to_city", "section_first", "section_last"]].tolist(),
                         ["", "ירושלים", 0, 3])

    def test_junctions_on_a_highway_at_the_citys_edge_do_not_make_a_route_local(self):
        real, rail = ("", ""), "ת. רכבת כרמיאל/רציפים"
        # Within the edge of the city's limits: junctions on its highway, and a town street that still counts.
        junction, by_town = ("85", "", 15), ("דרור", "", 15)
        trips = {
            # Highway junctions and two stops in town: a route passing by.
            "passing": [junction, junction, junction, ("", rail, 900), ("דרור", "", 900), None],
            # Junctions do not stop three in town from counting, the rail station with no street and a
            # numbered road deep in town among them; the line still runs to them.
            "through": [junction, ("", rail, 900), ("784", "", 900), by_town, junction, None],
        }
        routes = pd.DataFrame([{"rep_trip": trip, "short_name": trip, "trips_day": "20"} for trip in trips])
        stops = pd.DataFrame([
            {"trip_id": trip, "stop_sequence": sequence, "city": "כרמיאל" if call else "צפת",
             "street": call[0] if call else "", "stop_name": call[1] if call else "", "pickup_type": real[0],
             "drop_off_type": real[1], **at_depth(call[2] if call else -500)}
            for trip, calls in trips.items() for sequence, call in enumerate(calls)
        ])
        with limits():
            result = classify_routes(routes, stops, CITIES["karmiel"]).set_index("rep_trip")
        self.assertEqual(result["kind"].to_dict(), {"passing": "sparse", "through": "urban"})
        self.assertEqual(result.loc["through", ["section_first", "section_last"]].tolist(), [0, 4])

    def test_a_route_on_the_same_roads_both_ways_serves_the_city_only_if_both_directions_do(self):
        # Route 1 runs along one street both ways, serving it outbound and only dropping off inbound;
        # route 2 does the same but comes back by a street 500 m away.
        both, alight = ("", ""), ("1", "0")
        street, other = [(x, 2000) for x in range(1000, 3001, 500)], [(x, 2500) for x in range(3000, 999, -500)]
        trips = {("1", "0"): (street, both), ("1", "1"): (street[::-1], alight),
                 ("2", "0"): (street, both), ("2", "1"): (other, alight)}
        routes = pd.DataFrame([{"rep_trip": f"{n}-{d}", "short_name": n, "route_id": n+d, "direction_id": d,
                                "trips_day": "20"} for n, d in trips])
        stops = pd.DataFrame([
            {"trip_id": f"{n}-{d}", "stop_sequence": k, "city": "כרמיאל", "stop_name": "", "pickup_type": kind[0],
             "drop_off_type": kind[1], **dict(zip(("stop_lon", "stop_lat"), map(str, ITM.transform(200000+x, 700000+y, direction="INVERSE"))))}
            for (n, d), (points, kind) in trips.items() for k, (x, y) in enumerate(points)])
        shapes = {(n+d, d): list(zip(*ITM.transform(*zip(*[(200000+x, 700000+y) for x, y in points]), direction="INVERSE")))
                  for (n, d), (points, _) in trips.items()}
        with limits():
            result = classify_routes(routes, stops, CITIES["karmiel"], shapes).set_index("rep_trip")
        self.assertEqual(result["kind"].to_dict(), {"1-0": "sparse", "1-1": "sparse", "2-0": "urban", "2-1": "sparse"})

    def test_a_service_is_paired_with_its_own_return_not_another_operators_with_its_number(self):
        both, alight = ("", ""), ("1", "0")
        street = [(x, 2000) for x in range(1000, 3001, 500)]
        # Two operators' route 1 on one street: A's serves it, B's only drops off.
        trips = {("A", "0"): (street, both), ("B", "1"): (street[::-1], alight)}
        routes = pd.DataFrame([{"rep_trip": a, "short_name": "1", "route_id": a+d, "direction_id": d, "agency": a,
                                "route_desc": f"{a}1-{d}-#", "trips_day": "20"} for a, d in trips])
        stops = pd.DataFrame([
            {"trip_id": a, "stop_sequence": k, "city": "כרמיאל", "stop_name": "", "pickup_type": kind[0],
             "drop_off_type": kind[1], **dict(zip(("stop_lon", "stop_lat"), map(str, ITM.transform(200000+x, 700000+y, direction="INVERSE"))))}
            for (a, d), (points, kind) in trips.items() for k, (x, y) in enumerate(points)])
        shapes = {(a+d, d): list(zip(*ITM.transform(*zip(*[(200000+x, 700000+y) for x, y in points]), direction="INVERSE")))
                  for (a, d), (points, _) in trips.items()}
        with limits():
            result = classify_routes(routes, stops, CITIES["karmiel"], shapes).set_index("rep_trip")
        self.assertEqual(result["kind"].to_dict(), {"A": "urban", "B": "sparse"})
        # The same holds for two branches of one operator's line.
        routes["agency"], routes["route_desc"] = "X", ["11-1-0", "11-2-1"]
        with limits():
            result = classify_routes(routes, stops, CITIES["karmiel"], shapes).set_index("rep_trip")
        self.assertEqual(result["kind"].to_dict(), {"A": "urban", "B": "sparse"})

    def test_only_a_road_or_streetless_stop_near_or_beyond_the_limits_is_an_edge_junction(self):
        stops = pd.DataFrame([
            {"street": street, "city": city, "stop_name": name, **at_depth(depth)}
            for street, city, name, depth in [
                ("38", "בית שמש", "", 30), ("", "בית שמש", "", -200), ("38", "בית שמש", "", 400),
                # A town street at the limits, and stops the city adds that lie beyond them.
                ("שדרות הרב הרצוג", "בית שמש", "", -5), ("38", "מפעלי נחם הר טוב", "", -100),
                ("3856", "נחם", "איזור התעשיה נשר", 15)]])
        with limits():
            self.assertEqual(edge_stops(stops, CITIES["beit-shemesh"]).tolist(), [True, True, False, False, False, False])

    def test_a_city_with_a_boundary_relation_needs_its_boundary_file(self):
        stops = pd.DataFrame([{"street": "38", "city": "חריש", "stop_name": "", **at_depth(10)}])
        with self.assertRaises(FileNotFoundError):
            edge_stops(stops, dataclasses.replace(CITIES["harish"], slug="nowhere"))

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


class PaleStretchTests(unittest.TestCase):
    def test_stops_serve_the_city_by_the_rule_chosen(self):
        board, real, alight, neither = ("0", "1"), ("", ""), ("1", "0"), ("1", "1")
        # The second stop is a highway junction at the city's edge.
        calls = [("כרמיאל", "", 900, board), ("כרמיאל", "85", 15, real), ("כרמיאל", "", 900, alight),
                 ("כרמיאל", "", 900, neither), ("כרמיאל", "", 900, real), ("צפת", "", -500, real),
                 ("כרמיאל", "", 900, alight)]
        trip = pd.DataFrame([{"city": city, "street": street, "stop_name": "", "pickup_type": p, "drop_off_type": d,
                              **at_depth(depth)} for city, street, depth, (p, d) in calls])
        with limits():
            rules = serving_stops(trip, CITIES["karmiel"])
        # The first stop needs only boarding and the last only alighting; the highway counts only for "all".
        self.assertEqual(rules["strict"].tolist(), [True, False, False, False, True, False, True])
        self.assertEqual(rules["all"].tolist(), [True, True, True, False, True, False, True])

    def test_a_line_is_pale_beyond_its_serving_stops_and_where_it_skips_stops(self):
        along = [0, 100, 200, 1200, 1300, 1500]
        serving = [False, True, True, True, True, False]
        # Three stops passed between 200 and 1200, and one between 1300 and 1500.
        skipped = [400, 600, 800, 1400]
        self.assertEqual(pale_spans(along, serving, skipped), [[0, 100], [200, 1200], [1300, 1500]])
        self.assertEqual(pale_spans(along, serving, skipped[:2]), [[0, 100], [1300, 1500]])
        # A skipped stop beside one it calls at is the same stop's other platform.
        self.assertEqual(pale_spans(along, serving, [210, 600, 800]), [[0, 100], [1300, 1500]])
        self.assertEqual(pale_spans(along, [True]+[False]*5, [], 1600), [[0, 1600]])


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

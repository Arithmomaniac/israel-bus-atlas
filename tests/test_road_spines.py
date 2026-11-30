import unittest

import numpy as np
from shapely import LineString

from scripts.road_spines import RoadSpines


class RoadSpineTests(unittest.TestCase):
    def test_opposite_divided_ways_share_one_spine_but_a_branch_keeps_its_turn(self):
        tags = {"name": "Main", "highway": "primary", "oneway": "yes"}
        roads = RoadSpines([
            (tags, LineString([(0, -7), (100, -7)])),
            (tags, LineString([(100, -7), (200, -7)])),
            (tags, LineString([(200, 7), (0, 7)])),
            ({"name": "Side", "highway": "residential"}, LineString([(100, -7), (100, -90)])),
        ])
        self.assertEqual(len(roads.strokes), 2)
        out = roads.trace([(0, -7), (200, -7)])
        back = roads.trace([(200, 7), (101, 7), (0, 7)])
        np.testing.assert_array_equal(out[1:-1], back[-2:0:-1])
        self.assertTrue(np.all(out[1:-1, 1] == 0))
        branch = roads.trace([(0, -7), (100, -7), (100, -90)])
        np.testing.assert_array_equal(branch[-1], [100, -90])
        self.assertTrue(np.any(np.all(branch == [100, 0], axis=1)))

    def test_nearby_streets_same_direction_and_separate_levels_stay_separate(self):
        tags = {"highway": "primary", "name": "Main", "oneway": "yes"}
        lines = [(tags, [(0, 0), (200, 0)]), (tags, [(0, 20), (200, 20)]),
                 ({**tags, "name": "Side"}, [(200, 10), (0, 10)]),
                 ({**tags, "layer": "1"}, [(200, -8), (0, -8)])]
        roads = RoadSpines([(t, LineString(p)) for t, p in lines])
        self.assertEqual(len(roads.strokes), len(lines))
        for _, p in lines:
            self.assertTrue(np.all(roads.trace(p)[:, 1] == p[0][1]))

    def test_small_roundabout_is_a_shared_junction_not_a_missing_through_road(self):
        tags = {"highway": "tertiary"}
        ring = [(0, -10), (10, 0), (0, 10), (-10, 0), (0, -10)]
        roads = RoadSpines([(tags, LineString([(-80, 0), ring[3]])),
                            ({**tags, "junction": "roundabout"}, LineString(ring)),
                            (tags, LineString([ring[1], (80, 0)]))])
        out = roads.trace([(-80, 0), ring[3], ring[0], ring[1], (80, 0)])
        back = roads.trace([(80, 0), ring[1], ring[2], ring[3], (-80, 0)])
        np.testing.assert_array_equal(out, back[::-1])
        self.assertTrue(np.all(out[:, 1] == 0))
        self.assertEqual([list(spine.coords) for _, spine in roads.strokes if not spine.is_empty][0][-1], (0, 0))

    def test_one_way_record_can_contain_a_loop_or_an_out_and_back(self):
        tags = {"highway": "residential"}
        spur = [(0, 0), (90, 0), (15, 0)]
        loop = [(0, 100), (90, 100), (90, 190), (0, 190), (0, 100)]
        roads = RoadSpines([(tags, LineString(spur[:2])), (tags, LineString(loop))])
        self.assertEqual(roads.trace(spur)[:, 0].max(), 90)
        traced = LineString(roads.trace(loop))
        self.assertAlmostEqual(traced.length, LineString(loop).length)

    def test_trip_cutting_across_a_roundabout_uses_the_junction_but_an_overpass_does_not(self):
        tags = {"highway": "tertiary"}
        ring = [(-24, 0), (-17, -17), (0, -24), (17, -17), (24, 0), (17, 17), (0, 24), (-17, 17), (-24, 0)]
        start, end = (-100, 0), (100, 0)
        bridge = [(-50, 5), (50, 5)]
        roads = RoadSpines([(tags, LineString([start, ring[0]])),
                            ({**tags, "junction": "roundabout"}, LineString(ring)),
                            (tags, LineString([ring[4], end])),
                            ({**tags, "bridge": "yes", "layer": "1"}, LineString(bridge))])
        trace = roads.trace([start, ring[0], ring[1], (0, -5), ring[3], ring[4], end])
        self.assertTrue(np.all(trace[:, 1] == start[1]))
        self.assertTrue(np.all(roads.trace(bridge)[:, 1] == bridge[0][1]))

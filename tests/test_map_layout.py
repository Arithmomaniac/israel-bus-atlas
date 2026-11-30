import unittest

import numpy as np

from scripts.map_layout import line_graph, merge_close_junctions


class MapLayoutTests(unittest.TestCase):
    def test_both_directions_of_a_route_share_one_edge_and_lane(self):
        trunk = [(0, 0), (100, 0), (100, 100), (0, 100)]
        paths = {("1", "out"): trunk, ("2", "out"): trunk, ("1", "back"): trunk[::-1]}
        edges, trips = line_graph(paths, {"1": 0, "2": 1})
        self.assertEqual(len(edges), 1)
        (e, out), = trips["1", "out"]
        self.assertEqual(trips["1", "back"], [(e, -out)])
        self.assertEqual(trips["2", "out"], [(e, out)])

    def test_lines_through_a_junction_take_the_side_of_their_turn(self):
        # Straight, left-turning and right-turning lines meet at a T. No single
        # left/right side per street avoids a crossing; per-edge order can.
        west, middle, east, south = (0, 0), (100, 0), (200, 0), (100, 100)
        paths = {("A", "t"): [west, middle, east], ("B", "t"): [west, middle, south],
                 ("C", "t"): [south, middle, east]}
        ranks = {"A": 0, "B": 1, "C": 2}
        edges, trips = line_graph(paths, ranks)
        def side(key, i):
            verts, order = edges[trips[key][i][0]]
            (x0, y0), (x1, y1) = verts[:2]
            normal = np.array([y0-y1, x1-x0])/np.hypot(x1-x0, y1-y0)
            return normal*(order.index(ranks[key[0]])-(len(order)-1)/2)
        self.assertGreater(side(("B", "t"), 0)[1], side(("A", "t"), 0)[1])
        self.assertGreater(side(("C", "t"), 1)[1], side(("A", "t"), 1)[1])
        self.assertLess(side(("B", "t"), 1)[0], side(("C", "t"), 0)[0])

    def test_lines_leaving_the_city_take_the_side_of_their_way_on(self):
        # Both lines end together; A goes on south and B north, so A's lane is the southern one.
        trunk = [(0, 0), (100, 0), (200, 0)]
        paths = {("A", "t"): trunk, ("B", "t"): trunk}
        exits = {("A", "t"): (None, ("South", 90.)), ("B", "t"): (None, ("North", -90.))}
        edges, _ = line_graph(paths, {"A": 0, "B": 1}, exits=exits)
        (verts, order), = edges
        (x0, y0), (x1, y1) = verts[:2]
        south = np.sign(x1-x0)*(order.index(0)-order.index(1))
        self.assertGreater(south, 0)

    def test_a_terminus_inside_a_shared_street_ends_an_edge(self):
        road = [(0, 0), (50, 0), (100, 0), (150, 0)]
        edges, trips = line_graph({("1", "a"): road, ("1", "b"): road[2::-1]}, {"1": 0})
        self.assertEqual(len(trips["1", "a"]), 2)
        self.assertEqual(trips["1", "b"], [(trips["1", "a"][0][0], -trips["1", "a"][0][1])])

    def test_near_duplicate_paths_between_two_junctions_share_one_edge(self):
        paths = {("A", "t"): [(0, 0), (100, 0), (200, 0)], ("B", "t"): [(0, 0), (100, 2), (200, 0)]}
        edges, trips = line_graph(paths, {"A": 0, "B": 1}, reach=30)
        self.assertEqual(len(edges), 1)
        self.assertEqual(sorted(edges[0][1]), [0, 1])

    def test_merging_junctions_keeps_a_street_of_short_edges(self):
        street = [(x, 0) for x in range(0, 301, 20)]
        paths = {("A", "t"): street, **{(f"B{x}", "t"): [(x, 0), (x, 100)] for x in range(20, 300, 20)}}
        merged = merge_close_junctions(paths, {k[0]: 0 for k in paths}, 30)
        x = np.asarray(merged["A", "t"])[:, 0]
        self.assertGreater(np.ptp(x), 250)
        self.assertLess(len(merged["A", "t"]), len(street))

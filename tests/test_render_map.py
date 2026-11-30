import unittest

from shapely.geometry import LineString

from scripts.render_map import continuation


class ExitTests(unittest.TestCase):
    def test_an_exit_points_where_the_route_ends_not_where_it_first_turns(self):
        # East out of the city for 300 m, then 3 km south (down the map) to its terminus.
        shape = LineString([(0, 0), (500, 0), (800, 0), (800, 3000)])
        heading, turn = continuation(shape, 500, True)
        self.assertAlmostEqual(heading, 84.3, delta=.1)
        self.assertAlmostEqual(turn, 84.3, delta=.1)
        # Leaving backwards from the corner, the route heads north and its start lies west: a left turn.
        heading, turn = continuation(shape, 800, False)
        self.assertAlmostEqual(abs(heading), 180, delta=.1)
        self.assertAlmostEqual(turn, -90, delta=.1)
        self.assertIsNone(continuation(shape, shape.length, True))


if __name__ == "__main__":
    unittest.main()

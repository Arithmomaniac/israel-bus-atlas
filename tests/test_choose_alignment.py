import unittest

import numpy as np

from scripts.choose_alignment import bends, choose, distortion, segments, turn


def street(degrees, length=2000., start=(0., 0.)):
    """A straight street ``degrees`` anticlockwise of east on screen (y down)."""
    t = np.radians(degrees)
    s = np.arange(0, length+1, 10.)
    return np.column_stack((start[0]+s*np.cos(t), start[1]-s*np.sin(t)))


def network(*degrees):
    X = np.vstack([street(d, start=(5000.*i, 0.)) for i, d in enumerate(degrees)])
    ids, n = [], 0
    for _ in degrees:
        ids.append(list(range(n, n+201)))
        n += 201
    return [[i, [0]] for i in ids], X


class ChooseAlignmentTests(unittest.TestCase):
    def test_finds_the_turn_that_stands_a_tilted_city_level(self):
        edges, X = network(-20., -20., 70.)
        angle, best, plain, axis = choose(*segments(edges, X))
        self.assertEqual(angle, 20.)
        self.assertLess(best, .1)
        self.assertGreater(plain, 15)

    def test_takes_the_upright_fit_only_within_the_limit(self):
        # Lines 25° clockwise of east fit the grid turned 25° anticlockwise, standing level, or 20°
        # clockwise, on the diagonal. Manhattan's tilt allows the first; a tighter limit, the second.
        edges, X = network(-25., -25.)
        self.assertEqual(choose(*segments(edges, X))[0], 25.)
        self.assertEqual(choose(*segments(edges, X), limit=22.5)[0], -20.)

    def test_counts_a_staircase_as_bends(self):
        stairs = np.cumsum(np.array([[100., 0.] if i % 2 else [0., 100.] for i in range(10)]), axis=0)
        edges = [[list(range(10)), [0]]]
        self.assertAlmostEqual(bends(edges, stairs), 1000*8/900)
        self.assertEqual(bends(edges, np.column_stack((np.arange(10)*100., np.zeros(10)))), 0)

    def test_distortion_ignores_a_turn_but_not_a_shear(self):
        base = np.array([[0., 0.], [1000., 0.], [1000., 800.], [0., 800.], [500., 400.]])
        self.assertAlmostEqual(distortion(2*turn(base, 25.)+[300, -50], base), 0, places=9)
        self.assertGreater(distortion(base@np.array([[1., .3], [0., 1.]]), base), .05)


if __name__ == "__main__":
    unittest.main()

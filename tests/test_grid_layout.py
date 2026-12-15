import os
import subprocess
import sys
import unittest
from itertools import pairwise, permutations
from pathlib import Path
from unittest.mock import patch

import networkx as nx
import numpy as np
from scipy.spatial import Delaunay

from scripts.grid_layout import (
    SPACING,
    Grid,
    Router,
    _open_crossings,
    faces,
    minimum_cycle_basis,
    octilinear,
    octilinear_share,
    shoelace,
)
from scripts.map_layout import line_graph
from scripts.network_layout import Network


def diagram(paths):
    edges, _ = line_graph(paths, {k[0]: 0 for k in paths})
    net = Network(edges)
    X, failed = octilinear(net, net.raw)
    return net, X, failed


def corridor(amplitude, wavelength=1000., length=5000.):
    """A winding trunk route with a branch route leaving it at every bend, alternately north and south."""
    x = np.arange(0, length+1, 20.)
    road = np.column_stack((x, amplitude*np.sin(2*np.pi*x/wavelength)))
    paths = {("T", "t"): [tuple(p) for p in road]}
    for k, at in enumerate(np.arange(wavelength/4, length-wavelength/2, wavelength/2)):
        i = int(np.searchsorted(x, at))
        leg = road[i]+np.column_stack((np.zeros(31), np.sign(road[i, 1])*np.arange(0, 601, 20.)))
        paths[(f"B{k}", "t")] = [tuple(p) for p in np.vstack((road[:i+1], leg[1:]))]
    return paths


class GridLayoutTests(unittest.TestCase):
    def test_route_handles_an_empty_start_candidate_mask(self):
        router = Router(Grid((0, 0), (100, 100), spacing=10))
        router.candidates = lambda junction, point, relax=False: (
            (np.array([], dtype=int), np.zeros(0)) if junction == 0 else
            (np.array([0]), np.zeros(1)))
        self.assertIsNone(router.route(0, 1, np.array([[0., 0.], [10., 10.]]), (0, 0), (10, 10)))

    def test_does_not_retry_failed_jobs_without_detours_or_open_crossings(self):
        net = Network([([(0., 0.), (1000., 0.)], ["A"]),
                       ([(0., 100.), (1000., 100.)], ["B"])])
        with patch.object(Router, "route", return_value=None) as route:
            _, failed = octilinear(net, net.raw)
        self.assertEqual(failed, 2)
        self.assertEqual(route.call_count, 8)

    def test_does_not_retry_crossings_between_edges_without_routing_jobs(self):
        net = Network([([(0., 0.), (1000., 1000.)], ["A"]),
                       ([(0., 1000.), (1000., 0.)], ["B"])])
        points = net.raw + 10

        def route(_net, _base, _trips, _priority, state):
            state.update(order=[], jobs=[])
            return points, 0

        with (patch("scripts.grid_layout._octilinear_once", side_effect=route) as rounds,
              patch("scripts.grid_layout._detoured_jobs", return_value={}),
              patch("scripts.grid_layout._open_crossings", return_value={(0, 1)})):
            result, failed = octilinear(net, net.raw)

        self.assertEqual(rounds.call_count, 1)
        self.assertEqual(failed, 0)
        np.testing.assert_array_equal(result, points)

    def test_prefers_a_feasible_round_over_a_cheaper_round_with_failed_edges(self):
        net = Network([([(0., 0.), (1000., 100.)], ["A"])])
        feasible, failed_points = net.raw + 10, net.raw + 20

        def route(_net, _base, _trips, priority, state):
            state.update(order=[0], jobs=[])
            return (failed_points, 1) if priority else (feasible, 0)

        with (patch("scripts.grid_layout._octilinear_once", side_effect=route) as rounds,
              patch("scripts.grid_layout._detoured_jobs", side_effect=[{0: 3000.}, {}]),
              patch("scripts.grid_layout._open_crossings", return_value=set())):
            points, failed = octilinear(net, net.raw, strict=True)

        self.assertEqual(rounds.call_count, 2)
        self.assertEqual(failed, 0)
        np.testing.assert_array_equal(points, feasible)

    def test_only_crossings_away_from_junctions_are_retry_targets(self):
        open_net = Network([([(-500., 0.), (500., 0.)], ["A"]),
                            ([(0., -500.), (0., 500.)], ["B"])])
        knot_net = Network([([(0., 0.), (1000., 0.)], ["A"]),
                            ([(50., -500.), (50., 500.)], ["B"])])
        self.assertEqual(_open_crossings(open_net, open_net.raw, set()), {(0, 1)})
        self.assertEqual(_open_crossings(knot_net, knot_net.raw, set()), set())

    def test_branches_run_octilinear_and_apart(self):
        x = np.arange(0, 3001, 20.)
        trunk = np.column_stack((x, 25*np.sin(x/300)))
        fork = int(np.searchsorted(x, 1500))
        north = trunk[fork]+np.column_stack((np.arange(0, 1201, 20.), .7*np.arange(0, 1201, 20.)))
        south = trunk[fork]+np.column_stack((.2*np.arange(0, 1201, 20.), -np.arange(0, 1201, 20.)))
        net, X, failed = diagram({("A", "t"): [tuple(p) for p in trunk],
                                  ("B", "t"): [tuple(p) for p in np.vstack((trunk[:fork+1], north[1:]))],
                                  ("C", "t"): [tuple(p) for p in np.vstack((trunk[:fork+1], south[1:]))]})
        self.assertEqual(failed, 0)
        self.assertGreater(octilinear_share(net, X), .99)
        junctions = X[np.unique([ids[k] for ids in net.edges for k in (0, -1)])]
        for e, f in ((e, f) for e in range(len(net.edges)) for f in range(e)):
            P, Q = (X[ids][np.linalg.norm(X[ids][:, None]-junctions[None], axis=2).min(axis=1) > SPACING]
                    for ids in (net.edges[e], net.edges[f]))
            if len(P) and len(Q):
                self.assertGreater(np.linalg.norm(P[:, None]-Q[None], axis=2).min(), .4*SPACING)

    def test_a_winding_street_does_not_staircase_its_junctions(self):
        net, X, failed = diagram(corridor(60.))
        ends = np.r_[[ids[0] for ids in net.edges], [ids[-1] for ids in net.edges]]
        junctions = np.flatnonzero(np.bincount(ends, minlength=net.nodes) >= 3)
        self.assertEqual(failed, 0)
        self.assertLessEqual(np.ptp(X[junctions, 1]), SPACING)

    def test_a_detour_between_nearby_junctions_is_not_cut_short(self):
        # Route B leaves route A's street for a 1.5 km excursion and rejoins it 300 m further on.
        x = np.arange(0, 3001, 20.)
        trunk = np.column_stack((x, np.zeros_like(x)))
        up, down = np.arange(0, 1501, 20.), np.arange(1500, -1, -20.)
        detour = np.vstack((np.column_stack((np.full_like(up, 1400), up)),
                            np.column_stack((np.arange(1420, 1700, 20.), np.full(14, 1500.))),
                            np.column_stack((np.full_like(down, 1700), down))))
        net, X, failed = diagram({("A", "t"): [tuple(p) for p in trunk],
                                  ("B", "t"): [tuple(p) for p in np.vstack((trunk[:70], detour, trunk[86:]))]})
        self.assertEqual(failed, 0)
        long = max(range(len(net.edges)), key=lambda e: len(net.edges[e]))
        drawn, real = (np.linalg.norm(np.diff(P[net.edges[long]], axis=0), axis=1).sum() for P in (X, net.raw))
        self.assertGreater(drawn, .4*real)

    def test_a_shallow_detour_runs_beside_the_street_instead_of_the_street_around_it(self):
        # Route B leaves route A's street for a block 400 m deep and 1 km wide, less than two grid
        # spacings deep, as Harish route 22 does through Avnei Hen.
        x = np.arange(0, 3001, 20.)
        trunk = np.column_stack((x, np.zeros_like(x)))
        up = np.arange(0, 401, 20.)
        block = np.vstack((np.column_stack((np.full_like(up, 1000), up)),
                           np.column_stack((np.arange(1020, 2000, 20.), np.full(49, 400.))),
                           np.column_stack((np.full_like(up, 2000), up[::-1]))))
        net, X, failed = diagram({("A", "t"): [tuple(p) for p in trunk],
                                  ("B", "t"): [tuple(p) for p in np.vstack((trunk[:50], block, trunk[101:]))]})
        self.assertEqual(failed, 0)
        detour = max(range(len(net.edges)), key=lambda e: len(net.edges[e]))
        street = next(e for e, ids in enumerate(net.edges) if e != detour and
                      {ids[0], ids[-1]} == {net.edges[detour][0], net.edges[detour][-1]})
        self.assertEqual(np.ptp(X[net.edges[street], 1]), 0)
        self.assertGreaterEqual(np.abs(X[net.edges[detour], 1]-X[net.edges[street][0], 1]).max(), SPACING)

    def test_a_loop_keeps_its_size_when_the_first_route_in_drags_its_junction(self):
        # As in Harish's south: a street runs ESE to a junction, then south; route B leaves it for a
        # loop 900 m west and 400 m deep. Routed alone, the first edge saves a bend by dragging the
        # junction west, and the junctions below follow, squeezing the loop to a third of its size.
        def line(*points):
            out = [np.asarray(points[0], float)]
            for a, b in zip(np.asarray(points[:-1], float), np.asarray(points[1:], float)):
                out += list(a+(b-a)*np.linspace(0, 1, int(np.ceil(np.linalg.norm(b-a)/20.))+1)[1:, None])
            return [tuple(p) for p in out]
        fork, split, join, end = (580, 230), (580, 540), (580, 760), (580, 1330)
        net, X, failed = diagram({
            ("A", "t"): line((0, 0), fork, split, join, end),
            ("B", "t"): line((0, 0), fork, split, (-320, 580), (-320, 940), (580, 940), join, end),
            ("C", "t"): line((0, 0), fork, (1080, -170))})
        self.assertEqual(failed, 0)
        loop = max(range(len(net.edges)), key=lambda e: len(net.edges[e]))
        a = net.edges[loop][0]
        street = next(e for e, ids in enumerate(net.edges) if e != loop and {ids[0], ids[-1]} == {a, net.edges[loop][-1]})
        ring = [net.edges[loop], net.edges[street][::-1] if net.edges[street][0] == a else net.edges[street]]
        drawn, real = (shoelace(np.vstack([P[ids] for ids in ring])) for P in (X, net.raw))
        self.assertGreater(drawn, .6*real)

    def test_loops_do_not_depend_on_string_hashing(self):
        # A lattice's equal squares tie, so which loops are chosen and where each ring starts must not
        # follow Python's per-process string hashing, or rebuilding the same data routes differently.
        script = """
import numpy as np
from scripts.grid_layout import faces
base = np.array([(x, y) for y in range(0, 1501, 500) for x in range(0, 1501, 500)], float)
pairs = [(i, i+1) for i in range(16) if i % 4 < 3]+[(i, i+4) for i in range(12)]
jobs = [(e, np.array([a, b]), a, b, base[a], base[b]) for e, (a, b) in enumerate(pairs)]
print([(ring, round(enclosed), round(perimeter)) for ring, enclosed, perimeter in faces(jobs, base)])
"""
        runs = {subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True,
                               cwd=Path(__file__).parents[1], env={**os.environ, "PYTHONHASHSEED": seed}).stdout
                for seed in ("0", "1", "2", "3", "4", "5")}
        self.assertEqual(len(runs), 1, runs)

    def test_minimum_cycle_basis_is_the_networkx_one(self):
        rng = np.random.default_rng(1)
        G = nx.Graph()
        # Two street networks with blocks of every size and shape.
        for part in range(2):
            P = rng.uniform(0, 1000, (40, 2))
            for a, b in {tuple(sorted((int(t[i]), int(t[i-1])))) for t in Delaunay(P).simplices for i in range(3)}:
                if rng.random() < .7:
                    G.add_edge((part, a), (part, b), weight=float(np.hypot(*(P[a]-P[b]))))
        # Jobs as faces() joins them, each a node between its ends, several running between the same two.
        for k in range(30):
            a, b = rng.choice(8, 2, replace=False)
            w = float(rng.uniform(100, 500))
            G.add_edge((2, int(a)), (3, k), weight=w)
            G.add_edge((3, k), (2, int(b)), weight=w)
        # And a street with no loop.
        nx.add_path(G, [(4, i) for i in range(5)], weight=1.)
        self.assertEqual(minimum_cycle_basis(G), nx.minimum_cycle_basis(G, weight="weight"))
        self.assertEqual(minimum_cycle_basis(nx.Graph()), [])

    def test_minimum_cycle_basis_is_the_networkx_one_whatever_order_the_edges_come_in(self):
        for edges in (
                # Three roads of one length between two junctions: any two of their three loops would do.
                [(0, 2, 1.), (2, 1, 1.), (0, 3, 1.), (3, 1, 1.), (0, 4, 1.), (4, 1, 1.)],
                # A road from 0 to 1 all but as long as the way round by 2.
                [(0, 3, 1.), (3, 1, 5.), (0, 2, 1.), (0, 1, 2.0000000000000004), (2, 1, 1.)],
                # A spur so short that going out and back adds nothing to a loop.
                [(3, 0, 4e-16), (0, 1, 1.), (1, 2, 2.), (2, 0, 2.)],
                # A road of no length, and three.
                [(2, 1, 1.), (1, 0, 0.), (0, 3, 1.), (3, 2, 1.)],
                [(0, 1, 0.), (1, 2, 0.), (2, 0, 0.)],
                # A node named as NetworkX names the copy of another.
                [((0, 1), 2, .5), (0, (0, 1), .5), (2, 0, .5)],
                # Weights NetworkX adds in single precision, and none at all.
                [(0, 3, np.float32(.7)), (2, 1, np.float32(.4)), (0, 1, np.float32(1.8)), (3, 1, np.float32(.2)),
                 (0, 2, np.float32(.5))],
                [(0, 1), (1, 2), (2, 3), (3, 0)]):
            for order in permutations(edges):
                G = nx.Graph()
                for u, v, *w in order:
                    G.add_edge(u, v, **({"weight": w[0]} if w else {}))
                with np.errstate(all="raise"):
                    self.assertEqual(minimum_cycle_basis(G), nx.minimum_cycle_basis(G, weight="weight"), order)

    def test_the_diagram_is_the_one_the_networkx_cycle_basis_gives(self):
        # Routes parting and rejoining across a street grid whose blocks all differ, making six loops.
        corner = {(i, j): (600.*i+37*(i*j % 3), 550.*j-29*((i+2*j) % 3)) for i in range(4) for j in range(4)}

        def route(*corners):
            P, steps = np.array([corner[c] for c in corners]), np.linspace(0, 1, 30, endpoint=False)[:, None]
            return [tuple(p) for a, b in pairwise(P) for p in a+(b-a)*steps]+[tuple(P[-1])]

        paths = {("A", "t"): route((0, 0), (1, 0), (2, 0), (3, 0), (3, 1), (3, 2), (3, 3)),
                 ("B", "t"): route((0, 0), (0, 1), (0, 2), (0, 3), (1, 3), (2, 3), (3, 3)),
                 ("C", "t"): route((0, 0), (1, 0), (1, 1), (1, 2), (1, 3), (2, 3), (3, 3)),
                 ("D", "t"): route((0, 1), (1, 1), (2, 1), (3, 1)),
                 ("E", "t"): route((2, 0), (2, 1), (2, 2), (3, 2))}
        net = Network(line_graph(paths, {k[0]: 0 for k in paths})[0])

        def draw(basis):
            rings = []

            def recorded(jobs, base, smallest=1e4):
                rings.append(faces(jobs, base, smallest))
                return rings[-1]

            with (patch("scripts.grid_layout.minimum_cycle_basis", side_effect=basis),
                  patch("scripts.grid_layout.faces", side_effect=recorded)):
                X, _ = octilinear(net, net.raw)
            return X, rings

        X, rings = draw(minimum_cycle_basis)
        expected, expected_rings = draw(lambda G: nx.minimum_cycle_basis(G, weight="weight"))
        self.assertGreaterEqual(min(map(len, expected_rings)), 6)
        self.assertEqual(rings, expected_rings)
        np.testing.assert_array_equal(X, expected)

if __name__ == "__main__":
    unittest.main()

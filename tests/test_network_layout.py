import base64
import unittest

import numpy as np
from shapely.geometry import LineString, Point

from scripts.choose_alignment import bends
from scripts.map_layout import line_graph
from scripts.network_layout import (GAP, HEAD, OVERVIEW_GAP, OVERVIEW_STROKE, STROKE, Network, Pegs, attach,
                                    build_layout, city_chains, fit_field, layout_network)


def solve(paths, strengths, ranks=None, stops=None, enlarge=1.):
    edges, trips = line_graph(paths, ranks or {k[0]: 0 for k in paths})
    net = Network(edges)
    walks = [trips[k] for k in paths]
    bounds = (*(net.raw.min(axis=0)-1500), *(net.raw.max(axis=0)+1500))
    if stops is None:
        stops = np.vstack([np.asarray(p)[::10] for p in paths.values()])
    solved = {t: (X, warp) for _, t, X, warp, _ in layout_network(net, bounds, walks, strengths, stops, (enlarge,))}
    return net, {t: X for t, (X, _) in solved.items()}, {t: warp for t, (_, warp) in solved.items()}


def wiggle(points):
    """Peak-to-peak deviation from the best straight line."""
    x, y = points.T
    return np.ptp(y-np.polyval(np.polyfit(x, y, 1), x))


class NetworkLayoutTests(unittest.TestCase):
    def test_actual_geography_moves_lines_only_where_bundles_crowd(self):
        x = np.arange(0, 1601, 10.)
        street = [tuple(p) for p in np.column_stack((x+200, 600+18*np.sin(2*np.pi*x/400)))]
        # Two streets 40 m apart, each with three families: their overview bundles need more room.
        near, far = ([(s+200, y) for s in x] for y in (1500., 1540.))
        paths = {("W", "t"): street, **{(n, "t"): near for n in "ABC"}, **{(n, "t"): far for n in "DEF"}}
        edges, trips = line_graph(paths, {n: i for i, n in enumerate("WABCDEF")})
        net = Network(edges)
        stops = np.vstack([np.asarray(p)[::20] for p in (street, near, far)])
        layout, _ = build_layout(edges, trips, (0, 0, 2400, 2200), stops, [range(len(edges))]*len(stops),
                                 strengths=(0.,), enlargements=(0.,), grid=False)
        self.assertEqual(len(layout["levels"]), 1)
        X = net.raw+np.frombuffer(base64.b64decode(layout["levels"][0]["vertices"]), "<i2").reshape(-1, 2)/4
        line = {tuple(groups): ids for ids, groups in zip(net.edges, net.groups)}
        # Nothing crowds the wiggly street, so nothing straightens it: at most the land it is on
        # shifts a little as the crowded streets push apart.
        ids = line[(0,)]
        self.assertGreater(wiggle(X[ids]), .9*wiggle(net.raw[ids]))
        self.assertLess(np.abs(X[ids]-net.raw[ids]).max(), 5)
        gap = np.median(X[line[(4, 5, 6)], 1])-np.median(X[line[(1, 2, 3)], 1])
        self.assertGreater(gap, 100)

    def test_a_road_out_leaving_mid_street_leaves_the_street_solved_whole(self):
        x = np.arange(0, 1601, 10.)
        street = [tuple(p) for p in np.column_stack((x+200, 600+30*np.sin(2*np.pi*x/400)))]
        road = [street[80], (street[80][0]+200, street[80][1]+400), (street[80][0]+300, street[80][1]+900)]

        def build(paths, out=()):
            edges, trips = line_graph(paths, {"A": 0})
            skip = {e for k in out for e, _ in trips[k]}
            net = Network(edges)
            bounds = (*(net.raw.min(axis=0)-1500), *(net.raw.max(axis=0)+1500))
            stops = np.asarray(street[::20])
            return city_chains(net, skip), build_layout(edges, trips, bounds, stops, [range(len(edges))]*len(stops),
                                                        skip=skip, enlargements=(1.,), grid=False)[0]

        alone, plain = build({("A", "t"): street})
        chains, joined = build({("A", "t"): street, ("A", "o"): road}, [("A", "o")])
        # The road out splits the street where it leaves, but the city is solved with the street whole.
        self.assertEqual(len(chains), len(alone))
        self.assertEqual(len(chains[0][0]), 2)
        self.assertEqual((joined["sample"], joined["presets"]["nyc"]["straight"]),
                         (plain["sample"], plain["presets"]["nyc"]["straight"]))
        np.testing.assert_allclose(joined["reductions"], plain["reductions"], atol=.01)

    def test_wiggles_go_with_strength_and_lines_ride_the_background_at_zero(self):
        x = np.arange(0, 1601, 10.)
        road = np.column_stack((x+200, 600+18*np.sin(2*np.pi*x/400)))
        net, X, warp = solve({("A", "t"): [tuple(p) for p in road]}, [0, .5, 1])
        # Without straightening a line keeps its street's place in the (possibly enlarged) background.
        np.testing.assert_allclose(X[0], warp[0](net.raw), atol=1)
        middle = net.edges[0][len(net.edges[0])//5:-len(net.edges[0])//5]
        size = [wiggle(X[t][middle]) for t in (0, .5, 1)]
        self.assertLess(size[1], .7*size[0])
        self.assertLess(size[2], .1*size[0])

    def test_a_real_corner_survives_full_strength(self):
        leg = np.arange(0, 601, 10.)
        road = [(200+s, 200) for s in leg] + [(800, 200+s) for s in leg[1:]]
        net, X, _ = solve({("A", "t"): road}, [0, 1])
        ids = net.sequence([(0, 1)])
        P = X[1][ids]
        first = P[len(P)//4]-P[2]
        second = P[-3]-P[3*len(P)//4]
        cosine = first@second/np.linalg.norm(first)/np.linalg.norm(second)
        self.assertLess(abs(cosine), .1)
        corner = np.argmin(np.linalg.norm(net.raw-[800, 200], axis=1))
        self.assertLess(np.linalg.norm(X[1][corner]-[800, 200]), 45)

    def test_a_pinched_hairpin_opens_to_its_bundle_clearance(self):
        out = [(200+s, 500) for s in np.arange(0, 401, 10.)]
        back = [(600-s, 506) for s in np.arange(0, 401, 10.)]
        net, X, _ = solve({("A", "t"): out+back}, [.5])
        X = X[.5]
        ids = net.sequence(line_graph({("A", "t"): out+back}, {"A": 0})[1]["A", "t"])
        P = X[ids]
        half = len(P)//2
        gap = np.linalg.norm(P[half//2]-P[-1-half//2])
        self.assertGreater(gap, STROKE+GAP-1)

    def test_a_terminal_loop_keeps_a_round_head(self):
        street = [(200+s, 500) for s in np.arange(0, 401, 10.)]
        side = np.linspace(0, 1, 30)
        bottom = np.linspace(np.pi, 0, 20)[1:-1]
        loop = [*[(585-15*np.sin(np.pi/2*u), 515+200*u) for u in side],
                *[(600+30*np.cos(a), 715+30*np.sin(a)) for a in bottom],
                *[(615+15*np.sin(np.pi/2*u), 515+200*u) for u in side[::-1]]]
        net, X, _ = solve({("A", "t"): street+loop+street[::-1]}, [1])
        P = X[1][next(ids for ids in net.edges if ids[0] == ids[-1])]
        arc = np.r_[0, np.linalg.norm(np.diff(P, axis=0), axis=1).cumsum()]
        i, j = (np.argmin(np.abs(arc-(arc[-1]/2+d))) for d in (-np.pi/2*HEAD, np.pi/2*HEAD))
        self.assertGreater(np.linalg.norm(P[i]-P[j]), 1.6*HEAD)

    def test_a_turn_back_on_a_shared_street_keeps_its_spacing(self):
        street = [(200+s, 500+10*np.sin(s/90)) for s in np.arange(0, 1201, 10.)]
        out = street[:61]
        net, X, _ = solve({("A", "t"): out+out[-2::-1], ("B", "t"): street}, [1])
        X = X[1]
        apex = np.argmin(np.linalg.norm(net.raw-out[-1], axis=1))
        near = [ids for ids in net.edges if apex in (ids[0], ids[-1])]
        for ids in near:
            ids = ids if ids[0] == apex else ids[::-1]
            self.assertGreater(np.linalg.norm(X[ids[1]]-X[ids[0]]), .6*np.linalg.norm(net.raw[ids[1]]-net.raw[ids[0]]))

    def test_a_platform_keeps_its_side_and_place_along_the_street(self):
        road = [(200+s, 400+40*np.sin(s/150)) for s in np.arange(0, 1201, 10.)]
        net, X, _ = solve({("A", "t"): road}, [1])
        X = X[1]
        platforms = np.array([[500, 400+40*np.sin(300/150)+12], [900, 400+40*np.sin(700/150)-12]])
        moved = attach(net, net.raw, X, platforms, [{0}, {0}])
        P = X[net.edges[0]]
        sides = []
        for p, m in zip(platforms, moved):
            i = np.argmin(np.linalg.norm(net.raw-p, axis=1))
            self.assertLess(np.linalg.norm(m-X[i]), 20)
            j = np.argmin(np.linalg.norm(P-m, axis=1))
            d, w = P[min(j+1, len(P)-1)]-P[max(j-1, 0)], m-P[j]
            sides.append(np.sign(d[0]*w[1]-d[1]*w[0]))
        self.assertEqual(sides, [1, -1])

    def test_a_crowded_block_grows_in_both_directions_carrying_the_land_beside_it(self):
        x = np.arange(0, 1201, 10.)
        streets = 600+40*np.arange(6)
        paths = {(str(i), "t"): [(400+s, y) for s in x] for i, y in enumerate(streets)}
        net, X, warp = solve(paths, [0], {str(i): i for i in range(6)})
        y = X[0][[np.argmin(np.linalg.norm(net.raw-[1000, s], axis=1)) for s in streets], 1]
        # One overview lane per street, each a stroke plus white space from the next.
        self.assertGreater(np.diff(y).min(), OVERVIEW_STROKE+OVERVIEW_GAP-3)
        probes = np.array([[1000., 500.], [1000., 900.], [250., 700.], [1750., 700.]])
        moved = warp[0](probes)-probes
        self.assertLess(moved[0, 1], .25*(y[0]-streets[0]))
        self.assertGreater(moved[1, 1], .25*(y[-1]-streets[-1]))
        # Keeping its shape, the block also lengthens along its streets.
        self.assertLess(moved[2, 0], -3)
        self.assertGreater(moved[3, 0], 3)

    def test_only_enlargement_draws_a_neighbourhood_with_more_to_read_larger_than_a_sparse_suburb(self):
        # Like Manhattan on the Hertz map: two-family streets 220 m apart, whose overview lanes
        # cover only about a quarter of the land, grow relative to single-line streets 500 m apart.
        x = np.arange(0, 1201, 10.)
        dense = {(f"{i}{f}", "t"): [(400+s, 600+220*i) for s in x] for i in range(5) for f in "ab"}
        sparse = {(f"s{i}", "t"): [(3600+s, 600+500*i) for s in np.arange(0, 2401, 10.)] for i in range(5)}
        ranks = {**{f"{i}{f}": "ab".index(f) for i in range(5) for f in "ab"}, **{f"s{i}": 0 for i in range(5)}}
        growth = {}
        for enlarge in (0., 1.):
            warp = solve({**dense, **sparse}, [0], ranks, enlarge=enlarge)[2][0]

            def scale(a, b, warp=warp):
                return np.linalg.norm(np.diff(warp(np.array([a, b])), axis=0))/np.linalg.norm(np.subtract(b, a))
            growth[enlarge] = (scale([1000., 600.], [1000., 1480.])/scale([4800., 850.], [4800., 2350.]),
                               scale([500., 1040.], [1500., 1040.])/scale([4300., 1600.], [5300., 1600.]))
        # Across the streets and along them; without enlargement, nothing needs the room.
        np.testing.assert_allclose(growth[0.], 1, atol=.05)
        self.assertGreater(min(growth[1.]), 1.2)

    def test_the_build_lays_out_every_enlargement_and_strength_with_and_without_the_grid(self):
        x = np.arange(0, 1601, 10.)
        street = [tuple(p) for p in np.column_stack((x+200, 600+18*np.sin(2*np.pi*x/400)))]
        corner = [(400., 900+s) for s in np.arange(0, 301, 10.)]+[(400+s, 1200.) for s in np.arange(10, 801, 10.)]
        edges, trips = line_graph({("A", "t"): street, ("B", "t"): corner}, {"A": 0, "B": 1})
        stops = np.vstack([np.asarray(p)[::20] for p in (street, corner)])
        layout, report = build_layout(edges, trips, (0, 0, 2400, 1600), stops, [range(len(edges))]*len(stops),
                                      strengths=(0., .5, 1.), enlargements=(0., 1.))
        # Levels run through the strengths at each enlargement in turn, the grid's in the same order.
        order = [(e, s) for e in (0., 1.) for s in (0., .5, 1.)]
        self.assertEqual([(r["enlarge"], r["strength"], r["grid"]) for r in report],
                         [(*k, False) for k in order]+[(*k, True) for k in order])
        grid = layout["grid"]
        self.assertEqual({k: len(v) for k, v in grid.items()}, dict.fromkeys(grid, len(order)))
        self.assertEqual(len(layout["levels"]), len(order))
        presets = layout["presets"]
        self.assertEqual({k: (p["straight"], p["enlarge"], p["grid"]) for k, p in presets.items() if k != "nyc"},
                         {"geography": (0., 0., False), "chicago": (.5, 1., True)})
        self.assertEqual((presets["nyc"]["enlarge"], presets["nyc"]["grid"]), (1., False))
        self.assertEqual(presets["chicago"]["reduction"], grid["reductions"][order.index((1., .5))])
        self.assertGreater(min(grid["octilinear"]), .9)

    def test_the_best_alignment_routes_the_grid_on_the_turned_map_and_turns_everything_with_it(self):
        # A block 20° clockwise of upright, crossed by two streets: turned 20° anticlockwise, it
        # stands upright on the grid with fewer bends, and the land, stops and frame turn with it.
        t, centre = np.radians(-20), np.array([1300., 900.])
        turn = lambda x, y: tuple(centre+[x*np.cos(t)+y*np.sin(t), -x*np.sin(t)+y*np.cos(t)])

        def street(*corners):
            points = [turn(*c) for c in corners]
            out = [points[0]]
            for a, b in zip(points, points[1:]):
                out.extend(map(tuple, np.linspace(a, b, int(np.hypot(*np.subtract(b, a))//10)+1)[1:]))
            return out
        block = [(-500, -400), (500, -400), (500, 400), (-500, 400), (-500, -400)]
        paths = {("A", "t"): street(*block), ("B", "t"): street((-900, 0), (900, 0)),
                 ("C", "t"): street((0, -700), (0, 700))}
        edges, trips = line_graph(paths, {"A": 0, "B": 1, "C": 2})
        net = Network(edges)
        stops = np.vstack([np.asarray(p)[::20] for p in paths.values()])
        layout, report = build_layout(edges, trips, (0, 0, 2600, 1800), stops, [range(len(edges))]*len(stops),
                                      strengths=(0.,), enlargements=(0.,), align=20.)
        grid = layout["grid"]
        aligned = grid["aligned"]
        self.assertEqual(aligned["angle"], 20.)
        self.assertEqual([len(aligned[k]) for k in ("levels", "reductions", "octilinear", "failed")], [1]*4)
        self.assertEqual([r.get("align") for r in report], [None, None, 20.])
        quarters = lambda level, key: np.frombuffer(base64.b64decode(level[key]), "<i2").reshape(-1, 2)/4
        drawn = lambda level: net.raw+quarters(level, "vertices")
        lines = [[ids.tolist(), groups] for ids, groups in zip(net.edges, net.groups)]
        self.assertLess(bends(lines, drawn(aligned["levels"][0])), .8*bends(lines, drawn(grid["levels"][0])))
        self.assertEqual(aligned["failed"][0], 0)
        # The background turns as a whole about the middle: a frame corner moves as far as a turn
        # of 20° takes it, and the stops stay on their lines.
        field = aligned["levels"][0]["field"]
        offsets = np.frombuffer(base64.b64decode(field["offsets"]), "<i2").reshape(field["ny"], field["nx"], 2)/4
        self.assertAlmostEqual(np.linalg.norm(offsets[0, 0]), 2*np.hypot(*centre)*np.sin(np.radians(10)), delta=1)
        placed = stops+quarters(aligned["levels"][0], "stops")
        X = drawn(aligned["levels"][0])
        along = [LineString(X[ids]) for ids in net.edges]
        self.assertLess(max(min(line.distance(Point(p)) for line in along) for p in placed), 30)

    def test_background_field_follows_the_lines_and_keeps_the_frame(self):
        src = np.column_stack((np.arange(300., 901., 10.), np.full(61, 500.)))
        dst = src+[0, 30]
        field = fit_field((0, 0, 1200, 1000), src, dst, np.asarray)
        np.testing.assert_allclose(field.warp(src[10:-10]), dst[10:-10], atol=3)
        frame = np.array([[0, 0], [1200, 1000], [0, 600]])
        np.testing.assert_allclose(field.warp(frame), frame, atol=.01)

    def test_a_street_meets_a_moved_line_where_it_crosses_it_and_eases_back_away_from_it(self):
        net = Network([([(0., 0.), (2000., 0.)], [0])])
        street = np.column_stack((np.full(188, 1000.), np.arange(0., 3000., 16.)-1496))
        pegs = Pegs(net, street, np.column_stack((np.arange(187), np.arange(1, 188))))
        placed = pegs.place(net.raw+[0, 200], np.asarray)
        crossing = np.argmin(np.abs(street[:, 1]))
        np.testing.assert_allclose(placed[crossing], street[crossing]+[0, 200], atol=1)
        shift = placed[crossing:, 1]-street[crossing:, 1]
        self.assertTrue(np.all(np.diff(shift) <= 1e-9))
        self.assertLess(shift[-1], 40)

import unittest

from shapely.geometry import Point

from scripts.fetch_boundary import boundary


def relation_elements(outer, inner=()):
    nodes, ways, members = {}, [], []
    for role, rings in (("outer", outer), ("inner", inner)):
        for line in rings:
            references = []
            for coordinate in line:
                if coordinate not in nodes:
                    nodes[coordinate] = len(nodes) + 1
                references.append(nodes[coordinate])
            way_id = len(ways) + 1
            ways.append({"type": "way", "id": way_id, "nodes": references})
            members.append({"type": "way", "role": role, "ref": way_id})
    return [
        *({"type": "node", "id": node_id, "lon": lon, "lat": lat}
          for (lon, lat), node_id in nodes.items()),
        *ways,
        {"type": "relation", "id": 7, "members": members, "tags": {}},
    ]


class BoundaryTests(unittest.TestCase):
    def test_joins_split_outer_and_inner_ways(self):
        outer = [
            [(0, 0), (4, 0)], [(4, 0), (4, 4)],
            [(4, 4), (0, 4)], [(0, 4), (0, 0)],
        ]
        inner = [
            [(1, 1), (2, 1)], [(2, 1), (2, 2)],
            [(2, 2), (1, 2)], [(1, 2), (1, 1)],
        ]

        shape, relation = boundary(relation_elements(outer, inner), 7)

        self.assertEqual(relation["id"], 7)
        self.assertAlmostEqual(shape.area, 15)
        self.assertTrue(shape.contains(Point(.5, .5)))
        self.assertFalse(shape.contains(Point(1.5, 1.5)))

    def test_rejects_an_unclosed_outer_way_alongside_a_closed_ring(self):
        outer = [
            [(0, 0), (4, 0)], [(4, 0), (4, 4)],
            [(4, 4), (0, 4)], [(0, 4), (0, 0)],
            [(5, 0), (6, 0)],
        ]

        with self.assertRaisesRegex(ValueError, "unclosed outer"):
            boundary(relation_elements(outer), 7)

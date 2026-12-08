"""Download a city's municipal boundary from OpenStreetMap into ``config/boundaries/<city>.geojson``.

The page uses it only to tell whether a rider's location is in the city. OSM boundaries can lag
municipal changes; the file keeps the relation's version and date so the page can say how old it is.
"""

import argparse
import json

import requests
from shapely.geometry import LineString, MultiPolygon, Polygon, mapping
from shapely.ops import linemerge, polygonize_full, unary_union

from scripts.cities import CITIES, city_argument

API = "https://api.openstreetmap.org/api/0.6/relation/{}/full.json"


def boundary(elements, relation_id):
    """The relation's outer rings less its inner rings, as a (multi)polygon in lon/lat."""
    nodes = {e["id"]: (e["lon"], e["lat"]) for e in elements if e["type"] == "node"}
    ways = {e["id"]: e for e in elements if e["type"] == "way"}
    relation = next(e for e in elements if e["type"] == "relation" and e["id"] == relation_id)
    rings = {"outer": [], "inner": []}
    for member in relation["members"]:
        if member["type"] == "way" and member["role"] in rings:
            rings[member["role"]].append(LineString([nodes[n] for n in ways[member["ref"]]["nodes"]]))
    if not rings["outer"]:
        raise ValueError(f"Relation {relation_id} has no outer ways")
    def polygonize_rings(lines, role):
        polygons, cuts, dangles, invalid = polygonize_full(linemerge(lines))
        if not cuts.is_empty or not dangles.is_empty or not invalid.is_empty:
            raise ValueError(f"Relation {relation_id} has unclosed {role} ways")
        return unary_union(list(polygons.geoms))

    outer = polygonize_rings(rings["outer"], "outer")
    inner = polygonize_rings(rings["inner"], "inner") if rings["inner"] else None
    shape = outer.difference(inner) if inner is not None else outer
    if shape.is_empty or not isinstance(shape, (Polygon, MultiPolygon)):
        raise ValueError(f"Relation {relation_id} does not close into a polygon")
    return shape, relation


def fetch(city):
    response = requests.get(API.format(city.boundary), timeout=60,
                            headers={"User-Agent": "israel-bus-atlas (https://github.com/Arithmomaniac/israel-bus-atlas)"})
    response.raise_for_status()
    shape, relation = boundary(response.json()["elements"], city.boundary)
    feature = {
        "type": "Feature",
        "geometry": mapping(shape.simplify(0.00002)),
        "properties": {
            "name": relation["tags"].get("name"),
            "relation": city.boundary,
            "version": relation["version"],
            "timestamp": relation["timestamp"],
            "source": "OpenStreetMap",
            "license": "ODbL 1.0, © OpenStreetMap contributors",
        },
    }
    city.boundary_file.parent.mkdir(parents=True, exist_ok=True)
    city.boundary_file.write_text(json.dumps(feature, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{city.boundary_file}: relation {city.boundary} v{relation['version']} ({relation['timestamp']}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    city_argument(parser)
    fetch(CITIES[parser.parse_args().city])

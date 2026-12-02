"""Download OSM streets and landmarks covering the city sections of all local route shapes."""

import argparse
import json
from pathlib import Path

import pandas as pd
import requests

from scripts.cities import CITIES, city_argument
from scripts.corridors import city_section

SERVERS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter")


def route_bounds(classified_path, shapes_path, stops_path, padding=0.006):
    routes = pd.read_csv(classified_path, dtype=str, keep_default_na=False)
    urban = {(r.route_id, r.direction_id): r for r in routes[routes["kind"] == "urban"].itertuples(index=False)}
    if not urban:
        raise ValueError("No classified urban routes")
    stops = pd.read_csv(stops_path, dtype=str, keep_default_na=False)
    data = json.loads(shapes_path.read_text(encoding="utf-8"))
    points = []
    found = set()
    for feature in data["features"]:
        props = feature["properties"]
        key = (props["route_id"], props["direction_id"])
        if key in urban:
            found.add(key)
            row = urban[key]
            points.extend(city_section(feature["geometry"]["coordinates"], stops[stops["trip_id"] == row.rep_trip], row))
    if found != set(urban) or not points:
        raise ValueError(f"Missing urban route shapes: {sorted(set(urban) - found)}")
    return (
        min(p[1] for p in points) - padding,
        min(p[0] for p in points) - padding,
        max(p[1] for p in points) + padding,
        max(p[0] for p in points) + padding,
    )


STREETS = """
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link|service)$"];
  way["railway"="rail"]; node["railway"="station"];
  way["leisure"="park"]; way["landuse"~"^(forest|grass|recreation_ground|industrial|commercial)$"];
  way["natural"~"^(wood|water)$"]; way["waterway"="stream"];
  node["place"~"^(neighbourhood|suburb|quarter)$"];
"""
# Landmarks a rider finds the way by, as on the official city maps: schools, colleges, clinics and
# hospitals, and shopping centres. Kept in a file of their own, so fetching them changes no street.
LANDMARKS = """
  nwr["amenity"~"^(school|college|university|hospital|clinic)$"]["name"];
  nwr["healthcare"~"^(clinic|hospital|centre)$"]["name"];
  nwr["shop"="mall"]["name"]; nwr["amenity"="marketplace"]["name"];
"""


def fetch(bounds, output, body=STREETS, geometry="geom"):
    bbox = ",".join(f"{value:.6f}" for value in bounds)
    query = f"""
[out:json][timeout:240][bbox:{bbox}];
({body});
out {geometry} tags qt;
"""
    errors = []
    for server in SERVERS:
        try:
            response = requests.post(
                server, data={"data": query},
                headers={"User-Agent": "israel-bus-atlas/0.1 (personal research)"},
                timeout=300,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload.get("elements"), list) or not payload["elements"]:
                raise ValueError("Overpass response contains no elements")
        except (requests.RequestException, ValueError) as error:
            errors.append(f"{server}: {error}")
            continue
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        print(f"Downloaded {len(payload['elements'])} OSM elements to {output}")
        return
    raise RuntimeError("OSM download failed: " + "; ".join(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    city_argument(parser)
    parser.add_argument("--classified", type=Path, help="Default: output/<city>/classified_routes.csv")
    parser.add_argument("--processed", type=Path, help="Default: data/processed/<city>")
    parser.add_argument("--output", type=Path, help="Default: data/raw/osm-<city>.json, or "
                        "data/raw/osm-<city>-landmarks.json with --landmarks")
    parser.add_argument("--landmarks", action="store_true", help="Fetch landmarks instead of streets")
    args = parser.parse_args()
    city = CITIES[args.city]
    processed = args.processed or city.processed
    bounds = route_bounds(args.classified or city.review/"classified_routes.csv", processed/"route_shapes.geojson",
                                                  processed/"route_stops.csv")
    print("Bounding box S,W,N,E:", ", ".join(f"{x:.4f}" for x in bounds))
    if args.landmarks:
        fetch(bounds, args.output or city.landmarks, LANDMARKS, "center")
    else:
        fetch(bounds, args.output or city.osm)


if __name__ == "__main__":
    main()

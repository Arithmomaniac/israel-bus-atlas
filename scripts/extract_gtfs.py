"""Extract routes touching one city from a national GTFS feed for one date."""

import argparse
import json
import zipfile
from pathlib import Path

import pandas as pd

from scripts.cities import CITIES, city_argument

CHUNK_SIZE = 1_000_000
# Read when the feed has them: whether riders may board or alight, and the distance along the shape.
OPTIONAL = ("pickup_type", "drop_off_type", "shape_dist_traveled")


def extract(zip_path, output, day, city):
    date = pd.to_datetime(day, format="%Y%m%d")
    output.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        def read(name, **kwargs):
            return pd.read_csv(archive.open(name), dtype=str, encoding="utf-8-sig", keep_default_na=False, **kwargs)

        stops = read("stops.txt")
        stops["city"] = stops["stop_desc"].str.extract(r"עיר: (.*?) רציף")[0].fillna("").str.strip()
        stops["street"] = stops["stop_desc"].str.extract(r"רחוב: (.*?) עיר")[0].fillna("").str.strip()
        inside = [city.contains(c, n) for c, n in zip(stops["city"], stops["stop_name"])]
        city_stops = set(stops.loc[inside, "stop_id"])
        if not city_stops:
            raise ValueError(f"No {city.en} stops were found")
        translations = read("translations.txt")
        english = translations[translations["lang"].str.upper() == "EN"].drop_duplicates("trans_id").set_index("trans_id")["translation"]
        stops["stop_name_en"] = stops["stop_name"].map(english).fillna("")
        stops["city_en"] = stops["city"].map(english).fillna("")
        stops["platform"] = stops["stop_desc"].str.extract(r"רציף:\s*(.*?)\s*(?:קומה:|$)")[0].fillna("").str.strip()
        routes = read("routes.txt").merge(read("agency.txt")[["agency_id", "agency_name"]], on="agency_id", how="left")
        trips = read("trips.txt")
        active = set()
        if "calendar.txt" in archive.namelist():
            calendar = read("calendar.txt")
            weekday = date.day_name().lower()
            active.update(calendar.loc[
                (calendar[weekday] == "1") & (calendar["start_date"] <= day) & (calendar["end_date"] >= day),
                "service_id",
            ])
        if "calendar_dates.txt" in archive.namelist():
            exceptions = read("calendar_dates.txt")
            exceptions = exceptions[exceptions["date"] == day]
            active.update(exceptions.loc[exceptions["exception_type"] == "1", "service_id"])
            active.difference_update(exceptions.loc[exceptions["exception_type"] == "2", "service_id"])
        day_trips = trips[trips["service_id"].isin(active)]
        if day_trips.empty:
            raise ValueError(f"No active trips for {day}")
        day_ids = set(day_trips["trip_id"])
        header = read("stop_times.txt", nrows=0).columns
        columns = ["trip_id", "departure_time", "stop_id", "stop_sequence", *(c for c in OPTIONAL if c in header)]
        touching = set()
        for chunk in read("stop_times.txt", usecols=columns, chunksize=CHUNK_SIZE):
            touching.update(chunk.loc[chunk["trip_id"].isin(day_ids) & chunk["stop_id"].isin(city_stops), "trip_id"])
        if not touching:
            raise ValueError(f"No trips call at {city.en} stops on {day}")
        chunks = []
        for chunk in read("stop_times.txt", usecols=columns, chunksize=CHUNK_SIZE):
            selected = chunk[chunk["trip_id"].isin(touching)]
            if not selected.empty:
                chunks.append(selected)
        stop_times = pd.concat(chunks, ignore_index=True)
        for column in OPTIONAL:
            if column not in stop_times:
                stop_times[column] = ""
        stop_times["stop_sequence"] = pd.to_numeric(stop_times["stop_sequence"], errors="raise")
        stop_times = stop_times.sort_values(["trip_id", "stop_sequence"])
        stop_times["in_city"] = stop_times["stop_id"].isin(city_stops)
        stats = stop_times.groupby("trip_id").agg(
            n_stops=("stop_id", "size"), n_city=("in_city", "sum"), first_dep=("departure_time", "first")
        )
        selected_trips = day_trips[day_trips["trip_id"].isin(touching)].merge(routes, on="route_id")
        selected_trips = selected_trips.merge(stats, left_on="trip_id", right_index=True)
        rows = []
        for (route_id, direction), group in selected_trips.groupby(["route_id", "direction_id"], sort=True):
            shape = group["shape_id"].mode().iloc[0]
            candidates = group[group["shape_id"] == shape].sort_values("first_dep")
            representative = candidates.iloc[len(candidates) // 2]
            departures = sorted(group["first_dep"])
            rows.append({
                "service_date": date.date().isoformat(),
                "route_id": route_id, "direction_id": direction,
                "short_name": representative["route_short_name"], "long_name": representative["route_long_name"],
                "route_desc": representative["route_desc"], "agency": representative["agency_name"],
                "route_type": representative["route_type"], "headsign": representative["trip_headsign"],
                "trips_day": len(group), "trips_07_09": sum("07:00:00" <= dep < "09:00:00" for dep in departures),
                "first": departures[0], "last": departures[-1], "shape_id": shape,
                "rep_trip": representative["trip_id"], "n_stops": int(representative["n_stops"]),
                "n_city_stops": int(representative["n_city"]),
                "city_share": round(representative["n_city"] / representative["n_stops"], 2),
                "n_shape_variants": group["shape_id"].nunique(),
            })
        directions = pd.DataFrame(rows)
        directions.to_csv(output / "route_directions.csv", index=False, encoding="utf-8-sig")
        representative_stops = stop_times[stop_times["trip_id"].isin(directions["rep_trip"])].merge(
            directions[["rep_trip", "route_id", "direction_id", "short_name"]],
            left_on="trip_id", right_on="rep_trip",
        )
        representative_stops = representative_stops.merge(
            stops[["stop_id", "stop_code", "stop_name", "stop_name_en", "street", "city", "stop_lat", "stop_lon"]],
            on="stop_id",
        )
        representative_stops.drop(columns=["rep_trip", "in_city"]).sort_values(
            ["trip_id", "stop_sequence"]
        ).to_csv(output / "route_stops.csv", index=False, encoding="utf-8-sig")
        stops[stops["stop_id"].isin(set(stop_times["stop_id"]) | city_stops)].to_csv(
            output / "stops.csv", index=False, encoding="utf-8-sig"
        )
        stop_service = stop_times.merge(selected_trips[["trip_id", "route_short_name"]], on="trip_id").groupby("stop_id").agg(
            trips_day=("trip_id", "size"), routes=("route_short_name", lambda s: " ".join(sorted(set(s))))
        )
        stop_service.to_csv(output / "stop_service.csv", encoding="utf-8-sig")
        shape_ids = set(directions["shape_id"])
        shape_chunks = []
        for chunk in read("shapes.txt", chunksize=CHUNK_SIZE):
            selected = chunk[chunk["shape_id"].isin(shape_ids)]
            if not selected.empty:
                shape_chunks.append(selected)
        if not shape_chunks:
            raise ValueError("No matching GTFS shapes")
        points = pd.concat(shape_chunks, ignore_index=True)
        points["shape_pt_sequence"] = pd.to_numeric(points["shape_pt_sequence"], errors="raise")
        points = points.sort_values("shape_pt_sequence")
        by_shape = {key: value for key, value in points.groupby("shape_id")}
        features = []
        for row in rows:
            if row["shape_id"] not in by_shape:
                raise ValueError(f"Missing GTFS shape {row['shape_id']}")
            shape = by_shape[row["shape_id"]]
            coordinates = [[float(lon), float(lat)] for lon, lat in zip(shape["shape_pt_lon"], shape["shape_pt_lat"])]
            if len(coordinates) < 2:
                raise ValueError(f"GTFS shape {row['shape_id']} has fewer than two points")
            features.append({
                "type": "Feature", "properties": {key: str(value) for key, value in row.items()},
                "geometry": {"type": "LineString", "coordinates": coordinates},
            })
        (output / "route_shapes.geojson").write_text(
            json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8"
        )
    print(f"Extracted {len(rows)} route-directions and {len(touching)} trips for {day}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("day", help="Service date, YYYYMMDD")
    city_argument(parser)
    args = parser.parse_args()
    extract(args.zip, args.output, args.day, CITIES[args.city])


if __name__ == "__main__":
    main()

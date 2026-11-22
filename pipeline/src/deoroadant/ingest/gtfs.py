"""DPMO (Olomouc city transit) GTFS feed.

Outputs (data/raw/gtfs/):
  dpmo-olomouc-cz.zip          the feed as downloaded
  feed/                        extracted text files (own subfolder; data only)
  <table>.parquet              every GTFS table, all columns as strings (original names)
  stops_geo.parquet            stops as points (WGS84)
  route_shapes.parquet         one line per shape_id (from shapes.txt) or per trip pattern
                               (stop sequence) when shapes.txt is absent, with route info

Run: uv run python -I -m deoroadant.ingest.gtfs
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path, PurePosixPath

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString

from ..config import raw_dir
from ..net import download, save_table
from .manifest import Manifest

URL = "https://www.dpmo.cz/doc/dpmo-olomouc-cz.zip"
TABLES = [
    "agency", "stops", "routes", "trips", "stop_times", "calendar", "calendar_dates",
    "shapes", "feed_info", "transfers", "frequencies", "fare_attributes", "fare_rules",
]
MAX_UNCOMPRESSED = 2_000_000_000  # refuse zip bombs


def safe_extract(zpath: Path, dest: Path) -> list[Path]:
    """Extract only plain .txt files, flattened into an empty dest folder (no path traversal)."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    out = []
    with zipfile.ZipFile(zpath) as zf:
        total = sum(i.file_size for i in zf.infolist())
        if total > MAX_UNCOMPRESSED:
            raise RuntimeError(f"archive too large when extracted: {total} bytes")
        for info in zf.infolist():
            name = PurePosixPath(info.filename).name
            if info.is_dir() or not name.lower().endswith(".txt") or name.startswith("."):
                continue
            target = dest / name
            with zf.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            out.append(target)
    return out


def read_gtfs_table(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""], encoding="utf-8-sig")
    df.columns = [c.strip() for c in df.columns]
    return df


def _gtfs_date(s: str | float) -> pd.Timestamp | None:
    return pd.to_datetime(s, format="%Y%m%d", errors="coerce") if isinstance(s, str) else None


def main() -> None:
    out = raw_dir("gtfs")
    man = Manifest(
        source="gtfs",
        title="DPMO GTFS (MHD Olomouc)",
        provider="Dopravní podnik města Olomouce, a.s.",
        licence="unstated (DPMO public feed)",
        catalogue_id="C3",
    )
    zpath = download(URL, out / "dpmo-olomouc-cz.zip")
    files = safe_extract(zpath, out / "feed")
    man.add(name="dpmo-olomouc-cz.zip", url=URL, note=f"extracted to feed/: {sorted(p.name for p in files)}")

    tables: dict[str, pd.DataFrame] = {}
    for p in files:
        name = p.stem.lower()
        df = read_gtfs_table(p)
        tables[name] = df
        save_table(df, out / f"{name}.parquet")
        man.add(name=f"{name}.parquet", url=URL, rows=len(df), note=f"{p.name}, all columns as text")
        print(f"  {name}: {len(df)} rows")
    missing = [t for t in ("stops", "routes", "trips", "stop_times") if t not in tables]
    if missing:
        raise RuntimeError(f"GTFS feed lacks required tables: {missing}")

    # Validity window from calendar / calendar_dates / feed_info.
    starts, ends = [], []
    if "calendar" in tables:
        starts += list(tables["calendar"]["start_date"].map(_gtfs_date))
        ends += list(tables["calendar"]["end_date"].map(_gtfs_date))
    if "calendar_dates" in tables:
        d = tables["calendar_dates"]["date"].map(_gtfs_date)
        starts += list(d)
        ends += list(d)
    vfrom, vto = min(x for x in starts if pd.notna(x)), max(x for x in ends if pd.notna(x))
    fi = tables.get("feed_info")
    if fi is not None and len(fi):
        print(f"  feed_info: {fi.iloc[0].to_dict()}")
    print(f"feed validity (calendar): {vfrom:%Y-%m-%d} -> {vto:%Y-%m-%d}")

    # Stops as points.
    stops = tables["stops"].copy()
    stops["stop_lat"] = pd.to_numeric(stops["stop_lat"], errors="coerce")
    stops["stop_lon"] = pd.to_numeric(stops["stop_lon"], errors="coerce")
    sg = gpd.GeoDataFrame(stops, geometry=gpd.points_from_xy(stops["stop_lon"], stops["stop_lat"]), crs=4326)
    sg = sg[sg.geometry.notna() & ~sg.geometry.is_empty]
    save_table(sg, out / "stops_geo.parquet")
    man.add(name="stops_geo.parquet", url=URL, rows=len(sg), note="stops.txt as WGS84 points")

    # Route geometry.
    routes, trips = tables["routes"], tables["trips"].copy()
    for col in ("direction_id", "trip_headsign", "shape_id"):
        if col not in trips:
            trips[col] = None
    agg = {"n_trips": ("trip_id", "size"), "direction_id": ("direction_id", "first"), "trip_headsign": ("trip_headsign", "first")}
    if "shapes" in tables and len(tables["shapes"]) and trips["shape_id"].notna().any():
        sh = tables["shapes"].copy()
        sh["seq"] = pd.to_numeric(sh["shape_pt_sequence"], errors="coerce")
        sh["lat"] = pd.to_numeric(sh["shape_pt_lat"], errors="coerce")
        sh["lon"] = pd.to_numeric(sh["shape_pt_lon"], errors="coerce")
        sh = sh.sort_values(["shape_id", "seq"])
        lines = sh.groupby("shape_id").apply(lambda g: LineString(zip(g["lon"], g["lat"], strict=True)) if len(g) > 1 else None, include_groups=False)
        geo = gpd.GeoDataFrame({"shape_id": lines.index, "geometry": lines.values}, crs=4326).dropna(subset=["geometry"])
        per_shape = trips.groupby("shape_id").agg(route_id=("route_id", "first"), **agg)
        geo = geo.merge(per_shape, on="shape_id", how="left")
        geo["geometry_source"] = "shapes.txt"
    else:
        st = tables["stop_times"][["trip_id", "stop_id", "stop_sequence"]].copy()
        st["seq"] = pd.to_numeric(st["stop_sequence"], errors="coerce")
        st = st.sort_values(["trip_id", "seq"])
        pattern = st.groupby("trip_id")["stop_id"].agg(tuple).rename("pattern")
        t = trips.merge(pattern, left_on="trip_id", right_index=True)
        pats = t.groupby(["route_id", "pattern"]).agg(**agg).reset_index()
        xy = stops.set_index("stop_id")[["stop_lon", "stop_lat"]]
        pats["geometry"] = pats["pattern"].map(lambda p: LineString(xy.loc[list(p)].to_numpy()) if len(p) > 1 else None)
        pats["shape_id"] = [f"pattern_{i}" for i in range(len(pats))]
        pats["stop_ids"] = pats["pattern"].map(lambda p: " ".join(p))
        geo = gpd.GeoDataFrame(pats.drop(columns="pattern"), geometry="geometry", crs=4326).dropna(subset=["geometry"])
        geo["geometry_source"] = "stop sequence (no shapes.txt)"
    rcols = [c for c in ("route_id", "route_short_name", "route_long_name", "route_type", "route_color") if c in routes]
    geo = geo.merge(routes[rcols], on="route_id", how="left")
    save_table(geo, out / "route_shapes.parquet")
    man.add(name="route_shapes.parquet", url=URL, rows=len(geo), note=f"geometry from {geo['geometry_source'].iloc[0]}")

    rt = routes["route_type"].value_counts().to_dict() if "route_type" in routes else {}
    print(
        f"routes {len(routes)} (route_type {rt}), trips {len(trips)}, stops {len(sg)} "
        f"(bounds {sg.total_bounds.round(4).tolist()}), route geometries {len(geo)} from {geo['geometry_source'].iloc[0]}"
    )
    for it in man.items:
        if it.name in ("calendar.parquet", "calendar_dates.parquet", "trips.parquet", "stop_times.parquet"):
            it.time_from, it.time_to = f"{vfrom:%Y-%m-%d}", f"{vto:%Y-%m-%d}"
    man.items[0].time_from, man.items[0].time_to = f"{vfrom:%Y-%m-%d}", f"{vto:%Y-%m-%d}"
    print(man.save())


if __name__ == "__main__":
    main()

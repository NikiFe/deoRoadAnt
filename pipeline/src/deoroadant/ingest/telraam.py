"""Telraam counters in Olomouc via the key-free dashboard proxy (#32, #33). Licence: CC BY-NC (Telraam).

https://olomouc.digital/wp-json/mobilita/v1/telraam?type=dir&seg=<id>&date=YYYY-MM-DD → one day of hourly
counts for one segment (per direction: pedestrian, bike, car, heavy, night); ~2 s per call. (The /bundle
route returns all three segments plus ENCLOD locations e1 to e3 in one call, but its ENCLOD back-end times out
after 25 s for most past days, so it is used only for the last 14 days, for the ENCLOD part.)

Hours in the bundle are LOCAL time (Europe/Prague): checked against darkness: the "night" counts
(Telraam V2 counts in the dark without classes) switch to classified counts at local sunrise. ``ts`` is
the hour start in UTC, ``hour_local`` the original label. The proxy has no v85 or uptime; with
TELRAAM_API_KEY the official API could add them (not implemented: the proxy is enough).

Raw responses are cached in dir/<segment>/<date>.json and bundles/<date>.json (resumable; the last 2 days
are always re-fetched).
Segment geometry: https://telraam.net/api/segments/id/<id> (no key).

Run: uv run python -I -m deoroadant.ingest.telraam
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import date, datetime, timedelta, timezone

import geopandas as gpd
import pandas as pd
from shapely.geometry import shape

from .. import net
from ..config import CRS_WGS84, raw_dir
from .manifest import Manifest

SOURCE = "telraam"
BUNDLE = "https://olomouc.digital/wp-json/mobilita/v1/bundle"
DIR = "https://olomouc.digital/wp-json/mobilita/v1/telraam"
SEGMENT = "https://telraam.net/api/segments/id/{}"
SEGMENTS = {9000012407: "2026-10-29", 9000009871: "2025-10-30", 9000009799: "2025-10-22"}
START = date(2025, 10, 22)
PAUSE = 0.3


def fetch_dirs(out, end: date) -> None:
    n = 0
    for seg, since in SEGMENTS.items():
        sdir = out / "dir" / str(seg)
        sdir.mkdir(parents=True, exist_ok=True)
        d = max(START, date.fromisoformat(since) - timedelta(days=1))
        while d <= end:
            path = sdir / f"{d:%Y-%m-%d}.json"
            if not path.exists() or d >= end - timedelta(days=1):
                data = net.get_json(DIR, params={"type": "dir", "seg": str(seg), "date": f"{d:%Y-%m-%d}"})
                net.write_json(data, path)
                n += 1
                if n % 50 == 0:
                    print(f"  {seg} {d}", flush=True)
                time.sleep(PAUSE)
            d += timedelta(days=1)
    print(f"telraam: fetched {n} segment-days")


def fetch_bundles(out, start: date, end: date) -> None:
    bdir = out / "bundles"
    bdir.mkdir(exist_ok=True)
    d = start
    while d <= end:
        path = bdir / f"{d:%Y-%m-%d}.json"
        if not path.exists() or d >= end - timedelta(days=1):
            net.write_json(net.get_json(BUNDLE, params={"date": f"{d:%Y-%m-%d}"}), path)
            time.sleep(PAUSE)
        d += timedelta(days=1)


def _to_utc(day: str, hours: list[str]) -> pd.Series:
    local = pd.to_datetime([f"{day} {h}" for h in hours])
    return pd.Series(local.tz_localize("Europe/Prague", ambiguous=False, nonexistent="shift_forward").tz_convert("UTC"))


def _dir_frame(seg, day: str, dd: dict) -> pd.DataFrame | None:
    hours, data = (dd or {}).get("dates") or [], (dd or {}).get("data") or {}
    if not hours or not isinstance(data, dict):
        return None
    df = pd.DataFrame(data)
    df.insert(0, "hour_local", hours)
    df.insert(0, "date_local", day)
    df.insert(0, "segment_id", int(seg))
    df.insert(1, "ts", _to_utc(day, hours).to_numpy())
    return df


def parse_cache(out) -> tuple[pd.DataFrame, pd.DataFrame, list]:
    tel, enc, errors = [], [], []
    for path in sorted((out / "dir").glob("*/*.json")):
        df = _dir_frame(path.parent.name, path.stem, json.loads(path.read_text(encoding="utf-8")))
        if df is not None:
            tel.append(df)
    for path in sorted((out / "bundles").glob("*.json")):
        b = json.loads(path.read_text(encoding="utf-8"))
        day = b.get("date") or path.stem
        for e in b.get("errors") or []:
            errors.append({"date": day, "error": e})
        for loc, payload in ((b.get("enclod") or {}).get("locations") or {}).items():
            hours, data = (payload or {}).get("dates") or [], (payload or {}).get("data") or {}
            if not hours or not isinstance(data, dict):
                continue
            df = pd.DataFrame(data)
            df.insert(0, "hour_local", hours)
            df.insert(0, "date_local", day)
            df.insert(0, "location", loc)
            df.insert(1, "ts", _to_utc(day, hours).to_numpy())
            enc.append(df)
    tel = pd.concat(tel, ignore_index=True)
    for m in ["pedestrian", "bike", "car", "heavy", "night"]:
        tel[m] = tel[f"{m}_lft"].fillna(0) + tel[f"{m}_rgt"].fillna(0)
    # the proxy pads the first/last day with zeros outside the active period; keep rows, flag all-zero hours
    cnt = [c for c in tel.columns if c.endswith(("_lft", "_rgt"))]
    tel["all_zero"] = tel[cnt].fillna(0).sum(axis=1) == 0
    tel = tel.sort_values(["segment_id", "ts"]).drop_duplicates(["segment_id", "ts"]).reset_index(drop=True)
    enc = pd.concat(enc, ignore_index=True) if enc else pd.DataFrame(columns=["location", "ts"])
    enc = enc.sort_values(["location", "ts"]).drop_duplicates(["location", "ts"])
    return tel, enc.reset_index(drop=True), errors


def fetch_segments(out) -> gpd.GeoDataFrame:
    rows = []
    for seg, since in SEGMENTS.items():
        g = net.get_json(SEGMENT.format(seg))
        f = (g.get("features") or [{}])[0]
        p = f.get("properties") or {}
        inst = p.get("instances") or [{}]
        rows.append({
            "segment_id": seg, "timezone": p.get("timezone"), "expected_since": since,
            "first_data_package": min((i.get("first_data_package") for i in inst if i.get("first_data_package")), default=None),
            "last_data_package": max((i.get("last_data_package") for i in inst if i.get("last_data_package")), default=None),
            "instances": json.dumps(inst), "geometry": shape(f["geometry"]) if f.get("geometry") else None,
        })
        time.sleep(PAUSE)
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_WGS84)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--full", action="store_true", help="no-op (kept for a uniform interface); all days are always fetched")
    ap.parse_args(argv)
    out = raw_dir(SOURCE)
    today = datetime.now(timezone.utc).date()
    fetch_dirs(out, today)
    fetch_bundles(out, today - timedelta(days=13), today)
    tel, enc, errors = parse_cache(out)
    seg = fetch_segments(out)

    man = Manifest(source=SOURCE, title="Telraam – tři senzory v Olomouci (přes dashboard mobility)",
                   provider="Telraam (data), olomouc.digital (proxy); ENCLOD locations e1–e3 via the same proxy",
                   licence="CC BY-NC (Telraam)", catalogue_id="#32, #33")
    net.save_table(tel, out / "telraam_hourly.parquet")
    net.save_table(enc, out / "enclod_hourly.parquet")
    net.save_table(seg, out / "segments.parquet")
    if errors:
        net.save_table(pd.DataFrame(errors), out / "bundle_errors.parquet")
    active = tel[~tel.all_zero]
    man.add(name="telraam_hourly.parquet", url=DIR + "?type=dir&seg=<id>&date=<YYYY-MM-DD>", rows=len(tel), time_from=str(active.ts.min()),
            time_to=str(active.ts.max()), note="per segment × hour (UTC ts, local label); *_lft/_rgt directions + totals; no v85/uptime in proxy")
    man.add(name="enclod_hourly.parquet", url=BUNDLE, rows=len(enc), time_from=str(enc.ts.min()), time_to=str(enc.ts.max()),
            note="ENCLOD locations e1-e3 from the bundle, last 14 days only (location mapping not given by the proxy)")
    man.add(name="segments.parquet", url=SEGMENT.format("<id>"), rows=len(seg), note="segment geometry (MultiLineString)")
    man.save()
    for s, g in active.groupby("segment_id"):
        print(f"segment {s}: {len(g)} active hours, {g.ts.min()} → {g.ts.max()}, cars {int(g.car.sum())}, "
              f"peds {int(g.pedestrian.sum())}, bikes {int(g.bike.sum())}")
    print(f"enclod: {len(enc)} rows; bundle errors: {len(errors)}")


if __name__ == "__main__":
    main()

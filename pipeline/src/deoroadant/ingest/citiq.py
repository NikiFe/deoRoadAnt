"""CITIQ / EnCLOD sensor network of Olomouc (#2, #5, #8, #9, #10).

(a) Organiser ZIP "traffic sensors 15-min" (Drive): DM-243CLK magnetometers, one device per lane,
    15-min + hourly, length/speed classes, sensor GeoJSON with micro-zones, metadata.
(b) Organiser ZIP "weather stations": cleaned air temperature of 10 stations, 15-min, + invalid periods.
(c) CITIQ public API (no key), https://iot.citiq.cloud/portal/api/v2/view/<slug>/:
    olomouc-traffic-gates     hourly gate (parking-zone access) counts since 2024-09-10, ≤30 days per call,
                              slow server (~100 s per 30 days) → resumable windows (gates_hourly/_done.json)
    dopravni-senzory-olomouc  15-min, 41 devices (16 calibrated), from the end of the ZIP data to now, 1-day calls
    dopravni-brany-olomouc    15-min entry/exit of the 4 calibrated gates
    olomouc-traffic, verejny-prehled-teploty   last-value GeoJSON → device coordinates / metadata

Downloaded archives are extracted into their own new subdirectories and only parsed (never executed).
API timestamps are window ends (InfluxDB aggregateWindow); ``ts`` below is the interval START, the
original stamp is kept as ``ts_end``.

Quota: anonymous access is throttled after roughly 50 requests per day (HTTP 429, Retry-After ≈ 22 h).
Requests are never retried blindly on 429: a part stops and keeps its progress, or with --wait the
process sleeps until the quota resets. A free portal key in CITIQ_TOKEN is sent as 'Api-Key' if set.

Run:  uv run python -I -m deoroadant.ingest.citiq                 # everything but the long gate history
      uv run python -I -m deoroadant.ingest.citiq --full          # + gate history 2024-09 → now
      uv run python -I -m deoroadant.ingest.citiq --parts gates --wait   # resume gates through a 429 lock
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import geopandas as gpd
import httpx
import pandas as pd
from shapely.geometry import shape

from .. import net
from ..config import CRS_WGS84, raw_dir
from .manifest import Item, Manifest

SOURCE = "citiq"
API = "https://iot.citiq.cloud/portal/api/v2/view/"
ZIPS = {
    "traffic": ("1LpWseVpjV87LKWYda9GyxdXIl40FwuAc", "traffic_sensors_15min.zip"),
    "weather": ("1qdliOGMR1jQQ4a03dtSYf0Jo1c-d6CIJ", "weather_stations.zip"),
}
GATES_START = datetime(2024, 9, 1, tzinfo=timezone.utc)
PAUSE = 0.5
CALIBRATED_SITES = ["Štítného", "tř. Svornosti2", "Krapkova2", "Zamenhofova", "Na Vozovce", "Na Vozovce2",
                    "Nezvalova", "Eduarda Husserla"]

COLS_15M = {
    "cas": "ts", "uuid": "sensor_id", "dev_eui": "dev_eui", "profil_id": "profil_id", "profil_nazev": "profil_nazev",
    "pruh": "lane", "pruh_typ": "lane_type", "rychlostni_limit": "speed_limit", "azimut": "azimuth",
    "intenzita_celkem": "total", "smer_hlavni": "dir_main", "smer_protismer": "dir_opposite",
    "delka_kategorie_0": "len0_car", "delka_kategorie_1": "len1_van", "delka_kategorie_2": "len2_truck_bus",
    "delka_kategorie_3": "len3_heavy", "rychlost_kategorie_0": "speed0_lt30", "rychlost_kategorie_1": "speed1_30_50",
    "rychlost_kategorie_2": "speed2_50_70", "rychlost_kategorie_3": "speed3_gt70",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def zstamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- ZIPs


def fetch_zip(out: Path, key: str) -> Path:
    """Download (once) and extract into extract_<key>/ (a new directory; reused if already there)."""
    fid, name = ZIPS[key]
    zpath = out / "zip" / name
    if not zpath.exists():
        net.drive_download(fid, zpath)
    dest = out / f"extract_{key}"
    if not dest.exists():
        tmp = out / f".extract_{key}.tmp"
        tmp.mkdir(parents=True, exist_ok=False)
        with zipfile.ZipFile(zpath) as zf:
            root = tmp.resolve()
            for info in zf.infolist():
                target = (tmp / info.filename).resolve()
                if not str(target).startswith(str(root)):
                    raise RuntimeError(f"unsafe path in zip: {info.filename}")
            zf.extractall(tmp)
        tmp.rename(dest)
    return dest


def _listcol(v):
    return ",".join(map(str, v)) if isinstance(v, list) else v


def parse_traffic_zip(out: Path, man: Manifest, calibrated: set[str]) -> pd.DataFrame:
    root = next(fetch_zip(out, "traffic").glob("*/"))
    url = f"https://drive.google.com/file/d/{ZIPS['traffic'][0]}"

    # sensors: GeoJSON (keeps micro-zone links) + metadata
    gj = json.loads((root / "dopravni_senzory_olomouc.geojson").read_text(encoding="utf-8"))
    rows = []
    for f in gj["features"]:
        p = {k: _listcol(v) for k, v in f["properties"].items()}
        rows.append({**p, "geometry": shape(f["geometry"])})
    sensors = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_WGS84)
    sensors = sensors.rename(columns={"uuid": "sensor_id", "pruh": "lane", "pruh_typ": "lane_type"})
    for c in ["datum_instalace", "prvni_zaznam_db", "datum_od_validni", "datum_do"]:
        if c in sensors:
            sensors[c] = pd.to_datetime(sensors[c], utc=True, format="ISO8601")
    inst = pd.read_csv(root / "Explore-data-11_19_2026, 12_05_52 PM.csv", encoding="utf-8-sig", dtype=str)
    inst["date_installed"] = pd.to_datetime(pd.to_numeric(inst["dateInstalled"], errors="coerce"), unit="ms", utc=True)
    inst = inst.rename(columns={"uuid": "sensor_id", "mid": "mid", "nick": "nick"}).drop(columns=["dateInstalled"])
    sensors = sensors.merge(inst[["sensor_id", "mid", "nick"]], on="sensor_id", how="left")
    sensors["calibrated"] = sensors["sensor_id"].isin(calibrated)
    net.save_table(sensors, out / "sensors.parquet")
    net.save_table(inst, out / "sensor_installs.parquet")
    man.add(name="sensors.parquet", url=url, rows=len(sensors),
            note="one row per lane device (sensor_id = uuid); profil_id, lane, micro-zones, calibrated flag")
    man.add(name="sensor_installs.parquet", url=url, rows=len(inst), note="mid ↔ uuid ↔ nick, install date")

    # original GIS feed of profiles (192 incl. non-public)
    feed = json.loads((root / "original_traffic_gis_feed.json").read_text(encoding="utf-8"))
    frows = []
    for f in feed["features"]:
        p = {k: _listcol(v) for k, v in f["properties"].items() if not isinstance(v, dict)}
        frows.append({**p, "geometry": shape(f["geometry"]) if f.get("geometry") else None})
    fdf = gpd.GeoDataFrame(frows, geometry="geometry", crs=CRS_WGS84)
    fdf = fdf.drop(columns=[c for c in fdf.columns if fdf[c].map(lambda v: isinstance(v, (list, dict))).any()])
    net.save_table(fdf, out / "profiles_gis_feed.parquet")
    man.add(name="profiles_gis_feed.parquet", url=url, rows=len(fdf), note="CITIQ GIS feed of traffic profiles (id = profil_id)")

    # 15-min per-sensor CSVs → one tidy table
    frames = []
    for csv in sorted((root / "senzory_15m").glob("*.csv")):
        frames.append(pd.read_csv(csv, dtype={"uuid": str, "dev_eui": str, "profil_nazev": str, "pruh": str}))
    df = pd.concat(frames, ignore_index=True).rename(columns=COLS_15M)
    df["ts"] = pd.to_datetime(df["ts"], utc=True, format="ISO8601")
    df["calibrated"] = df["sensor_id"].isin(calibrated)
    df = df.drop_duplicates(["sensor_id", "ts"]).sort_values(["sensor_id", "ts"]).reset_index(drop=True)
    net.save_table(df, out / "traffic_15min.parquet")
    man.add(name="traffic_15min.parquet", url=url, rows=len(df), time_from=str(df.ts.min()), time_to=str(df.ts.max()),
            note="per lane device, 15-min, ts = interval start UTC; classes reliable only where calibrated")

    h = pd.read_csv(root / "COMBINED_doprava_senzory_olomouc_1h.csv", dtype={"uuid": str, "dev_eui": str})
    h = h.rename(columns=COLS_15M)
    h["ts"] = pd.to_datetime(h["ts"], utc=True, format="ISO8601")
    h["calibrated"] = h["sensor_id"].isin(calibrated)
    net.save_table(h, out / "traffic_1h.parquet")
    man.add(name="traffic_1h.parquet", url=url, rows=len(h), time_from=str(h.ts.min()), time_to=str(h.ts.max()),
            note="organiser hourly aggregate of the same sensors")
    print(f"traffic zip: {len(sensors)} sensors ({sensors.calibrated.sum()} calibrated), 15-min {len(df)} rows "
          f"{df.ts.min()} → {df.ts.max()}, hourly {len(h)} rows")
    return df


def parse_weather_zip(out: Path, man: Manifest) -> None:
    root = next(fetch_zip(out, "weather").glob("*/"))
    url = f"https://drive.google.com/file/d/{ZIPS['weather'][0]}"
    df = pd.read_csv(root / "COMBINED_data_cele_obdobi_202506_202611.csv")
    df.columns = ["ts", "station", "station_id", "temp_c"]
    # Naive stamps are UTC: checked against the CC0 ArcGIS weather table (median |diff| 0.19 °C at lag 0, 0.8 °C at 1 h).
    df["ts"] = pd.to_datetime(df["ts"]).dt.tz_localize("UTC")
    df = df.sort_values(["station_id", "ts"]).reset_index(drop=True)
    net.save_table(df, out / "weather_stations_15min.parquet")
    inv = json.loads((root / "invalid_periods.json").read_text(encoding="utf-8"))
    inv = pd.DataFrame(inv)
    for c in ["start", "end"]:
        inv[c] = pd.to_datetime(inv[c]).dt.tz_localize("UTC")
    inv["priznaky"] = inv["priznaky"].map(lambda v: " | ".join(v) if isinstance(v, list) else v)
    net.save_table(inv.rename(columns={"uuid": "station_id", "meteostanice": "station"}), out / "weather_invalid_periods.parquet")
    man.add(name="weather_stations_15min.parquet", url=url, rows=len(df), time_from=str(df.ts.min()),
            time_to=str(df.ts.max()), note="cleaned air temperature, 10 stations; invalid periods already removed")
    man.add(name="weather_invalid_periods.parquet", url=url, rows=len(inv), note="removed maintenance/storage periods")
    print(f"weather zip: {len(df)} rows, {df.station_id.nunique()} stations, {df.ts.min()} → {df.ts.max()}")


# --------------------------------------------------------------------------- API


class Throttled(RuntimeError):
    """CITIQ answered 429; the anonymous quota is small (~50 requests/day, then a ~22 h lock)."""

    def __init__(self, retry_after: int):
        super().__init__(f"CITIQ throttled, retry after {retry_after} s ({retry_after / 3600:.1f} h)")
        self.retry_after = retry_after


WAIT_ON_THROTTLE = False  # set by --wait: sleep through a 429 instead of stopping


def api_get(url: str, params: dict | None = None):
    """GET JSON from CITIQ. Optional CITIQ_TOKEN env var → 'Authorization: Api-Key …' (higher quota).

    No blind retries on 429 (they would burn quota): either stop (Throttled) or sleep Retry-After (--wait).
    """
    headers = {}
    token = os.environ.get("CITIQ_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Api-Key {token}"
    for attempt in range(6):
        try:
            r = net.client().get(url, params=params, headers=headers)
        except httpx.TransportError:
            time.sleep(5 * 2**attempt)
            continue
        if r.status_code == 429:
            wait = int(r.headers.get("retry-after", "3600") or 3600)
            if WAIT_ON_THROTTLE and wait < 30 * 3600:
                print(f"  throttled: sleeping {wait / 3600:.1f} h until the quota resets", flush=True)
                time.sleep(wait + 60)
                continue
            raise Throttled(wait)
        if r.status_code >= 500:
            time.sleep(5 * 2**attempt)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"CITIQ request failed repeatedly: {url} {params}")


def api_json(slug: str, **params):
    return api_get(f"{API}{slug}/", params={"format": "json", **params})


def _results_to_wide(resp: dict, window: timedelta) -> pd.DataFrame:
    recs = []
    for res in resp.get("results") or []:
        sid, name = res.get("source_identifier"), res.get("object_name")
        for m in res.get("measurements") or []:
            key = re.sub(r"_(sum|mean|diff)$", "", m["key"])
            for v in m.get("values") or []:
                recs.append((sid, name, v["point"]["time"], key, v["point"]["value"]))
    if not recs:
        return pd.DataFrame()
    long = pd.DataFrame(recs, columns=["source_id", "object_name", "ts_end", "key", "value"])
    wide = long.pivot_table(index=["source_id", "object_name", "ts_end"], columns="key", values="value",
                            aggfunc="first").reset_index()
    wide.columns.name = None
    wide["ts_end"] = pd.to_datetime(wide["ts_end"], utc=True, format="ISO8601")
    wide.insert(2, "ts", wide["ts_end"] - window)
    return wide


CC0_FROM = datetime(2025, 10, 1, tzinfo=timezone.utc)  # traffic_profiles (CC0, 15-min) covers these gates
CC0_TO = datetime(2026, 5, 19, tzinfo=timezone.utc)


def _load_done(gdir: Path) -> list[tuple[datetime, datetime]]:
    path = gdir / "_done.json"
    if path.exists():
        return [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in json.loads(path.read_text())]
    done = []  # first scheme: one file per calendar month (YYYY-MM.parquet)
    for f in sorted(gdir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].parquet")):
        m0 = datetime.strptime(f.stem, "%Y-%m").replace(tzinfo=timezone.utc)
        done.append((m0, datetime(m0.year + (m0.month == 12), m0.month % 12 + 1, 1, tzinfo=timezone.utc)))
    return done


def _save_done(gdir: Path, done) -> None:
    (gdir / "_done.json").write_text(json.dumps([(a.isoformat(), b.isoformat()) for a, b in sorted(done)]))


def _missing_windows(start: datetime, end: datetime, done, max_days: int = 30):
    """Gaps of [start, end) not covered by done, cut into ≤max_days windows; the period after the CC0
    table first, then before it, the CC0-covered period last (only a cross-check there)."""
    gaps, t = [], start
    for a, b in sorted(done):
        if a > t:
            gaps.append((t, min(a, end)))
        t = max(t, b)
    if t < end:
        gaps.append((t, end))
    cut = []  # split gaps at the CC0 period bounds so the priorities below are exact
    for a, b in gaps:
        pts = [a] + [x for x in (CC0_FROM, CC0_TO) if a < x < b] + [b]
        cut += list(zip(pts[:-1], pts[1:]))
    wins = []
    for a, b in cut:
        while a < b:
            w = min(a + timedelta(days=max_days), b)
            wins.append((a, w))
            a = w
    prio = lambda w: 0 if w[0] >= CC0_TO else (1 if w[1] <= CC0_FROM else 2)
    return sorted(wins, key=lambda w: (prio(w), w[0]))


def fetch_gates(out: Path, man: Manifest, start: datetime) -> None:
    """Hourly gate counts in ≤30-day windows (resumable via gates_hourly/_done.json)."""
    meta_path = out / "gates_metadata.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    else:
        meta = api_get(f"{API}olomouc-traffic-gates/metadata/")
        net.write_json(meta, meta_path)
    gates = pd.DataFrame([{"gate_pk": g["id"], "source_id": g["influxdb_uuid"], "name": g["name"],
                           "lon": g["location"]["lon"], "lat": g["location"]["lat"]} for g in meta["gates"]])
    gates = gpd.GeoDataFrame(gates, geometry=gpd.points_from_xy(gates.lon, gates.lat), crs=CRS_WGS84)
    net.save_table(gates, out / "gates.parquet")
    gdir = out / "gates_hourly"
    gdir.mkdir(exist_ok=True)
    now = utcnow().replace(minute=0, second=0, microsecond=0)  # whole hours only
    done = _load_done(gdir)
    try:
        for w0, w1 in _missing_windows(start, now, done):
            t0 = time.time()
            resp = api_json("olomouc-traffic-gates", start=zstamp(w0), stop=zstamp(w1))
            df = _results_to_wide(resp, timedelta(hours=1))
            if not df.empty:
                df = df[(df.ts >= w0) & (df.ts < w1)].drop_duplicates(["source_id", "ts"])
            complete = w1 <= now - timedelta(hours=6)
            path = gdir / f"w_{w0:%Y%m%d}_{f'{w1:%Y%m%d}' if complete else 'open'}.parquet"
            df.to_parquet(path.with_suffix(".tmp"), index=False)
            path.with_suffix(".tmp").replace(path)
            if complete:
                done.append((w0, w1))
                _save_done(gdir, done)
            print(f"gates {w0:%Y-%m-%d}..{w1:%Y-%m-%d}: {len(df)} rows, {time.time() - t0:.0f}s", flush=True)
            time.sleep(PAUSE)
    except Throttled as exc:
        print(f"gates: stopped early ({exc}). Re-run later (or with --wait / CITIQ_TOKEN); progress is kept.")
    _save_done(gdir, done)
    build_gates(out, man, start, now)


def build_gates(out: Path, man: Manifest, start: datetime = GATES_START, now: datetime | None = None) -> None:
    """Combine the window files into gates_hourly.parquet (no network)."""
    now = now or utcnow().replace(minute=0, second=0, microsecond=0)
    gdir = out / "gates_hourly"
    gates = gpd.read_parquet(out / "gates.parquet")
    done = _load_done(gdir)
    files = sorted(gdir.glob("*.parquet"))
    allg = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True).drop_duplicates(["source_id", "ts"])
    allg = allg.drop(columns=[c for c in ["gate_pk", "name"] if c in allg]).merge(
        gates[["source_id", "gate_pk", "name"]], on="source_id", how="left").sort_values(["source_id", "ts"])
    net.save_table(allg, out / "gates_hourly.parquet")
    missing = _missing_windows(start, now, done)
    note = "hourly, ts = hour start; gate_increment_value = net in−out; len*_speed* class counts"
    if missing:
        note += f"; NOT YET FETCHED: {len(missing)} windows, e.g. {missing[0][0]:%Y-%m-%d}..{missing[-1][1]:%Y-%m-%d}"
    man.add(name="gates.parquet", url=f"{API}olomouc-traffic-gates/metadata/", rows=len(gates),
            note="gate source_id = influxdb_uuid = PROFIL_ID of the CC0 traffic-profile table")
    man.add(name="gates_hourly.parquet", url=f"{API}olomouc-traffic-gates/", rows=len(allg),
            time_from=str(allg.ts.min()), time_to=str(allg.ts.max()), note=note)
    print(f"gates: {len(allg)} rows, {allg.source_id.nunique()} gates, {allg.ts.min()} → {allg.ts.max()}; "
          f"{len(missing)} windows still missing")


def fetch_api_sensors(out: Path, man: Manifest, start: datetime) -> set[str]:
    """dopravni-senzory-olomouc in 1-day calls from `start` to now; returns calibrated sensor ids."""
    sdir = out / "api_sensors_15min"
    sdir.mkdir(exist_ok=True)
    now = utcnow().replace(minute=0, second=0, microsecond=0)  # whole windows only
    day = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    devs_path = out / "api_sensor_devices.parquet"
    names = {}
    if devs_path.exists():
        d0 = pd.read_parquet(devs_path)
        names = dict(zip(d0.sensor_id, d0.device_name))
    try:
        _fetch_api_days(sdir, day, now, names)
    except Throttled as exc:
        print(f"api sensors: stopped early ({exc}); keeping what is on disk")
    if not names:
        raise RuntimeError("no device list for dopravni-senzory-olomouc yet")
    devs = pd.DataFrame({"sensor_id": list(names), "device_name": list(names.values())})
    devs["calibrated"] = ~devs["device_name"].str.endswith("_RF")
    net.save_table(devs, devs_path)
    return _save_api_sensors(out, man, sdir, devs)


def _fetch_api_days(sdir: Path, day: datetime, now: datetime, names: dict) -> None:
    while day < now:
        nxt = min(day + timedelta(days=1), now)
        path = sdir / f"{day:%Y-%m-%d}.parquet"
        complete = day + timedelta(days=1) <= now - timedelta(hours=6)
        if not (path.exists() and complete):
            resp = api_json("dopravni-senzory-olomouc", start=zstamp(day), stop=zstamp(nxt))
            for r in resp.get("results") or []:
                names[r["source_identifier"]] = r["object_name"]
            df = _results_to_wide(resp, timedelta(minutes=15))
            if not df.empty:
                df = df[(df.ts >= day) & (df.ts < nxt)]
            df.to_parquet(path, index=False)
            print(f"  api sensors {day:%Y-%m-%d}: {len(df)} rows", flush=True)
            time.sleep(PAUSE)
        day = nxt


def _save_api_sensors(out: Path, man: Manifest, sdir: Path, devs: pd.DataFrame) -> set[str]:
    allp = pd.concat([pd.read_parquet(f) for f in sorted(sdir.glob("*.parquet"))], ignore_index=True)
    allp = allp.rename(columns={"source_id": "sensor_id"})
    allp["calibrated"] = allp["sensor_id"].isin(set(devs.loc[devs.calibrated, "sensor_id"]))
    net.save_table(allp, out / "api_sensors_15min.parquet")
    url = f"{API}dopravni-senzory-olomouc/"
    man.add(name="api_sensor_devices.parquet", url=url, rows=len(devs), note="device name ending _RF = refurbished, not calibrated")
    man.add(name="api_sensors_15min.parquet", url=url, rows=len(allp), time_from=str(allp.ts.min()),
            time_to=str(allp.ts.max()), note="15-min continuation of the ZIP for the 41 API devices; ts = interval start")
    print(f"api sensors: {len(devs)} devices ({devs.calibrated.sum()} calibrated), {len(allp)} rows "
          f"{allp.ts.min()} → {allp.ts.max()}")
    return set(devs.loc[devs.calibrated, "sensor_id"])


def fetch_brany(out: Path, man: Manifest) -> None:
    stop = utcnow().replace(minute=0, second=0, microsecond=0)
    try:
        resp = api_json("dopravni-brany-olomouc", start="2026-01-01T00:00:00Z", stop=zstamp(stop))
    except Throttled as exc:
        print(f"calibrated gates: skipped ({exc}); keeping the previous file")
        return
    df = _results_to_wide(resp, timedelta(minutes=15))
    df = df[df.ts_end.dt.second.eq(0) & df.ts_end.dt.minute.isin([0, 15, 30, 45])]  # whole windows only
    net.save_table(df, out / "calibrated_gates_15min.parquet")
    man.add(name="calibrated_gates_15min.parquet", url=f"{API}dopravni-brany-olomouc/", rows=len(df),
            time_from=str(df.ts.min()), time_to=str(df.ts.max()),
            note="4 calibrated gates (Krapkova2, Zamenhofova, Nezvalova, Eduarda Husserla), entry/exit/total; sparse (zero rows missing)")
    print(f"calibrated gates: {len(df)} rows, {df.ts.min()} → {df.ts.max()}")


def fetch_last_value_geo(out: Path, man: Manifest) -> None:
    for slug in ["olomouc-traffic", "verejny-prehled-teploty"]:
        try:
            g = api_get(f"{API}{slug}/", params={"format": "geojson"})
        except Throttled as exc:
            print(f"{slug}: skipped ({exc}); keeping the previous file")
            continue
        rows = []
        for f in g.get("features") or []:
            p = dict(f.get("properties") or {})
            p.pop("measurements", None)
            lv = p.pop("last_value", None) or {}
            p = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v) for k, v in p.items()}
            p.update({f"last_{k.replace('device_frmpayload_data_', '')}": v for k, v in lv.items()})
            rows.append({"feature_id": f.get("id"), **p, "geometry": shape(f["geometry"]) if f.get("geometry") else None})
        gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_WGS84)
        gdf = gdf.dropna(axis=1, how="all")
        if "name" in gdf:
            gdf["calibrated"] = ~gdf["name"].astype(str).str.endswith("_RF")
        name = f"devices_{slug.replace('-', '_')}.parquet"
        net.save_table(gdf, out / name)
        man.add(name=name, url=f"{API}{slug}/?format=geojson", rows=len(gdf), note="last-value view: device coordinates + metadata")
        print(f"{slug}: {len(gdf)} devices")


# --------------------------------------------------------------------------- main

PARTS = ["api_sensors", "zip", "weather", "brany", "geo"]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parts", default=",".join(PARTS),
                    help="comma list of: " + ",".join(PARTS + ["gates", "gates_build"]) + " (gates_build = no network)")
    ap.add_argument("--full", action="store_true", help="also fetch the gate history since 2024-09 (slow)")
    ap.add_argument("--gates-from", default=None, help="YYYY-MM-DD start for gates (default 2024-09-01)")
    ap.add_argument("--wait", action="store_true", help="on HTTP 429 sleep until the quota resets instead of stopping")
    args = ap.parse_args(argv)
    global WAIT_ON_THROTTLE
    WAIT_ON_THROTTLE = args.wait
    parts = [p.strip() for p in args.parts.split(",") if p.strip()]
    if args.full and "gates" not in parts:
        parts.append("gates")

    out = raw_dir(SOURCE)
    man = Manifest(source=SOURCE, title="Senzorová síť CITIQ / EnCLOD Olomouc (doprava, brány, meteo)",
                   provider="statutární město Olomouc / EnCLOD, CITIQ (iot.citiq.cloud) + organiser ZIPs",
                   licence="unstated (city sensor network; organiser-provided hackathon data)",
                   catalogue_id="#2, #5, #8, #9, #10")
    mpath = out / "_manifest.json"
    if mpath.exists():
        man.items = [Item(**i) for i in json.loads(mpath.read_text(encoding="utf-8")).get("items", [])]

    def run(prefixes, fn, *a):
        before = [i for i in man.items if i.name.startswith(prefixes)]
        man.items = [i for i in man.items if not i.name.startswith(prefixes)]
        r = fn(*a)
        added = {i.name for i in man.items if i.name.startswith(prefixes)}
        man.items += [i for i in before if i.name not in added]  # parts skipped by throttling keep their entry
        man.save()
        return r

    calibrated: set[str] = set()
    if "api_sensors" in parts or "zip" in parts:
        # the API pull starts at the start of the last ZIP day (overlap for validation)
        zip_end = datetime(2026, 11, 19, tzinfo=timezone.utc)
        if (out / "traffic_15min.parquet").exists():
            zip_end = pd.read_parquet(out / "traffic_15min.parquet", columns=["ts"]).ts.max().to_pydatetime()
        if "api_sensors" in parts:
            calibrated = run(("api_sensor",), fetch_api_sensors, out, man, zip_end)
        elif (out / "api_sensor_devices.parquet").exists():
            d = pd.read_parquet(out / "api_sensor_devices.parquet")
            calibrated = set(d.loc[d.calibrated, "sensor_id"])
    if "zip" in parts:
        run(("sensor", "profiles_gis", "traffic_"), parse_traffic_zip, out, man, calibrated)
    if "weather" in parts:
        run(("weather",), parse_weather_zip, out, man)
    if "brany" in parts:
        run(("calibrated_gates",), fetch_brany, out, man)
    if "geo" in parts:
        run(("devices_",), fetch_last_value_geo, out, man)
    if "gates" in parts:
        start = datetime.fromisoformat(args.gates_from).replace(tzinfo=timezone.utc) if args.gates_from else GATES_START
        run(("gates",), fetch_gates, out, man, start)
    elif "gates_build" in parts:
        run(("gates",), build_gates, out, man)
    man.save()


if __name__ == "__main__":
    main()

"""City sensor portal Invipo (data-ol.invipo.partners), no auth, ODbL, attribution "statutární město Olomouc" (#24, B).

All calls: POST https://data-ol.invipo.partners/api/datasets/v2/<path> with a JSON body.

Parts (``--parts``, comma separated; default = all quick parts):
  meta         traffic-control/items (includeMeta) → controllers.parquet, detectors.parquet
  incidents    traffic-events/incidents (NDIC feed since 2022-11) → incidents_all.parquet, incidents.parquet (dedup)
  parking      parking/items + v1 city-dashboard/parking/list (snapshot with last-24h and typical profiles)
  counters     traffic-counters/history-total, hourly class totals (one aggregate series, from 2026-10-05)
  environment  environment-monitoring/items + /history (hourly, per item, since 2025-06)
  detectors    traffic-control/reports/aggregated-detector-data, 10-min veh/h per detector (since 2026-04-01),
               resumable: one parquet per month × controller × group; vehicle detectors first. Added by --full.
  hourly       rebuild detector_hourly.parquet from the 10-min files on disk (runs after detectors).

Run:  uv run python -I -m deoroadant.ingest.invipo            # quick parts (~1 min)
      uv run python -I -m deoroadant.ingest.invipo --full     # + detector history (~40 min, resumable)
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import shape

from .. import net
from ..config import CRS_WGS84, raw_dir
from .manifest import Item, Manifest

SOURCE = "invipo"
API = "https://data-ol.invipo.partners/api/datasets/"
V2 = API + "v2/"
LICENCE = "ODbL (attribution: statutární město Olomouc)"

DETECTOR_START = datetime(2026, 4, 1, tzinfo=timezone.utc)  # first 10-min interval: 2026-04-01 14:30Z
ENV_START = datetime(2025, 6, 1, tzinfo=timezone.utc)
INCIDENTS_FROM = "2022-11-01T00:00:00.000Z"
PAUSE = 0.1
ROWS_PER_CALL = 40_000  # detector rows per request; sets the window length per controller


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def post(path: str, body: dict, api: str = V2):
    return net.post_json(api + path, body)


# --------------------------------------------------------------------------- detector names

_SKIP = re.compile(r"rez|empty|dve.e|extern|hasici|^\d", re.I)
_VEH_ALIAS = re.compile(r"^D[a-z]{1,3}\d*_(?P<sig>[VS])(?P<grp>[A-Z])(?P<d1>\d)?(?P<d2>\d)?$")
_VEH = re.compile(r"^D(?P<sig>[VS])(?P<grp>[A-Z])(?P<d1>\d)?(?P<d2>\d)?(?P<suffix>|[ _].*|[´'a]|vzd|vj)$", re.I)
_TRAM = re.compile(r"^(DT|DAT|DdT|DsT|DzT|DssT|DvzT|DKT|EOVT|VDT|DPr?mT)")
_PED = re.compile(r"^(DP|Dvyz?P|dp|Dp[a-z]_P)", re.I)
_CYC = re.compile(r"^DC", re.I)
_BUS = re.compile(r"^DAV")


def parse_detector(name: str) -> dict:
    """Classify a detector by its signal-plan name.

    D + V/S (vehicle / arrow-signal vehicle group) + signal-group letter + two digits. The digit order was
    checked against May 2026 counts at all reporting intersections: detectors sharing the SECOND digit
    count the same stream (e.g. at 135 Pražská x tř. Míru DVE21/DVE31/DVE41 and DVH21/31/41 agree within
    0-5 %, corr 0.97-0.99), detectors sharing the first digit do not. So DVA21 = vehicle, group A,
    position 2 along the lane (1 = nearest the stop line), lane 1; one detector per lane = position 1
    (or the lowest present). A single digit (DVA1) is taken as the lane.
    DP* pedestrian push-button, DC* cyclist, DT*/DAT* tram (DAT = tram priority check-in/out),
    DAV* bus priority (virtual), everything else 'other'.
    """
    out = {"kind": "other", "signal_type": None, "approach": None, "lane": None, "det_index": None, "suffix": None}
    n = (name or "").strip()
    if not n or _SKIP.search(n) and not _VEH.match(n):
        return out
    m = _VEH_ALIAS.match(n)
    if m:
        out.update(kind="vehicle", signal_type=m["sig"], approach=m["grp"], suffix="alias")
    elif (m := _VEH.match(n)) and not n.lower().startswith(("dve?e", "dveře")):
        out.update(kind="vehicle", signal_type=m["sig"].upper(), approach=m["grp"].upper(), suffix=m["suffix"] or None)
    else:
        if _TRAM.match(n):
            out["kind"] = "tram"
        elif _BUS.match(n):
            out["kind"] = "bus"
        elif _PED.match(n):
            out["kind"] = "pedestrian"
        elif _CYC.match(n):
            out["kind"] = "cyclist"
        return out
    d1, d2 = m["d1"], m["d2"]
    if d1 and d2:
        out["det_index"], out["lane"] = int(d1), int(d2)
    elif d1:
        out["lane"] = int(d1)
    return out


# --------------------------------------------------------------------------- meta


def fetch_meta(out: Path, man: Manifest) -> tuple[pd.DataFrame, pd.DataFrame]:
    items = post("traffic-control/items", {"includeMeta": True})
    net.write_json(items, out / "traffic_control_items.json")
    ctrl_rows, det_rows = [], []
    for it in items:
        meta = it.get("meta") or {}
        lon, lat = (it.get("position") or {}).get("coordinates", [None, None])[:2]
        sgroups = [g.get("name") for g in meta.get("signalGroups") or []]
        dets = meta.get("detectors") or []
        ctrl_rows.append(
            {
                "item_id": it["id"],
                "controller_guid": meta.get("guid"),
                "controller_code": None if meta.get("controllerId") is None else str(meta.get("controllerId")),
                "name": it.get("name"),
                "producer": it.get("producer"),
                "protocol": meta.get("protocol"),
                "operating_status": it.get("operatingStatus"),
                "n_detectors": len(dets),
                "signal_groups": ",".join(g for g in sgroups if g),
                "lon": lon,
                "lat": lat,
            }
        )
        sg_clean = {re.sub(r"[^A-Z]", "", g or "") for g in sgroups}
        for d in dets:
            p = parse_detector(d.get("name"))
            sg = f"{p['signal_type']}{p['approach']}" if p["kind"] == "vehicle" else None
            det_rows.append(
                {
                    "item_id": it["id"],
                    "controller_name": it.get("name"),
                    "detector_no": int(d["no"]),
                    "detector_name": d.get("name"),
                    **p,
                    "signal_group": sg,
                    "signal_group_in_meta": (sg in sg_clean) if sg else None,
                    "lon": lon,
                    "lat": lat,
                }
            )
    ctrl = pd.DataFrame(ctrl_rows)
    ctrl = gpd.GeoDataFrame(ctrl, geometry=gpd.points_from_xy(ctrl.lon, ctrl.lat), crs=CRS_WGS84)
    det = pd.DataFrame(det_rows)
    net.save_table(ctrl, out / "controllers.parquet")
    net.save_table(det, out / "detectors.parquet")
    url = V2 + "traffic-control/items"
    man.add(name="controllers.parquet", url=url, rows=len(ctrl), note="signal controllers; position = intersection point")
    man.add(
        name="detectors.parquet",
        url=url,
        rows=len(det),
        note="one row per controller x detector; kind parsed from name (vehicle/pedestrian/cyclist/tram/bus/other)",
    )
    print(f"meta: {len(ctrl)} controllers, {len(det)} detectors; kinds {det.kind.value_counts().to_dict()}")
    return ctrl, det


def load_meta(out: Path, man: Manifest) -> tuple[pd.DataFrame, pd.DataFrame]:
    if not (out / "detectors.parquet").exists():
        return fetch_meta(out, man)
    return pd.read_parquet(out / "controllers.parquet"), pd.read_parquet(out / "detectors.parquet")


# --------------------------------------------------------------------------- incidents

_ROAD = re.compile(r"(?<![\w/])(D[1-9]\d?|I{1,3}/\d{1,5})(?![\w/])")
_STREET = re.compile(r"\b(?:ulice|v ulici|ul\.)\s+(.+?)(?=\s*(?:,|;|\)| v obci| - |$))")
_MUNI = re.compile(r"\b(?:v obci|v katastru obce|obec)\s+(.+?)(?=\s*(?:,|;|\)|$))")
_AUTH = re.compile(r"Vydal:\s*([^,;\n]+)")
_SRC = re.compile(r"zdroj:\s*([^,;\n]+)")
_FULL = re.compile(
    r"úpln\w* uzavír|uzavírk\w* úpln|neprůjezdn\w* (?:silnice|komunikace|úsek)|"
    r"(?:silnice|komunikace) (?:je )?(?:zcela |zde )?uzavřen|, uzavřeno,",
    re.I,
)
_LANE = re.compile(
    r"jízdní pruh\w* uzavřen|uzavřen\w* (?:levý |pravý |střední |odbočovací |připojovací )?jízdní pruh|"
    r"neprůjezdn\w* (?:\w+ )?(?:jízdní )?pruh|zúžen|průjezdných pruhů|rozsah: [^,]*pruh|krajnice[^,]*uzavřen|"
    r"částečn\w* uzavír|střídav\w* provoz|kyvadlov",
    re.I,
)


def parse_incident_text(desc: str) -> dict:
    d = desc or ""
    roads = _ROAD.findall(d)
    street = _STREET.search(d)
    muni = _MUNI.search(d)
    auth = _AUTH.search(d)
    src = _SRC.search(d)
    if _FULL.search(d):
        kind = "full"
    elif _LANE.search(d):
        kind = "lane"
    else:
        kind = None
    return {
        "road": roads[0] if roads else None,
        "roads_all": ",".join(dict.fromkeys(roads)) or None,
        "street": street.group(1).strip() if street else None,
        "municipality": muni.group(1).strip() if muni else None,
        "closure_kind": kind,
        "authority": auth.group(1).strip() if auth else None,
        "feed_source": src.group(1).strip() if src else None,
    }


def fetch_incidents(out: Path, man: Manifest) -> None:
    to = iso(utcnow() + timedelta(days=90))
    body = {"from": INCIDENTS_FROM, "to": to, "limit": 20000}
    feats = post("traffic-events/incidents", body)
    if isinstance(feats, dict):
        feats = feats.get("features") or feats.get("data") or []
    if len(feats) >= body["limit"]:
        print("WARNING: incidents hit the limit; raise it")
    rows = []
    for f in feats:
        p = dict(f.get("properties") or {})
        geom = shape(f["geometry"]) if f.get("geometry") else None
        rows.append({**p, "geometry": geom})
    df = pd.DataFrame(rows).rename(
        columns={"from": "valid_from", "to": "valid_to", "isReadonly": "is_readonly", "itemId": "item_id"}
    )
    for c in ["valid_from", "valid_to", "timestamp"]:
        df[c] = pd.to_datetime(df[c], utc=True, format="ISO8601")
    parsed = pd.DataFrame([parse_incident_text(x) for x in df["description"]])
    df = pd.concat([df, parsed], axis=1)
    gdf = gpd.GeoDataFrame(df, geometry="geometry", crs=CRS_WGS84)
    net.save_table(gdf, out / "incidents_all.parquet")

    # One event appears once per type (Accident/Roadworks/Closure): collapse on (description, from, to).
    key = ["description", "valid_from", "valid_to"]
    g = gdf.sort_values("timestamp").groupby(key, dropna=False, sort=False)
    dedup = g.agg(
        types=("type", lambda s: ",".join(sorted(set(s)))),
        n_rows=("id", "size"),
        ids=("id", lambda s: ",".join(s)),
        title=("title", "first"),
        timestamp=("timestamp", "max"),
        important=("important", "max"),
        source=("source", "first"),
        geometry=("geometry", "first"),
        **{c: (c, "first") for c in parsed.columns},
    ).reset_index()
    dedup["is_closure"] = dedup["types"].str.contains("Closure")
    dedup["is_accident"] = dedup["types"].str.contains("Accident")
    dedup = gpd.GeoDataFrame(dedup, geometry="geometry", crs=CRS_WGS84)
    net.save_table(dedup, out / "incidents.parquet")
    url = V2 + "traffic-events/incidents"
    tf, tt = str(gdf.valid_from.min()), str(gdf.valid_from.max())
    man.add(name="incidents_all.parquet", url=url, rows=len(gdf), time_from=tf, time_to=tt,
            note="raw NDIC features, one row per (event, type); parsed road/street/closure_kind/authority")
    man.add(name="incidents.parquet", url=url, rows=len(dedup), time_from=tf, time_to=tt,
            note="deduplicated on (description, valid_from, valid_to); types = set of types")
    print(f"incidents: {len(gdf)} rows → {len(dedup)} unique; {tf} → {tt}; "
          f"closure_kind {dedup.closure_kind.value_counts(dropna=False).to_dict()}")


# --------------------------------------------------------------------------- parking, counters, environment


def fetch_parking(out: Path, man: Manifest) -> None:
    items = post("parking/items", {})
    rows = [{"item_id": i["id"], "name": i.get("name"), "geometry": shape(i["position"])} for i in items]
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_WGS84)
    net.save_table(gdf, out / "parking_items.parquet")
    man.add(name="parking_items.parquet", url=V2 + "parking/items", rows=len(gdf))

    snap = post("city-dashboard/parking/list", {}, api=API + "v1/")
    now = utcnow()
    net.write_json(snap, out / f"parking_dashboard_{now:%Y%m%dT%H%MZ}.json")
    lots, prof = [], []
    for p in snap:
        occ = (p.get("occupancy") or {}).get("overall") or {}
        cap = p.get("capacity") or {}
        lots.append(
            {
                "item_id": p["id"],
                "name": p.get("name"),
                "provider": prov.get("name") if isinstance(prov := p.get("provider"), dict) else prov,
                "type": p.get("type"),
                "paid": p.get("paid"),
                "capacity_total": cap.get("total") if isinstance(cap, dict) else cap,
                "occupancy_total": occ.get("total"),
                "occupancy_free": occ.get("free"),
                "snapshot_ts": now,
                "lon": p.get("lng"),
                "lat": p.get("lat"),
            }
        )
        for profile, values in ((p.get("history") or {}).items()):
            for v in values or []:
                prof.append({"item_id": p["id"], "profile": profile, "hour_local": v.get("hour"), "value": v.get("value")})
    lots = pd.DataFrame(lots)
    prof = pd.DataFrame(prof)
    net.save_table(lots, out / "parking_dashboard.parquet")
    net.save_table(prof, out / "parking_profiles.parquet")
    url = API + "v1/city-dashboard/parking/list"
    man.add(name="parking_dashboard.parquet", url=url, rows=len(lots), note="snapshot at retrieval; no history API")
    man.add(name="parking_profiles.parquet", url=url, rows=len(prof),
            note="history.last24 / workingDays / nonWorkingDays; value = occupancy %, hour local time")
    print(f"parking: {len(gdf)} items, {len(lots)} dashboard lots, {len(prof)} profile rows")


def fetch_counters(out: Path, man: Manifest) -> None:
    start = datetime(2026, 9, 1, tzinfo=timezone.utc)
    end = utcnow()
    rows = []
    t = start
    while t < end:
        t2 = min(t + timedelta(days=30), end)
        resp = post("traffic-counters/history-total", {"from": iso(t), "to": iso(t2), "period": "day", "limit": 5000})
        for r in resp:
            row = {"ts": r["timestamp"], "total": r.get("total")}
            for v in r.get("volume") or []:
                row[f"class_{v['class']}"] = v.get("count")
            rows.append(row)
        t = t2
        time.sleep(PAUSE)
    df = pd.DataFrame(rows)
    if df.empty:
        print("counters: no data")
        return
    df["ts"] = pd.to_datetime(df["ts"], utc=True, format="ISO8601")
    df = df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    net.save_table(df, out / "traffic_counters_hourly.parquet")
    man.add(name="traffic_counters_hourly.parquet", url=V2 + "traffic-counters/history-total", rows=len(df),
            time_from=str(df.ts.min()), time_to=str(df.ts.max()),
            note="hourly totals over all counters (aggregate, no per-counter split: items endpoint returns 500); class 1-4 undocumented")
    print(f"counters: {len(df)} hours, {df.ts.min()} → {df.ts.max()}")


def fetch_environment(out: Path, man: Manifest) -> None:
    items = post("environment-monitoring/items", {})
    net.write_json(items, out / "environment_items.json")
    rows = []
    for i in items:
        meta = i.get("meta") or {}
        rows.append({
            "item_id": i["id"], "name": i.get("name"), "producer": i.get("producer"),
            "station_type": meta.get("type"), "measurements": ",".join(meta.get("measurements") or []),
            "geometry": shape(i["position"]) if i.get("position") else None,
        })
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_WGS84)
    net.save_table(gdf, out / "environment_items.parquet")
    man.add(name="environment_items.parquet", url=V2 + "environment-monitoring/items", rows=len(gdf))

    hdir = out / "environment_hourly"
    hdir.mkdir(exist_ok=True)
    end = utcnow()
    frames = []
    for i in items:
        path = hdir / f"{i['id']}.parquet"
        recs = []
        t = ENV_START
        while t < end:
            t2 = min(t + timedelta(days=60), end)
            resp = post("environment-monitoring/history", {"itemId": [i["id"]], "type": "hourly", "from": iso(t), "to": iso(t2)})
            recs.extend(resp)
            t = t2
            time.sleep(PAUSE)
        df = pd.DataFrame(recs)
        if df.empty:
            continue
        df["ts"] = pd.to_datetime(df.pop("timestamp"), utc=True, format="ISO8601")
        # road temperatures come as [{height, temperature}] → one column per height (cm)
        if "roadTemperatures" in df:
            rt = df.pop("roadTemperatures")
            rt = rt.map(lambda v: v if isinstance(v, list) else [])
            for h in sorted({x["height"] for lst in rt for x in lst}):
                df[f"road_temp_{'m' if h < 0 else ''}{abs(h)}"] = rt.map(
                    lambda lst, h=h: next((x["temperature"] for x in lst if x["height"] == h), None)
                )
        df = df.drop(columns=[c for c in ["roadStatus"] if c in df])
        df = df.dropna(axis=1, how="all")
        df.columns = [re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", c).lower() for c in df.columns]  # airPm25 → air_pm25
        df = df.drop_duplicates("ts").sort_values("ts")
        df.insert(0, "item_id", i["id"])
        net.save_table(df, path)
        frames.append(df)
    allh = pd.concat(frames, ignore_index=True)
    net.save_table(allh, out / "environment_hourly.parquet")
    man.add(name="environment_hourly.parquet", url=V2 + "environment-monitoring/history", rows=len(allh),
            time_from=str(allh.ts.min()), time_to=str(allh.ts.max()), note="hourly per item; road_temp_* by depth (cm)")
    print(f"environment: {len(gdf)} items, {len(allh)} hourly rows, {allh.ts.min()} → {allh.ts.max()}")


# --------------------------------------------------------------------------- detector history

DET_COLS = ["ts", "item_id", "detector_no", "vehicles_per_hour", "original_vehicles_per_hour", "is_valid", "is_processed"]


def _month_starts(start: datetime, end: datetime):
    m = datetime(start.year, start.month, 1, tzinfo=timezone.utc)
    while m < end:
        nxt = datetime(m.year + (m.month == 12), m.month % 12 + 1, 1, tzinfo=timezone.utc)
        yield m, nxt
        m = nxt


def _fetch_controller_window(item_id: str, det_nos: list[int], t0: datetime, t1: datetime) -> pd.DataFrame:
    """[t0, t1) for the given detectors, in windows sized to ~ROWS_PER_CALL rows."""
    days = max(1, min(10, ROWS_PER_CALL // max(1, len(det_nos) * 144)))
    recs = []
    t = t0
    while t < t1:
        t2 = min(t + timedelta(days=days), t1)
        body = {"itemId": item_id, "from": iso(t), "to": iso(t2 - timedelta(seconds=1)), "detectorIds": det_nos}
        recs.extend(post("traffic-control/reports/aggregated-detector-data", body))
        t = t2
        time.sleep(PAUSE)
    df = pd.DataFrame(recs)
    if df.empty:
        return pd.DataFrame({c: pd.Series(dtype=t) for c, t in zip(
            DET_COLS, ["datetime64[ms, UTC]", "str", "int16", "float32", "float32", "bool", "bool"])})
    df = df.rename(columns={
        "intervalStart": "ts", "itemId": "item_id", "detectorId": "detector_no", "vehiclesPerHour": "vehicles_per_hour",
        "originalVehiclesPerHour": "original_vehicles_per_hour", "isValid": "is_valid", "isProcessed": "is_processed",
    })
    df["ts"] = pd.to_datetime(df["ts"], utc=True, format="ISO8601")
    df = df[DET_COLS].drop_duplicates(["ts", "detector_no"])
    return df.astype({"detector_no": "int16", "vehicles_per_hour": "float32", "original_vehicles_per_hour": "float32"})


def fetch_detector_history(out: Path, det: pd.DataFrame, groups=("vehicle", "other")) -> None:
    ddir = out / "detector_10min"
    run_start = utcnow()
    det = det.assign(group=det["kind"].where(det["kind"] == "vehicle", "other"))
    t_start = time.time()
    n_rows = 0
    for group in groups:
        sel = det[det.group == group]
        by_ctrl = sel.groupby("item_id")["detector_no"].apply(lambda s: sorted(int(x) for x in s))
        for m0, m1 in _month_starts(DETECTOR_START, run_start):
            complete = m1 <= run_start - timedelta(hours=6)
            mdir = ddir / f"{m0:%Y-%m}"
            mdir.mkdir(parents=True, exist_ok=True)
            for item_id, nos in by_ctrl.items():
                path = mdir / f"{group}__{item_id}.parquet"
                if path.exists() and path.stat().st_size > 0 and complete:
                    continue
                df = _fetch_controller_window(item_id, nos, max(m0, DETECTOR_START), min(m1, run_start))
                tmp = path.with_suffix(".tmp")
                df.to_parquet(tmp, index=False)
                tmp.replace(path)
                n_rows += len(df)
            el = time.time() - t_start
            print(f"detectors {group} {m0:%Y-%m}: done ({n_rows} rows this run, {el / 60:.1f} min)", flush=True)


def build_hourly(out: Path, det: pd.DataFrame, man: Manifest) -> None:
    import duckdb

    ddir = out / "detector_10min"
    files = sorted(ddir.glob("*/*.parquet"))
    if not files:
        print("hourly: no 10-min files yet")
        return
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.register("det", det[["item_id", "detector_no", "detector_name", "kind", "approach", "lane", "det_index"]])
    glob = str(ddir / "*" / "*.parquet")
    q = f"""
        SELECT date_trunc('hour', ts) AS hour, r.item_id, r.detector_no::INTEGER AS detector_no,
               any_value(d.detector_name) AS detector_name, any_value(d.kind) AS kind,
               avg(vehicles_per_hour) FILTER (WHERE is_valid) AS veh_per_hour,
               count(*) FILTER (WHERE is_valid) AS n_valid,
               count(*) AS n_intervals
        FROM read_parquet('{glob}') r
        LEFT JOIN det d ON d.item_id = r.item_id AND d.detector_no = r.detector_no
        GROUP BY ALL ORDER BY r.item_id, detector_no, hour
    """
    hourly = con.execute(q).df()
    hourly["hour"] = pd.to_datetime(hourly["hour"]).dt.tz_convert("UTC") if hourly["hour"].dt.tz is not None else \
        pd.to_datetime(hourly["hour"]).dt.tz_localize("UTC")
    net.save_table(hourly, out / "detector_hourly.parquet")
    stats = con.execute(f"SELECT count(*), min(ts), max(ts), count(DISTINCT item_id), "
                        f"count(DISTINCT item_id || '/' || detector_no) FROM read_parquet('{glob}')").fetchone()
    url = V2 + "traffic-control/reports/aggregated-detector-data"
    man.add(name="detector_10min/<YYYY-MM>/<group>__<item_id>.parquet", url=url, rows=int(stats[0]),
            time_from=str(stats[1]), time_to=str(stats[2]),
            note=f"10-min veh/h per detector; {stats[3]} controllers, {stats[4]} detectors; group vehicle|other")
    man.add(name="detector_hourly.parquet", url=url, rows=len(hourly), time_from=str(hourly.hour.min()),
            time_to=str(hourly.hour.max()), note="mean veh/h over valid 10-min intervals; n_valid of n_intervals")
    print(f"hourly: {stats[0]} 10-min rows ({stats[3]} controllers, {stats[4]} detectors, {stats[1]} → {stats[2]}) "
          f"→ {len(hourly)} hourly rows")


# --------------------------------------------------------------------------- main

QUICK = ["meta", "incidents", "parking", "counters", "environment"]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parts", default=",".join(QUICK), help="comma list of: " + ",".join(QUICK + ["detectors", "hourly"]))
    ap.add_argument("--full", action="store_true", help="also download the detector history and build the hourly table")
    ap.add_argument("--groups", default="vehicle,other", help="detector groups for the history (vehicle first)")
    args = ap.parse_args(argv)
    parts = [p.strip() for p in args.parts.split(",") if p.strip()]
    if args.full:
        parts += [p for p in ("detectors", "hourly") if p not in parts]

    out = raw_dir(SOURCE)
    man_path = out / "_manifest.json"
    man = Manifest(source=SOURCE, title="Otevřená data ze senzorů města Olomouce (portál Invipo)",
                   provider="statutární město Olomouc (Invipo, data-ol.invipo.partners)", licence=LICENCE,
                   catalogue_id="#24, B")
    # keep manifest items of parts not run this time
    if man_path.exists():
        old = json.loads(man_path.read_text(encoding="utf-8"))
        man.items = [Item(**i) for i in old.get("items", [])]

    def drop_items(prefixes):
        man.items = [i for i in man.items if not i.name.startswith(prefixes)]

    if "meta" in parts:
        drop_items(("controllers", "detectors.parquet"))
        _, det = fetch_meta(out, man)
    else:
        _, det = load_meta(out, man)
    steps = {
        "incidents": (("incidents",), lambda: fetch_incidents(out, man)),
        "parking": (("parking",), lambda: fetch_parking(out, man)),
        "counters": (("traffic_counters",), lambda: fetch_counters(out, man)),
        "environment": (("environment",), lambda: fetch_environment(out, man)),
    }
    for p, (prefixes, fn) in steps.items():
        if p in parts:
            drop_items(prefixes)
            fn()
            man.save()
    if "detectors" in parts:
        fetch_detector_history(out, det, groups=tuple(g for g in args.groups.split(",") if g))
    if "hourly" in parts:
        drop_items(("detector_",))
        build_hourly(out, det, man)
    man.save()


if __name__ == "__main__":
    main()

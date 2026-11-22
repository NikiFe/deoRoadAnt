"""Count-site table: every traffic measurement mapped onto the road graph (labels for the volume model M1).

Outputs (data/processed/):
  count_sites.parquet       one row per measurement site (edge, node or census section) with match quality,
                            coverage and mean weekday daily volume
  count_obs_hourly.parquet  site_id × UTC hour: veh (measured direction, or both), heavy, bike, ped, valid

Sources and rules
  citiq:<profil_id>:<A|B>  CITIQ magnetometers (organiser ZIP + API continuation), one site per profile ×
                           travel direction (lanes grouped by the GIS feed's direction_key). veh = sum of the
                           lane devices' main-direction counts; when only one direction of a two-way road is
                           instrumented, the devices' opposite-direction counts form the other site
                           (note "from_opposite"). Mapped to the nearest car edge ≤25 m whose bearing matches the
                           lane azimuth and whose oneway allows that direction; dir = azimuth vs u→v.
                           calibrated = all devices of the site are among the 16 non-_RF devices. heavy = length
                           class 2 (trucks/buses), only for calibrated sites. Class 3 is "unclassified" (CITIQ
                           API naming), not heavy.
  gate:<profil_id>         regional CC0 profile table (parking-zone gates), veh = vjezd + |vyjezd| (= intenzita)
                           per hour, both directions. Zero-traffic intervals are absent in the source: hours
                           are zero-filled inside days whose daytime coverage shows the sensor was alive.
  loop:<item_id>           Invipo signal controller → nearest intersection node (car_degree ≥ 3, ≤40 m).
                           Hourly entering volume = Σ over vehicle lanes of ONE detector per (signal group,
                           lane): position ≥2 preferred, position 1 as fallback (name = D V|S group position
                           lane, e.g. DVA21 = group A, position 2, lane 1). Remote (…vzd) and …_udp detectors are
                           dropped; lane representatives that duplicate another lane (corr ≥0.98, mean within
                           5 %) are merged. An hour is valid when ≥70 % of the controller's lanes (those seen
                           that month) report. Mid-block pedestrian-crossing controllers ("přechod") are
                           edge sites instead (both directions).
  telraam:<segment>        Telraam segment → edge with the largest overlap (15 m buffer); car + heavy, both
                           directions (lft/rgt kept, not tied to u→v); hours with any "night" (unclassified
                           dark) counts are invalid.
  census:<CIS_SU>          ŘSD census 2025 sections with SV > 0; edge_ids = car edges whose midpoint is ≤20 m
                           from the section and carry the same road number (or ≤8 m without a ref), as in
                           segment_features. mean_weekday_daily = AADT SV (annual average, all days), heavy =
                           TV/SV. No hourly rows.

mean_weekday_daily: mean daily sum over local (Europe/Prague) Mon-Fri non-holiday days whose every hour is
valid. For Telraam the dark hours are estimated (night count × that day's car+heavy share); see the note column.

Run: cd pipeline && uv run python -I -m deoroadant.features.count_sites
"""

from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.ops import linemerge

from ..config import CRS_WGS84, CRS_WORK, PROCESSED, processed_dir, raw_dir
from .segment_features import refs, road_no

TZ = "Europe/Prague"
EDGE_MAX_M = 25.0
NODE_MAX_M = 40.0
CENSUS_MAX_M = 20.0
BEARING_TOL = 30.0
LANE_SHARE_VALID = 0.7
QUARTER_MAX = 600.0  # vehicles per lane device per 15 min (= 2,400 veh/h, above any lane capacity)
OPP_SHARE_MIN = 0.25  # a single-direction device must see ≥25 % opposite traffic to give the other direction
NON_CAR_LANES = {"SIDEWALK", "BIKE", "GREENERY", "TRAM", "PARKING", "BARRIER"}
# UTM 33N grid convergence at Olomouc (17.25 E, 49.6 N): true bearing = grid bearing + γ
GAMMA = math.degrees(math.atan(math.tan(math.radians(17.25 - 15.0)) * math.sin(math.radians(49.6))))


# ============================================================================ calendar


def czech_holidays(years) -> set[date]:
    out = set()
    for y in years:
        for m, d in [(1, 1), (5, 1), (5, 8), (7, 5), (7, 6), (9, 28), (10, 28), (11, 17), (12, 24), (12, 25), (12, 26)]:
            out.add(date(y, m, d))
        a, b, c = y % 19, y // 100, y % 100  # Easter Sunday (anonymous Gregorian algorithm)
        d_, e = divmod(b, 4)
        f = (b + 8) // 25
        g = (b - f + 1) // 3
        h = (19 * a + b - d_ - g + 15) % 30
        i, k = divmod(c, 4)
        l_ = (32 + 2 * e + 2 * i - h - k) % 7
        m_ = (a + 11 * h + 22 * l_) // 451
        month = (h + l_ - 7 * m_ + 114) // 31
        day = (h + l_ - 7 * m_ + 114) % 31 + 1
        easter = date(y, month, day)
        out |= {easter - timedelta(days=2), easter + timedelta(days=1)}
    cal = raw_dir("calendar") / "calendar.csv"
    if cal.exists():
        c = pd.read_csv(cal, usecols=["date", "is_public_holiday"])
        out |= set(pd.to_datetime(c.loc[c.is_public_holiday.astype(str) == "True", "date"]).dt.date)
    return out


HOLIDAYS = czech_holidays(range(2023, 2028))


def daily_stats(obs: pd.DataFrame, value: str = "veh") -> pd.DataFrame:
    """Per site: mean daily sum over full valid local weekdays (non-holiday), number of such days."""
    o = obs[["site_id", "ts", value, "valid"]].copy()
    loc = o.ts.dt.tz_convert(TZ)
    o["d"] = loc.dt.date
    o["ok"] = o["valid"].fillna(False).astype(bool) & o[value].notna()
    g = o.groupby(["site_id", "d"]).agg(n_ok=("ok", "sum"), tot=(value, "sum")).reset_index()
    exp = {d: len(pd.date_range(pd.Timestamp(d, tz=TZ), pd.Timestamp(d + timedelta(days=1), tz=TZ),
                                freq="h", inclusive="left")) for d in g.d.unique()}
    g["full"] = g.n_ok == g.d.map(exp)
    g["wd"] = g.d.map(lambda d: d.weekday() < 5 and d not in HOLIDAYS)
    s = g[g.full & g.wd].groupby("site_id").agg(mean_weekday_daily=("tot", "mean"), n_full_weekdays=("tot", "size"))
    return s


# ============================================================================ graph matching


def _bearing(p0, p1) -> float:
    return (math.degrees(math.atan2(p1.x - p0.x, p1.y - p0.y)) + GAMMA) % 360.0


def local_bearing(line, pt) -> float:
    s = line.project(pt)
    a, b = max(0.0, s - 5.0), min(line.length, s + 5.0)
    if b - a < 0.5:
        a, b = 0.0, line.length
    return _bearing(line.interpolate(a), line.interpolate(b))


def angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


class Graph:
    def __init__(self) -> None:
        cols = ["edge_id", "osm_way_id", "u", "v", "highway", "name", "ref", "oneway", "car_ok", "in_city", "geometry"]
        e = gpd.read_parquet(PROCESSED / "graph_edges.parquet", columns=cols).to_crs(CRS_WORK)
        self.edges = e.reset_index(drop=True)
        self.car = self.edges[self.edges.car_ok].reset_index(drop=True)
        n = gpd.read_parquet(PROCESSED / "graph_nodes.parquet", columns=["node_id", "car_degree", "traffic_signals", "geometry"])
        self.junctions = n[n.car_degree >= 3].to_crs(CRS_WORK).reset_index(drop=True)

    def match_edge(self, pt, azimuth=None, directed=False, max_dist=EDGE_MAX_M, service_penalty=10.0) -> dict:
        idx = self.car.sindex.query(pt, predicate="dwithin", distance=max_dist)
        if len(idx) == 0:
            return {"match_quality": "failed", "match_note": f"no car edge within {max_dist:.0f} m"}
        cands = []
        for i in idx:
            r = self.car.iloc[i]
            d = r.geometry.distance(pt)
            c = {"i": i, "d": d, "edge_id": int(r.edge_id), "name": r["name"], "way": r.osm_way_id, "dir": 0,
                 "ok_bearing": True, "feasible": True, "bdiff": None}
            if azimuth is not None and not pd.isna(azimuth):
                eb = local_bearing(r.geometry, pt)
                diff = angle_diff(azimuth, eb)
                und = min(diff, 180.0 - diff)
                c["dir"] = 1 if diff < 90 else -1
                c["bdiff"] = und
                c["ok_bearing"] = und <= BEARING_TOL
                if directed and ((r.oneway == 1 and c["dir"] == -1) or (r.oneway == -1 and c["dir"] == 1)):
                    c["feasible"] = False
            c["score"] = (d + (0 if c["ok_bearing"] else 20.0) + (0 if c["feasible"] else 100.0)
                          + (service_penalty if r.highway == "service" else 0.0))
            cands.append(c)
        cands.sort(key=lambda c: c["score"])
        best = cands[0]
        notes = []
        if not best["ok_bearing"]:
            notes.append(f"bearing off by {best['bdiff']:.0f}°")
        if not best["feasible"]:
            notes.append("direction against oneway")
        rivals = [c for c in cands[1:] if c["score"] <= best["score"] + 3.0 and c["ok_bearing"] and c["feasible"]
                  and c["way"] != best["way"] and (c["name"] != best["name"] or pd.isna(best["name"]))]
        if rivals:
            notes.append(f"rival edge {rivals[0]['edge_id']} ({rivals[0]['name']}) within 3 m")
        quality = "good" if not notes else "ambiguous"
        r = self.car.iloc[best["i"]]
        return {"edge_id": best["edge_id"], "dir": best["dir"], "match_dist_m": round(best["d"], 1),
                "match_quality": quality, "match_note": "; ".join(notes) or None,
                "edge_name": r["name"], "edge_highway": r.highway, "bearing_diff": best["bdiff"]}

    def match_line(self, line, buffer=15.0) -> dict:
        """Edge (any mode, car preferred) with the largest overlap with a counted street segment."""
        buf = line.buffer(buffer)
        idx = self.edges.sindex.query(buf, predicate="intersects")
        if len(idx) == 0:
            return {"match_quality": "failed", "match_note": "no edge within 15 m of the segment"}
        sub = self.edges.iloc[idx].copy()
        sub["overlap"] = sub.geometry.intersection(buf).length
        sub["score"] = sub.overlap * np.where(sub.car_ok, 1.0, 0.6)
        best = sub.sort_values("score", ascending=False).iloc[0]
        mid = line.interpolate(0.5, normalized=True)
        share = best.overlap / max(1.0, min(best.geometry.length, line.length))
        quality = "good" if share >= 0.6 else "ambiguous"
        return {"edge_id": int(best.edge_id), "dir": 0, "match_dist_m": round(best.geometry.distance(mid), 1),
                "match_quality": quality,
                "match_note": None if quality == "good" else f"overlap only {share:.0%}",
                "edge_name": best["name"], "edge_highway": best.highway, "car_ok_edge": bool(best.car_ok)}

    def match_node(self, pt, max_dist=NODE_MAX_M) -> dict:
        idx = self.junctions.sindex.query(pt, predicate="dwithin", distance=max_dist)
        if len(idx) == 0:
            return {"match_quality": "failed", "match_note": f"no junction (car_degree≥3) within {max_dist:.0f} m"}
        sub = self.junctions.iloc[idx].copy()
        sub["d"] = sub.geometry.distance(pt)
        sub = sub.sort_values("d")
        best = sub.iloc[0]
        cluster = sub[sub.geometry.distance(best.geometry) <= 30.0]
        others = sub[sub.geometry.distance(best.geometry) > 30.0]
        quality, note = "good", None
        if len(others) and others.d.iloc[0] <= best.d + 5.0:
            quality, note = "ambiguous", f"another junction {int(others.node_id.iloc[0])} within 5 m of the same distance"
        return {"node_id": int(best.node_id), "node_ids": ",".join(map(str, cluster.node_id.astype(int))),
                "match_dist_m": round(best.d, 1), "match_quality": quality, "match_note": note}


def to_work(lon, lat):
    return gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs=CRS_WGS84).to_crs(CRS_WORK)


# ============================================================================ liveness


def alive_grid(h: pd.DataFrame, key: str, nq_col: str, vol_col: str, alive_frac=0.3, busy_vph=20.0) -> pd.DataFrame:
    """Full hourly grid per `key` between its first and last hour, for sources that send nothing when no
    vehicle passed (CITIQ v1 devices, Invipo loops): missing hours are zero traffic on days the device was
    alive, unless the hour is normally busy (then it is an outage → invalid).

    alive day (local date): reported intervals ≥ alive_frac × the device's median per reporting day.
    busy hour: the device's median volume at that local hour (over hours with data) ≥ busy_vph.
    """
    out = []
    for k, g in h.groupby(key, sort=False):
        g = g.set_index("ts").sort_index()
        grid = pd.date_range(g.index.min(), g.index.max(), freq="h", tz="UTC")
        g = g.reindex(grid)
        g.index.name = "ts"
        g[key] = k
        g[nq_col] = g[nq_col].fillna(0)
        loc = g.index.tz_convert(TZ)
        day = pd.Series(loc.date, index=g.index)
        dq = g[nq_col].groupby(day.values).sum()
        alive = dq >= alive_frac * dq[dq > 0].median()
        lh = pd.Series(loc.hour, index=g.index)
        med = g[vol_col].groupby(lh.values).median()
        busy = lh.map(med >= busy_vph).fillna(False).astype(bool)
        g["alive"] = day.map(alive).fillna(False).astype(bool).values
        g["valid"] = g.alive & ~((g[nq_col] == 0) & busy)
        out.append(g.reset_index())
    return pd.concat(out, ignore_index=True)


# ============================================================================ CITIQ lane devices


def citiq_sites(G: Graph) -> tuple[pd.DataFrame, pd.DataFrame]:
    src = raw_dir("citiq")
    sensors = gpd.read_parquet(src / "sensors.parquet")
    feed_path = next((src / "extract_traffic").glob("*/original_traffic_gis_feed.json"))
    feed = {f["properties"]["id"]: f for f in json.loads(feed_path.read_text(encoding="utf-8"))["features"]}

    # device → direction key, lane type, azimuth (GIS feed lanes; the ZIP's lane_type is unreliable)
    dev = []
    for s in sensors.itertuples():
        f = feed.get(int(s.profil_id))
        lanes = {l["name"]: l for l in (f["properties"].get("lanes") or [])} if f else {}
        lane = lanes.get(s.lane)
        dev.append({"sensor_id": s.sensor_id, "profil_id": int(s.profil_id), "profil_nazev": s.profil_nazev,
                    "lane": s.lane, "dkey": lane["direction_key"] if lane else str(s.lane)[0],
                    "lane_type": lane["lane_type"] if lane else None,
                    "azimuth": float(lane["direction_azimuth"]) if lane and lane.get("direction_azimuth") is not None
                    else s.azimut, "calibrated": bool(s.calibrated), "lon": s.lon, "lat": s.lat})
    dev = pd.DataFrame(dev)
    # the 2024 parking-zone gate devices (IN/OUT on access lanes; the "olomouc-traffic" view) are the same
    # hardware behind the regional gate table → own source, not road-section volumes
    lv_path = src / "devices_olomouc_traffic.parquet"
    gate_uuids = set(pd.read_parquet(lv_path).uuid) if lv_path.exists() else set()
    dev["gate_device"] = dev.sensor_id.isin(gate_uuids)
    n_noncar = int(dev.lane_type.isin(NON_CAR_LANES).sum())
    dev = dev[~dev.lane_type.isin(NON_CAR_LANES)]

    # 15-min data: ZIP + API continuation (API rows only after each device's last ZIP row)
    cols = ["sensor_id", "ts", "dir_main", "dir_opposite", "len0_car", "len1_van", "len2_truck_bus", "len3_heavy"]
    z = pd.read_parquet(src / "traffic_15min.parquet", columns=cols)
    api_path = src / "api_sensors_15min.parquet"
    if api_path.exists():
        a = pd.read_parquet(api_path).rename(columns={
            "device_summary_positive_flow": "dir_main", "device_summary_opposite_flow": "dir_opposite",
            "device_summary_cars": "len0_car", "device_summary_vans": "len1_van",
            "device_summary_trucks": "len2_truck_bus", "device_summary_uncategorized": "len3_heavy"})
        last = z.groupby("sensor_id").ts.max()
        a = a[a.ts > a.sensor_id.map(last).fillna(pd.Timestamp("1970-01-01", tz="UTC"))]
        z = pd.concat([z, a[cols]], ignore_index=True)
    z = z[z.sensor_id.isin(dev.sensor_id)]
    # bad quarter-hours: impossible values (> 600 per lane = 2,400 veh/h) and backlog bursts after an outage
    # (counter devices deliver the missed vehicles in one interval, e.g. 269 vs a usual ≤ 40)
    z["tot"] = z.dir_main + z.dir_opposite
    z["lh"] = z.ts.dt.tz_convert(TZ).dt.hour
    p95 = z[z.tot <= QUARTER_MAX].groupby(["sensor_id", "lh"]).tot.quantile(0.95).rename("p95").reset_index()
    z = z.merge(p95, on=["sensor_id", "lh"], how="left")
    z["bad"] = (z.tot > QUARTER_MAX) | (z.tot > np.maximum(40.0, 4.0 * z.p95.fillna(0)))
    n_bad = int(z.bad.sum())
    for c in ("dir_main", "dir_opposite", "len2_truck_bus", "tot"):
        z[c] = z[c].where(~z.bad)
    z["hour"] = z.ts.dt.floor("h")
    hd = z.groupby(["sensor_id", "hour"]).agg(
        main=("dir_main", "sum"), opp=("dir_opposite", "sum"), heavy=("len2_truck_bus", "sum"),
        tot=("tot", "sum"), nq=("ts", "nunique"), nbad=("bad", "sum")).reset_index().rename(columns={"hour": "ts"})
    # v1 devices send nothing in quarter-hours without traffic (nights ~100 % missing): zero-fill on alive days
    hd = alive_grid(hd, "sensor_id", "nq", "tot")
    for c in ("main", "opp", "heavy", "nbad"):
        hd[c] = hd[c].fillna(0.0)
    # a bad quarter invalidates its hour and the 3 hours before it (the backlog's source period)
    hd = hd.sort_values(["sensor_id", "ts"])
    badh = (hd.nbad > 0).astype(float)
    taint = badh.groupby(hd.sensor_id).transform(lambda b: b[::-1].rolling(4, min_periods=1).max()[::-1]).astype(bool)
    hd["valid"] = hd.valid & ~taint
    # share of the opposite direction each device sees (used to decide whether opposite counts form a site)
    opp_share = (hd.groupby("sensor_id").opp.sum() / (hd.groupby("sensor_id").main.sum()
                                                       + hd.groupby("sensor_id").opp.sum()).replace(0, np.nan))
    hd = hd.merge(dev[["sensor_id", "profil_id", "dkey"]], on="sensor_id")

    # direction groups per profile; single instrumented direction of a two-way road → opposite counts
    groups = []
    for pid, d in dev.groupby("profil_id"):
        f = feed.get(pid)
        car_keys = {l["direction_key"]: float(l["direction_azimuth"]) for l in (f["properties"].get("lanes") or [])
                    if l.get("lane_type") in ("CAR", "BUS")} if f else {}
        present = sorted(d.dkey.unique())
        for k in present:
            dd = d[d.dkey == k]
            groups.append({"profil_id": pid, "dkey": k, "sensors": list(dd.sensor_id), "from_opposite": False,
                           "gate_device": bool(dd.gate_device.all()),
                           "azimuth": car_keys.get(k, dd.azimuth.iloc[0]), "calibrated": bool(dd.calibrated.all()),
                           "name": d.profil_nazev.iloc[0], "lon": d.lon.iloc[0], "lat": d.lat.iloc[0]})
        missing = [k for k in car_keys if k not in present]
        sees_both = opp_share.reindex(d.sensor_id).min() >= OPP_SHARE_MIN
        if len(present) == 1 and len(missing) == 1 and sees_both:
            k = missing[0]
            groups.append({"profil_id": pid, "dkey": k, "sensors": list(d.sensor_id), "from_opposite": True,
                           "gate_device": bool(d.gate_device.all()),
                           "azimuth": car_keys[k], "calibrated": bool(d.calibrated.all()),
                           "name": d.profil_nazev.iloc[0], "lon": d.lon.iloc[0], "lat": d.lat.iloc[0]})
    obs, sites = [], []
    for g in groups:
        sid = f"citiq:{g['profil_id']}:{g['dkey']}"
        x = hd[hd.sensor_id.isin(g["sensors"])]
        col = "opp" if g["from_opposite"] else "main"
        o = x.groupby("ts").agg(veh=(col, "sum"), heavy=("heavy", "sum"), ndev=("sensor_id", "nunique"),
                                nvalid=("valid", "sum")).reset_index()
        o["valid"] = (o.ndev == len(g["sensors"])) & (o.nvalid == len(g["sensors"]))
        if not g["calibrated"] or g["from_opposite"]:
            o["heavy"] = np.nan
        o.insert(0, "site_id", sid)
        obs.append(o[["site_id", "ts", "veh", "heavy", "valid"]])
        sites.append({"site_id": sid, "source": "citiq_gate" if g["gate_device"] else "citiq", "kind": "edge",
                      "lon": g["lon"], "lat": g["lat"],
                      "name": g["name"], "source_ref": str(g["profil_id"]), "direction_key": g["dkey"],
                      "azimuth": g["azimuth"], "calibrated": g["calibrated"], "n_devices": len(g["sensors"]),
                      "daily_note": "; ".join(x for x in [
                          "opposite-direction counts of the other lane's devices" if g["from_opposite"] else None,
                          "parking-zone gate device (access lane), duplicates gate:*; it does not count a road section"
                          if g["gate_device"] else None] if x) or None})
    sites = pd.DataFrame(sites)
    pts = to_work(sites.lon, sites.lat)
    m = [G.match_edge(p, az, directed=True) for p, az in zip(pts, sites.azimuth)]
    sites = pd.concat([sites, pd.DataFrame(m)], axis=1)
    print(f"citiq: {len(sites)} direction sites from {dev.profil_id.nunique()} profiles "
          f"({n_noncar} devices on non-car lanes of the GIS feed dropped; {n_bad} bad quarter-hours removed)")
    return sites, pd.concat(obs, ignore_index=True)


# ============================================================================ regional gates


def gate_sites(G: Graph) -> tuple[pd.DataFrame, pd.DataFrame]:
    p = pd.read_parquet(raw_dir("traffic_profiles") / "profiles.parquet",
                        columns=["ts", "profil_id", "profil_nazev", "intenzita"])
    gates = gpd.read_parquet(raw_dir("citiq") / "gates.parquet")
    p["hour"] = p.ts.dt.floor("h")
    p["bad"] = p.intenzita > QUARTER_MAX * 2  # gate profiles cover up to two lanes
    p["intenzita"] = p.intenzita.where(~p.bad)
    obs, sites = [], []
    for pid, d in p.groupby("profil_id"):
        h = d.groupby("hour").agg(veh=("intenzita", "sum"), nq=("ts", "nunique"), nbad=("bad", "sum"))
        grid = pd.date_range(h.index.min().floor("D"), h.index.max().ceil("D"), freq="h", inclusive="left", tz="UTC")
        h = h.reindex(grid)
        h.index.name = "ts"
        loc = h.index.tz_convert(TZ)
        # sensor alive on a local day ⇔ enough daytime quarter-hours with traffic (relative to the gate's norm)
        day = pd.Series(loc.date, index=h.index)
        daytime = (loc.hour >= 6) & (loc.hour < 22)
        cov = h.nq.where(daytime, 0).fillna(0).groupby(day.values).sum()
        alive = cov >= 0.3 * cov[cov > 0].median()
        h["valid"] = day.map(alive).fillna(False).astype(bool).values & ~(h.nbad.fillna(0) > 0).values
        h["veh"] = h.veh.fillna(0.0)
        h = h.reset_index()
        h.insert(0, "site_id", f"gate:{pid}")
        h["heavy"] = np.nan
        obs.append(h[["site_id", "ts", "veh", "heavy", "valid"]])
        g = gates[gates.source_id == pid]
        sites.append({"site_id": f"gate:{pid}", "source": "gate", "kind": "edge", "name": d.profil_nazev.iloc[0],
                      "source_ref": pid, "lon": g.lon.iloc[0] if len(g) else np.nan,
                      "lat": g.lat.iloc[0] if len(g) else np.nan, "calibrated": False,
                      "daily_note": "parking-zone gate (entries + exits); hours zero-filled on alive days"})
    sites = pd.DataFrame(sites)
    ok = sites.lon.notna()
    m = [G.match_edge(pt, None, service_penalty=5.0) if good else
         {"match_quality": "failed", "match_note": "no gate coordinates"}
         for pt, good in zip(to_work(sites.lon.fillna(0), sites.lat.fillna(0)), ok)]
    sites = pd.concat([sites, pd.DataFrame(m)], axis=1)
    print(f"gates: {len(sites)} sites")
    return sites, pd.concat(obs, ignore_index=True)


# ============================================================================ Invipo loops


def _lane_keys(det: pd.DataFrame) -> pd.DataFrame:
    """One row per vehicle detector with (signal group, lane key, position, preference rank) or excluded."""
    d = det[det.kind == "vehicle"].copy()
    suf = d.suffix.fillna("")
    d["sg"] = d.signal_type.fillna("") + d.approach.fillna("")
    d["excluded"] = suf.isin(["vzd", "_udp"]) | d.detector_name.str.contains("GATE", case=False)
    lane = d.lane.astype("Int64").astype(str)
    fj = suf.str.match(r"^_F_J \d$")
    sp = suf.str.match(r"^ \d$")
    d["lane_key"] = np.where(d.lane.notna(), "L" + lane, d.detector_name)
    d.loc[fj, "lane_key"] = "FJ"
    d.loc[fj, "det_index"] = suf[fj].str[-1].astype(float)
    d.loc[sp, "lane_key"] = "L" + suf[sp].str[-1]
    pos = d.det_index.astype(float)
    d["pref"] = np.where(pos >= 2, pos - 2, np.where(pos == 1, 10, 20))  # 2,3,4… then 1 then unknown
    return d


def loop_sites(G: Graph) -> tuple[pd.DataFrame, pd.DataFrame]:
    src = raw_dir("invipo")
    det = pd.read_parquet(src / "detectors.parquet")
    ctrl = pd.read_parquet(src / "controllers.parquet")
    # hourly vehicles per detector from the 10-min files: Σ veh/h ÷ 6. Intervals without vehicles are
    # simply absent in the API (zero rows are ~1-6 %, nights ~half missing), so absent = 0 on alive days.
    # (detector_hourly.parquet averages the present intervals instead and overstates quiet hours.)
    import duckdb

    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    glob = str(src / "detector_10min" / "*" / "vehicle__*.parquet")
    h = con.execute(f"""
        SELECT item_id, detector_no::INTEGER AS detector_no, date_trunc('hour', ts) AS ts,
               sum(vehicles_per_hour) FILTER (WHERE vehicles_per_hour <= 3000) / 6.0 AS veh, count(*) AS nint,
               count(*) FILTER (WHERE vehicles_per_hour > 3000) AS nbad
        FROM read_parquet('{glob}') WHERE is_valid GROUP BY ALL""").df()
    h["ts"] = pd.to_datetime(h.ts, utc=True)
    lk = _lane_keys(det)
    n_excl = int(lk.excluded.sum())
    lk = lk[~lk.excluded]
    lk["key"] = lk.item_id + "/" + lk.detector_no.astype(str)
    h["key"] = h.item_id + "/" + h.detector_no.astype(str)
    h = h[h.key.isin(lk.key)]
    g = alive_grid(h[["key", "ts", "veh", "nint", "nbad"]], "key", "nint", "veh", busy_vph=float("inf"))
    g["veh"] = g.veh.fillna(0.0)
    g["nbad"] = g.nbad.fillna(0)
    g = g.merge(lk[["key", "item_id", "sg", "lane_key", "pref"]], on="key")
    g["d"] = g.ts.dt.tz_convert(TZ).dt.date
    g["lane"] = g.sg + ":" + g.lane_key

    # one detector per (controller, signal group, lane) and local day: best preference alive that day
    choice = (g[g.alive].drop_duplicates(["item_id", "lane", "d", "key"])
              .sort_values(["item_id", "lane", "d", "pref"]).drop_duplicates(["item_id", "lane", "d"]))
    rep = g.merge(choice[["item_id", "lane", "d", "key"]], on=["item_id", "lane", "d", "key"])

    # merge lanes that are the same stream counted twice (corr ≥ 0.98 and means within 5 %)
    drops = []
    for (item, sg), gg in rep.groupby(["item_id", "sg"]):
        w = gg.pivot_table(index="ts", columns="lane", values="veh")
        if w.shape[1] < 2:
            continue
        cols = sorted(w.columns, key=lambda c: -w[c].notna().sum())
        kept = []
        for c in cols:
            dup = False
            for k in kept:
                x = w[[c, k]].dropna()
                if len(x) > 200 and x[c].corr(x[k]) >= 0.98 and abs(x[c].mean() - x[k].mean()) <= 0.05 * x[k].mean():
                    dup = True
                    drops.append((item, c, k))
                    break
            if not dup:
                kept.append(c)
    if drops:
        dd = pd.DataFrame(drops, columns=["item_id", "lane", "dup_of"])
        rep = rep.merge(dd[["item_id", "lane"]], how="left", indicator=True)
        rep = rep[rep._merge == "left_only"].drop(columns="_merge")

    rep["month"] = rep.ts.dt.tz_convert(None).dt.to_period("M")
    universe = rep.groupby(["item_id", "month"]).lane.nunique().rename("n_lanes_total")
    o = rep.groupby(["item_id", "ts", "month"]).agg(
        veh=("veh", "sum"), n_lanes=("lane", "nunique"), nint=("nint", "sum"), nbad=("nbad", "sum")).reset_index()
    o = o.merge(universe.reset_index(), on=["item_id", "month"])
    # an hour without any interval from any lane at a normally busy hour is an outage
    o["lh"] = o.ts.dt.tz_convert(TZ).dt.hour
    med = o[o.nint > 0].groupby(["item_id", "lh"]).veh.median().rename("med")
    o = o.merge(med.reset_index(), on=["item_id", "lh"], how="left")
    outage = (o.nint == 0) & (o.med.fillna(0) >= 50)
    o["valid"] = (o.n_lanes >= LANE_SHARE_VALID * o.n_lanes_total) & ~outage & (o.nbad == 0)
    o["site_id"] = "loop:" + o.item_id
    o["heavy"] = np.nan
    obs = o[["site_id", "ts", "veh", "heavy", "valid", "n_lanes", "n_lanes_total"]]

    lanes_used = rep.groupby("item_id").lane.nunique()
    sites = []
    c = ctrl[ctrl.item_id.isin(o.item_id.unique())]
    for r in c.itertuples():
        crossing = bool(re.search(r"p[řr]echod", str(r.name), re.I)) and " x " not in str(r.name)
        pt = to_work([r.lon], [r.lat]).iloc[0]
        if crossing:
            m = G.match_edge(pt, None)
            kind = "edge"
            if m["match_quality"] != "failed":
                m["match_note"] = "; ".join(x for x in ["mid-block crossing → edge, both directions", m.get("match_note")] if x)
        else:
            m = G.match_node(pt)
            kind = "node"
            if m["match_quality"] == "failed":
                e = G.match_edge(pt, None)
                if e["match_quality"] != "failed":
                    m = {**e, "match_quality": "ambiguous", "match_note": "no junction within 40 m → nearest edge"}
                    kind = "edge"
        sites.append({"site_id": f"loop:{r.item_id}", "source": "loop", "kind": kind, "name": r.name,
                      "source_ref": r.item_id, "lon": r.lon, "lat": r.lat, "calibrated": True,
                      "n_lanes": int(lanes_used.get(r.item_id, 0)),
                      "daily_note": "entering volume, Σ one detector per vehicle lane" if kind == "node"
                      else "through volume at a crossing, both directions", **m})
    sites = pd.DataFrame(sites)
    print(f"loops: {len(sites)} controllers with data; {n_excl} remote/udp detectors excluded; "
          f"{len(drops)} duplicate lane series merged")
    return sites, obs


# ============================================================================ Telraam


def telraam_sites(G: Graph) -> tuple[pd.DataFrame, pd.DataFrame]:
    src = raw_dir("telraam")
    t = pd.read_parquet(src / "telraam_hourly.parquet")
    segs = gpd.read_parquet(src / "segments.parquet").to_crs(CRS_WORK)
    t["veh"] = t.car + t.heavy
    t["valid"] = (t.night.fillna(0) == 0) & ~t.all_zero
    t["veh_lft"] = t.car_lft + t.heavy_lft
    t["veh_rgt"] = t.car_rgt + t.heavy_rgt
    t["site_id"] = "telraam:" + t.segment_id.astype(str)
    t = t[~t.all_zero]
    obs = t.rename(columns={"pedestrian": "ped"})[["site_id", "ts", "veh", "heavy", "bike", "ped", "valid",
                                                  "veh_lft", "veh_rgt", "night"]]
    sites = []
    for s in segs.itertuples():
        line = linemerge(s.geometry) if s.geometry.geom_type == "MultiLineString" else s.geometry
        if line.geom_type == "MultiLineString":
            line = max(line.geoms, key=lambda g: g.length)
        m = G.match_line(line)
        mid = gpd.GeoSeries([line.interpolate(0.5, normalized=True)], crs=CRS_WORK).to_crs(CRS_WGS84).iloc[0]
        sites.append({"site_id": f"telraam:{s.segment_id}", "source": "telraam", "kind": "edge",
                      "source_ref": str(s.segment_id), "lon": mid.x, "lat": mid.y, "calibrated": True,
                      "daily_note": "dark hours estimated: night count × day's car+heavy share", **m})
    sites = pd.DataFrame(sites)

    # daily estimate incl. dark hours (night counts are all modes, unclassified)
    tt = t.copy()
    tt["d"] = tt.ts.dt.tz_convert(TZ).dt.date
    day = tt.groupby(["site_id", "d"]).agg(
        veh=("veh", "sum"), night=("night", "sum"), allm=("veh", "size"),
        cls=("car", "sum"), hv=("heavy", "sum"), bk=("bike", "sum"), pd_=("pedestrian", "sum")).reset_index()
    share = (day.cls + day.hv) / (day.cls + day.hv + day.bk + day.pd_).replace(0, np.nan)
    day["est"] = day.veh + day.night * share
    exp = {d: len(pd.date_range(pd.Timestamp(d, tz=TZ), pd.Timestamp(d + timedelta(days=1), tz=TZ), freq="h",
                                inclusive="left")) for d in day.d.unique()}
    full = day.allm == day.d.map(exp)
    wd = day.d.map(lambda d: d.weekday() < 5 and d not in HOLIDAYS)
    est = day[full & wd].groupby("site_id").agg(tel_daily=("est", "mean"), tel_days=("est", "size"))
    sites = sites.merge(est, left_on="site_id", right_index=True, how="left")
    print(f"telraam: {len(sites)} segments")
    return sites, obs


# ============================================================================ census


def census_sites(G: Graph) -> pd.DataFrame:
    cs = gpd.read_parquet(raw_dir("rsd") / "census_2025_sections.parquet")
    cs = cs[cs.geometry.notna() & (cs.SV > 0)].to_crs(CRS_WORK)
    hull = shapely.box(*G.edges.total_bounds)
    n_out = int((~cs.geometry.intersects(hull)).sum())
    cs = cs[cs.geometry.intersects(hull)].reset_index(drop=True)
    cs["road"] = cs.PSILNICE.map(road_no)
    car = G.car
    mids = gpd.GeoDataFrame({"k": range(len(car))}, geometry=car.geometry.interpolate(0.5, normalized=True).values,
                            crs=CRS_WORK)
    j = gpd.sjoin_nearest(mids, cs[["CIS_SU", "road", "geometry"]], max_distance=CENSUS_MAX_M, how="inner",
                          distance_col="d")
    j = j[~j.index.duplicated()]
    er = car.ref.map(refs).values[j.k.values]
    ok = [(r in sr) or (not sr and d < 8) for r, sr, d in zip(j.road.values, er, j.d.values)]
    j = j[np.array(ok, dtype=bool)]
    j["edge_id"] = car.edge_id.values[j.k.values]
    edges_by = j.groupby("CIS_SU").edge_id.apply(lambda s: sorted(map(int, s)))
    dist_by = j.groupby("CIS_SU").d.median()
    rows = []
    for r in cs.itertuples():
        line = r.geometry if r.geometry.geom_type == "LineString" else linemerge(r.geometry)
        mid = line.interpolate(0.5, normalized=True) if line.geom_type == "LineString" else r.geometry.centroid
        eids = edges_by.get(r.CIS_SU, [])
        rep_edge, dist, note = None, None, None
        if eids:
            sub = car[car.edge_id.isin(eids)]
            dd = sub.geometry.distance(mid)
            rep_edge, dist = int(sub.edge_id.iloc[int(np.argmin(dd.values))]), float(dist_by[r.CIS_SU])
        else:
            near = car.sindex.query(r.geometry, predicate="dwithin", distance=CENSUS_MAX_M)
            note = ("road number differs from the nearby car edges' ref" if len(near)
                    else "section lies outside the graph's road coverage")
        rows.append({"site_id": f"census:{r.CIS_SU}", "source": "census", "kind": "section", "source_ref": r.CIS_SU,
                     "name": f"{r.PSILNICE} {r.ZU} – {r.KU}", "_mid": mid,
                     "edge_id": rep_edge, "dir": 0, "edge_ids": ",".join(map(str, eids)) or None,
                     "n_edges": len(eids), "match_dist_m": None if dist is None else round(dist, 1),
                     "match_quality": "good" if eids else "failed",
                     "match_note": note,
                     "calibrated": True, "mean_weekday_daily": float(r.SV),
                     "heavy_share": float(r.TV) / float(r.SV) if r.SV else np.nan,
                     "daily_note": "census 2025 AADT (annual average of all days), not a weekday mean"})
    s = pd.DataFrame(rows)
    ll = gpd.GeoSeries(s.pop("_mid"), crs=CRS_WORK).to_crs(CRS_WGS84)
    s["lon"], s["lat"] = ll.x.values, ll.y.values
    print(f"census: {len(s)} sections with SV>0 inside the graph extent ({n_out} outside skipped), "
          f"{int((s.n_edges > 0).sum())} matched to edges")
    return s


# ============================================================================ assemble + checks


def main() -> None:
    out = processed_dir()
    G = Graph()
    parts = [citiq_sites(G), gate_sites(G), loop_sites(G), telraam_sites(G)]
    sites = pd.concat([p[0] for p in parts], ignore_index=True)
    frames = []
    for p in parts:
        o = p[1].copy()
        o["ts"] = pd.to_datetime(o["ts"], utc=True).astype("datetime64[us, UTC]")
        frames.append(o)
    obs = pd.concat(frames, ignore_index=True)
    obs["valid"] = obs["valid"].fillna(False).astype(bool)
    obs = obs.sort_values(["site_id", "ts"]).reset_index(drop=True)

    # coverage and daily volumes from the hourly table
    cov = obs.groupby("site_id").agg(first_ts=("ts", "min"), last_ts=("ts", "max"),
                                     n_hours=("valid", "sum"))
    hv = obs[obs.valid & obs.heavy.notna()].groupby("site_id")[["heavy", "veh"]].sum()
    cov["heavy_share"] = hv.heavy / hv.veh.replace(0, np.nan)
    tel_bh = obs[obs.site_id.str.startswith("telraam:") & obs.valid].groupby("site_id")[["heavy", "veh"]].sum()
    cov.loc[tel_bh.index, "heavy_share"] = tel_bh.heavy / tel_bh.veh.replace(0, np.nan)
    sites = sites.merge(cov, left_on="site_id", right_index=True, how="left")
    sites = sites.merge(daily_stats(obs), left_on="site_id", right_index=True, how="left")
    tel = sites.source == "telraam"
    sites.loc[tel, "mean_weekday_daily"] = sites.loc[tel, "tel_daily"]
    sites.loc[tel, "n_full_weekdays"] = sites.loc[tel, "tel_days"]
    sites = sites.drop(columns=["tel_daily", "tel_days"])
    sites = pd.concat([sites, census_sites(G)], ignore_index=True)

    # loop nodes vs ŘSD census arms within 150 m (Σ SV / 2 ≈ inbound AADT from the census-covered arms)
    cs = gpd.read_parquet(raw_dir("rsd") / "census_2025_sections.parquet").to_crs(CRS_WORK)
    cs = cs[cs.SV > 0]
    lp = sites.source == "loop"
    pts = to_work(sites.loc[lp, "lon"], sites.loc[lp, "lat"])
    half, roads = [], []
    for pt in pts:
        near = cs[cs.geometry.distance(pt) <= 150]
        half.append(near.SV.sum() / 2 if len(near) else np.nan)
        roads.append(" ".join(near.PSILNICE.astype(str).str.strip()) or None)
    sites.loc[lp, "census_arms_sv_half"] = half
    sites.loc[lp, "census_arms_roads"] = roads
    sites["ratio_to_census_arms"] = sites.mean_weekday_daily / sites.census_arms_sv_half
    n_arms = sites.census_arms_roads.fillna("").str.split().map(len)
    suspect = lp & (n_arms >= 3) & (sites.ratio_to_census_arms > 2.0)
    sites["volume_flag"] = np.where(suspect, "loop total >2x census inflow with >=3 census arms: lanes likely "
                                    "double counted (name convention?)", None)

    sites["calibrated"] = sites.calibrated.fillna(False).astype(bool)
    for c in ("edge_id", "node_id", "n_hours", "n_full_weekdays", "n_devices", "n_lanes", "n_edges"):
        if c in sites:
            sites[c] = pd.to_numeric(sites[c], errors="coerce").astype("Int64")
    sites["dir"] = pd.to_numeric(sites["dir"], errors="coerce").astype("Int8")
    sites = gpd.GeoDataFrame(sites, geometry=gpd.points_from_xy(sites.lon, sites.lat), crs=CRS_WGS84)
    sites.to_parquet(out / "count_sites.parquet", index=False)
    obs.to_parquet(out / "count_obs_hourly.parquet", index=False)
    print(f"\nwrote count_sites.parquet ({len(sites)} sites) and count_obs_hourly.parquet ({len(obs)} rows, "
          f"{int(obs.valid.sum())} valid)")
    checks(sites, obs, G)


def checks(sites: pd.DataFrame, obs: pd.DataFrame, G: Graph) -> None:
    pd.set_option("display.width", 200)
    print("\n== sites per source × match quality")
    print(pd.crosstab(sites.source, sites.match_quality, margins=True).to_string())
    print("\n== match distance (m)")
    print(sites.groupby("source").match_dist_m.describe(percentiles=[0.5, 0.9]).round(1).to_string())
    bad = sites[sites.match_quality != "good"][["site_id", "name", "match_quality", "match_dist_m", "match_note"]]
    print(f"\n== not good ({len(bad)})\n{bad.to_string(max_colwidth=60)}")

    print("\n== weekday hourly profile (local time, mean veh/h on valid non-holiday weekdays), calibrated CITIQ")
    cal = sites[(sites.source == "citiq") & sites.calibrated].sort_values("n_hours", ascending=False)
    picks = cal.drop_duplicates("source_ref").head(3).site_id.tolist()
    o = obs[obs.site_id.isin(picks) & obs.valid].copy()
    loc = o.ts.dt.tz_convert(TZ)
    o = o[(loc.dt.weekday < 5).values & ~loc.dt.date.isin(HOLIDAYS).values]
    o["h"] = o.ts.dt.tz_convert(TZ).dt.hour
    prof = o.pivot_table(index="h", columns="site_id", values="veh", aggfunc="mean").round(1)
    print(prof.T.to_string())
    print("peak hour:", prof.idxmax().to_dict())

    print("\n== loop sanity: 135 Pražská x tř. Míru")
    lp = sites[sites.name.astype(str).str.contains("Pražská x tř. Míru", regex=False)]
    if len(lp):
        r = lp.iloc[0]
        pt = to_work([r.lon], [r.lat]).iloc[0]
        print(f"loop entering volume, mean weekday: {r.mean_weekday_daily:,.0f} veh/day ({r.n_full_weekdays} full "
              f"weekdays, {r.n_lanes} lanes); census arms within 150 m [{r.census_arms_roads}]: Σ SV/2 = "
              f"{r.census_arms_sv_half:,.0f} (AADT) → ratio {r.ratio_to_census_arms:.2f}")
        other = sites[(sites.source.isin(["citiq", "telraam", "gate"])) & sites.mean_weekday_daily.notna()].copy()
        other["d"] = to_work(other.lon, other.lat).distance(pt).values
        print(other[other.d <= 350].sort_values("d")[["site_id", "name", "calibrated", "d", "mean_weekday_daily"]]
              .round(0).to_string())
    print("\n== all loop sites vs census arms (ratio > 1 is expected where some arms carry no census)")
    lt = sites[sites.source == "loop"][["name", "kind", "n_lanes", "mean_weekday_daily", "n_full_weekdays",
                                        "census_arms_sv_half", "ratio_to_census_arms", "census_arms_roads"]]
    print(lt.sort_values("mean_weekday_daily").round(2).to_string(max_colwidth=40))

    print("\n== mean_weekday_daily outside 50 … 60,000")
    x = sites[(sites.mean_weekday_daily > 60000) | (sites.mean_weekday_daily < 50)]
    print(x[["site_id", "name", "source", "mean_weekday_daily", "n_full_weekdays", "calibrated"]].to_string()
          if len(x) else "none")
    print("\n== sites without any full valid weekday:",
          int(sites[sites.source != "census"].n_full_weekdays.fillna(0).eq(0).sum()))


if __name__ == "__main__":
    main()

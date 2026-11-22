"""Model M1: weekday daily motor-vehicle volume and heavy-vehicle share per mapped street segment (v1).

Replaces models/volume_v0.py (ridge on census AADT + class priors for local streets) with a LightGBM model
trained on real counts from every road source in count_sites.parquet.

Labels (one row per edge, average weekday daily volume, both directions of that edge together):
  census    ŘSD 2025 AADT on its matched segments (segment_features: same road number required, ramps and
            roundabouts dropped) × weekday factor F_WD estimated from the loop controllers' day-of-week pattern.
            A one-way carriageway of a dual road gets half the section AADT (the census counts both
            carriageways). Weight per segment = min(1, 4 / segments in the section) → ≤ 4 per section.
  citiq     CITIQ road magnetometers (not the parking-zone gate devices), recent window only (local days from
            RECENT_FROM): full valid non-holiday weekdays, dead-device days (< 25 % of the site's median)
            dropped, ≥ MIN_DAYS days per direction. Directions of a profile on one two-way edge are summed; on
            one-way edges each carriageway gets its own direction. A single measured direction on a two-way
            edge is doubled (weight × 0.5). Weight = min(1, days / 15) × 0.6 if uncalibrated × 0.8 if the
            edge match was ambiguous.
  telraam   car + heavy, both directions (count_sites daily estimate incl. dark hours), weight 0.8.
  loop_edge mid-block crossing controller with a clean edge match (through volume, both directions).
  Junction loops are never used for training: they are the independent validation (entering volume).

Model: LightGBM on log(daily volume), monotone increasing in car/truck betweenness and road rank.
CV: GroupKFold, groups = connected components of street name (or ref, or 500 m block) and census section.
Validation: junction loops, Σ predicted volume on the arms ÷ 2 vs loop entering volume ÷ LOOP_ENTRY_FACTOR.
Heavy share: see heavy_share(). Hourly profiles: per-site hour shares over full valid days, median per group.

Outputs (data/processed/):
  volume_v1.parquet        edge_id, aadt_est (weekday daily, both directions), heavy_share_est, profile_group,
                           label_source, label_daily, label_weight, oof_pred
  hourly_profiles.parquet  profile_group × day_type (weekday | weekend) × local hour: share of the day,
                           plus day_factor (that day type's daily volume ÷ weekday daily)
  volume_v1.report.json    metrics, class medians, loop validation, exclusions
  models/volume_v1.txt     LightGBM booster

Run: cd pipeline && uv run python -I -m deoroadant.models.volume
"""

from __future__ import annotations

import json
import math
from datetime import date

import geopandas as gpd
import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from sklearn.linear_model import RidgeCV
from sklearn.model_selection import GroupKFold

from ..config import CRS_WORK, PROCESSED, processed_dir
from ..features.count_sites import HOLIDAYS, TZ
from . import volume_v0

RECENT_FROM = date(2026, 9, 1)  # CITIQ: older (ZIP-era) series of the long-running devices are on another basis
MIN_DAYS = 5
DEAD_DAY_FRAC = 0.25
LOOP_ENTRY_FACTOR = 1.3  # junction loops count ~1.2-1.4× the census inflow (count_sites check)
SEED = 7

FEATURES = [
    "log_btw_car", "log_btw_truck", "road_rank", "lanes", "maxspeed_kmh", "oneway", "is_link", "plan_main_network",
    "plan_supra_city", "winter_priority", "admin_level", "log_residents", "log_day_density", "log_pt_departures",
    "log_poi", "parking_per_100m", "signals_on", "intersections_at_ends", "end_degree", "log_length", "calming_on",
    "truck_ok",
]
MONOTONE = {"log_btw_car": 1, "log_btw_truck": 1, "road_rank": 1}
PARAMS = dict(
    objective="regression", learning_rate=0.03, num_leaves=4, min_data_in_leaf=20, min_sum_hessian_in_leaf=0.5,
    feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=2.0, verbose=-1, seed=SEED,
    monotone_constraints_method="advanced", deterministic=True, num_threads=4,
)
N_ROUNDS = 800  # small trees, picked from 8 variants on the grouped CV (differences within ~3 points)
# Classes without a single label: the trees cannot tell them from the lowest-rank / non-link class they share
# leaves with (rank 1 has no data, so living streets land in residential leaves; motorway ramps in motorway
# leaves). Prior factors on the model output, applied only while the class has no labels.
UNLABELLED_CLASS_FACTOR = {"living_street": 0.3, "motorway_link": 0.4, "trunk_link": 0.4, "primary_link": 0.4}
# Road sites dropped after inspection (reason goes to the report)
EXCLUDE_SITES = {
    "citiq:346:A": "profile 'E.Beneše1' matched (ambiguous) to an unnamed side edge; 134/day both directions is 17× "
                   "below the same street's other profile E.Beneše2 (2,300/day)",
    "citiq:346:B": "see citiq:346:A",
}

PROFILE_GROUP = {
    "motorway": "major", "trunk": "major", "primary": "major", "secondary": "major",
    "tertiary": "tertiary",
    "unclassified": "local", "residential": "local", "living_street": "local", "service": "local",
}
CLASS_ORDER = ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street"]


def profile_group(highway: str) -> str:
    return PROFILE_GROUP.get(str(highway).replace("_link", ""), "local")


# ============================================================================ day tables


def day_table(obs: pd.DataFrame) -> pd.DataFrame:
    """site × local day: daily sum, all hours valid?, weekday (Mon-Fri, non-holiday) / weekend (Sat, Sun, holiday)."""
    o = obs[["site_id", "ts", "veh", "valid"]].copy()
    loc = o.ts.dt.tz_convert(TZ)
    o["d"] = loc.dt.date
    o["ok"] = o.valid & o.veh.notna()
    g = o.groupby(["site_id", "d"]).agg(n_ok=("ok", "sum"), n=("ok", "size"), tot=("veh", "sum")).reset_index()
    exp = {d: len(pd.date_range(pd.Timestamp(d, tz=TZ), pd.Timestamp(d, tz=TZ) + pd.Timedelta(days=1), freq="h",
                                inclusive="left")) for d in g.d.unique()}
    g["full"] = g.n_ok == g.d.map(exp)
    g["dow"] = g.d.map(lambda d: d.weekday())
    g["holiday"] = g.d.isin(HOLIDAYS)
    g["day_type"] = np.where((g.dow < 5) & ~g.holiday, "weekday", "weekend")
    g = g[g.full].copy()
    # dead-device days: far below the site's usual level for that day type
    med = g.groupby(["site_id", "day_type"]).tot.transform("median")
    g["dead"] = g.tot < DEAD_DAY_FRAC * med
    return g


def weekday_factor(sites: pd.DataFrame, days: pd.DataFrame) -> tuple[float, dict]:
    """mean weekday daily ÷ AADT-like mean (average of the 7 day-of-week means; holidays dropped).
    From the junction loops (main roads, like the census sections)."""
    lp = sites[(sites.source == "loop") & sites.volume_flag.isna()].site_id
    d = days[days.site_id.isin(lp) & ~days.dead & ~days.holiday]
    by = d.groupby(["site_id", "dow"]).tot.mean().unstack()
    by = by[(d.groupby(["site_id", "dow"]).size().unstack() >= 4).all(axis=1)]
    f = by[[0, 1, 2, 3, 4]].mean(axis=1) / by.mean(axis=1)
    sat = by[5] / by[[0, 1, 2, 3, 4]].mean(axis=1)
    sun = by[6] / by[[0, 1, 2, 3, 4]].mean(axis=1)
    info = {"sites": int(len(f)), "median": round(float(f.median()), 3), "iqr": [round(float(f.quantile(q)), 3)
                                                                                 for q in (0.25, 0.75)],
            "saturday_vs_weekday": round(float(sat.median()), 3), "sunday_vs_weekday": round(float(sun.median()), 3)}
    return float(f.median()), info


# ============================================================================ labels


def _bearing(line) -> float:
    (x0, y0), (x1, y1) = line.coords[0], line.coords[-1]
    return math.degrees(math.atan2(x1 - x0, y1 - y0)) % 360.0


def census_labels(f: pd.DataFrame, geo: gpd.GeoDataFrame, f_wd: float) -> pd.DataFrame:
    lab = f[f.census_aadt.notna() & f.car_ok & ~f.is_link & f.road_number.notna() & (f.junction != "roundabout")]
    lab = lab[["edge_id", "census_section", "census_aadt", "oneway", "highway"]].copy()
    g = geo.set_index("edge_id").loc[lab.edge_id]
    lab["bearing"] = [(_bearing(ln) + (180.0 if ow == -1 else 0.0)) % 360.0
                      for ln, ow in zip(g.geometry.values, g.oneway_dir.values)]
    lab["geom"] = g.geometry.values
    # one-way carriageway of a dual road: an opposite-direction one-way segment of the same section within 40 m
    dual = np.zeros(len(lab), dtype=bool)
    for _, s in lab[lab.oneway].groupby("census_section"):
        idx = s.index
        for i in idx:
            for j in idx:
                if i == j:
                    continue
                diff = abs(s.at[i, "bearing"] - s.at[j, "bearing"]) % 360.0
                if min(diff, 360 - diff) > 120 and s.at[i, "geom"].distance(s.at[j, "geom"]) <= 40:
                    dual[lab.index.get_loc(i)] = True
                    break
    lab["dual_half"] = dual
    n_seg = lab.groupby("census_section").edge_id.transform("size")
    out = pd.DataFrame({
        "edge_id": lab.edge_id.values,
        "label_daily": (lab.census_aadt * f_wd * np.where(dual, 0.5, 1.0)).values,
        "label_weight": np.minimum(1.0, 4.0 / n_seg).values,
        "label_source": "census",
        "census_section": lab.census_section.values,
        "note": np.where(dual, "dual carriageway: half of section AADT", None),
        "n_days": np.nan, "calibrated": True,
    })
    return out


def citiq_labels(sites: pd.DataFrame, days: pd.DataFrame, f: pd.DataFrame, geo: gpd.GeoDataFrame,
                 excluded: list) -> pd.DataFrame:
    c = sites[sites.source == "citiq"].copy()
    for sid, why in EXCLUDE_SITES.items():
        if sid in set(c.site_id):
            excluded.append({"site_id": sid, "name": c.loc[c.site_id == sid, "name"].iloc[0], "reason": why})
    c = c[~c.site_id.isin(EXCLUDE_SITES)]
    d = days[days.site_id.isin(c.site_id) & (days.day_type == "weekday") & ~days.dead & (days.d >= RECENT_FROM)]
    st = d.groupby("site_id").agg(daily=("tot", "mean"), n_days=("tot", "size"))
    c = c.merge(st, left_on="site_id", right_index=True, how="left")
    c["n_days"] = c.n_days.fillna(0).astype(int)
    feat_ok = set(f.edge_id[f.car_ok])
    oneway = geo.set_index("edge_id").oneway_dir
    for r in c.itertuples():
        if r.n_days < MIN_DAYS:
            why = (f"{r.n_days} full valid weekdays since {RECENT_FROM} (< {MIN_DAYS})"
                   + (f"; all-time mean {r.mean_weekday_daily:.0f}/day over {r.n_full_weekdays} days is stale"
                      if (r.n_full_weekdays or 0) > 100 else ""))
            excluded.append({"site_id": r.site_id, "name": r.name, "reason": why})
        elif r.edge_id not in feat_ok:
            excluded.append({"site_id": r.site_id, "name": r.name, "reason": "edge not a mapped car segment"})
    c = c[(c.n_days >= MIN_DAYS) & c.edge_id.isin(feat_ok)]
    n_dir_profile = sites[sites.source == "citiq"].groupby("source_ref").site_id.size()
    rows = []
    for pid, p in c.groupby("source_ref"):
        both = len(p) == 2 and n_dir_profile[pid] == 2
        for e, pe in p.groupby("edge_id"):
            two_way = oneway.get(e, 0) == 0
            note = None
            if not two_way:
                val, used = pe.daily.sum(), pe
            elif both:
                val, used = p.daily.sum(), p
                note = "both directions summed"
            else:
                val, used = 2.0 * pe.daily.sum(), pe
                note = "single direction on a two-way edge, doubled"
            w = min(1.0, used.n_days.min() / 15.0)
            w *= 1.0 if used.calibrated.all() else 0.6
            w *= 0.8 if (used.match_quality != "good").any() else 1.0
            w *= 0.5 if note and note.startswith("single") else 1.0
            rows.append({"edge_id": int(e), "label_daily": float(val), "label_weight": round(w, 3),
                         "label_source": "citiq", "census_section": None, "note": note,
                         "n_days": int(used.n_days.min()), "calibrated": bool(used.calibrated.all()),
                         "site_ids": ",".join(used.site_id)})
    return pd.DataFrame(rows)


def other_labels(sites: pd.DataFrame, f: pd.DataFrame, excluded: list) -> pd.DataFrame:
    feat_ok = set(f.edge_id[f.car_ok])
    rows = []
    for r in sites[sites.source == "telraam"].itertuples():
        if pd.isna(r.mean_weekday_daily) or r.edge_id not in feat_ok:
            excluded.append({"site_id": r.site_id, "name": r.edge_name,
                             "reason": "no full weekday" if pd.isna(r.mean_weekday_daily)
                             else f"matched to a non-car edge ({r.edge_highway})"})
            continue
        rows.append({"edge_id": int(r.edge_id), "label_daily": float(r.mean_weekday_daily), "label_weight": 0.8,
                     "label_source": "telraam", "census_section": None, "note": None,
                     "n_days": int(r.n_full_weekdays), "calibrated": True, "site_ids": r.site_id})
    lp = sites[(sites.source == "loop") & (sites.kind == "edge")]
    for r in lp.itertuples():
        crossing = "přechod" in str(r.name) or "prechod" in str(r.name)
        if not crossing or r.match_quality != "good" or pd.isna(r.mean_weekday_daily):
            why = ("junction controller with no junction within 40 m (entering volume, not an edge count)"
                   if not crossing else "edge match ambiguous" if r.match_quality != "good" else "no full weekday")
            excluded.append({"site_id": r.site_id, "name": r.name, "reason": why})
            continue
        if "Masarykova" in str(r.name) and r.edge_name != "Masarykova třída":
            excluded.append({"site_id": r.site_id, "name": r.name,
                             "reason": f"crossing on Masarykova but matched to {r.edge_name} ({r.edge_highway})"})
            continue
        rows.append({"edge_id": int(r.edge_id), "label_daily": float(r.mean_weekday_daily), "label_weight": 0.8,
                     "label_source": "loop_edge", "census_section": None, "note": "mid-block crossing loops",
                     "n_days": int(r.n_full_weekdays), "calibrated": True, "site_ids": r.site_id})
    return pd.DataFrame(rows)


# ============================================================================ features, groups


def design(f: pd.DataFrame) -> pd.DataFrame:
    X = pd.DataFrame(index=f.index)
    X["log_btw_car"] = np.log1p(f.betweenness_car * 1e4)
    X["log_btw_truck"] = np.log1p(f.betweenness_truck * 1e4)
    X["road_rank"] = f.road_rank.astype(float)
    X["lanes"] = f.lanes.clip(1, 6)
    X["maxspeed_kmh"] = f.maxspeed_kmh.clip(10, 130)
    X["oneway"] = f.oneway.astype(float)
    X["is_link"] = f.is_link.astype(float)
    X["plan_main_network"] = f.plan_main_network.astype(float)
    X["plan_supra_city"] = f.plan_supra_city.astype(float)
    X["winter_priority"] = f.winter_priority
    X["admin_level"] = f.administrator.map({"ŘSD": 2.0, "SSOK (Olomoucký kraj)": 1.0, "město Olomouc": 0.0})
    X["log_residents"] = np.log1p(f.residents_150m)
    X["log_day_density"] = np.log1p(f.zone_day_pop_density)
    X["log_pt_departures"] = np.log1p(f.pt_departures_150m)
    X["log_poi"] = np.log1p(f.poi_150m)
    X["parking_per_100m"] = f.parking_per_100m.clip(0, 60)
    X["signals_on"] = f.signals_on.astype(float)
    X["intersections_at_ends"] = f.intersections_at_ends.astype(float)
    X["end_degree"] = (f.u_degree + f.v_degree).astype(float)
    X["log_length"] = np.log(f.length_m.clip(lower=5))
    X["calming_on"] = f.calming_on.astype(float)
    X["truck_ok"] = f.truck_ok.astype(float)
    return X[FEATURES]


def cv_groups(lab: pd.DataFrame, geo: gpd.GeoDataFrame) -> np.ndarray:
    """Connected components over street name (else ref, else 500 m block) and census section."""
    g = geo.set_index("edge_id").loc[lab.edge_id]
    mid = g.geometry.interpolate(0.5, normalized=True)
    blk = ("blk:" + (mid.x // 500).astype(int).astype(str) + "_" + (mid.y // 500).astype(int).astype(str)).values
    name = g["name"].fillna("").str.strip().values
    ref = g["ref"].fillna("").str.strip().values
    k1 = np.where(name != "", "name:" + name, np.where(ref != "", "ref:" + ref, blk))
    k2 = np.where(lab.census_section.notna(), "sec:" + lab.census_section.astype(str), k1)
    keys, inv = np.unique(np.concatenate([k1, k2]), return_inverse=True)
    n = len(lab)
    a, b = inv[:n], inv[n:]
    m = coo_matrix((np.ones(n), (a, b)), shape=(len(keys), len(keys)))
    _, comp = connected_components(m, directed=False)
    return comp[a]


# ============================================================================ metrics


def metrics(y: np.ndarray, p: np.ndarray, w: np.ndarray | None = None) -> dict:
    """y, p in log space."""
    if len(y) == 0:
        return {"n": 0}
    ape = np.abs(np.exp(p - y) - 1)
    ss = ((y - p) ** 2).sum()
    st = ((y - y.mean()) ** 2).sum()
    return {"n": int(len(y)), "median_abs_pct_err": round(float(np.median(ape)), 3),
            "r2_log": round(float(1 - ss / st), 3) if st > 0 else None,
            "median_ratio": round(float(np.exp(np.median(p - y))), 3)}


def eval_by_source(lab: pd.DataFrame, cols: dict) -> dict:
    """Per source. Census evaluated per section (mean log over its segments), others per edge."""
    out = {}
    for src, s in lab.groupby("label_source"):
        key = s.census_section if src == "census" else s.edge_id
        agg = {"y": np.log(s.label_daily)}
        for name, c in cols.items():
            agg[name] = np.log(np.maximum(s[c], 1.0))
        e = pd.DataFrame(agg).groupby(key.values).mean()
        out[src] = {name: metrics(e.y.values, e[name].values) for name in cols}
        out[src]["unit"] = "census section" if src == "census" else "edge"
    return out


# ============================================================================ heavy share


def heavy_share(f: pd.DataFrame, geo: gpd.GeoDataFrame, sites: pd.DataFrame) -> tuple[np.ndarray, dict]:
    """Numbered roads: census TV/SV of the section, else the nearest section on the same road number (≤ 3 km),
    else the census class median. Non-numbered city streets: half the census class median for main classes
    (the census covers numbered through-roads only; calibrated CITIQ tertiary reads < 2 %), low fixed shares
    on local streets (calibrated CITIQ residential median ≈ 0.1-0.3 %). Then weight limits and truck bans."""
    cen = f.census_aadt.notna() & f.car_ok & (f.census_aadt > 0) & f.road_number.notna()
    hs_cen = (f.census_aadt_heavy / f.census_aadt).where(cen)
    sec = pd.DataFrame({"sec": f.census_section, "hs": hs_cen, "road": f.road_number, "hw": f.highway})[cen]
    # class medians from census sections (one value per section and class)
    by_class = sec.drop_duplicates(["sec", "hw"]).groupby(sec.hw.str.replace("_link", "")).hs.median()
    cal = sites[(sites.source == "citiq") & sites.calibrated & sites.heavy_share.notna()]
    cal_class = cal.groupby(cal.edge_highway.str.replace("_link", "")).heavy_share.median()
    numbered = {
        "motorway": by_class.get("motorway", 0.18), "trunk": by_class.get("trunk", by_class.get("primary", 0.08)),
        "primary": by_class.get("primary", 0.08), "secondary": by_class.get("secondary", 0.05),
        "tertiary": by_class.get("tertiary", 0.05), "unclassified": 0.03, "residential": 0.02,
    }
    city = {k: 0.5 * v for k, v in numbered.items() if k in ("motorway", "trunk", "primary", "secondary", "tertiary")}
    city.update({"unclassified": 0.02, "residential": max(0.005, float(cal_class.get("residential", 0.005))),
                 "living_street": 0.003, "service": 0.005})
    hw = f.highway.str.replace("_link", "")
    base = pd.Series(np.where(f.road_number.notna(), hw.map(numbered), hw.map(city)), index=f.index)
    base = base.fillna(hw.map(city)).fillna(0.005).astype(float)
    prior = {"numbered_roads": numbered, "city_streets": city}
    # same road number: nearest census section's share (main roads between counted sections)
    g = geo.set_index("edge_id").loc[f.edge_id]
    mid = gpd.GeoSeries(g.geometry.interpolate(0.5, normalized=True).values, crs=CRS_WORK)
    near = pd.Series(np.nan, index=f.index)
    for road, idx in f[f.road_number.notna() & ~cen].groupby("road_number").groups.items():
        sidx = f.index[cen & (f.road_number == road)]
        if len(sidx) == 0:
            continue
        src = mid.iloc[f.index.get_indexer(sidx)]
        for i in idx:
            dd = src.distance(mid.iloc[f.index.get_loc(i)])
            j = int(np.argmin(dd.values))
            if dd.values[j] <= 3000:
                near[i] = hs_cen[sidx[j]]
    hs = hs_cen.fillna(near).fillna(base)
    # restrictions (measured census values stay as they are)
    mw = f.maxweight_t
    capped = ~cen
    hs = np.where(capped & (mw <= 3.5), np.minimum(hs, 0.005), hs)
    hs = np.where(capped & (mw > 3.5) & (mw <= 7.5), np.minimum(hs, 0.01), hs)
    hs = np.where(capped & (mw > 7.5) & (mw <= 12), np.minimum(hs, 0.03), hs)
    hs = np.where(~f.truck_ok, 0.005, hs)  # trucks banned: buses only
    hs = np.clip(hs, 0.002, 0.35)
    info = {"census_class_median": {k: round(float(v), 3) for k, v in by_class.items()},
            "citiq_calibrated_class_median": {k: round(float(v), 4) for k, v in cal_class.items()},
            "prior_used": {g: {k: round(float(v), 4) for k, v in p.items()} for g, p in prior.items()},
            "segments_from_census": int(cen.sum()), "segments_from_same_road": int(near.notna().sum())}
    return np.where(f.car_ok, hs, 0.0), info


# ============================================================================ hourly profiles


def hourly_profiles(sites: pd.DataFrame, obs: pd.DataFrame, days: pd.DataFrame) -> pd.DataFrame:
    use = sites[((sites.source == "loop") & sites.volume_flag.isna())
                | (sites.source == "citiq")].copy()
    use["group"] = np.where(use.source == "loop", "major", use.edge_highway.map(profile_group))
    ok = days[~days.dead & days.site_id.isin(use.site_id)][["site_id", "d", "day_type", "tot"]]
    o = obs[obs.site_id.isin(use.site_id)][["site_id", "ts", "veh"]].copy()
    loc = o.ts.dt.tz_convert(TZ)
    o["d"] = loc.dt.date
    o["hour"] = loc.dt.hour
    o = o.merge(ok, on=["site_id", "d"])
    # per site: share of each hour = Σ hour volume / Σ daily volume over its full valid days
    n_days = ok.groupby(["site_id", "day_type"]).size()
    keep = n_days[n_days >= MIN_DAYS].index
    hs = o.groupby(["site_id", "day_type", "hour"]).veh.sum()
    tot = o.groupby(["site_id", "day_type"]).veh.sum()
    share = (hs / tot).rename("share").reset_index()
    share = share[share.set_index(["site_id", "day_type"]).index.isin(keep)]
    share = share.merge(use[["site_id", "group"]], on="site_id")
    # median over sites: a few factory-shift sites (spikes at 6, 14, 22 h) must not shape a whole class
    prof = share.groupby(["group", "day_type", "hour"]).agg(share=("share", "median"),
                                                             n_sites=("site_id", "nunique")).reset_index()
    prof["share"] = prof.share / prof.groupby(["group", "day_type"]).share.transform("sum")
    # weekend daily ÷ weekday daily per site, median per group
    m = ok.groupby(["site_id", "day_type"]).tot.mean().unstack()
    m = m[m.index.isin(keep.get_level_values(0))].dropna()
    fac = (m.weekend / m.weekday).rename("r").reset_index().merge(use[["site_id", "group"]], on="site_id")
    fac = fac.groupby("group").r.median()
    prof["day_factor"] = np.where(prof.day_type == "weekday", 1.0, prof.group.map(fac))
    return prof


# ============================================================================ loop validation


def loop_validation(sites: pd.DataFrame, geo: gpd.GeoDataFrame, preds: dict[str, pd.Series]) -> dict:
    lp = sites[(sites.source == "loop") & (sites.kind == "node") & sites.mean_weekday_daily.notna()]
    car = geo[geo.car_ok]
    rows = []
    for r in lp.itertuples():
        cl = {int(x) for x in str(r.node_ids).split(",")}
        touch = car[car.u.isin(cl) | car.v.isin(cl)]
        arms = touch[~(touch.u.isin(cl) & touch.v.isin(cl))]
        row = {"site_id": r.site_id, "name": r.name, "loop_entering": r.mean_weekday_daily,
               "n_arms": len(arms), "flag": r.volume_flag}
        for k, p in preds.items():
            v = arms.edge_id.map(p)
            row[f"covered_{k}"] = float(v.notna().mean())
            row[f"pred_inflow_{k}"] = float(v.fillna(0).sum() / 2)
        rows.append(row)
    t = pd.DataFrame(rows)
    target = t.loop_entering / LOOP_ENTRY_FACTOR
    out = {"sites": int(len(t)), "sites_flagged_double_counted_excluded": int(t.flag.notna().sum())}
    t = t[t.flag.isna()]
    target = target[t.index]
    for k in preds:
        ratio = t[f"pred_inflow_{k}"] / target
        t[f"ratio_{k}"] = ratio
        out[k] = {"n": int(len(ratio)),
                  "ratio_quantiles": {q: round(float(ratio.quantile(float(q))), 2)
                                      for q in ("0.1", "0.25", "0.5", "0.75", "0.9")},
                  "median_abs_log_err": round(float(np.median(np.abs(np.log(ratio)))), 3),
                  "share_within_0.67_1.5": round(float(((ratio > 0.67) & (ratio < 1.5)).mean()), 2)}
    out["per_site"] = t[["name", "loop_entering", "n_arms", "covered_v1"]
                        + [c for c in t if c.startswith(("pred_", "ratio_"))]] \
        .round(2).to_dict(orient="records")
    return out


# ============================================================================ main


def main() -> None:
    f = pd.read_parquet(PROCESSED / "segment_features.parquet")
    geo = gpd.read_parquet(PROCESSED / "graph_edges.parquet",
                           columns=["edge_id", "name", "ref", "oneway", "junction", "u", "v", "car_ok", "geometry"]
                           ).to_crs(CRS_WORK).rename(columns={"oneway": "oneway_dir"})
    f = f.merge(geo[["edge_id", "junction"]], on="edge_id", how="left")
    sites = gpd.read_parquet(PROCESSED / "count_sites.parquet")
    road_sites = sites[sites.source.isin(["citiq", "loop", "telraam"])].site_id
    obs = pd.read_parquet(PROCESSED / "count_obs_hourly.parquet", columns=["site_id", "ts", "veh", "valid"])
    obs = obs[obs.site_id.isin(road_sites)]
    days = day_table(obs)

    f_wd, f_wd_info = weekday_factor(sites, days)
    print(f"weekday factor (weekday daily ÷ AADT-like mean) from loops: {f_wd:.3f} {f_wd_info}")

    # ---------------------------------------------------------------- labels
    excluded: list[dict] = [{"site_id": s, "name": n, "reason": "parking-zone access gate, not a road-section count"}
                            for s, n in sites.loc[sites.source.isin(["gate", "citiq_gate"]), ["site_id", "name"]]
                            .itertuples(index=False)]
    for r in sites[(sites.source == "loop") & sites.volume_flag.notna()].itertuples():
        excluded.append({"site_id": r.site_id, "name": r.name,
                         "reason": "loop flagged double counted (also left out of the validation)"})
    cen = census_labels(f, geo, f_wd)
    cit = citiq_labels(sites, days, f, geo, excluded)
    oth = other_labels(sites, f, excluded)
    cit_all = cit.copy()
    # one row per edge: a direct count on the edge beats the census section value (kept as a cross-check)
    direct = pd.concat([cit, oth], ignore_index=True).sort_values("label_weight", ascending=False)
    direct = direct.drop_duplicates("edge_id")
    overlap = cen.merge(direct[["edge_id", "label_daily", "label_source", "calibrated"]], on="edge_id",
                        suffixes=("_census", "_count"))
    lab = pd.concat([direct, cen[~cen.edge_id.isin(direct.edge_id)]], ignore_index=True)
    lab = lab[lab.label_daily > 0].reset_index(drop=True)
    print("labels per source:", lab.label_source.value_counts().to_dict())
    if len(overlap):
        r = overlap.label_daily_count / overlap.label_daily_census
        print(f"count vs census on {len(overlap)} shared edges: median ratio {r.median():.2f}")

    # ---------------------------------------------------------------- CV
    X_all = design(f)
    row = pd.Series(np.arange(len(f)), index=f.edge_id)
    X = X_all.iloc[row[lab.edge_id].values].reset_index(drop=True)
    y = np.log(lab.label_daily.values)
    w = lab.label_weight.values
    groups = cv_groups(lab, geo)
    mono = [MONOTONE.get(c, 0) for c in FEATURES]
    params = {**PARAMS, "monotone_constraints": mono}
    oof = np.zeros(len(lab))
    oof_v0m = np.zeros(len(lab))  # v0 method (ridge on v0 features) refit on the same labels and folds
    Xv0 = volume_v0.design(f).iloc[row[lab.edge_id].values].reset_index(drop=True)
    folds = list(GroupKFold(n_splits=5).split(X, y, groups))
    for tr, te in folds:
        m = lgb.train(params, lgb.Dataset(X.iloc[tr], y[tr], weight=w[tr]), num_boost_round=N_ROUNDS)
        oof[te] = m.predict(X.iloc[te])
        r = RidgeCV(alphas=np.logspace(-2, 3, 20)).fit(Xv0.iloc[tr], y[tr], sample_weight=w[tr])
        oof_v0m[te] = r.predict(Xv0.iloc[te])
    lab["oof_pred"] = np.exp(oof)
    lab["oof_v0_method"] = np.exp(oof_v0m)
    v0 = pd.read_parquet(PROCESSED / "volume_v0.parquet").set_index("edge_id")
    lab["v0_file_wd"] = lab.edge_id.map(v0.aadt_est) * f_wd  # v0 is AADT (all days): same weekday factor
    ev = eval_by_source(lab, {"v1_oof": "oof_pred", "v0_file": "v0_file_wd", "v0_method_oof": "oof_v0_method"})
    all_ev = {name: metrics(y, np.log(np.maximum(lab[c].values, 1))) for name, c in
              [("v1_oof", "oof_pred"), ("v0_file", "v0_file_wd"), ("v0_method_oof", "oof_v0_method")]}
    print(json.dumps(ev, indent=1))

    # ---------------------------------------------------------------- final model
    booster = lgb.train(params, lgb.Dataset(X, y, weight=w), num_boost_round=N_ROUNDS)
    models_dir = processed_dir() / "models"
    models_dir.mkdir(exist_ok=True)
    booster.save_model(str(models_dir / "volume_v1.txt"))
    pred = np.exp(booster.predict(X_all))
    labelled_classes = set(f.highway[f.edge_id.isin(lab.edge_id)])
    prior_applied = {k: v for k, v in UNLABELLED_CLASS_FACTOR.items() if k not in labelled_classes}
    pred = pred * f.highway.map(prior_applied).fillna(1.0).values
    aadt = np.where(f.car_ok, np.clip(pred, 20, 80_000), 0.0)
    imp = pd.Series(booster.feature_importance("gain"), index=FEATURES)
    imp = (imp / imp.sum()).sort_values(ascending=False).round(3)

    hs, hs_info = heavy_share(f, geo, sites)
    out = pd.DataFrame({"edge_id": f.edge_id, "aadt_est": np.round(aadt, 0), "heavy_share_est": np.round(hs, 4),
                        "profile_group": f.highway.map(profile_group)})
    out = out.merge(lab[["edge_id", "label_source", "label_daily", "label_weight", "oof_pred"]], on="edge_id",
                    how="left")
    out.to_parquet(processed_dir() / "volume_v1.parquet", index=False)

    # ---------------------------------------------------------------- checks
    car = f.car_ok
    med = pd.DataFrame({"hw": f.highway, "v1": aadt, "v0": v0.aadt_est.reindex(f.edge_id).values * f_wd})[car]
    cls = med.groupby("hw").agg(n=("v1", "size"), v1_median=("v1", "median"), v0_median_wd=("v0", "median"))
    cls = cls.reindex([c for c in CLASS_ORDER + sorted(set(cls.index) - set(CLASS_ORDER)) if c in cls.index])
    print(cls.round(0).to_string())
    ordered = cls.reindex([c for c in CLASS_ORDER if c in cls.index]).v1_median
    monotone_ok = bool((ordered.diff().dropna() <= 0).all())

    preds = {"v1": pd.Series(aadt, index=f.edge_id),
             "v0": pd.Series(v0.aadt_est.reindex(f.edge_id).values * f_wd, index=f.edge_id)}
    loops = loop_validation(sites, geo, preds)
    print("loop validation:", {k: v for k, v in loops.items() if k != "per_site"})

    prof = hourly_profiles(sites, obs, days)
    prof.to_parquet(processed_dir() / "hourly_profiles.parquet", index=False)
    peaks = {f"{g}/{d}": int(p.loc[p.share.idxmax(), "hour"]) for (g, d), p in prof.groupby(["group", "day_type"])}
    print("profile peaks (local hour):", peaks)

    lab_out = lab.copy()
    lab_out["abs_log_err"] = np.abs(np.log(lab_out.oof_pred / lab_out.label_daily))
    worst = lab_out[lab_out.label_source != "census"].sort_values("abs_log_err", ascending=False).head(10)
    report = {
        "target": "average weekday (Mon–Fri non-holiday) daily motor vehicles, both directions of the edge",
        "weekday_factor": {"value": round(f_wd, 3), **f_wd_info,
                           "use": "census AADT × factor → weekday mean; v0 (AADT) × factor for comparisons"},
        "labels": {"rows": int(len(lab)), "per_source": lab.label_source.value_counts().to_dict(),
                   "census_sections": int(lab.census_section.nunique()),
                   "census_dual_carriageway_halved": int(cen.note.notna().sum()),
                   "citiq_edges_uncalibrated": int((~cit_all.calibrated).sum()),
                   "citiq_single_direction_doubled": int(cit_all.note.fillna("").str.startswith("single").sum()),
                   "count_vs_census_shared_edges": None if overlap.empty else {
                       "n": int(len(overlap)),
                       "median_ratio_count_over_census": round(float((overlap.label_daily_count
                                                                      / overlap.label_daily_census).median()), 2)}},
        "cv": {"folds": 5, "groups": int(len(np.unique(groups))), "by_source": ev, "all_rows_per_edge": all_ev,
               "note": "v0_file = published volume_v0 (in-sample on census rows) × weekday factor; v0_method_oof = "
                       "the v0 ridge refit on these labels in the same folds"},
        "largest_oof_errors_non_census": worst[["edge_id", "label_source", "label_daily", "oof_pred", "n_days",
                                                "calibrated", "site_ids"]].round(0).to_dict(orient="records"),
        "class_medians": {"monotone_order_ok": monotone_ok,
                          "unlabelled_class_prior_factor_applied": prior_applied,
                          **cls.round(0).to_dict(orient="index")},
        "loop_validation": {"definition": f"Σ predicted volume on the arms at the junction node(s) ÷ 2 vs loop "
                                          f"entering volume ÷ {LOOP_ENTRY_FACTOR}", **loops},
        "heavy_share": hs_info,
        "hourly_profiles": {"groups": PROFILE_GROUP, "peak_hour": peaks,
                            "sites": prof.groupby(["group", "day_type"]).n_sites.max().to_dict()},
        "feature_importance_gain": imp.to_dict(),
        "params": {**PARAMS, "rounds": N_ROUNDS, "monotone": MONOTONE},
        "excluded": excluded,
    }
    hp = report["hourly_profiles"]
    hp["sites"] = {f"{k[0]}/{k[1]}": int(v) for k, v in hp["sites"].items()}
    (processed_dir() / "volume_v1.report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False,
                                                                     default=str))
    print(f"wrote volume_v1.parquet ({len(out)} rows), hourly_profiles.parquet, volume_v1.report.json, "
          f"models/volume_v1.txt; feature gain: {imp.head(8).to_dict()}")


if __name__ == "__main__":
    main()

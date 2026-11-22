"""Replay of real closures: does the simulation predict how traffic changed at the signalised junctions?

Events: the lane closure on Pražská (I/35) from 11 May 2026, the full closure of the residential street Šubova
(water connection to one house, summer 2026) and of the residential part of Jižní (connections for new houses,
from 26 October 2026) and of Wolkerova (railway and tram crossing repair, four weekdays in October 2026).
The closed edges are the ones the app takes out (closures.geojson), except Šubova, which
left the feed before it was saved.
Observed: weekday entering volumes at the junction loop detectors (Invipo), before (1 Apr to 10 May) against
during (18 May to 26 Jun, before the school holidays). The city-wide change at junctions far from the closure
(over 3 km) is subtracted, which removes the seasonal trend.
Simulated: the same lane cut in the traffic simulation (Rust backend, /api/scenario), change of the volume on
the junction's arms.

Writes data/processed/validation_closure.json. Needs the backend running with its baseline ready.

Run: uv run python -I -m deoroadant.models.validate_closure
"""

from __future__ import annotations

import json

import geopandas as gpd
import httpx
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from ..config import CRS_WORK, PROCESSED, processed_dir

BACKEND = "http://127.0.0.1:8787"
# public holidays and the autumn school break
HOLIDAYS = {"2026-04-03", "2026-04-06", "2026-05-01", "2026-05-08", "2026-07-05", "2026-07-06", "2026-09-28",
            "2026-10-28", "2026-10-29", "2026-10-30", "2026-11-17"}
NEAR_KM, CONTROL_KM = 2.5, 3.0

# Real closures replayed. Windows avoid public and school holidays switching between before and during.
EVENTS = [
    # the record names I/46 only as the detour; Šubova itself is a residential street
    {"key": "subova", "label": "Šubova, úplná uzavírka mezi Chválkovickou a Kubatovou", "street": "Šubova",
     "kind": "closed", "point": (17.28756, 49.61315), "radius_m": 350,
     "before": ("2026-07-01", "2026-07-24"), "during": ("2026-07-29", "2026-08-26")},
    {"key": "prazska", "label": "Pražská (I/35), částečná uzavírka", "street": "Pražská", "kind": "narrowed",
     "feed_from": "2026-05-11", "before": ("2026-04-01", "2026-05-10"), "during": ("2026-05-18", "2026-06-26")},
    {"key": "wolkerova", "label": "Wolkerova, úplná uzavírka (oprava křížení železnice a tramvaje)", "street": "Wolkerova",
     "kind": "closed", "feed_from": "2026-10-22", "before": ("2026-10-01", "2026-10-21"),
     "during": ("2026-10-22", "2026-10-27")},
    {"key": "jizni", "label": "Jižní, úplná uzavírka obytné části (přípojky pro nové domy)", "street": "Jižní",
     "kind": "closed", "feed_from": "2026-10-26", "before": ("2026-10-01", "2026-10-23"),
     "during": ("2026-10-27", "2026-11-19")},
]


def weekday_daily(obs: pd.DataFrame, lo: str, hi: str) -> pd.Series:
    o = obs[(obs.ts >= pd.Timestamp(lo, tz="Europe/Prague")) & (obs.ts < pd.Timestamp(hi, tz="Europe/Prague") +
                                                                 pd.Timedelta(days=1))].copy()
    o["day"] = o.ts.dt.tz_convert("Europe/Prague").dt.date.astype(str)
    o = o[o.valid & ~o.day.isin(HOLIDAYS)]
    o = o[pd.to_datetime(o.day).dt.day_of_week < 5]
    full = o.groupby(["site_id", "day"]).agg(veh=("veh", "sum"), n=("veh", "size"))
    full = full[full.n >= 23]
    return full.groupby("site_id").veh.median()


def replay(ev: dict, e: gpd.GeoDataFrame, vol: pd.Series, sites0: gpd.GeoDataFrame, obs: pd.DataFrame) -> dict:
    if "point" in ev:
        geom = gpd.GeoSeries(gpd.points_from_xy([ev["point"][0]], [ev["point"][1]]), crs=4326).to_crs(CRS_WORK).iloc[0]
        ids = e[(e.name == ev["street"]) & (e.distance(geom) < ev["radius_m"])].edge_id.astype(int).tolist()
    else:
        feats = json.loads((PROCESSED / "web" / "closures.geojson").read_text())["features"]
        f = next(f for f in feats if f["properties"]["misto"].startswith(ev["street"]) and f["properties"]["od"] == ev["feed_from"])
        geom = gpd.GeoDataFrame.from_features([f], crs=4326).to_crs(CRS_WORK).geometry.iloc[0]
        ids = f["properties"].get("edges") or e[(e.name == ev["street"]) & (e.distance(geom) < 40)].edge_id.astype(int).tolist()
    body = ({"closed": ids} if ev["kind"] == "closed" else {"narrowed": ids}) | {"detail": True}
    r = httpx.post(f"{BACKEND}/api/scenario", json=body, timeout=600)
    r.raise_for_status()
    sim = {x["id"]: x for x in r.json()["edges"]}

    sites = sites0.copy()
    sites["dist_km"] = sites.distance(geom) / 1000
    before, during = weekday_daily(obs, *ev["before"]), weekday_daily(obs, *ev["during"])
    sites["obs_before"] = sites.site_id.map(before)
    sites["obs_during"] = sites.site_id.map(during)
    sites = sites[sites.obs_before.notna() & sites.obs_during.notna()].copy()
    sites["obs_pct"] = 100 * (sites.obs_during / sites.obs_before - 1)
    control = float(sites[sites.dist_km > CONTROL_KM].obs_pct.median())
    sites["obs_adj_pct"] = sites.obs_pct - control
    closed = set(ids)

    def predicted(node_ids: str) -> float:
        nodes = {int(n) for n in str(node_ids).split(",") if n}
        arms = [a for a in e[e.u.isin(nodes) | e.v.isin(nodes)].edge_id.astype(int) if a not in closed]
        base = sum(float(vol.get(a, 0)) for a in arms)
        delta = sum(sim[a]["new"] - sim[a]["base"] for a in arms if a in sim)
        return 100 * delta / base if base > 0 else np.nan

    sites["sim_pct"] = sites.node_ids.map(predicted)
    near = sites[sites.dist_km <= NEAR_KM].sort_values("dist_km")
    sig = near[(near.sim_pct.abs() >= 2) | (near.obs_adj_pct.abs() >= 5)]
    # a simulated change under half a percent is no prediction of a direction
    agree = float(((sig.sim_pct.abs() >= 0.5) & (np.sign(sig.sim_pct) == np.sign(sig.obs_adj_pct))).mean()) if len(sig) else None
    # how often a junction far from the closure changed as much: the ordinary spread between the windows
    far = sites[sites.dist_km > CONTROL_KM].obs_adj_pct.abs()
    rho = float(spearmanr(near.sim_pct, near.obs_adj_pct).statistic) if len(near) >= 4 else None
    out = {
        "event": ev["label"], "segments": len(ids), "windows": {"before": ev["before"], "during": ev["during"]},
        "seasonal_control_pct": round(control, 1), "junctions_near": len(near),
        "junctions_with_clear_change": len(sig),
        "sign_agreement": None if agree is None else round(agree, 2),
        "spearman": None if rho is None or np.isnan(rho) else round(rho, 2),
        "mae_pct_points": round(float((near.sim_pct - near.obs_adj_pct).abs().mean()), 1),
        "sites": [{"name": s.name, "dist_km": round(s.dist_km, 2), "observed_pct": round(s.obs_adj_pct, 1),
                   "simulated_pct": round(s.sim_pct, 1), "before": round(s.obs_before), "during": round(s.obs_during),
                   "far_share": round(float((far >= abs(s.obs_adj_pct)).mean()), 2) if len(far) else None}
                  for s in near.itertuples()],
    }
    print(json.dumps({k: v for k, v in out.items() if k != "sites"}, ensure_ascii=False))
    print(near[["name", "dist_km", "obs_before", "obs_during", "obs_adj_pct", "sim_pct"]].round(1).to_string(index=False))
    return out


def main() -> None:
    e = gpd.read_parquet(PROCESSED / "graph_edges.parquet", columns=["edge_id", "u", "v", "name", "geometry"]).to_crs(CRS_WORK)
    vol = pd.read_parquet(PROCESSED / "volume_v1.parquet")[["edge_id", "aadt_est"]].set_index("edge_id").aadt_est
    sites = pd.read_parquet(PROCESSED / "count_sites.parquet")
    sites = sites[(sites.source == "loop") & (sites.kind == "node") & sites.node_ids.notna()]
    sites = gpd.GeoDataFrame(sites, geometry=gpd.points_from_xy(sites.lon, sites.lat), crs=4326).to_crs(CRS_WORK)
    obs = pd.read_parquet(PROCESSED / "count_obs_hourly.parquet", columns=["site_id", "ts", "veh", "valid"])
    obs = obs[obs.site_id.isin(sites.site_id)]
    report = {ev["key"]: replay(ev, e, vol, sites, obs) for ev in EVENTS}
    (processed_dir() / "validation_closure.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

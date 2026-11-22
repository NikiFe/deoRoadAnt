"""Interim daily traffic per segment (stand-in for model M1 until the sensor count sites are in).

log(AADT) is regressed on road importance (free-flow betweenness) and road attributes, calibrated on
the 2025 national census sections that cover Olomouc main roads. A linear model is used on purpose:
there are only ~85 census sections, and residential streets (no census) must extrapolate smoothly.
Evaluation holds out whole census sections (GroupKFold).

Output: data/processed/volume_v0.parquet (edge_id, aadt_est, heavy_share_est).
Run: uv run python -I -m deoroadant.models.volume_v0
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
from sklearn.linear_model import RidgeCV
from sklearn.model_selection import GroupKFold

from ..config import PROCESSED, processed_dir

FEATURES = [
    "log_btw_car", "log_btw_truck", "road_rank", "lanes", "maxspeed_kmh", "plan_main_network", "plan_supra_city",
    "log_residents", "log_day_density", "oneway",
]
MAIN_RANK = 4  # tertiary and above: covered by the census, use the regression
# Local streets have no census. Typical daily volumes for Czech towns, scaled by road importance
# within the class. Replaced by model M1 once the city sensors on local streets are in.
LOCAL_PRIOR = {3: 1500.0, 2: 600.0, 1: 150.0, 0: 0.0}
LOCAL_BTW_EXPONENT = 0.4


def design(f: pd.DataFrame) -> pd.DataFrame:
    X = pd.DataFrame(index=f.index)
    X["log_btw_car"] = np.log1p(f.betweenness_car * 1e4)
    X["log_btw_truck"] = np.log1p(f.betweenness_truck * 1e4)
    X["road_rank"] = f.road_rank
    X["lanes"] = f.lanes.clip(1, 6)
    X["maxspeed_kmh"] = f.maxspeed_kmh.clip(10, 130)
    X["plan_main_network"] = f.plan_main_network.astype(float)
    X["plan_supra_city"] = f.plan_supra_city.astype(float)
    X["log_residents"] = np.log1p(f.residents_150m)
    X["log_day_density"] = np.log1p(f.zone_day_pop_density.fillna(f.zone_day_pop_density.median()))
    X["oneway"] = f.oneway.astype(float)
    return X[FEATURES]


def main() -> None:
    f = pd.read_parquet(PROCESSED / "segment_features.parquet")
    X = design(f)
    # ramps share their section's label but carry only part of it -> not used as labels
    lab = f.census_aadt.notna() & f.car_ok & ~f.is_link & (f.road_rank >= MAIN_RANK)
    y = np.log(f.loc[lab, "census_aadt"])
    groups = f.loc[lab, "census_section"]

    cv = GroupKFold(n_splits=5)
    pred = np.zeros(lab.sum())
    for tr, te in cv.split(X[lab], y, groups):
        m = RidgeCV(alphas=np.logspace(-2, 3, 20)).fit(X[lab].iloc[tr], y.iloc[tr])
        pred[te] = m.predict(X[lab].iloc[te])
    # evaluate per census section (segments of one section share the label)
    ev = pd.DataFrame({"sec": groups.values, "y": y.values, "p": pred}).groupby("sec").mean()
    mape = float(np.median(np.abs(np.exp(ev.p) / np.exp(ev.y) - 1)))
    r2 = float(1 - ((ev.y - ev.p) ** 2).sum() / ((ev.y - ev.y.mean()) ** 2).sum())
    base = float(np.median(np.abs(np.exp(ev.y.mean()) / np.exp(ev.y) - 1)))

    model = RidgeCV(alphas=np.logspace(-2, 3, 20)).fit(X[lab], y)
    main_pred = np.exp(model.predict(X))
    main_pred = np.where(f.is_link, 0.4 * main_pred, main_pred)  # a ramp carries part of the road's flow

    local = f.road_rank < MAIN_RANK
    btw = f.betweenness_car.clip(lower=1e-7)
    rel = btw / btw.groupby(f.road_rank).transform("median")
    local_pred = f.road_rank.map(LOCAL_PRIOR).fillna(300.0) * rel**LOCAL_BTW_EXPONENT
    local_pred = local_pred.clip(upper=6000)

    aadt = np.where(local, local_pred, main_pred)
    aadt = np.where(f.car_ok, np.clip(aadt, 30, 60_000), 0.0)

    # heavy-vehicle share: census average by road rank, fallback 3 % on local streets
    hs = (f.census_aadt_heavy / f.census_aadt).where(lab)
    share_by_rank = hs.groupby(f.road_rank).median()
    heavy_share = f.road_rank.map(share_by_rank).fillna(0.03).clip(0.01, 0.35)
    heavy_share = np.where(f.truck_ok, heavy_share, 0.005)

    out = pd.DataFrame({"edge_id": f.edge_id, "aadt_est": aadt.round(0), "heavy_share_est": heavy_share})
    out.to_parquet(processed_dir() / "volume_v0.parquet", index=False)
    report = {
        "labelled_segments": int(lab.sum()),
        "census_sections": int(groups.nunique()),
        "cv_section_r2_log": round(r2, 3),
        "cv_section_median_abs_pct_error": round(mape, 3),
        "baseline_median_abs_pct_error": round(base, 3),
        "alpha": float(model.alpha_),
        "coefficients": dict(zip(FEATURES, np.round(model.coef_, 3).tolist())),
    }
    (processed_dir() / "volume_v0.report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    q = pd.Series(aadt[f.car_ok]).groupby(f.highway[f.car_ok].values).median().round(0)
    print("median predicted AADT by class:", q.to_dict())


if __name__ == "__main__":
    main()

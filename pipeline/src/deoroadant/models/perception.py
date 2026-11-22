"""Model M3: how a street feels, from traffic, scenery and surroundings.

One LightGBM model (cross-entropy objective, labels in [0, 1]) per perception score. Rows are
weighted by survey evidence. Validation holds out 500 m blocks (GroupKFold) so a respondent's
neighbouring marks never sit on both sides of a split. Planner-editable features carry monotone
constraints so that sliders always move scores in a defensible direction.

Outputs (data/processed/):
  models/perception_<target>.txt   LightGBM boosters
  perception_pred.parquet          edge_id, pred_<target>, oof_<target>
  perception_explain.parquet       top factors per segment and target (SHAP, in score points)
  perception.report.json           CV metrics, external check against the 2026 survey

Run: uv run python -I -m deoroadant.models.perception
"""

from __future__ import annotations

import json

import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.model_selection import GroupKFold

from ..config import PROCESSED, processed_dir
from ..features.labels import FEATURE_CS

TARGETS = {
    # target: evidence column
    "overall_neg": "ev_overall",
    "fear_day": "ev_fear",
    "fear_night": "ev_fear",
    "heat_neg": "ev_heat",
    "traffic_nuisance": "ev_traffic",
}

SURFACE_CODE = {"asphalt": 0, "concrete": 1, "paving": 2, "cobbles": 3, "unpaved": 4, "other": 5, "unknown": -1}

FEATURES = [
    "log_aadt", "heavy_share", "maxspeed_kmh", "lanes", "road_rank", "oneway", "signals_on", "crossings_on",
    "calming_on", "intersections_at_ends", "log_btw_walk", "log_btw_bike", "lamps_per_100m", "sidewalk_m2_per_m",
    "sidewalk_mean_state", "buildings_30m", "floors_mean_30m", "built_share_30m", "log_residents",
    "share_65plus_150m", "share_0_14_150m", "zone_day_pop_density", "zone_night_pop_density", "poi_150m",
    "schools_300m", "playgrounds_150m", "pt_departures_150m", "green_share_50m", "trees_per_100m",
    "zone_tree_cover", "zone_surface_temp", "land_price_czk_m2", "dist_brownfield_m", "parking_per_100m",
    "acc_25m", "acc_pedestrian_25m", "plan_main_network", "plan_pedestrian", "plan_cycle", "winter_priority",
    "surface_code", "cycleway_tag", "is_pedestrian_street",
    # tree canopy at least 3 m tall over the street, within 15 m and 50 m (features/canopy.py)
    "canopy_road", "canopy_15m", "canopy_50m",
]
# inputs that exist once the aerial-photo tree job and the sun-and-sky job have run
# (features/trees_aerial.py, features/sun.py): used when their tables are there
OPTIONAL = ["trees_aerial_per_100m", "crown_15m", "green_aerial_50m", "shade_day_15m", "shade_pm_15m", "sky_15m"]
OPTIONAL_TABLES = ["trees_aerial_edges.parquet", "sun_edges.parquet"]

# Planner-editable features and the direction a defensible model must respect (+1 = worse score).
MONOTONE: dict[str, dict[str, int]] = {
    "overall_neg": {"log_aadt": 1, "heavy_share": 1, "green_share_50m": -1, "sidewalk_mean_state": 1,
                    "dist_brownfield_m": -1, "lamps_per_100m": -1, "trees_per_100m": -1, "maxspeed_kmh": 1,
                    "canopy_road": -1, "canopy_15m": -1, "canopy_50m": -1, "crown_15m": -1, "trees_aerial_per_100m": -1,
                    "green_aerial_50m": -1},
    "fear_day": {"lamps_per_100m": -1, "dist_brownfield_m": -1, "sidewalk_mean_state": 1, "maxspeed_kmh": 1},
    "fear_night": {"lamps_per_100m": -1, "dist_brownfield_m": -1, "sidewalk_mean_state": 1},
    "heat_neg": {"green_share_50m": -1, "trees_per_100m": -1, "canopy_road": -1, "canopy_15m": -1, "canopy_50m": -1,
                 "crown_15m": -1, "trees_aerial_per_100m": -1, "green_aerial_50m": -1, "shade_day_15m": -1, "shade_pm_15m": -1},
    "traffic_nuisance": {"log_aadt": 1, "heavy_share": 1, "maxspeed_kmh": 1, "calming_on": -1},
}

PARAMS = dict(
    objective="cross_entropy", learning_rate=0.04, num_leaves=24, min_data_in_leaf=40, feature_fraction=0.8,
    bagging_fraction=0.8, bagging_freq=1, lambda_l2=2.0, verbose=-1, seed=7,
    # "intermediate" holds the constraints exactly; "advanced" let tiny violations through (checked on all streets)
    monotone_constraints_method="intermediate",
)
ROUNDS = 500
# the hyperparameter search (--search N): drawn at random, judged by the same spatial cross-validation
SPACE = dict(num_leaves=[12, 16, 24, 32, 48, 64], min_data_in_leaf=[20, 40, 80, 160],
             learning_rate=[0.02, 0.03, 0.04, 0.06], feature_fraction=[0.5, 0.65, 0.8, 0.95],
             lambda_l2=[0.0, 1.0, 2.0, 5.0, 10.0], rounds=[300, 500, 800, 1200])
DEFAULT_HP = dict(num_leaves=24, min_data_in_leaf=40, learning_rate=0.04, feature_fraction=0.8, lambda_l2=2.0, rounds=ROUNDS)


def design(f: pd.DataFrame, vol: pd.DataFrame) -> pd.DataFrame:
    d = f.merge(vol, on="edge_id", how="left")
    X = pd.DataFrame(index=d.index)
    X["log_aadt"] = np.log1p(d.aadt_est.fillna(0))
    X["heavy_share"] = d.heavy_share_est.fillna(0.02)
    feats = FEATURES + [c for c in OPTIONAL if c in d.columns]
    for col in feats:
        if col in X:
            continue
        if col == "log_btw_walk":
            X[col] = np.log1p(d.betweenness_walk * 1e4)
        elif col == "log_btw_bike":
            X[col] = np.log1p(d.betweenness_bike * 1e4)
        elif col == "log_residents":
            X[col] = np.log1p(d.residents_150m)
        elif col == "surface_code":
            X[col] = d.surface.map(SURFACE_CODE).fillna(-1)
        elif col == "is_pedestrian_street":
            X[col] = (d.highway == "pedestrian").astype(float)
        else:
            X[col] = pd.to_numeric(d[col], errors="coerce").astype(float)
    return X[feats]


def evidence_weight(ev: pd.Series) -> np.ndarray:
    return (ev / (ev + 2.0) + 0.05).values


def reason_cols(cols, target: str) -> list[str]:
    """What people wrote in the other surveys near the segment (features/reasons_edges.py): never the
    score's own survey, so the cross-validated accuracy is not flattered."""
    return [c for c in cols if c.startswith(f"rs_{target}_")]


def train_target(X, y, w, groups, target, hp: dict | None = None, final: bool = True):
    hp = {**DEFAULT_HP, **(hp or {})}
    feats = list(X.columns)
    mono = [MONOTONE.get(target, {}).get(c, 0) for c in feats]
    params = {**PARAMS, **{k: v for k, v in hp.items() if k != "rounds"}, "monotone_constraints": mono}
    rounds = int(hp["rounds"])
    oof = np.zeros(len(y))
    for tr, te in GroupKFold(n_splits=5).split(X, y, groups):
        b = lgb.train(params, lgb.Dataset(X.iloc[tr], y.iloc[tr], weight=w[tr]), rounds)
        oof[te] = b.predict(X.iloc[te])
    booster = lgb.train(params, lgb.Dataset(X, y, weight=w), rounds) if final else None
    return booster, oof


def search(X, y, w, groups, target, ev, n: int) -> tuple[dict, dict]:
    """The best of n settings by spatially cross-validated weighted R² (the first one is the default)."""
    rng = np.random.default_rng(sum(map(ord, target)))  # the same draws on every run
    tried = []
    for k in range(n):
        hp = dict(DEFAULT_HP) if k == 0 else {key: vals[int(rng.integers(len(vals)))] for key, vals in SPACE.items()}
        _, oof = train_target(X, y, w, groups, target, hp, final=False)
        r2 = metrics(y.values, oof, w, ev)["weighted_r2_oof"]
        tried.append((r2, hp))
        print(f"  {target} {k + 1}/{n}: R2 {r2:.3f} {hp}", flush=True)
    best = max(tried, key=lambda t: t[0])
    return best[1], {"candidates": n, "default_r2": tried[0][0], "best_r2": best[0]}


def metrics(y, p, w, ev) -> dict:
    m = ev >= 1.0
    yb = np.average(y[m], weights=w[m])
    r2 = 1 - np.average((y[m] - p[m]) ** 2, weights=w[m]) / np.average((y[m] - yb) ** 2, weights=w[m])
    return {
        "weighted_r2_oof": round(float(r2), 3),
        "spearman_oof": round(float(spearmanr(y[m], p[m]).statistic), 3),
        "mae_oof": round(float(np.average(np.abs(y[m] - p[m]), weights=w[m])), 4),
        "mae_baseline_city_mean": round(float(np.average(np.abs(y[m] - yb), weights=w[m])), 4),
        "segments_evaluated": int(m.sum()),
    }


def explain(booster, X: pd.DataFrame, edge_ids: pd.Series, target: str, top: int = 10) -> pd.DataFrame:
    """SHAP contributions converted from log-odds to score points (local linearisation)."""
    contrib = booster.predict(X, pred_contrib=True)  # n x (features + bias), log-odds
    p = booster.predict(X)
    scale = p * (1 - p)
    c = contrib[:, :-1] * scale[:, None]
    order = np.argsort(-np.abs(c), axis=1)[:, :top]
    rows = []
    for i in range(len(X)):
        for r, j in enumerate(order[i]):
            rows.append((edge_ids.iat[i], target, r + 1, X.columns[j], float(X.iat[i, j]), float(c[i, j])))
    return pd.DataFrame(rows, columns=["edge_id", "target", "rank", "feature", "value", "contribution"])


def apply_noise(pred: pd.DataFrame, X: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Calm from traffic starts from the street's own noise (models/noise.py); the survey model only nudges it.
    pred_traffic_nuisance keeps its meaning (0 calm .. 1 none), the learned one stays as ..._survey."""
    from scipy.stats import spearmanr

    from .noise import klid, noise_db

    if "pred_traffic_nuisance_survey" not in pred:
        pred["pred_traffic_nuisance_survey"] = pred["pred_traffic_nuisance"]
    survey = 100 - pred["pred_traffic_nuisance_survey"].to_numpy() * 100
    mid = float(np.median(survey))
    aadt = np.expm1(X["log_aadt"].to_numpy())
    k = klid(aadt, X["heavy_share"].to_numpy(), X["maxspeed_kmh"].to_numpy(), survey, mid)
    pred["pred_traffic_nuisance"] = 1 - k / 100
    pred["noise_db"] = noise_db(aadt, X["heavy_share"].to_numpy(), X["maxspeed_kmh"].to_numpy())
    r = report["targets"].setdefault("traffic_nuisance", {})
    r["method"] = "RLS-90 road noise 25 m by day, scaled 45-75 dB to 100-0, survey model nudge <= 10 points"
    r["survey_mid"] = round(mid, 2)
    r["spearman_calm_vs_cars"] = round(float(spearmanr(k, aadt).statistic), 3)
    return pred


def noise_only() -> None:
    """Apply the noise score to the outputs of the last training run, without retraining."""
    pred = pd.read_parquet(processed_dir() / "perception_pred.parquet")
    X = pd.read_parquet(processed_dir() / "perception_X.parquet")
    report = json.loads((processed_dir() / "perception.report.json").read_text())
    pred = apply_noise(pred.merge(X[["edge_id"]], on="edge_id"), X.set_index("edge_id").loc[pred.edge_id].reset_index(), report)
    pred.to_parquet(processed_dir() / "perception_pred.parquet", index=False)
    (processed_dir() / "perception.report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print({k: v for k, v in report["targets"]["traffic_nuisance"].items() if k != "top_features"})


def rescore() -> None:
    """Predictions and explanations from the model files as they are, without training: after the inputs
    gained columns or a model file was replaced. The cross-validated columns (oof_*) stay as they were."""
    X = pd.read_parquet(processed_dir() / "perception_X.parquet")
    pred = pd.read_parquet(processed_dir() / "perception_pred.parquet").set_index("edge_id").loc[X.edge_id].reset_index()
    report = json.loads((processed_dir() / "perception.report.json").read_text())
    explains = []
    for target in TARGETS:
        b = lgb.Booster(model_file=str(processed_dir() / "models" / f"perception_{target}.txt"))
        Xt = X[b.feature_name()]
        col = "pred_traffic_nuisance_survey" if target == "traffic_nuisance" else f"pred_{target}"
        pred[col] = b.predict(Xt)
        explains.append(explain(b, Xt, X.edge_id, target))
    pred = apply_noise(pred, X, report)
    pred.to_parquet(processed_dir() / "perception_pred.parquet", index=False)
    pd.concat(explains).to_parquet(processed_dir() / "perception_explain.parquet", index=False)
    (processed_dir() / "perception.report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print("rescored", len(pred), "segments")


def main(n_search: int = 1) -> None:
    f = pd.read_parquet(PROCESSED / "segment_features.parquet")
    vol_path = PROCESSED / "volume_v1.parquet"
    vol = pd.read_parquet(vol_path if vol_path.exists() else PROCESSED / "volume_v0.parquet")
    t = pd.read_parquet(PROCESSED / "perception_targets.parquet")
    f = f.merge(t, on="edge_id", how="inner").reset_index(drop=True)
    rs_path = PROCESSED / "reasons_edges.parquet"
    rs = pd.read_parquet(rs_path) if rs_path.exists() else pd.DataFrame({"edge_id": f.edge_id})
    f = f.merge(rs, on="edge_id", how="left").reset_index(drop=True)
    # tree canopy from the canopy height map (features/canopy.py)
    f = f.merge(pd.read_parquet(PROCESSED / "canopy_edges.parquet"), on="edge_id", how="left").reset_index(drop=True)
    for name in OPTIONAL_TABLES:
        if (PROCESSED / name).exists():
            f = f.merge(pd.read_parquet(PROCESSED / name), on="edge_id", how="left").reset_index(drop=True)
            print("with", name, flush=True)
    X = design(f, vol)
    groups = f.block_id.values
    models_dir = processed_dir() / "models"
    models_dir.mkdir(exist_ok=True)

    pred = pd.DataFrame({"edge_id": f.edge_id})
    explains = []
    report: dict = {"features": list(X.columns), "targets": {}}
    Xs = {}
    for target, ev_col in TARGETS.items():
        y = f[target]
        ev = f[ev_col].values
        w = evidence_weight(f[ev_col])
        Xt = pd.concat([X, f[reason_cols(f.columns, target)].fillna(0.0)], axis=1)
        Xs[target] = Xt
        hp, tried = search(Xt, y, w, groups, target, ev, n_search) if n_search > 1 else (dict(DEFAULT_HP), None)
        booster, oof = train_target(Xt, y, w, groups, target, hp)
        booster.save_model(str(models_dir / f"perception_{target}.txt"))
        pred[f"pred_{target}"] = booster.predict(Xt)
        pred[f"oof_{target}"] = oof
        report["targets"][target] = metrics(y.values, oof, w, ev)
        report["targets"][target]["reason_inputs"] = len(Xt.columns) - len(X.columns)
        report["targets"][target]["params"] = {k: (float(v) if isinstance(v, float) else int(v)) for k, v in hp.items()}
        if tried:
            # chosen by the same cross-validation it is scored on: the default's score is kept beside it
            report["targets"][target]["search"] = tried
        gain = pd.Series(booster.feature_importance("gain"), index=Xt.columns).sort_values(ascending=False)
        report["targets"][target]["top_features"] = [
            f"{FEATURE_CS.get(k, (k, ''))[0]} ({k})" for k in gain.index[:8]
        ]
        explains.append(explain(booster, Xt, f.edge_id, target))
        print(target, report["targets"][target])

    # external check: 2026 safe-route survey (collected 9 years after the main map)
    k26 = f.k_safety_2026_traffic.values
    for target in ("fear_day", "overall_neg", "traffic_nuisance"):
        rho = spearmanr(pred[f"oof_{target}"], k26).statistic
        report["targets"][target]["spearman_vs_2026_traffic_safety_marks"] = round(float(rho), 3)

    pred = apply_noise(pred, X, report)
    pred.to_parquet(processed_dir() / "perception_pred.parquet", index=False)
    pd.concat(explains).to_parquet(processed_dir() / "perception_explain.parquet", index=False)
    # every input any score uses, so the service can re-score a street after an edit
    allX = pd.concat([X] + [Xs[t].drop(columns=X.columns) for t in TARGETS], axis=1)
    allX.assign(edge_id=f.edge_id).to_parquet(processed_dir() / "perception_X.parquet", index=False)
    (processed_dir() / "perception.report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(json.dumps({k: {m: v for m, v in r.items() if m != "top_features"} for k, r in report["targets"].items()},
                     indent=1))
    for k, r in report["targets"].items():
        print(k, "->", "; ".join(r["top_features"][:5]))


if __name__ == "__main__":
    import sys

    args = sys.argv[1:]
    if "noise" in args:
        noise_only()
    elif "rescore" in args:
        rescore()
    else:
        # --search N: try N settings per score (heavy: about N times the training); default the fixed one
        main(int(args[args.index("--search") + 1]) if "--search" in args else 1)

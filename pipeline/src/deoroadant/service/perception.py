"""Re-score streets with the perception model after a planner's edit (lighting, greenery, traffic, ...)."""

from __future__ import annotations

import json

import lightgbm as lgb
import numpy as np
import pandas as pd

from ..config import PROCESSED
from ..models.noise import klid

TARGET_KEY = {"overall_neg": "pohoda", "fear_day": "bezpeci_den", "fear_night": "bezpeci_noc",
              "heat_neg": "teplo", "traffic_nuisance": "klid"}

# Planner levers: name → (model feature, how the edit value maps onto it)
LEVERS = {
    "lamps_per_100m": "lamps_per_100m",  # lamps per 100 m
    "green_share_50m": "green_share_50m",  # share 0..1
    "trees_per_100m": "trees_per_100m",
    "maxspeed_kmh": "maxspeed_kmh",
    "sidewalk_mean_state": "sidewalk_mean_state",  # 0 flawless … 3 poor
    "dist_brownfield_m": "dist_brownfield_m",
    "heavy_share": "heavy_share",  # share 0..1
    "calming_on": "calming_on",
    "traffic_factor": "log_aadt",  # multiplier on cars per day
}


class Perception:
    def __init__(self) -> None:
        self.models = {t: lgb.Booster(model_file=str(PROCESSED / "models" / f"perception_{t}.txt")) for t in TARGET_KEY}
        X = pd.read_parquet(PROCESSED / "perception_X.parquet")
        rep = json.loads((PROCESSED / "perception.report.json").read_text())
        # calm from traffic is the street's noise, nudged by the survey model (models/noise.py)
        self.survey_mid = rep["targets"].get("traffic_nuisance", {}).get("survey_mid")
        self.X = X.set_index("edge_id")
        self.features = [c for c in X.columns if c != "edge_id"]
        self.base = self._predict(self.X)

    def _predict(self, X: pd.DataFrame) -> pd.DataFrame:
        out = pd.DataFrame(index=X.index)
        for t, k in TARGET_KEY.items():
            # each score has its own inputs (what people wrote in the other surveys differs per score)
            cols = self.models[t].feature_name()
            out[k] = 100 - self.models[t].predict(X[cols]) * 100
        if self.survey_mid is not None:
            out["klid"] = klid(np.expm1(X["log_aadt"].to_numpy()), X["heavy_share"].to_numpy(),
                               X["maxspeed_kmh"].to_numpy(), out["klid"].to_numpy(), self.survey_mid)
        return out

    def edit(self, X: pd.DataFrame, changes: dict[str, float]) -> pd.DataFrame:
        X = X.copy()
        for lever, value in changes.items():
            col = LEVERS[lever]
            if lever == "traffic_factor":
                X[col] = np.log1p(np.expm1(X[col]) * value)
            else:
                if lever == "green_share_50m":
                    # greenery a planner adds is trees along the street: the canopy within 15 m grows by as
                    # much (the models hold "more canopy is never worse" for it)
                    if "canopy_15m" in X:
                        X["canopy_15m"] = (X["canopy_15m"] + (value - X[col])).clip(0, 1)
                X[col] = value
        return X

    def score(self, edge_ids: list[int], changes: dict[str, float]) -> dict:
        """Scores before and after the edit; per edge and the length-free mean over the given edges."""
        ids = [i for i in edge_ids if i in self.X.index]
        if not ids:
            return {"before": {}, "after": {}, "edges": {}}
        X = self.X.loc[ids]
        after = self._predict(self.edit(X, changes))
        before = self.base.loc[ids]
        return {
            "before": before.mean().round(2).to_dict(),
            "after": after.mean().round(2).to_dict(),
            "edges": {int(i): {"before": before.loc[i].round(2).to_dict(), "after": after.loc[i].round(2).to_dict()}
                      for i in ids},
        }

    def score_traffic(self, ids: list[int], factor: np.ndarray, heavy: np.ndarray) -> dict[int, dict]:
        """Score change per edge when its traffic is multiplied by `factor` and the truck share set to `heavy`."""
        X = self.X.loc[ids].copy()
        X["log_aadt"] = np.log1p(np.expm1(X["log_aadt"].to_numpy()) * factor)
        X["heavy_share"] = heavy
        d = self._predict(X) - self.base.loc[ids]
        return {int(i): d.loc[i].to_dict() for i in ids}

    def value(self, edge_id: int, feature: str) -> float | None:
        if edge_id not in self.X.index:
            return None
        return float(self.X.at[edge_id, feature])

    def delta_all(self, changes_fn) -> pd.DataFrame:
        """Per-edge change of every score when the edit is applied to all streets."""
        return self._predict(changes_fn(self.X.copy())) - self.base

    def city_effect(self, changes_fn) -> dict:
        """Mean change over every street when the edit is applied everywhere (for 'how much does X matter')."""
        X2 = changes_fn(self.X.copy())
        after = self._predict(X2)
        return (after - self.base).mean().round(2).to_dict()

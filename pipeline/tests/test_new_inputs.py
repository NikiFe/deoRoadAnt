"""The sun's position for the shade job, and the model taking the new inputs only when they exist."""

import datetime as dt
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def _sun():
    spec = importlib.util.spec_from_file_location("sun_job", ROOT / "gpu" / "sun" / "sun.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_july_sun_stands_south_at_noon_and_rises_in_the_east():
    sun = _sun()
    az, el = sun.sun_position(dt.date(2026, 7, 15), 13.0)  # solar noon in Olomouc is about 13:00 summer time
    assert 170 < az < 195 and 60 < el < 64
    az, el = sun.sun_position(dt.date(2026, 7, 15), 7.0)
    assert 60 < az < 90 and 10 < el < 25
    az, el = sun.sun_position(dt.date(2026, 12, 21), 13.0)  # winter noon: low in the south
    assert 15 < el < 19


def test_the_model_takes_new_inputs_only_when_they_are_there():
    from deoroadant.models.perception import FEATURES, design

    n = 3
    f = pd.DataFrame({c: np.zeros(n) for c in FEATURES} | {"edge_id": range(n), "betweenness_walk": 0.0,
                                                           "betweenness_bike": 0.0, "residents_150m": 0.0,
                                                           "surface": "asphalt", "highway": "residential"})
    vol = pd.DataFrame({"edge_id": range(n), "aadt_est": 100.0, "heavy_share_est": 0.02})
    assert "shade_pm_15m" not in design(f, vol).columns
    X = design(f.assign(shade_pm_15m=0.4, crown_15m=0.1), vol)
    assert {"shade_pm_15m", "crown_15m"} <= set(X.columns)
    assert list(X.columns[: len(FEATURES)]) == FEATURES

"""Calm from traffic ("klid od dopravy") from the street's own traffic noise.

The 2015 environment survey behind the learned score is too sparse to learn from: that model scored a street
with 500 cars a day and one with 30,000 nearly alike. Calm from traffic is first of all a matter of the noise a
road makes, so the score now starts there:

  noise   RLS-90 emission level 25 m from the road by day (the standard formula behind many road-noise maps):
          hourly traffic M = 0.06 x vehicles per day, truck share p in %, speed v in km/h
            L_m25 = 37.3 + 10 log10(M (1 + 0.082 p))
            D_v   = L_car - 37.3 + 10 log10((100 + (10^(0.1 (L_truck - L_car)) - 1) p) / (100 + 8.23 p))
            L_car = 27.7 + 10 log10(1 + (0.02 v)^3),  L_truck = 23.1 + 12.5 log10(v)
  score   45 dB or less is fully calm (100), 75 dB or more none (0), linear between
  nudge   the survey model may move a street by at most 10 points, where people marked traffic as a nuisance
"""

from __future__ import annotations

import numpy as np

QUIET_DB, LOUD_DB = 45.0, 75.0
NUDGE = 0.3  # share of the survey model's deviation from its median that is kept
NUDGE_MAX = 10.0


def noise_db(aadt, heavy_share, speed_kmh) -> np.ndarray:
    """Day emission level (dB(A)) 25 m from the road; heavy_share as a fraction 0..1."""
    m = np.maximum(np.asarray(aadt, dtype=float), 1.0) * 0.06
    p = np.clip(np.asarray(heavy_share, dtype=float) * 100, 0, 100)
    v = np.clip(np.nan_to_num(np.asarray(speed_kmh, dtype=float), nan=50.0), 30, 130)
    l25 = 37.3 + 10 * np.log10(m * (1 + 0.082 * p))
    l_car = 27.7 + 10 * np.log10(1 + (0.02 * v) ** 3)
    l_truck = 23.1 + 12.5 * np.log10(v)
    d_v = l_car - 37.3 + 10 * np.log10((100 + (10 ** (0.1 * (l_truck - l_car)) - 1) * p) / (100 + 8.23 * p))
    return l25 + d_v


def calm(db) -> np.ndarray:
    return np.clip((LOUD_DB - np.asarray(db, dtype=float)) / (LOUD_DB - QUIET_DB), 0, 1) * 100


def klid(aadt, heavy_share, speed_kmh, survey_klid, survey_mid: float) -> np.ndarray:
    """The score shown: calm from the street's noise, nudged by what the survey model says."""
    nudge = np.clip(NUDGE * (np.asarray(survey_klid, dtype=float) - survey_mid), -NUDGE_MAX, NUDGE_MAX)
    return np.clip(calm(noise_db(aadt, heavy_share, speed_kmh)) + nudge, 0, 100)

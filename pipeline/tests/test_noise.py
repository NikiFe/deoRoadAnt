"""Calm from traffic from the street's own noise (models/noise.py)."""

import numpy as np

from deoroadant.models.noise import calm, klid, noise_db


def test_noise_grows_with_traffic_trucks_and_speed():
    quiet, busy = noise_db([500], [0.02], [50])[0], noise_db([30000], [0.06], [50])[0]
    assert 44 < quiet < 50 and 64 < busy < 70
    assert noise_db([5000], [0.10], [50])[0] > noise_db([5000], [0.02], [50])[0]
    assert noise_db([5000], [0.03], [70])[0] > noise_db([5000], [0.03], [30])[0]
    # ten times the traffic is about ten decibels
    assert 9.5 < noise_db([20000], [0.03], [50])[0] - noise_db([2000], [0.03], [50])[0] < 10.5


def test_calm_scale_and_survey_nudge():
    assert calm([45])[0] == 100 and calm([75])[0] == 0 and calm([60])[0] == 50
    base = klid([30000], [0.06], [50], [75], 75)[0]
    # the survey model only nudges, by at most ten points
    assert abs(klid([30000], [0.06], [50], [100], 75)[0] - base) <= 10
    assert klid([500], [0.02], [50], [75], 75)[0] - base > 50
    assert np.all((klid([0, 1e6], [0, 1], [30, 130], [0, 100], 50) >= 0) & (klid([0, 1e6], [0, 1], [30, 130], [0, 100], 50) <= 100))

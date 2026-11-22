"""The perception model must move scores in a defensible direction for every planner lever."""

from __future__ import annotations

import numpy as np
import pytest

from .conftest import needs_data

pytestmark = needs_data


@pytest.fixture(scope="module")
def sample(perception):
    """Every street segment: a sample once missed a rare violation, the whole city takes seconds."""
    return [int(i) for i in perception.X.index.to_numpy()]


def _delta(perception, ids, changes):
    r = perception.score(ids, changes)["edges"]
    return {k: np.array([r[i]["after"][k] - r[i]["before"][k] for i in ids]) for k in
            ("pohoda", "bezpeci_den", "bezpeci_noc", "teplo", "klid")}


@pytest.mark.parametrize("lever,value,scores", [
    ("lamps_per_100m", 25.0, ["bezpeci_noc", "bezpeci_den", "pohoda"]),
    ("green_share_50m", 0.9, ["teplo", "pohoda"]),
    ("trees_per_100m", 20.0, ["teplo", "pohoda"]),
    ("sidewalk_mean_state", 0.0, ["pohoda", "bezpeci_den", "bezpeci_noc"]),
    ("dist_brownfield_m", 2000.0, ["pohoda", "bezpeci_den", "bezpeci_noc"]),
])
def test_improvements_never_lower_scores(perception, sample, lever, value, scores):
    X = perception.X.loc[sample]
    # only edges where the lever is actually an improvement
    better = X[lever] < value if lever not in ("sidewalk_mean_state",) else X[lever] > value
    ids = [i for i, b in zip(sample, better) if b]
    d = _delta(perception, ids, {lever: value})
    for k in scores:
        assert (d[k] >= -1e-6).all(), (lever, k, d[k].min())


def test_less_traffic_never_lowers_calm(perception, sample):
    d = _delta(perception, sample, {"traffic_factor": 0.5})
    assert (d["klid"] >= -1e-6).all() and (d["pohoda"] >= -1e-6).all()


def test_lower_speed_never_lowers_calm(perception, sample):
    X = perception.X.loc[sample]
    ids = [i for i, v in zip(sample, X.maxspeed_kmh) if v > 30]
    d = _delta(perception, ids, {"maxspeed_kmh": 30.0})
    assert (d["klid"] >= -1e-6).all()


def test_baseline_matches_exported_scores(perception, data):
    ids = list(data.edges)[:200]
    for i in ids:
        exported = data.edges[i]["scores"]["pohoda"]
        assert abs(perception.base.at[i, "pohoda"] - exported) <= 0.51

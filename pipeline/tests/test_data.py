"""Sanity checks on the built data: features, simulation demand and the closure replay report."""

from __future__ import annotations

import json

import pandas as pd

from deoroadant.config import PROCESSED

from .conftest import needs_data

pytestmark = needs_data


def test_wide_streets_have_their_lamps(data):
    """Lamps stand at the kerb; a four-lane street must still count them (the reach grows with width)."""
    f = pd.read_parquet(PROCESSED / "segment_features.parquet", columns=["edge_id", "lamps_per_100m", "highway"])
    masarykova = f[f.edge_id.isin(data.streets["Masarykova třída"].edges)]
    assert (masarykova.lamps_per_100m > 0).mean() >= 0.9
    motorway = f[f.highway == "motorway"]
    assert (motorway.lamps_per_100m == 0).mean() >= 0.9  # unlit, as in reality


def test_demand_matches_the_city():
    d = pd.read_parquet(PROCESSED / "demand_points.parquet")
    cells, gws = d[d.kind == "cell"], d[d.kind == "gateway"]
    assert 90_000 <= cells.res.sum() <= 110_000  # Olomouc has about 100 000 residents
    assert len(gws) >= 15 and (gws.vol > 0).all()
    assert gws.through.between(0, 1).all()


def test_closure_replay_report():
    r = json.loads((PROCESSED / "validation_closure.json").read_text())
    w = r["wolkerova"]
    # most junctions with a clear change moved the way the simulation said, the nearest one within ±50 %
    # (the band the traffic model's junction check uses)
    assert w["junctions_with_clear_change"] >= 5 and w["sign_agreement"] >= 0.6
    first = w["sites"][0]
    assert first["observed_pct"] > 5 and 0.67 < first["simulated_pct"] / first["observed_pct"] < 1.5
    # a small residential street moves next to nothing at the junctions, in the data and in the simulation
    assert all(abs(s["simulated_pct"]) < 1 for s in r["subova"]["sites"])

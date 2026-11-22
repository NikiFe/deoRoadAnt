"""HTTP endpoints of the model service (no language model calls, no running backend needed)."""

from __future__ import annotations

import pytest

from .conftest import needs_data

pytestmark = needs_data


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from deoroadant.service import app as app_module

    app_module.assistant.client = None  # never call the API from tests
    return TestClient(app_module.app), app_module


def test_health(client):
    c, _ = client
    j = c.get("/svc/health").json()
    assert j["ok"] is True and "spend" in j


def test_rescore_greenery(client):
    c, m = client
    eid = m.data.streets["Dobrovského"].rep
    j = c.post("/svc/perception/score", json={"edge_id": eid, "set": {"green_share_50m": 0.8}}).json()
    assert j["scores"]["teplo"] >= j["before"]["teplo"]


def test_rescore_unknown_edge(client):
    c, _ = client
    assert c.post("/svc/perception/score", json={"edge_id": 1, "set": {}}).status_code == 404


def test_chat_rules_answer(client):
    c, _ = client
    j = c.post("/svc/ai/chat", json={"text": "Zavři Pražskou na měsíc"}).json()
    assert j["engine"] == "rules" and j["draft"]["name"] == "Pražská"


def test_chat_unknown_without_model_says_so(client):
    c, _ = client
    j = c.post("/svc/ai/chat", json={"text": "jaké je počasí na Měsíci?"}).json()
    assert j["engine"] == "none" and j["intent"] == "volna_otazka"


def test_empty_scenario_rejected(client):
    c, _ = client
    assert c.post("/svc/scenario", json={"items": []}).status_code == 400


def test_about_reports_model_accuracy(client):
    c, _ = client
    j = c.get("/svc/about").json()
    assert 0 < j["traffic"]["median_err_pct"] < 100
    assert j["perception"]["overall_neg"]["mae_points"] > 0
    assert "usd" in j["ai"]

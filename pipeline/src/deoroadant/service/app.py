"""HTTP endpoints under /svc (the Vite dev server proxies them)."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .data import Data
from .llm import Assistant
from .perception import LEVERS, Perception
from .router import Router
from .scenario import Scenarios, SimulationNotReady

data = Data()
perception = Perception()
router = Router(data, perception)
assistant = Assistant(data, perception)
scenarios = Scenarios(data, perception)
app = FastAPI(title="deoRoadAnt service")


def _profiles() -> dict:
    """What the street profiles cost, and how many streets have one: the spend file counts every model call
    over all runs (profiles rewritten after a model update count again), the profiles file each street once."""
    spend = _json("ai_spend_descriptions.json")
    if not spend:
        return {}
    done = _json("descriptions.json")
    return {"usd": spend.get("usd", 0.0), "calls": spend.get("calls", 0),
            "streets": len([k for k in done if not k.startswith("_")]) or spend.get("streets", 0)}


def _json(name: str) -> dict:
    import json

    from ..config import PROCESSED

    p = PROCESSED / name
    return json.loads(p.read_text()) if p.exists() else {}


@app.get("/svc/about")
def about() -> dict:
    """Model accuracy and AI use, for the app's about dialog."""
    perc = _json("perception.report.json").get("targets", {})
    vol = _json("volume_v1.report.json")
    val = _json("validation_closure.json")
    sim = scenarios.status().get("fit", {})
    census = vol.get("cv", {}).get("by_source", {}).get("census", {}).get("v1_oof", {})
    loops = vol.get("loop_validation", {}).get("v1", {})
    # the replay shown: the busiest closed road the loops saw (Wolkerova), else the first one checked
    sub = val.get("wolkerova") or val.get("subova", {})
    import re

    def junction(name: str) -> str:
        n = re.sub(r",\s*Olomouc$", "", name).strip()
        n = re.sub(r"\s+x\s+", " × ", n)
        n = re.sub(r"\s+,", ",", n)
        return re.sub(r"^[A-Z]?\d+\s+", "", n)

    for s_ in sub.get("sites", []):
        s_["name"] = junction(s_["name"])
    return {
        "traffic": {"median_err_pct": round(100 * census.get("median_abs_pct_err", 0)),
                    "loop_junctions": loops.get("n"), "loop_within_1_5": round(100 * loops.get("share_within_0.67_1.5", 0))},
        "perception": {k: {"r2": v.get("weighted_r2_oof"), "mae_points": round(100 * v.get("mae_oof", 0), 1)}
                       for k, v in perc.items()},
        "simulation": {"median_err_pct": round(100 * sim.get("median_abs_pct_err", 0)) if sim else None,
                       "replay_event": sub.get("event"), "replay_sign_agreement": sub.get("sign_agreement"),
                       "replay_period": (sub.get("windows") or {}).get("during", [None])[0],
                       "replay_clear_junctions": sub.get("junctions_with_clear_change"),
                       "replay_sites": sub.get("sites", [])[:3]},
        "ai": assistant.spend(),
        # the one reading of the survey notes (features/reasons.py): how many texts, what it cost
        "reasons": _json("ai_spend_reasons.json"),
        "profiles": _profiles(),
    }


class ScoreReq(BaseModel):
    edge_id: int
    set: dict[str, float]


class ChatReq(BaseModel):
    text: str
    edge_id: int | None = None
    score: str = "pohoda"
    history: list[dict] = []


@app.get("/svc/health")
def health() -> dict:
    return {"ok": True, "ai_configured": assistant.client is not None, "spend": assistant.spend(),
            "budget_usd": assistant.budget}


@app.post("/svc/perception/score")
def score(req: ScoreReq) -> dict:
    changes = {k: v for k, v in req.set.items() if k in LEVERS}
    res = perception.score([req.edge_id], changes)["edges"].get(req.edge_id)
    if res is None:
        raise HTTPException(404, "no features for this edge")
    return {"scores": res["after"], "before": res["before"]}


@app.post("/svc/ai/chat")
def chat(req: ChatReq) -> dict:
    a = router.route(req.text, req.edge_id, req.score)
    if a is None:
        selected = data.street_for_edge(req.edge_id)
        a = assistant.answer(req.text, req.history, data.find_streets(req.text, req.edge_id), selected, req.edge_id)
        a.intent = "volna_otazka"
    return a.to_json()


class ScenarioReq(BaseModel):
    items: list[dict]


@app.get("/svc/sim/status")
def sim_status() -> dict:
    return scenarios.status()


@app.post("/svc/scenario")
def scenario(req: ScenarioReq) -> dict:
    if not req.items:
        raise HTTPException(400, "empty scenario")
    try:
        return scenarios.run(req.items)
    except SimulationNotReady:
        raise HTTPException(503, "simulation baseline is still being computed")

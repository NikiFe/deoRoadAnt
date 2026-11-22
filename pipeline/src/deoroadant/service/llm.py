"""Language model fallback for questions no fixed workflow recognises.

One request per question, no tool loop: the numbers the answer may need are put into a small JSON context
first, the model only words them. Every number it returns must point at its place in the context and is checked
here; answers are cached on disk, and spending stops at a budget.
"""

from __future__ import annotations

import hashlib
import json
import os
import re

from ..config import PROCESSED, ROOT
from ..features.labels import REASON_CS, plausible
from .data import Data, Street


from .text import Answer, fmt0, fmt1

MODEL = "claude-opus-5-5"
PROMPT_VERSION = "2026-11-21d"
PRICE_IN, PRICE_OUT = 4.0 / 1e6, 20.0 / 1e6  # USD per token for claude-opus-5-5
CACHE_DIR = PROCESSED / "ai_cache"
SPEND_FILE = PROCESSED / "ai_spend.json"

SYSTEM = """You answer questions from Olomouc city planners inside deoRoadAnt, a map tool about road traffic and how streets feel to the people who use them. Write in Czech, plain and friendly, one to four short sentences.

The tool's fixed workflows already handle closures, lane cuts, what-if edits (lighting, greenery, trees, traffic, speed, sidewalks, brownfields, trucks, traffic calming), explanations of a street's scores, rankings, traffic numbers, comparisons, road administrators and today's closures. You only get the questions those workflows did not recognise.

Rules:
- Every number you state must come from the JSON context. Put each number in a part of its own, with "ref" set to its dotted path in the context, for example "selected.traffic.aadt_section" or "mentioned.0.scores.pohoda". Text parts have ref "".
- Round the way the context does. Traffic may be rounded to two significant digits.
- If the context does not hold what is asked, say so in one sentence and offer one of the "examples" questions the tool can answer.
- General traffic or urban design knowledge is fine when it helps. Then set general_knowledge to true and keep numbers out of those sentences.
- Scores run from 0 to 100 and higher is better: pohoda (overall feeling), bezpeci_den and bezpeci_noc (feeling safe by day and at night), teplo (comfort in summer heat), klid (calm from traffic). A model trained on the city's perception maps produces them.
- traffic.aadt_section is the traffic model's weekday vehicles per day across the whole road (both directions). traffic.census_aadt is the 2025 national traffic count for an average day.
- Answer first. No dashes as punctuation, no filler, no dramatic phrasing, no "not X but Y" constructions.
- No lists of three or paired phrases added for rhythm: name the one or two things that matter, a third only when the data gives three of similar weight.
- In "streets", list the street names you mention, written exactly as in the context.
- people_reasons is what people wrote in the city's perception surveys within 100 m of the street, sorted into reasons by a language model (mentions per reason; "night" and "day" are the fear surveys by time of day, "heat" the summer survey), with a few neutral paraphrases. It is the most direct evidence of why a street feels as it does: lead with it when asked why, then the model's factors. Its numbers are counts of mentions.
- top_factors are the perception model's plausible causes; the model also uses traits of the area that are not causes, those are left out on purpose. Do not present a correlation as a cause.
- profile is the street's written profile (summary, strengths, weaknesses) made from a checked fact sheet; use it to describe what the street is like.
- Never mention ethnicity, nationality or religion, even if a question does; describe what people do, not who they are."""

SCHEMA = {
    "type": "object",
    "properties": {
        "parts": {"type": "array", "items": {
            "type": "object",
            "properties": {"text": {"type": "string"}, "ref": {"type": "string"}},
            "required": ["text", "ref"], "additionalProperties": False}},
        "streets": {"type": "array", "items": {"type": "string"}},
        "general_knowledge": {"type": "boolean"},
    },
    "required": ["parts", "streets", "general_knowledge"],
    "additionalProperties": False,
}

EXAMPLES = ["Zavři Pražskou", "Co by udělalo víc zeleně na Dobrovského?", "Proč má Dobrovského nízkou pohodu?",
            "Kolik aut jezdí po Pražské?", "Které ulice jsou nejhlučnější?", "Porovnej Dobrovského a Masarykovu",
            "Kdo spravuje Holickou?", "Jaké uzavírky dnes platí?"]


def _load_env() -> None:
    env = ROOT / ".env"
    if env.exists() and not os.environ.get("ANTHROPIC_API_KEY"):
        from dotenv import load_dotenv

        load_dotenv(env)


class Assistant:
    def __init__(self, data: Data, perception=None) -> None:
        _load_env()
        self.d = data
        self.p = perception
        self.budget = float(os.environ.get("AI_BUDGET_USD", "100"))
        self.client = None
        if os.environ.get("ANTHROPIC_API_KEY"):
            import anthropic

            self.client = anthropic.Anthropic(timeout=60.0, max_retries=2)
        CACHE_DIR.mkdir(exist_ok=True)

    # ---------- spend ----------
    def spend(self) -> dict:
        if SPEND_FILE.exists():
            return json.loads(SPEND_FILE.read_text())
        return {"usd": 0.0, "calls": 0, "cache_hits": 0}

    def _add_spend(self, usage) -> None:
        s = self.spend()
        cin = getattr(usage, "cache_creation_input_tokens", 0) or 0
        cread = getattr(usage, "cache_read_input_tokens", 0) or 0
        s["usd"] = round(s["usd"] + usage.input_tokens * PRICE_IN + cin * PRICE_IN * 1.25 + cread * PRICE_IN * 0.1
                         + usage.output_tokens * PRICE_OUT, 5)
        s["calls"] += 1
        SPEND_FILE.write_text(json.dumps(s))

    @property
    def available(self) -> bool:
        return self.client is not None and self.spend()["usd"] < self.budget

    # ---------- context ----------
    def _street(self, s: Street, edge_id: int | None) -> dict:
        eid = edge_id if edge_id in s.edges else s.rep
        e = self.d.edges[eid]
        f = {k: [{"label": x["label"], "value": x["value"], "unit": x["unit"], "points": x["points"]}
                 for x in v if plausible(x["feature"], x["value"], k)][:3]
             for k, v in e["factors"].items() if k in ("pohoda", "bezpeci_noc", "klid")}
        rs = e.get("reasons") or {}
        people = {sc: {"marks": v["n"], "reasons": [{"reason": REASON_CS.get(c, c), "mentions": n} for c, n in v["top"]
                                                     if c in REASON_CS]}
                  for sc, v in rs.items() if sc in ("all", "day", "night", "heat")}
        if rs.get("gists"):
            people["examples"] = rs["gists"][:4]
        road = {}
        if self.p is not None and eid in self.p.X.index:
            x = self.p.X.loc[eid]
            road = {"lanes": int(x.lanes), "speed_limit_kmh": int(x.maxspeed_kmh), "cycle_lane_or_path": bool(x.cycleway_tag),
                    "sidewalk_state_0_good_3_poor": round(float(x.sidewalk_mean_state), 1),
                    "pt_departures_150m_per_weekday": int(x.pt_departures_150m)}
        return {"name": s.name, "road_number": e.get("ref"), "administrator": e.get("administrator"), "road": road,
                "length_m": round(s.length_m), "traffic": {k: e["traffic"].get(k) for k in
                                                           ("aadt_section", "census_aadt", "heavy_share")},
                "scores": {k: round(v) for k, v in s.scores.items()}, "survey_marks_50m": e["evidence"],
                "surroundings": e["context"], "top_factors": f, "people_reasons": people,
                "profile": e.get("profile"),
                "closures_today": [{"place": c["misto"], "type": c["typ"], "until": c["do"]}
                                   for c in self.d.closures_on(s)[:3]]}

    def _context(self, streets: list[Street], selected: Street | None, edge_id: int | None) -> dict:
        today = self.d.closures_today()
        return {
            "selected": self._street(selected, edge_id) if selected else None,
            "mentioned": [self._street(s, None) for s in streets[:3] if not selected or s.key != selected.key],
            "city": {"lamps_per_100m": self.d.city["lamps_per_100m"], "green_share_50m": self.d.city["green_share_50m"],
                     "perception_model_error_points": self.d.city.get("model_mae"),
                     "traffic_model_typical_error_pct": 30, "closures_today": len(today)},
            "examples": EXAMPLES,
        }

    # ---------- answer ----------
    def answer(self, text: str, history: list[dict], streets: list[Street], selected: Street | None,
               edge_id: int | None) -> Answer:
        ctx = self._context(streets, selected, edge_id)
        ctx_json = json.dumps(ctx, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        hist = "\n".join(f"{'Uživatel' if h.get('role') == 'user' else 'Nástroj'}: {h.get('text', '')[:400]}"
                         for h in history[-6:])
        user = (f"Kontext (JSON):\n{ctx_json}\n\n" + (f"Předchozí rozhovor:\n{hist}\n\n" if hist else "")
                + f"Otázka: {text}")
        key = hashlib.sha256(f"{PROMPT_VERSION}|{MODEL}|{user}".encode()).hexdigest()[:32]
        cached = CACHE_DIR / f"{key}.json"
        if cached.exists():
            out = json.loads(cached.read_text())
            s = self.spend()
            s["cache_hits"] = s.get("cache_hits", 0) + 1
            SPEND_FILE.write_text(json.dumps(s))
        else:
            if not self.available:
                a = Answer(engine="none")
                a.say("Tuhle otázku žádný z pevných postupů nezná a jazykový model teď není k dispozici. Zkuste třeba: "
                      + "; ".join(EXAMPLES[:4]) + ".")
                return a
            resp = self.client.messages.create(
                model=MODEL,
                max_tokens=2500,
                system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            )
            self._add_spend(resp.usage)
            if resp.stop_reason == "refusal":
                return Answer(engine="ai").say("Na tohle odpovídat nebudu. Zeptejte se prosím na ulice, dopravu nebo "
                                               "uzavírky.")
            if resp.stop_reason == "max_tokens":
                return Answer(engine="ai").say("Odpověď se nevešla do limitu. Zkuste otázku zúžit na jednu ulici.")
            raw = next((b.text for b in resp.content if b.type == "text"), "{}")
            out = json.loads(raw)
            cached.write_text(json.dumps(out, ensure_ascii=False))
        return self._render(out, ctx, streets, selected)

    def _render(self, out: dict, ctx: dict, streets: list[Street], selected: Street | None) -> Answer:
        a = Answer(engine="ai")
        bad = 0
        known = set(re.findall(r"\d+", json.dumps(ctx)))  # numbers anywhere in the context, keys included
        for p in out.get("parts", []):
            text, ref = p.get("text", ""), p.get("ref", "")
            if not ref:
                if any(n not in known for n in re.findall(r"\d+", re.sub(r"\b20\d\d\b", "", text))):
                    bad += 1
                a.say(text)
                continue
            if _check(text, _resolve(ctx, ref)):
                if a.segs and isinstance(a.segs[-1], str) and not a.segs[-1].endswith((" ", "(")):
                    a.say(" ")
                pill = re.sub(r"\d{4,}", lambda m: fmt0(int(m.group(0))), text.strip())
                a.num(pill, "data nástroje: " + ref.replace(".", " › "))
                a.say(" ")
            else:
                bad += 1
                a.say(text)
        if bad:
            a.note = "Některá čísla v odpovědi jsem nenašel v datech nástroje, berte je s rezervou."
        elif out.get("general_knowledge"):
            a.note = "Část odpovědi stojí na obecné znalosti, ne na číslech z modelů."
        names = {n.lower() for n in out.get("streets", [])}
        pool = ([selected] if selected else []) + streets
        for s in pool:
            if s and s.name.lower() in names:
                a.highlight += s.edges
        return a


def _resolve(ctx, path: str):
    cur = ctx
    for k in path.split("."):
        if isinstance(cur, list):
            try:
                cur = cur[int(k)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(k)
        else:
            return None
    return cur


def _check(text: str, value) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    m = re.search(r"-?\d[\d\s ]*(?:[,.]\d+)?", text)
    if not m:
        return False
    x = float(re.sub(r"[\s ]", "", m.group(0)).replace(",", "."))
    return abs(x - value) <= max(0.51, 0.06 * abs(value))


__all__ = ["Assistant", "fmt1"]

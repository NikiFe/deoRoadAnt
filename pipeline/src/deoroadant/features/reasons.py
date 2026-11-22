"""What people wrote on the city's perception maps, read by a language model.

The fear, danger, crime, heat, cycling and "two wheels" surveys, and the comments on the main perception map,
carry free text: why a place feels unsafe ("bezdomovci", "tma"), what happened there, what would help. These
are the most direct evidence of why a street feels the way it does, and the perception model's own features
cannot see most of them (nobody publishes where people sleep rough or drink).

Two steps, both cached, both logged against the AI budget:
  propose  a sample of the texts goes to the model, which proposes categories for a planner to approve
  label    every distinct text gets one or more of the approved categories and a short neutral paraphrase

Run: uv run python -m deoroadant.features.reasons propose|label
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from ..config import PROCESSED, RAW, ROOT

MODEL = "claude-opus-5-5"
PRICE_IN, PRICE_OUT = 4.0 / 1e6, 20.0 / 1e6  # USD per token for claude-opus-5-5
SPEND_FILE = PROCESSED / "ai_spend_reasons.json"
CACHE = PROCESSED / "reasons_cache"
PROPOSED = PROCESSED / "reasons_taxonomy.proposed.json"
TAXONOMY = PROCESSED / "reasons_taxonomy.json"  # the approved one
LABELS = PROCESSED / "reasons_labels.parquet"

# (layer, text column, what the text answers): the survey's own question decides how a text reads
SOURCES = [
    ("strach_body", "duvod", "proč se tu bojím"),
    ("strach_body", "zkusenost_text", "co se mi tu stalo"),
    ("pocit_nebezpeci_body", "duvod", "proč se tu necítím bezpečně"),
    ("strach_z_kriminality_body", "duvod", "proč se tu bojím kriminality"),
    ("strach_z_kriminality_polygony", "duvod", "proč se tu bojím kriminality"),
    ("pocitova_mapa_body", "poznamky", "poznámka k místu na pocitové mapě"),
    ("pocitova_mapa_linie", "poznamky", "poznámka k úseku na pocitové mapě"),
    ("pocitova_mapa_polygony", "poznamky", "poznámka k oblasti na pocitové mapě"),
    ("letni_teplotni_body", "detail", "v létě je tu horko nebo příjemně, proč"),
    ("letni_teplotni_polygony", "detail", "v létě je tu horko nebo příjemně, proč"),
    ("letni_teplotni_body", "opatreni", "co by pomohlo proti horku"),
    ("letni_teplotni_polygony", "opatreni", "co by pomohlo proti horku"),
    ("zimni_teplotni_body", "duvod", "proč je tu v zimě nepříjemná zima"),
    ("zimni_teplotni_polygony", "duvod", "proč je tu v zimě nepříjemná zima"),
    ("zimni_teplotni_body", "opatreni", "co by pomohlo proti zimě"),
    ("zimni_teplotni_polygony", "opatreni", "co by pomohlo proti zimě"),
    ("cyklistika_body", "duvod", "problém pro cyklisty"),
    ("mesta_na_dvou_kolech_body", "detail", "místo pro kolo nebo koloběžku, dobré nebo špatné"),
    ("mesta_na_dvou_kolech_linie", "detail", "úsek pro kolo nebo koloběžku, dobrý nebo špatný"),
    ("mesta_na_dvou_kolech_polygony", "detail", "oblast pro kolo nebo koloběžku, dobrá nebo špatná"),
    ("bezpecna_cesta_2026", "specifikace", "nebezpečné místo na cestě (projekt Bezpečná cesta)"),
]
SKIP = {"neuvedeno", "nevím", "nevim", "-", ".", "x", "ne", "ano", "žádný", "zadny", "nic"}


def _env() -> None:
    env = ROOT / ".env"
    if env.exists() and not os.environ.get("ANTHROPIC_API_KEY"):
        from dotenv import load_dotenv

        load_dotenv(env)


def texts() -> pd.DataFrame:
    """Every non-empty text with its source and question, one row per mark (duplicates kept for counting)."""
    rows = []
    for layer, col, question in SOURCES:
        f = RAW / "perception" / f"{layer}.parquet"
        if not f.exists():
            continue
        d = pd.read_parquet(f)
        if col not in d.columns:
            continue
        s = d[col].astype("string").str.strip()
        for oid, t in zip(d["OBJECTID"], s):
            if t is None or pd.isna(t) or len(t) < 2 or t.lower() in SKIP:
                continue
            rows.append({"layer": layer, "field": col, "question": question, "objectid": int(oid), "text": str(t)})
    df = pd.DataFrame(rows)
    df["key"] = [hashlib.sha1(f"{q}|{t}".encode()).hexdigest()[:16] for q, t in zip(df.question, df.text)]
    return df


# ---------- spend ----------
def spend() -> dict:
    return json.loads(SPEND_FILE.read_text()) if SPEND_FILE.exists() else {"usd": 0.0, "calls": 0, "texts": 0}


def _add_spend(usage, n_texts: int = 0, factor: float = 1.0) -> None:
    """factor 0.5 for the Message Batches API, which bills half."""
    s = spend()
    cin = getattr(usage, "cache_creation_input_tokens", 0) or 0
    cread = getattr(usage, "cache_read_input_tokens", 0) or 0
    s["usd"] = round(s["usd"] + factor * (usage.input_tokens * PRICE_IN + cin * PRICE_IN * 1.25 + cread * PRICE_IN * 0.1
                                          + usage.output_tokens * PRICE_OUT), 5)
    s["calls"] += 1
    s["texts"] = s.get("texts", 0) + n_texts
    SPEND_FILE.write_text(json.dumps(s))


def _budget_left() -> float:
    chat = PROCESSED / "ai_spend.json"
    used = spend()["usd"] + (json.loads(chat.read_text())["usd"] if chat.exists() else 0.0)
    return float(os.environ.get("AI_BUDGET_USD", "100")) - used


def _client():
    _env()
    import anthropic

    return anthropic.Anthropic(timeout=300.0, max_retries=3)


# ---------- step 1: categories ----------
PROPOSE_SYSTEM = """You help Olomouc city planners read free-text answers from the city's perception-map surveys (Czech). People marked places where they feel afraid, unsafe, too hot or too cold, where cycling is hard, or simply pleasant or unpleasant, and wrote why.

Propose the categories a planner needs to sort these reasons, so that for any street the tool can say what people most often name there. Rules:
- 10 to 16 categories, each one distinct, each one something a city can see, measure or act on (people on the street, lighting, traffic, cleanliness, greenery, heat, wind, surfaces, cycling infrastructure, and so on). Include categories for positive reasons too (what makes a place pleasant), since many notes praise a place.
- Labels in Czech, short (one to four words), neutral and respectful, usable as is in a public tool: "lidé bez domova", never slurs or loaded words.
- Ethnicity, nationality or religion must never be a category or appear in any label, definition or example. A text that names such a group as a reason for fear belongs to a neutral category about people on the street (for example groups of people, harassment, begging), chosen by what they do, not who they are.
- A catch-all "jiné" for what fits nowhere.
- For each category give: id (short snake_case ASCII), label (Czech), definition (one Czech sentence on what belongs there and what does not), polarity ("negative", "positive" or "either"), and three short typical texts from the sample (paraphrased neutrally if the original is offensive)."""

TAX_SCHEMA = {
    "type": "object",
    "properties": {
        "categories": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"}, "label": {"type": "string"}, "definition": {"type": "string"},
                "polarity": {"type": "string", "enum": ["negative", "positive", "either"]},
                "examples": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["id", "label", "definition", "polarity", "examples"], "additionalProperties": False}},
        "notes": {"type": "string"},
    },
    "required": ["categories", "notes"],
    "additionalProperties": False,
}


def propose(n: int = 520) -> dict:
    df = texts().drop_duplicates("key")
    # every source is heard: an even share per question, the rest by size
    per = max(12, n // df.question.nunique())
    idx = [i for _, g in df.groupby("question") for i in g.sample(min(len(g), per), random_state=7).index]
    sample = df.loc[idx].sample(frac=1, random_state=7).head(n)
    lines = "\n".join(f"[{q}] {t[:300]}" for q, t in zip(sample.question, sample.text))
    client = _client()
    resp = client.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=PROPOSE_SYSTEM,
        messages=[{"role": "user", "content": f"Vzorek {len(sample)} odpovědí (v hranatých závorkách otázka):\n\n{lines}"}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": TAX_SCHEMA}},
    )
    _add_spend(resp.usage)
    if resp.stop_reason not in ("end_turn", "stop_sequence"):
        raise RuntimeError(f"stopped: {resp.stop_reason}")
    out = json.loads(next(b.text for b in resp.content if b.type == "text"))
    out["sample_size"] = len(sample)
    out["texts_total"] = int(len(df))
    PROPOSED.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return out


# ---------- step 2: labels ----------
LABEL_SYSTEM_TMPL = """You label free-text answers from Olomouc perception-map surveys (Czech) for city planners.

Categories (id: label: definition):
{cats}

For each numbered text give:
- cats: the ids of every category the text names as a reason (one or more; "jine" only when nothing else fits). Judge by what the text says, read together with the survey question in brackets.
- polarity: "negative" if the text explains why the place is bad, "positive" if why it is good, "suggestion" if it proposes what should be done (a measure, a wish), "neutral" otherwise.
- gist: the reason in neutral Czech, at most 10 words, lowercase, no quotes. Never mention ethnicity, nationality or religion: describe what people do ("skupiny lidí obtěžují"), not who they are. No slurs, no personal data, no names of private persons.
Answer for every number given, in the same order."""

LABEL_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "n": {"type": "integer"},
            "cats": {"type": "array", "items": {"type": "string"}},
            "polarity": {"type": "string", "enum": ["negative", "positive", "suggestion", "neutral"]},
            "gist": {"type": "string"},
        },
        "required": ["n", "cats", "polarity", "gist"], "additionalProperties": False}}},
    "required": ["items"],
    "additionalProperties": False,
}


def _batch_key(system: str, batch: pd.DataFrame) -> str:
    return hashlib.sha1(("v1|" + system + "|" + "|".join(batch.key)).encode()).hexdigest()[:24]


def _body(batch: pd.DataFrame) -> str:
    return "\n".join(f"{i}. [{q}] {t[:400]}" for i, (q, t) in enumerate(zip(batch.question, batch.text)))


def _parse(raw: str, batch: pd.DataFrame, valid: set[str]) -> list[dict]:
    items = json.loads(raw)["items"]
    by_n = {it["n"]: it for it in items}
    out = []
    for i, k in enumerate(batch.key):
        it = by_n.get(i) or {"cats": ["jine"], "polarity": "neutral", "gist": ""}
        cats = [c for c in it["cats"] if c in valid] or ["jine"]
        out.append({"key": k, "cats": cats, "polarity": it["polarity"], "gist": it["gist"].strip()})
    return out


def _label_batch(client, system: str, batch: pd.DataFrame, valid: set[str]) -> list[dict]:
    key = _batch_key(system, batch)
    f = CACHE / f"{key}.json"
    if f.exists():
        return json.loads(f.read_text())
    body = _body(batch)
    for attempt in range(3):
        resp = client.messages.create(
            model=MODEL,
            max_tokens=12000,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": body}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": LABEL_SCHEMA}},
        )
        _add_spend(resp.usage, len(batch))
        if resp.stop_reason == "refusal":
            # a text the model will not read: leave the batch unlabelled rather than guess
            out = [{"key": k, "cats": ["jine"], "polarity": "neutral", "gist": ""} for k in batch.key]
            break
        if resp.stop_reason != "end_turn":
            time.sleep(2)
            continue
        out = _parse(next(b.text for b in resp.content if b.type == "text"), batch, valid)
        break
    else:
        raise RuntimeError("batch failed three times")
    f.write_text(json.dumps(out, ensure_ascii=False))
    return out


BATCH_FILE = PROCESSED / "reasons_batch.json"


def _setup(batch_size: int = 60):
    tax = json.loads(TAXONOMY.read_text())
    valid = {c["id"] for c in tax["categories"]} | {"jine"}
    cats = "\n".join(f"{c['id']}: {c['label']}: {c['definition']}" for c in tax["categories"])
    system = LABEL_SYSTEM_TMPL.format(cats=cats)
    CACHE.mkdir(exist_ok=True)
    df = texts()
    uniq = df.drop_duplicates("key").reset_index(drop=True)
    batches = [uniq.iloc[i:i + batch_size] for i in range(0, len(uniq), batch_size)]
    return system, valid, df, batches


def submit() -> str:
    """Every batch not yet cached goes to the Message Batches API (half price, done within the hour)."""
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    system, valid, _, batches = _setup()
    todo = [b for b in batches if not (CACHE / f"{_batch_key(system, b)}.json").exists()]
    if _budget_left() < 15:
        raise RuntimeError("AI budget nearly spent, not labelling")
    reqs = [Request(custom_id=_batch_key(system, b), params=MessageCreateParamsNonStreaming(
        model=MODEL, max_tokens=12000,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": _body(b)}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": LABEL_SCHEMA}},
    )) for b in todo]
    batch = _client().messages.batches.create(requests=reqs)
    BATCH_FILE.write_text(json.dumps({"id": batch.id, "requests": len(reqs)}))
    print(f"submitted {len(reqs)} requests as {batch.id}")
    return batch.id


def collect(wait: bool = True) -> pd.DataFrame | None:
    """Writes the batch's answers into the cache; what failed is redone one by one; then the labels table."""
    client = _client()
    bid = json.loads(BATCH_FILE.read_text())["id"]
    while True:
        b = client.messages.batches.retrieve(bid)
        if b.processing_status == "ended":
            break
        if not wait:
            print(b.processing_status, b.request_counts)
            return None
        print(f"  {b.request_counts.processing} still processing, {b.request_counts.succeeded} done", flush=True)
        time.sleep(60)
    system, valid, df, batches = _setup()
    by_key = {_batch_key(system, x): x for x in batches}
    failed = 0
    for r in client.messages.batches.results(bid):
        batch = by_key.get(r.custom_id)
        if batch is None:
            continue
        f = CACHE / f"{r.custom_id}.json"
        if r.result.type != "succeeded":
            failed += 1
            continue
        msg = r.result.message
        _add_spend(msg.usage, len(batch), factor=0.5)
        if msg.stop_reason != "end_turn":
            failed += 1
            continue
        f.write_text(json.dumps(_parse(next(x.text for x in msg.content if x.type == "text"), batch, valid),
                                ensure_ascii=False))
    print(f"batch done, {failed} to redo one by one")
    return label()


def label(batch_size: int = 60, workers: int = 4) -> pd.DataFrame:
    system, valid, df, batches = _setup(batch_size)
    uniq = df.drop_duplicates("key").reset_index(drop=True)
    if _budget_left() < 15:
        raise RuntimeError("AI budget nearly spent, not labelling")
    client = _client()
    results: list[dict] = []
    with ThreadPoolExecutor(workers) as ex:
        for n, out in enumerate(ex.map(lambda b: _label_batch(client, system, b, valid), batches)):
            results += out
            if n % 10 == 0:
                print(f"  {n + 1}/{len(batches)} batches, spent ${spend()['usd']:.2f}", flush=True)
    lab = pd.DataFrame(results)
    lab["cats"] = lab["cats"].apply(lambda c: ",".join(c))
    full = df.merge(lab, on="key", how="left")
    full.to_parquet(LABELS)
    return full


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "propose"
    if step == "propose":
        out = propose()
        for c in out["categories"]:
            print(f"{c['id']:22s} {c['polarity']:8s} {c['label']}: {c['definition']}")
        print("notes:", out["notes"])
        print("spent:", spend())
    elif step == "submit":
        submit()
    elif step in ("label", "collect"):
        full = collect() if step == "collect" else label()
        print(full.cats.str.split(",").explode().value_counts().to_string())
        print("spent:", spend())

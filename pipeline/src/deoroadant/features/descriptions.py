"""What each street stretch is like: strengths and weaknesses written by a language model from a fact sheet.

The panel used to list the reasons people give near a street by raw count, so even a pleasant street opened
with "lidi bez domova 18×" (a background found almost everywhere), and the model's factor sentences said
things like "stahuje ji stav chodníků, 1 ze 3". Now each named stretch (features/stretches.py) gets a fact
sheet: its scores and where they rank in the city, traffic and noise, greenery and lighting against the city,
what lies within 200 m (faculties, dorms, parks, the river, the station, shops, bars), accidents, today's
closures, and what people praise and complain about nearby with how much more often than in the city as a
whole. Opus 5.5 (Message Batches, half price) writes a short summary and the strengths and weaknesses, each
tagged with the scores it explains. Every number in the text must appear in the sheet, or the point is
dropped. Ethnicity is never mentioned.

Run: uv run python -m deoroadant.features.descriptions sheets|submit [--dropped]|collect|verify
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from collections import Counter

import geopandas as gpd
import numpy as np
import pandas as pd

from ..config import CRS_WORK, PROCESSED, RAW
from .labels import REASON_CS
from .reasons import PRICE_IN, PRICE_OUT, _budget_left, _client

MODEL = "claude-opus-5-5"
EFFORT = "medium"  # low wrote clumsier Czech and padded every list to three in a pilot of 12 streets
SHEETS = PROCESSED / "stretch_sheets.json"
POIS = PROCESSED / "pois.parquet"
BATCH = PROCESSED / "descriptions_batch.json"
OUT = PROCESSED / "descriptions.json"
RAW_OUT = PROCESSED / "descriptions_raw.json"  # the answers as they came, before the number check
SPEND = PROCESSED / "ai_spend_descriptions.json"
SCORE_KEYS = ["pohoda", "bezpeci_den", "bezpeci_noc", "teplo", "klid"]
NEAR_M = 200.0
POS_CATS = {"prijemne_prostredi", "zelen_stin", "voda_ochlazeni", "cyklo_infrastruktura", "osvetleni", "mhd_zastavky",
            "chodniky_povrchy"}
REASON_POS = {"prijemne_prostredi": "klid a příjemné prostředí", "zelen_stin": "zeleň a stín", "voda_ochlazeni": "voda",
              "cyklo_infrastruktura": "dobré cyklostezky", "osvetleni": "dobré osvětlení", "mhd_zastavky": "dobré MHD",
              "chodniky_povrchy": "dobré chodníky"}


# ---------- places nearby (OpenStreetMap) ----------
def _poi_cat(t) -> str | None:
    a, b, sh, le, tu, hi, rw = (t.get(k) for k in ("amenity", "building", "shop", "leisure", "tourism", "historic", "railway"))
    name = (t.get("name") or "").lower()
    if a in ("university", "college") or b == "university" or "fakulta" in name:
        return "fakulta"
    if b == "dormitory" or a == "dormitory" or "kolej" in name and b in ("yes", "residential", "dormitory", None):
        return "koleje"
    if a in ("school", "kindergarten"):
        return "škola"
    if a == "hospital":
        return "nemocnice"
    if rw == "station" or a == "bus_station":
        return "nádraží"
    if le in ("park", "garden") and t.get("name"):
        return "park"
    if a in ("bar", "pub", "nightclub", "biergarten"):
        return "bar"
    if a in ("restaurant", "cafe", "fast_food", "ice_cream"):
        return "restaurace"
    if sh:
        return "obchod"
    if tu in ("attraction", "museum", "gallery", "viewpoint") or hi in ("monument", "memorial", "castle", "church") \
            or a == "place_of_worship" and t.get("name"):
        return "památka"
    if le in ("stadium", "sports_centre", "pitch", "swimming_pool") and t.get("name"):
        return "sport"
    if a == "theatre" or a == "cinema" or a == "arts_centre":
        return "kultura"
    return None


def pois() -> gpd.GeoDataFrame:
    if POIS.exists():
        return gpd.read_parquet(POIS)
    import osmium

    rows = []

    class H(osmium.SimpleHandler):
        def add(self, t, lon, lat):
            if not (17.15 < lon < 17.40 and 49.53 < lat < 49.66):
                return
            c = _poi_cat(t)
            if c:
                rows.append((c, t.get("name"), lon, lat))

        def node(self, n):
            if n.location.valid() and len(n.tags):
                self.add(n.tags, n.location.lon, n.location.lat)

        def way(self, w):
            if not len(w.tags):
                return
            try:
                pts = [(nd.lon, nd.lat) for nd in w.nodes if nd.location.valid()]
            except Exception:
                return
            if pts:
                self.add(w.tags, float(np.mean([p[0] for p in pts])), float(np.mean([p[1] for p in pts])))

    H().apply_file(str(RAW / "osm" / "olomoucky-latest.osm.pbf"), locations=True)
    # rivers are lines: a few points along the named ones
    g = gpd.GeoDataFrame(pd.DataFrame(rows, columns=["cat", "name", "lon", "lat"]),
                         geometry=gpd.points_from_xy([r[2] for r in rows], [r[3] for r in rows]), crs=4326).to_crs(CRS_WORK)
    g[["cat", "name", "geometry"]].to_parquet(POIS)
    return g


# ---------- fact sheets ----------
def _wavg(v: pd.Series, w: pd.Series):
    m = v.notna()
    return float(np.average(v[m], weights=w[m])) if m.any() and w[m].sum() > 0 else None


def sheets() -> dict:
    from .reasons_edges import _marks

    facts = json.loads((PROCESSED / "web" / "facts.json").read_text())
    city, edges = facts["city"], facts["edges"]
    st = pd.read_parquet(PROCESSED / "stretches.parquet")
    geo = gpd.read_parquet(PROCESSED / "graph_edges.parquet", columns=["edge_id", "geometry"]).to_crs(CRS_WORK)
    feat = pd.read_parquet(PROCESSED / "segment_features.parquet", columns=["edge_id", "acc_25m", "acc_pedestrian_25m"])
    X = pd.read_parquet(PROCESSED / "perception_X.parquet", columns=["edge_id", "sidewalk_mean_state"])
    df = st.merge(geo, on="edge_id").merge(feat, on="edge_id", how="left").merge(X, on="edge_id", how="left")
    df = gpd.GeoDataFrame(df, geometry="geometry", crs=CRS_WORK)
    df["len"] = df.geometry.length
    rows = []
    for eid in df.edge_id:
        f = edges.get(str(int(eid)), {})
        t, c, sc = f.get("traffic", {}), f.get("context", {}), f.get("scores", {})
        rows.append({"edge_id": eid, "highway": f.get("highway"), "admin": f.get("administrator"), "ref": f.get("ref"),
                     "cars": t.get("aadt_section"), "heavy": t.get("heavy_share"), "noise": t.get("noise_db"),
                     "speed": f.get("maxspeed"), "lanes": f.get("lanes"), "lamps": c.get("lamps_per_100m"),
                     "green": c.get("green_share_50m"), "canopy": c.get("canopy_15m"), "shade_pm": c.get("shade_pm_15m"),
                     "sky": c.get("sky_15m"),
                     **{f"s_{k}": sc.get(k) for k in SCORE_KEYS}})
    df = df.merge(pd.DataFrame(rows), on="edge_id")
    named = df[df.name.notna()]
    by = named.groupby("stretch")
    lengths = by["len"].sum()
    keep = lengths[lengths >= 60].index
    agg = {}
    for sid in keep:
        g = by.get_group(sid)
        agg[sid] = {k: _wavg(g[f"s_{k}"], g["len"]) for k in SCORE_KEYS}
    scores = pd.DataFrame(agg).T
    pct = scores.rank(pct=True)

    marks = _marks()
    marks = marks[~marks.geometry.geom_type.str.contains("Polygon") | (marks.geometry.area <= 200_000)]
    marks["cat_list"] = marks["cats"].fillna("jine").str.split(",")
    tot_neg = Counter(c for cl, p in zip(marks.cat_list, marks.polarity) if p == "negative" for c in cl)
    tot_pos = Counter(c for cl, p in zip(marks.cat_list, marks.polarity) if p == "positive" for c in cl)
    sn, sp = sum(tot_neg.values()) or 1, sum(tot_pos.values()) or 1
    P = pois()
    closures = gpd.read_file(PROCESSED / "web" / "closures.geojson").to_crs(CRS_WORK)
    # read back as timestamps: plain dates again, None when open (kept out of pandas, which makes None a NaN)
    def day(x):
        return None if x is None or (not isinstance(x, str) and pd.isna(x)) else str(x)[:10]

    od, do = [day(x) for x in closures.od], [day(x) for x in closures.do]
    today = time.strftime("%Y-%m-%d")
    live = [(o or "0") <= today <= (d or "9999") for o, d in zip(od, do)]
    closures = closures.assign(until=pd.Series([d for d in do], index=closures.index, dtype=object))[live]

    out = {}
    for sid in keep:
        g = by.get_group(sid)
        line = g.geometry.union_all()
        near = line.buffer(100)
        m = marks[marks.intersects(near)]
        neg = Counter(c for cl, p in zip(m.cat_list, m.polarity) if p == "negative" for c in cl if c in REASON_CS)
        pos = Counter(c for cl, p in zip(m.cat_list, m.polarity) if p == "positive" for c in cl if c in REASON_POS)
        nn, nposi = sum(neg.values()), sum(pos.values())

        def lift(cnt, n_here, tot, s_all):
            return round((cnt / n_here) / (tot / s_all), 1) if n_here and tot else None

        people = {
            "marks_with_reason_100m": int(len(m)),
            "complaints": [{"reason": REASON_CS[c], "mentions": n, "times_city_share": lift(n, nn, tot_neg[c], sn)}
                           for c, n in neg.most_common(5) if n >= 2],
            "praise": [{"reason": REASON_POS[c], "mentions": n, "times_city_share": lift(n, nposi, tot_pos[c], sp)}
                       for c, n in pos.most_common(3) if n >= 2],
            "examples_negative": m[m.polarity == "negative"].gist.dropna().value_counts().index[:4].tolist(),
            "examples_positive": m[m.polarity == "positive"].gist.dropna().value_counts().index[:3].tolist(),
            "suggestions": m[m.polarity == "suggestion"].gist.dropna().value_counts().index[:2].tolist(),
        }
        around = P[P.intersects(line.buffer(NEAR_M))]
        places = {}
        for cat, h in around.groupby("cat"):
            names = [x for x in h.name.dropna().unique().tolist() if x][:4]
            places[cat] = {"count": int(len(h)), **({"named": names} if names else {})}
        cl = closures[closures.intersects(line.buffer(15))]
        L = float(g["len"].sum())
        sw = _wavg(g.sidewalk_mean_state, g["len"])
        sheet = {
            "street": g.name.iloc[0], "length_m": int(round(L, -1)),
            # (no lane count: OpenStreetMap often counts parking strips as lanes)
            "road": {"type": g.highway.mode().iloc[0], "administrator": g.admin.dropna().mode().iloc[0] if g.admin.notna().any() else None,
                     "speed_limit_kmh": int(g.speed.max()) if g.speed.notna().any() else None},
            "scores_0_100": {k: int(round(agg[sid][k])) for k in SCORE_KEYS if agg[sid][k] is not None},
            "scores_city_percentile": {k: int(round(100 * pct.at[sid, k])) for k in SCORE_KEYS if pd.notna(pct.at[sid, k])},
            "traffic": {"cars_per_weekday_max": int(round(g.cars.max(), -2)) if g.cars.notna().any() else None,
                        "heavy_share_pct": round(float(g.heavy.max()), 1) if g.heavy.notna().any() else None,
                        "noise_db_day_25m_max": int(g.noise.max()) if g.noise.notna().any() else None},
            "surroundings": {"greenery_within_50m_pct": int(round(_wavg(g.green, g["len"]) or 0)),
                             "city_greenery_pct": city.get("green_share_50m"),
                             # trees as crown cover (canopy height map): the tree count of OpenStreetMap misses most
                             "tree_crowns_within_15m_pct": int(round(_wavg(g.canopy, g["len"]) or 0)),
                             "city_tree_crowns_15m_pct": city.get("canopy_15m"),
                             "summer_afternoon_shade_within_15m_pct": int(round(_wavg(g.shade_pm, g["len"]) or 0)),
                             "city_summer_afternoon_shade_pct": city.get("shade_pm_15m"),
                             "sky_view_0_1": round(_wavg(g.sky, g["len"]), 2) if g.sky.notna().any() else None,
                             "lamps_per_100m": round(_wavg(g.lamps, g["len"]) or 0, 1),
                             "city_lamps_per_100m": city.get("lamps_per_100m"),
                             "sidewalks": None if sw is None else ("dobré" if sw < 0.75 else "průměrné" if sw < 1.5 else "zhoršené" if sw < 2.25 else "špatné")},
            "places_within_200m": places,
            "accidents_2023_2026_within_25m": int(g.acc_25m.fillna(0).sum()),
            "pedestrian_accidents": int(g.acc_pedestrian_25m.fillna(0).sum()),
            "closures_today": [{"place": r.misto, "type": r.typ, "until": r.until} for r in cl.itertuples()][:3],
            "people": people,
        }
        out[str(int(sid))] = sheet
    SHEETS.write_text(json.dumps(out, ensure_ascii=False))
    return out


# ---------- writing ----------
SYSTEM = """You write short street profiles for Olomouc city planners in deoRoadAnt, a map tool. Czech, plain and concrete, the way a colleague who checked the data would jot it down.

The reader is a city planner who knows Olomouc street by street: never describe the street, where it is or what kind of street it is. Write only what raises or lowers its scores, and why.

From one street's fact sheet (JSON) write:
- summary: what sets this street's scores apart, one or two sentences, at most 22 words. Lead with the cause the planner could not guess, not with what most streets share (light traffic and quiet are normal for a side street; mention them only when a score rests on them).
- strengths and weaknesses: one point for each clear cause in the sheet, most telling first. Most streets have one or two per side; add a third only when it weighs as much as the first. An empty list is fine. Each point at most 12 words, names one concrete cause and what it does, and adds to the summary rather than repeating its figure. Tag each with the scores it explains: pohoda (overall feeling), bezpeci_den, bezpeci_noc (feeling safe by day / at night), teplo (comfort in summer heat, called "chládek"), klid (calm from traffic, built on road noise).

Write like a person, not a template:
- No fixed sentence shape. Do not build summaries as "A a B drží X, ale C a D ubírají Y". Use a contrast only when the street has a strong plus and a strong minus, and then once.
- No lists of three and no pairs added for rhythm ("pohodu i chládek", "ve dne i v noci", "studenti, obchody a restaurace"). Name the one or two causes that matter; a third only when the sheet gives three distinct ones of similar weight.
- Say what happens instead of using stock verbs: avoid "drží", "ubírají", "srážejí", "táhnou dolů" ("V noci je tu tma, 0,1 lampy na 100 m proti 9,8 ve městě."; "Lidé tu častěji než jinde píšou o rychlých autech."). These two show different shapes; do not copy them.
- Vary how sentences and points begin; do not start most points with the same word.
- No intensifiers (výrazně, velmi, hodně) unless a number backs them. No marketing words, no dashes as punctuation, no "ne X, ale Y".
- Natural Czech word order: a contrast opens its clause with "ale" (", ale přechody jsou nepřehledné"), never "přechody ale jsou". Read each sentence once more for grammar before you finish.
- Write every number in digits ("12 obchodů", not "dvanáct"), so it can be checked against the sheet. Points end without a full stop.

How to read the sheet:
- scores_0_100: higher is better; scores_city_percentile says where the street ranks among the city's streets (90 = better than 90 %). A high score needs strengths that explain it; a low score weaknesses. Do not call a street bad at something it ranks well in.
- people: what people wrote in the city's perception surveys within 100 m, sorted into reasons. times_city_share compares the reason's share here with the city as a whole: about 1 is the usual background found everywhere, 1.5 or more is distinctive. Mention a complaint only if it is distinctive or very frequent; never present the city's usual background as this street's problem. Praise and examples tell what people like.
- places_within_200m: faculties (fakulta), dorms (koleje), schools, parks, the station (nádraží), shops (obchod), restaurants, bars, sights (památka), sport. Use them to explain who uses the street and why it feels as it does (students, families, nightlife, a park nearby), when it fits the scores.
- traffic: cars per weekday on the busiest part, truck share, day road noise in dB 25 m from the road (55 dB and less is quiet, 65 dB and more loud). The panel above shows the cars of the segment the planner clicked, so a number of cars always says it is the busiest part ("až 7 800 aut na nejrušnějším úseku"). Lamps and greenery are compared with the city average in the sheet.
- trees: tree_crowns_within_15m_pct is the share of the street and its pavements under tree crowns at least 3 m tall (from a canopy height map); there is no count of trees, so describe trees by their crowns ("koruny stromů kryjí 30 % ulice"), never as a number of trees, and never say a street has no trees when its crowns cover more than a few percent.
- summer_afternoon_shade_within_15m_pct: the share of the ground within 15 m that is in shade from buildings and trees between 14:00 and 18:00 on a July day, a computed estimate; compare it with the city value. It explains comfort in summer heat (teplo) far better than greenery alone.
- sky_view_0_1: how much sky is seen from the street, 1 open, below 0,5 enclosed by buildings or trees. An open street with little shade heats up by day.
- accidents are police records 2023 to 2026 within 25 m; mention only if notable (several, or pedestrians).
- General knowledge is fine for why something matters (a faculty brings students on foot), never as a fact about this street that the sheet does not give.
- Numbers: only ones that appear in the sheet, written the same way (thousands with a space). No other numbers. Not every point needs one.
- Never mention ethnicity, nationality or religion; describe what people do. Write "lidé bez domova", never slurs.
- Name the street only if needed; the reader already sees it."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "object", "properties": {
            "text": {"type": "string"}, "scores": {"type": "array", "items": {"type": "string", "enum": SCORE_KEYS}}},
            "required": ["text", "scores"], "additionalProperties": False}},
        "weaknesses": {"type": "array", "items": {"type": "object", "properties": {
            "text": {"type": "string"}, "scores": {"type": "array", "items": {"type": "string", "enum": SCORE_KEYS}}},
            "required": ["text", "scores"], "additionalProperties": False}},
    },
    "required": ["summary", "strengths", "weaknesses"],
    "additionalProperties": False,
}


def _key(sid: str, sheet: dict) -> str:
    return "s" + hashlib.sha1(("v1|" + SYSTEM + json.dumps(sheet, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()[:20] + "_" + sid


def cut_by_check(raw: dict, sh: dict) -> set[str]:
    """Streets whose profile lost a point or its summary to the number check (their sheet moved on)."""
    checked, _ = verify(raw, sh)
    n = lambda d: len(d.get("strengths", [])) + len(d.get("weaknesses", [])) + bool(d.get("summary"))  # noqa: E731
    return {sid for sid, d in checked.items() if n(d) < n(raw[sid])}


def submit(only: set[str] | None = None) -> str:
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    sh = json.loads(SHEETS.read_text())
    if only is not None:
        sh = {sid: s for sid, s in sh.items() if sid in only}
    done = json.loads(OUT.read_text()) if OUT.exists() else {}
    if _budget_left() < 20:
        raise RuntimeError("AI budget nearly spent")
    reqs = [Request(custom_id=_key(sid, s)[:64], params=MessageCreateParamsNonStreaming(
        model=MODEL, max_tokens=8000,
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": json.dumps(s, ensure_ascii=False)}],
        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
    )) for sid, s in sh.items() if _key(sid, s) not in done.get("_keys", {})]
    b = _client().messages.batches.create(requests=reqs)
    BATCH.write_text(json.dumps({"id": b.id, "requests": len(reqs)}))
    print(f"submitted {len(reqs)} street profiles as {b.id}")
    return b.id


NUM = re.compile(r"\d+(?:[ \u00a0]\d{3})*(?:,\d+)?")  # a thousands space may be a no-break space


def _numbers(obj) -> set[str]:
    """Every number in the sheet as it may be written: 12000 -> "12000", "12 000"; 3.5 -> "3,5"."""
    out: set[str] = set()

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                # units live in the field names: "lamps_per_100m", "accidents_2023_2026_within_25m"
                for part in str(k).split("_"):
                    out.update(NUM.findall(part))
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, bool):
            return
        elif isinstance(x, (int, float)):
            v = float(x)
            for s in {f"{v:g}", f"{int(round(v))}" if abs(v - round(v)) < 1e-9 else f"{v:.1f}"}:
                s = s.replace(".", ",")
                out.add(s)
                if "," not in s and len(s) > 3:
                    out.add(f"{int(s):,}".replace(",", " "))
        elif isinstance(x, str):
            out.update(n.replace(" ", " ") for n in NUM.findall(x))

    walk(obj)
    return out


# the model's two recurring slips in 1 111 profiles: "žádné nákladní auty" and "s … málo auty"
_SLIPS = [
    (re.compile(r"\b([Ss]koro |[Tt]éměř |)žádné nákladní auty\b"), r"\1žádná nákladní auta"),
    (re.compile(r"\bmálo auty\b"), "malým provozem"),
    # "s málo lampami" is spoken Czech: written, the amount takes a noun
    (re.compile(r"\b(se?) málo lampami\b"), r"\1 malým počtem lamp"),
    (re.compile(r"\b(se?) méně lampami\b"), r"\1 menším počtem lamp"),
    (re.compile(r"\b(se?) málo zelení\b"), r"\1 malým podílem zeleně"),
    (re.compile(r"\b(se?) méně zelení\b"), r"\1 menším podílem zeleně"),
    (re.compile(r"\b(se?) hodně zelení\b"), r"\1 velkým podílem zeleně"),
    (re.compile(r"\b(se?) málo lidmi\b"), r"\1 malým počtem lidí"),
]


def _czech(text: str) -> str:
    """A decimal point the model wrote the English way ("9.8") becomes the Czech comma; known slips go."""
    text = re.sub(r"(?<=\d)\.(?=\d)", ",", text)
    for pat, rep in _SLIPS:
        text = pat.sub(rep, text)
    return text


def _round_cars(m: re.Match) -> str:
    v = int(re.sub(r"\D", "", m.group(1)))
    step = 10 ** max(0, len(str(v)) - 2)
    r = int(v / step + 0.5) * step
    return f"{r:,}".replace(",", "\u00a0") + " " + m.group(2)


# after the number check: the wording the app uses elsewhere, so the panel's header and its profile agree
def _ale_first(m: re.Match) -> str:
    """", přechody ale ubírají klid" reads as ", ale přechody ubírají klid": "ale" opens the clause. A comma
    that only lists ("Méně lamp, málo zeleně a nehody ale ubírají") stays: its clause is too short to be one."""
    clause = re.split(r"[.,;:!?]", m.string[: m.start()])[-1].split()
    return f", ale {m.group(1)}" if len(clause) >= 3 else m.group(0)


def _busiest(fmt: str):
    """Add "na nejrušnějším úseku" to a count of cars, unless the sentence says it already."""
    return lambda m: m.group(0) if "nejrušněj" in m.string else m.expand(fmt)


_DISPLAY = [
    # cars to two significant digits, as the panel's own figure ("18 000", not "17 700")
    (re.compile(r"\b(\d{1,3}(?:[ \u00a0]\d{3})+) (aut|auty)\b"), _round_cars),
    # the traffic model counts a working day
    (re.compile(r"\b(aut|auty) denně\b"), r"\1 za pracovní den"),
    # "až" quotes the street's busiest part; the panel's figure is the segment clicked: say which, once
    (re.compile(r"\b([Aa]ž (?:kolem )?\d{1,3}(?:[ \u00a0]\d{3})+ aut za pracovní den)(?! na)"), _busiest(r"\1 na nejrušnějším úseku")),
    # any count of cars is the street's busiest part (the panel's figure is the segment clicked)
    (re.compile(r"(?<![Aa]ž )(?<![Aa]ž\u00a0)\b(\d{1,3}(?:[ \u00a0]\d{3})+) aut za pracovní den\b(?! na)"), _busiest(r"až \1 aut za pracovní den na nejrušnějším úseku")),
    (re.compile(r"(?<![Aa]ž )(?<![Aa]ž\u00a0)\b(\d{1,3}(?:[ \u00a0]\d{3})+) aut\b(?! za| na)"), _busiest(r"až \1 aut na nejrušnějším úseku")),
    (re.compile(r"\b([Aa]ž (?:kolem )?\d{1,3}(?:[ \u00a0]\d{3})+ aut)\b(?! za| na)"), _busiest(r"\1 na nejrušnějším úseku")),
    # the text already said "up to": "Jen až 1 000 aut" is "Jen 1 000 aut"
    (re.compile(r"\b([Jj]en|[Dd]o|[Nn]ejvýš|[Nn]anejvýš|[Nn]ejvýše|[Kk]olem)[ \u00a0]až[ \u00a0](?=\d)"), r"\1 "),
    (re.compile(r", ((?:[\w%\u00a0]+ ){1,5}?)ale (?=\w)"), _ale_first),
    (re.compile(r"\ba z toho\b"), "z toho"),
    (re.compile(r"(?<![,:]) z toho\b"), ", z toho"),
    # "lidé zmiňují lidi bez domova" says people twice; the list after it stays in the accusative
    (re.compile(r"\bzmiňují lidi bez domova\b"), "zmiňují přítomnost lidí bez domova"),
    (re.compile(r"\b([Ll]idé bez domova) (zmiňováni|zmiňovaní)\b"), r"\1 jsou \2"),
    # a comparative with nothing to compare against
    (re.compile(r"\bRušnější\b(?![^.]*\bnež\b)"), "Rušná"),
    (re.compile(r"\brušnější\b(?![^.]*\bnež\b)"), "rušná"),
    (re.compile(r"\b(\d+,\d+) lamp\b"), r"\1 lampy"),
    (re.compile(r"\bvýrazně často\b"), "velmi často"),
    (re.compile(r"\bnež ve městě\b"), "než jinde ve městě"),
    # the police records start in 2023 and run into 2026
    (re.compile(r"\bZa tři roky\b"), "Od roku 2023"),
    (re.compile(r"\bza tři roky\b"), "od roku 2023"),
    (re.compile(r"\b(\d+) (nehod\w*) v okolí\b(?! od| za)"), r"\1 \2 v okolí od roku 2023"),
]


def _display(text: str) -> str:
    for pat, rep in _DISPLAY:
        text = pat.sub(rep, text)
    # a count of accidents always says since when (the police records start in 2023)
    if "2023" not in text:
        text = re.sub(r"\b(\d+ nehod\w*)\b", r"\1 od roku 2023", text, count=1)
    return text


def _ok(text: str, allowed: set[str]) -> bool:
    def known(n: str) -> bool:
        n = n.replace(" ", " ")
        # "5,0" is the sheet's 5 written with its decimal
        return n in allowed or (n.endswith(",0") and n[:-2] in allowed)
    return all(known(n) for n in NUM.findall(text))


# where each number in a sheet comes from, for the panel's numbered sources (the web holds the wording)
_SOURCE_OF = [
    (("traffic", "cars_per_weekday_max"), "traffic"), (("traffic", "heavy_share_pct"), "traffic"),
    (("traffic", "noise_db_day_25m_max"), "noise"),
    (("accidents_2023_2026_within_25m",), "accidents"), (("pedestrian_accidents",), "accidents"),
    (("surroundings", "tree_crowns_within_15m_pct"), "canopy"), (("surroundings", "city_tree_crowns_15m_pct"), "canopy"),
    (("surroundings", "summer_afternoon_shade_within_15m_pct"), "shade"), (("surroundings", "city_summer_afternoon_shade_pct"), "shade"),
    (("surroundings", "sky_view_0_1"), "shade"),
    (("surroundings", "lamps_per_100m"), "lamps"), (("surroundings", "city_lamps_per_100m"), "lamps"),
    (("surroundings", "greenery_within_50m_pct"), "green"), (("surroundings", "city_greenery_pct"), "green"),
    (("people",), "people"), (("places_within_200m",), "places"), (("closures_today",), "closures"),
    (("scores_0_100",), "scores"), (("scores_city_percentile",), "scores"),
    (("road", "speed_limit_kmh"), "road"), (("length_m",), "road"),
]


def _number_sources(sheet: dict) -> dict[str, list[str]]:
    """Each number of the sheet, as it may be written, to the sources it can come from, in sheet order."""
    out: dict[str, list[str]] = {}

    def add(n: str, src: str) -> None:
        if src not in out.setdefault(n, []):
            out[n].append(src)

    for path, src in _SOURCE_OF:
        node = sheet
        for k in path:
            node = node.get(k) if isinstance(node, dict) else None
        if node is None:
            continue
        unit = {str(p) for p in path}
        nums = set(_numbers(node)) | set(_numbers({k: None for k in unit}))
        if src == "traffic" and isinstance(node, (int, float)) and node >= 1000:
            v = int(node)
            step = 10 ** max(0, len(str(v)) - 2)
            nums.add(f"{int(v / step + 0.5) * step:,}".replace(",", " "))
        for n in nums:
            n = n.replace("\u00a0", " ")
            add(n, src)
            if "," not in n:
                add(f"{n},0", src)  # "26,0 %": the sheet's 26.0 written with its decimal
    add("2023", "accidents")
    # the sheet's fixed reach, written into the text: "0,1 lampy na 100 m", "do 200 m žádná místa"
    add("100", "lamps")
    add("200", "places")
    return out


# words that say which source a number belongs to when two sources share it ("zeleň jen 2 %" is not the
# 2 % of lorries); Czech puts the unit after the number, so the words after it count first
_SOURCE_WORDS = {
    "traffic": ("aut", "náklad", "kamion", "provoz", "vozid"),
    "noise": ("db", "hluk"),
    "accidents": ("nehod", "chodc", "srážk"),
    "canopy": ("korun", "strom"),
    "shade": ("stín", "nebe", "slun"),
    "lamps": ("lamp", "osvětl", "světl"),
    "green": ("zeleň", "zelen", "park"),
    "people": ("lidé", "lidí", "píš", "zmiň", "značk", "pocit"),
    "places": ("obchod", "škol", "zastáv", "hospod", "kavár", "restaur", "míst"),
    "closures": ("uzavír", "uzavř"),
    "scores": ("skór", "percentil", "bod"),
    "road": ("km/h", "rychlost"),
}


def _pick_source(text: str, start: int, end: int, cands: list[str]) -> str:
    if len(cands) == 1:
        return cands[0]
    after, before = text[end : end + 40].lower(), text[max(0, start - 40) : start].lower()

    def dist(src: str) -> float:
        words = _SOURCE_WORDS.get(src, ())
        hits = [after.find(w) for w in words if w in after]
        if hits:
            return min(hits)
        hits = [len(before) - before.rfind(w) for w in words if w in before]
        return 100 + min(hits) if hits else 1000

    return min(cands, key=lambda c: (dist(c), cands.index(c)))


# a reach or a period, not a figure: "na 100 m", "do 200 m", "od roku 2023" (the panel shows no pill there)
_REACH = re.compile(r"(?:\bdo|\bod|\bna|okolí)[ \u00a0]$", re.I)


def is_reach(text: str, start: int, end: int) -> bool:
    n = text[start:end]
    return bool(
        (_REACH.search(text[max(0, start - 6) : start]) and re.match(r"[ \u00a0]m(?!\w)", text[end:]))
        or (re.fullmatch(r"20[0-3]\d", n) and not re.match(r"[ \u00a0]aut", text[end:]))
    )


def number_sources(texts: list[str], srcs: dict[str, list[str]]) -> dict[str, str]:
    """The source of each figure the texts show, read from the words around its first appearance."""
    out: dict[str, str] = {}
    for t in texts:
        for m in NUM.finditer(t):
            n = m.group(0).replace("\u00a0", " ")
            if is_reach(t, m.start(), m.end()):
                continue
            if n in srcs and n not in out:
                out[n] = _pick_source(t, m.start(), m.end(), srcs[n])
    return out


def _no_stop(t: str) -> str:
    """A point reads as a phrase: no closing full stop, except one that ends a date ("do 30. 11.")."""
    return t if re.search(r"\d{1,2}\.[ \u00a0]?\d{1,2}\.$", t) else re.sub(r"\.$", "", t)


def verify(raw: dict, sh: dict) -> tuple[dict, int]:
    """Keep only the points whose every number is in the street's sheet."""
    out, dropped = {}, 0
    for sid, d in raw.items():
        if sid not in sh:
            continue
        d = {**d, "summary": _czech(d.get("summary", ""))}
        allowed = _numbers(sh[sid])
        for side in ("strengths", "weaknesses"):
            # bullet points read as phrases: no closing full stop (one closing a date, "do 30. 11.", stays)
            pts = [{**p, "text": _no_stop(_czech(p["text"]).strip())} for p in d.get(side, [])]
            keep = [{**p, "text": _display(p["text"])} for p in pts if _ok(p["text"], allowed)]
            dropped += len(pts) - len(keep)
            d[side] = keep
        if not _ok(d["summary"], allowed):
            d["summary"] = ""
            dropped += 1
        d["summary"] = _display(d["summary"])
        # the source of each figure, sentence by sentence ("hluk 47 dB" and "stín 47 %" can share a profile),
        # so the panel can number them like its other sources
        srcs = _number_sources(sh[sid])
        d["nums"] = number_sources([d["summary"]], srcs)
        for side in ("strengths", "weaknesses"):
            d[side] = [{**p, "nums": number_sources([p["text"]], srcs)} for p in d[side]]
        out[sid] = d
    return out, dropped


def collect(wait: bool = True) -> dict:
    client = _client()
    bid = json.loads(BATCH.read_text())["id"]
    while True:
        b = client.messages.batches.retrieve(bid)
        if b.processing_status == "ended":
            break
        if not wait:
            print(b.processing_status, b.request_counts)
            return {}
        print(f"  {b.request_counts.processing} processing, {b.request_counts.succeeded} done", flush=True)
        time.sleep(60)
    sh = json.loads(SHEETS.read_text())
    by_key = {_key(sid, s)[:64]: sid for sid, s in sh.items()}
    out = json.loads(OUT.read_text()) if OUT.exists() else {}
    keys = out.setdefault("_keys", {})
    spend = json.loads(SPEND.read_text()) if SPEND.exists() else {"usd": 0.0, "calls": 0, "streets": 0}
    raw = json.loads(RAW_OUT.read_text()) if RAW_OUT.exists() else {}
    for r in client.messages.batches.results(bid):
        sid = by_key.get(r.custom_id)
        if sid is None or r.result.type != "succeeded":
            continue
        msg = r.result.message
        u = msg.usage
        spend["usd"] = round(spend["usd"] + 0.5 * (u.input_tokens * PRICE_IN + (u.cache_read_input_tokens or 0) * PRICE_IN * 0.1
                                                   + (u.cache_creation_input_tokens or 0) * PRICE_IN * 1.25
                                                   + u.output_tokens * PRICE_OUT), 5)
        spend["calls"] += 1
        if msg.stop_reason != "end_turn":
            continue
        raw[sid] = json.loads(next(x.text for x in msg.content if x.type == "text"))
        keys[_key(sid, sh[sid])] = sid
        spend["streets"] += 1
    RAW_OUT.write_text(json.dumps(raw, ensure_ascii=False))
    SPEND.write_text(json.dumps(spend))
    checked, dropped = verify(raw, sh)
    out.update(checked)
    OUT.write_text(json.dumps(out, ensure_ascii=False))
    print(f"profiles {len(out) - 1}, points dropped for an unchecked number: {dropped}, spent ${spend['usd']:.2f}")
    return out


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "sheets"
    if step == "sheets":
        s = sheets()
        print(len(s), "fact sheets")
    elif step == "submit":
        # --dropped: only the profiles the number check cut after their sheet changed (a model update)
        only = cut_by_check(json.loads(RAW_OUT.read_text()), json.loads(SHEETS.read_text())) if "--dropped" in sys.argv else None
        submit(only)
    elif step == "collect":
        collect()
    elif step == "verify":
        # the number check again over the stored answers, no API call
        sh = json.loads(SHEETS.read_text())
        out = json.loads(OUT.read_text()) if OUT.exists() else {"_keys": {}}
        checked, dropped = verify(json.loads(RAW_OUT.read_text()), sh)
        out.update(checked)
        OUT.write_text(json.dumps(out, ensure_ascii=False))
        print(f"profiles {len(checked)}, points dropped for an unchecked number: {dropped}")

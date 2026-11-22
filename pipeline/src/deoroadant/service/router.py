"""Fixed workflows for the planner's questions. Each one reads the question with plain rules, computes the
answer from the data and models, and words it from a template, so it costs nothing and every number in it is
checked by construction. Only a question no workflow claims goes to the language model (see llm.py)."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from .data import SCORE_KEYS, Data, Street
from .perception import Perception
from .text import Answer, date_cs, date_short, estimate, fmt0, fmt1, fold, half_up, plural, points

SCORE_NOM = {"pohoda": "pohoda", "bezpeci_den": "bezpečí ve dne", "bezpeci_noc": "bezpečí v noci",
             "teplo": "chládek", "klid": "klid od dopravy"}
SCORE_ACC = {"pohoda": "pohodu", "bezpeci_den": "bezpečí ve dne", "bezpeci_noc": "bezpečí v noci",
             "teplo": "chládek", "klid": "klid od dopravy"}
SRC_PERCEPTION = "model vnímání ulic (pocitové mapy Olomouce, 2015 až 2025)"
SRC_TRAFFIC = "model dopravy (sčítání ŘSD 2025, čidla CITIQ a Telraam)"
SRC_CENSUS = "celostátní sčítání dopravy ŘSD 2025"
SRC_CLOSURES = "dopravní uzavírky města Olomouce"
CLOSURE_TYPE = {"uplna": "úplná uzavírka", "castecna": "částečná uzavírka", "dopravni-omezeni": "omezení provozu"}


# "na měsíc", "na 2 týdny", "od 1. 12. do 15. 12.": a closure's length, which the one-day simulation ignores
_DURATION = re.compile(r"\bna (\d+ ?)?(dn|den|dny|tyd|mesic|rok|pul roku|pol roku)|\b(od|do) \d{1,2}\. ?\d{1,2}\.")


@dataclass
class Ctx:
    text: str  # original
    t: str  # folded
    edge_id: int | None  # selected segment in the UI
    score: str  # perception layer shown on the map
    streets: list[Street]  # streets named in the question
    selected: Street | None


def _closure_short(x: dict, since: bool = False) -> str:
    out = CLOSURE_TYPE.get(x["typ"] or "", "uzavírka")
    if since and x.get("od"):
        out += f" od {date_short(x['od'])}"
    if x.get("do"):
        out += f" do {date_short(x['do'])}"
    return out


def _sentence(s: str) -> str:
    s = s.rstrip()
    return s + (" " if s.endswith(".") else ". ")


def _any(t: str, pat: str) -> bool:
    return re.search(pat, t) is not None


def score_from_text(t: str, default: str) -> str:
    if _any(t, r"noc|\btm[aeyu]\b|setm|vecer|potm"):
        return "bezpeci_noc"
    if _any(t, r"bezpec|nebezpec|strach|bat se|boji"):
        return "bezpeci_den"
    if _any(t, r"horko|horku|tepl|\blet[oe]\b|vedr|prehriv|chlad|stin"):
        return "teplo"
    if _any(t, r"hluk|hluc|klid|ruch|rusn|ruseni|hlucn"):
        return "klid"
    if _any(t, r"pohod|prijemn|celkov|dojem|libi"):
        return "pohoda"
    return default


class Router:
    def __init__(self, data: Data, perception: Perception) -> None:
        self.d = data
        self.p = perception
        self.workflows = [
            ("pomoc", self.help_),
            ("uzavirka", self.closure_cmd),
            ("pruh", self.lane_cmd),
            ("uzavirky_dnes", self.closures_list),
            ("doporuceni", self.recommend),
            ("co_kdyby", self.whatif),
            ("porovnani", self.compare),
            ("poradi", self.ranking),
            ("proc", self.explain),
            ("doprava", self.traffic),
            ("spravce", self.administrator),
            ("ukaz", self.show),
            ("ulice", self.street_only),
        ]

    # ---------- entry ----------
    def route(self, text: str, edge_id: int | None, score: str) -> Answer | None:
        t = fold(text).strip()
        selected = self.d.street_for_edge(edge_id)
        ctx = Ctx(text, t, edge_id, score if score in SCORE_KEYS else "pohoda", self.d.find_streets(text, edge_id),
                  selected)
        for name, wf in self.workflows:
            a = wf(ctx)
            if a is not None:
                a.intent = name
                return a
        return None

    def _target(self, c: Ctx) -> Street | None:
        """The street the question is about: named in it, else the one selected on the map."""
        return c.streets[0] if c.streets else c.selected

    def _edge_in(self, s: Street, c: Ctx) -> int:
        return c.edge_id if c.edge_id in s.edges else s.rep

    def _need_street(self, what: str) -> Answer:
        return Answer().say(f"Napište, o které ulici mluvíte, nebo ji vyberte na mapě. Pak {what}.")

    # ---------- help ----------
    def help_(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"^(ahoj|dobry den|cau|zdravim|nazdar)\b|co umis|napoved|pomoc\b|jak (to )?funguje|"
                         r"co se (te |vas )?(muzu|mohu|da) (zeptat|ptat)|co (vsechno )?(dokazes|zvladnes)"):
            return None
        a = Answer()
        a.say("Umím tohle, stačí napsat vlastními slovy: uzavřít ulici (Zavři Pražskou), zúžit ji na jeden "
              "pruh, vyzkoušet úpravu ulice (Co by udělalo víc zeleně na Dobrovského?), vysvětlit, proč je ulice "
              "příjemná nebo ne, říct, kolik po ní jezdí aut a kdo ji spravuje, porovnat dvě ulice, seřadit ulice "
              "(Které ulice jsou nejhlučnější?) a vypsat dnešní uzavírky.")
        return a

    # ---------- closures as a scenario ----------
    # (the dates go with the draft so two closures of one street stay apart; the simulation itself is one weekday)
    def _dates(self, t: str) -> tuple[dt.date, dt.date]:
        today = dt.date.today()
        start = today + dt.timedelta(days=1)
        m = re.search(r"od (\d{1,2})\.\s?(\d{1,2})\.?(\s?(\d{4}))?", t)
        if m:
            start = dt.date(int(m.group(4) or today.year), int(m.group(2)), int(m.group(1)))
        m = re.search(r"do (\d{1,2})\.\s?(\d{1,2})\.?(\s?(\d{4}))?", t)
        if m:
            return start, dt.date(int(m.group(4) or today.year), int(m.group(2)), int(m.group(1)))
        days = 30
        if m := re.search(r"na (\d+)\s*(dn|den|dny)", t):
            days = int(m.group(1))
        elif m := re.search(r"na (\d+)\s*tydn", t):
            days = 7 * int(m.group(1))
        elif m := re.search(r"na (\d+)\s*mesic", t):
            days = 30 * int(m.group(1))
        elif re.search(r"na (jeden )?tyden", t):
            days = 7
        elif re.search(r"na (jeden )?den\b|na dnes|zitra", t):
            days = 1
        elif re.search(r"na (pul|pol) roku", t):
            days = 182
        elif re.search(r"na rok", t):
            days = 365
        return start, start + dt.timedelta(days=days)

    def _draft(self, s: Street, kind: str, c: Ctx) -> Answer:
        start, end = self._dates(c.t)
        e = self.d.edges[s.rep]
        a = Answer(draft={"kind": kind, "name": s.name, "ref": e.get("ref"), "ids": s.edges,
                          "from": start.isoformat(), "to": end.isoformat()}, highlight=[])
        if s.aadt_max > 0:
            a.say(f"{s.name} má na nejrušnějším úseku podle modelu ").num(f"{estimate(s.aadt_max)} aut", SRC_TRAFFIC)
            a.say(" za pracovní den" + (f" a spravuje ji {e['administrator']}. " if e.get("administrator") else ". "))
        elif e.get("administrator"):
            a.say(f"{s.name} spravuje {e['administrator']}. ")
        on = [x for x in self.d.closures_on(s) if x["typ"] or x["do"]]
        if on:
            a.say(_sentence("Už teď tu platí " + ", ".join(_closure_short(x) for x in on[:2])))
        if _DURATION.search(c.t):
            # the draft keeps the dates, but the simulation is one ordinary weekday: say so rather than imply more
            a.say("Na délce uzavírky výsledek nezáleží, simulace počítá jeden běžný pracovní den se zavřenou ulicí. ")
        return a

    def closure_cmd(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"\b(u?zavri|u?zavrit|u?zavreme|u?zavrete|u?zavru|u?zavrou|u?zavre|uzavreni\w*|zavreni\w*|"
                         r"zablokuj\w*|zakaz vjezd\w*|neprujezdn\w*)\b"):
            return None
        s = c.streets[0] if c.streets else (c.selected if _any(c.t, r"\b(ji|tu|tuhle|tuto|ulici|ten usek)\b") or
                                            len(c.t.split()) <= 3 else None)
        if s is None:
            return self._need_street("připravím návrh uzavírky")
        return self._draft(s, "uzavirka", c)

    def lane_cmd(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"\bzuz\w*|jeden pruh|1 pruh|jednoho pruhu|jednom pruhu|ubr\w* pruh|odeb\w* pruh"):
            return None
        s = self._target(c)
        if s is None:
            return self._need_street("připravím návrh zúžení")
        return self._draft(s, "pruh", c)

    def closures_list(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"uzavirk|uzavren|zavren|omezeni|objizd|stavb|opravuj|rozkop|prace na silnic"):
            return None
        today = self.d.closures_today()
        a = Answer()
        if c.streets:
            for s in c.streets:
                on = self.d.closures_on(s)
                if not on:
                    a.say(f"Na ulici {s.name} dnes podle městského přehledu žádná uzavírka neplatí. ")
                    continue
                a.say(f"{s.name}: ")
                a.say(_sentence("; ".join(_closure_short(x, since=True) + (f" ({x['popis'].rstrip('.')})" if x.get("popis") else "")
                                          for x in on[:3])))
                a.highlight += s.edges
            a.sources.append(SRC_CLOSURES)
            return a
        # restrictions (parking, a closed sidewalk) are counted apart: the road stays open
        restr = [x for x in today if x["typ"] == "dopravni-omezeni"]
        n = len(today) - len(restr)
        a.say("Dnes platí ").num(f"{n} {plural(n, 'uzavírka', 'uzavírky', 'uzavírek')}", SRC_CLOSURES)
        if restr:
            a.say(" a ").num(f"{len(restr)} omezení", SRC_CLOSURES).say(" provozu, třeba omezené stání nebo uzavřený chodník")
        a.say(". ")
        full = [x for x in today if x["typ"] == "uplna"]
        if full:
            a.say(_sentence("Úplně zavřené jsou " + "; ".join(
                x["misto"] + (f" do {date_short(x['do'])}" if x["do"] else "") for x in full[:4])))
        soon = [x for x in today if x["do"]][:3]
        if soon:
            a.say(_sentence("Nejdřív skončí " + "; ".join(f"{x['misto']} ({date_short(x['do'])})" for x in soon)))
        a.say("Celý seznam je v kartě Uzavírky a scénáře.")
        return a

    # ---------- what-if edits ----------
    LEVERS = [
        # name, trigger, scores to report
        ("lamps", r"lamp|osvetl|svetl|\bsvit", ["bezpeci_noc", "bezpeci_den", "pohoda"]),
        ("trees", r"strom|alej|stromorad", ["teplo", "pohoda"]),
        ("green", r"zelen|park\b|travnik|kvetin|zahon", ["teplo", "pohoda"]),
        ("traffic", r"(mene|ubyt|ubude|snizi|omezi|odklon|uber|polovic)\w*.{0,25}(aut|doprav|provoz|vozid)|"
                    r"(aut|doprav|provoz|vozid)\w*.{0,25}(mene|ubyt|ubude|snizi|omezi|odklon|polovic)|"
                    r"(vic|vice|pribude|zvysi)\w*.{0,15}(aut|doprav|provoz)", ["klid", "pohoda", "bezpeci_den"]),
        ("speed", r"\d+\s*km|tricitk|zon\w* 30|rychlost|zpomal", ["klid", "bezpeci_den", "pohoda"]),
        ("sidewalk", r"chodnik", ["pohoda", "bezpeci_den"]),
        ("brownfield", r"brownfield|arel|zanedban|ruin", ["pohoda", "bezpeci_noc"]),
        ("trucks", r"kamion|nakladn|tezk\w* (aut|vozid)", ["klid", "pohoda"]),
        ("calming", r"retard|zpomalovac|prah|zklidn|ostruvk|sikan", ["klid", "bezpeci_den"]),
    ]
    CHANGE = (r"zon\w* 30|tricitk|\d+ ?km|co by|kdyby|kdybych|kdybychom|pridat|pridam|pridej|pridani|\bvic\b|vice|zvys|zvets|posil|dopln|"
              r"vysad|zasad|oprav|zakaz|odstran|sniz|omez|zpomal|zmen|uprav|\bdej\b|nastav|udelej|zaved|"
              r"\bbez\b|mene|ubyt|ubude|zlepsi|vylepsi|pomohl|pomuze|vyplati|zasah|opatren|\bna \d|o \d+ ?%")

    def _num_after(self, t: str, pat: str) -> float | None:
        m = re.search(pat, t)
        return float(m.group(1).replace(",", ".")) if m else None

    def _changes(self, lever: str, t: str, eid: int | None) -> tuple[dict, list] | None:
        """Model edit for one lever plus the words describing it: [(text, number, source), ...]."""
        cur = (lambda f: self.p.value(eid, f)) if eid is not None else (lambda f: None)
        city = self.d.city
        if lever == "lamps":
            a = cur("lamps_per_100m")
            b = self._num_after(t, r"na (\d+(?:[.,]\d+)?)\s*(?:lamp|svetel)")
            if b is None:
                b = max(round(city["lamps_per_100m"], 1), round((a or 0) * 1.5, 1), (a or 0) + 3)
            return {"lamps_per_100m": b}, [("bude na 100 m ", f"{fmt1(b)} {plural(b, 'lampa', 'lampy', 'lamp', 'lampy')}",
                                            "veřejné osvětlení města"),
                                           (" místo ", fmt1(a) if a is not None else None, None)]
        if lever == "green":
            a = cur("green_share_50m")
            b = self._num_after(t, r"na (\d+)\s*%")
            dpp = self._num_after(t, r"o (\d+)\s*(?:%|procent)")
            if b is not None:
                b = b / 100
            else:
                b = min(1.0, (a or 0) + (dpp or 20) / 100)
            return {"green_share_50m": b}, [("bude zeleň pokrývat ", f"{fmt0(b * 100)} %", "OpenStreetMap"), (" okolí", None, None),
                                            (" místo ", f"{fmt0(a * 100)} %" if a is not None else None, None)]
        if lever == "trees":
            a = cur("trees_per_100m")
            b = self._num_after(t, r"na (\d+(?:[.,]\d+)?)\s*strom") or (a or 0) + 8
            return {"trees_per_100m": b}, [("bude na 100 m ", f"{fmt1(b)} {plural(b, 'strom', 'stromy', 'stromů', 'stromu')}",
                                           "stromy podél ulic, OpenStreetMap"),
                                           (" místo ", fmt1(a) if a is not None else None, None)]
        if lever == "traffic":
            pct = self._num_after(t, r"o (\d+)\s*(?:%|procent)")
            more = _any(t, r"(vic|vice|pribude|zvysi)\w*.{0,15}(aut|doprav|provoz)")
            if pct is None:
                pct = 50 if _any(t, r"polovic") else 30
            f = 1 + pct / 100 if more else 1 - pct / 100
            return {"traffic_factor": f}, [("aut " + ("přibude o " if more else "ubude o "), f"{fmt0(pct)} %", SRC_TRAFFIC)]
        if lever == "speed":
            a = cur("maxspeed_kmh")
            b = self._num_after(t, r"(\d+)\s*km") or 30
            if a is not None and a <= b:
                # already that slow: nothing to model, the answer says so
                return {}, [("už teď má povolenou rychlost ", f"{fmt0(a)} km/h", "OpenStreetMap")]
            return {"maxspeed_kmh": b}, [("bude povolená rychlost ", f"{fmt0(b)} km/h", "OpenStreetMap"),
                                         (" místo ", f"{fmt0(a)} km/h" if a is not None else None, None)]
        if lever == "sidewalk":
            a = cur("sidewalk_mean_state")
            return {"sidewalk_mean_state": 0.0}, [("budou chodníky opravené, stav ", "0 ze 3", "pasport chodníků"),
                                                  (" místo ", f"{fmt1(a)} ze 3" if a is not None else None, None)]
        if lever == "brownfield":
            return {"dist_brownfield_m": 2000.0}, [("zmizí nejbližší brownfield", None, None)]
        if lever == "trucks":
            a = cur("heavy_share")
            return {"heavy_share": 0.005}, [("skoro přestanou jezdit nákladní auta, jejich podíl bude ", "0,5 %", SRC_CENSUS),
                                            (" místo ", f"{fmt1(a * 100)} %" if a is not None else None, None)]
        if lever == "calming":
            a = cur("calming_on") or 0
            return {"calming_on": a + 1}, [("přibude prvek zklidnění dopravy", None, None)]
        return None

    def whatif(self, c: Ctx) -> Answer | None:
        levers = [(n, rep) for n, pat, rep in self.LEVERS if _any(c.t, pat)]
        if not levers or not _any(c.t, self.CHANGE):
            return None
        s = self._target(c)
        if s is None:
            return self._whatif_city(levers, c)
        eid = self._edge_in(s, c)
        changes: dict = {}
        words: list = []
        noops: list = []
        report: list[str] = []
        for n, rep in levers:
            ch, w = self._changes(n, c.t, eid)
            if not ch:
                noops.append(w)
                continue
            changes |= ch
            words.append(w)
            report += [k for k in rep if k not in report]

        def say_words(a: Answer, ws: list) -> None:
            for i, w in enumerate(ws):
                if i:
                    a.say(" a ")
                for text, num, src in w:
                    if num is None and text.startswith(" místo"):
                        continue
                    a.say(text)
                    if num is not None:
                        a.num(num, src)

        if not words:
            # every asked change is already there (a 30 zone on a street that already has 30 km/h)
            a = Answer()
            a.say(f"Ulice {s.name} ")
            say_words(a, noops)
            a.say(", takže by se tím na ní nic nezměnilo.")
            a.highlight = s.edges
            return a
        res = self.p.score([eid], changes)["edges"].get(eid)
        if not res:
            return None
        a = Answer(action={"type": "whatif", "edge_id": eid, "edits": {
            k: v for k, v in (("lamps", changes.get("lamps_per_100m")),
                              ("green", None if "green_share_50m" not in changes else changes["green_share_50m"] * 100))
            if v is not None}})
        a.say(f"Když na ulici {s.name} ")
        say_words(a, words)
        # the change itself, in tenths of a point like every other answer about perception; the panel
        # shows the new whole-point scores, and its badge is this change rounded
        a.say(", model vnímání ukazuje: ")
        deltas = [res["after"][k] - res["before"][k] for k in report[:3]]
        moved = [(k, d) for k, d in zip(report[:3], deltas) if abs(d) >= 0.05]
        still = [SCORE_NOM[k] for k, d in zip(report[:3], deltas) if abs(d) < 0.05]
        last_verb = None
        for i, (k, d) in enumerate(moved):
            if i:
                a.say(" a " if i == len(moved) - 1 else ", ")
            verb = "se zlepší" if d > 0 else "se zhorší"
            a.say(f"{SCORE_NOM[k]} {'' if verb == last_verb else verb + ' '}o ").num(points(d), SRC_PERCEPTION)
            last_verb = verb
        if still:
            # "pohoda se zlepší o 0,1 bodu, bezpečí v noci ani bezpečí ve dne se nezmění"
            if moved:
                a.say(" a " if len(still) == 1 else ", ")
            a.say((still[0] if len(still) == 1 else ", ".join(still[:-1]) + " ani " + still[-1]) + " se nezmění")
        a.say(". ")
        if noops:
            a.say(f"Ulice {s.name} ")
            say_words(a, noops)
            a.say(". ")
        if max(abs(x) for x in deltas) < 0.5:
            a.say("Změna je menší než půl bodu. Model tomuhle zásahu na této ulici dává malou váhu, víc tu podle něj "
                  "rozhoduje okolí ulice.")
        elif max(deltas) >= 3:
            a.say("To je znatelný posun, nová čísla jsou v panelu ulice.")
        a.highlight = s.edges
        return a

    CITY_WHAT = {"lamps": "osvětlení dorovnané aspoň na průměr města", "green": "o 20 procentních bodů víc zeleně",
                 "trees": "8 stromů navíc na 100 m", "traffic": "o 30 % méně aut", "speed": "nejvýš 30 km/h",
                 "sidewalk": "opravené chodníky", "brownfield": "žádné brownfieldy", "trucks": "skoro žádné kamiony",
                 "calming": "jeden prvek zklidnění na každém úseku"}

    def _apply_city(self, names: list[str]):
        import numpy as np

        city = self.d.city

        def apply(X):
            for n in names:
                if n == "lamps":
                    X["lamps_per_100m"] = np.maximum(X["lamps_per_100m"], city["lamps_per_100m"])
                elif n == "green":
                    X["green_share_50m"] = np.minimum(1, X["green_share_50m"] + 0.2)
                elif n == "trees":
                    X["trees_per_100m"] = X["trees_per_100m"] + 8
                elif n == "traffic":
                    X["log_aadt"] = np.log1p(np.expm1(X["log_aadt"]) * 0.7)
                elif n == "speed":
                    X["maxspeed_kmh"] = np.minimum(X["maxspeed_kmh"], 30)
                elif n == "sidewalk":
                    X["sidewalk_mean_state"] = 0
                elif n == "brownfield":
                    X["dist_brownfield_m"] = 2000
                elif n == "trucks":
                    X["heavy_share"] = np.minimum(X["heavy_share"], 0.005)
                elif n == "calming":
                    X["calming_on"] = X["calming_on"] + 1
            return X

        return apply

    def _whatif_city(self, levers, c: Ctx) -> Answer:
        eff = self.p.city_effect(self._apply_city([n for n, _ in levers]))
        report = []
        for _, rep in levers:
            report += [k for k in rep if k not in report]
        a = Answer()
        a.say("Nevybrali jste ulici, tak jsem zkusil " + " a ".join(self.CITY_WHAT[n] for n, _ in levers)
              + " na všech ulicích města najednou. V průměru se změní ")
        for i, k in enumerate(report[:3]):
            a.say(("" if i == 0 else ", ") + f"{SCORE_NOM[k]} o ").num(points(eff[k]) if eff[k] >= 0 else
                                                                         "−" + points(eff[k]), SRC_PERCEPTION)
        a.say(". Pro jednu ulici napište její jméno, nebo ji vyberte na mapě. Kde by zásah pomohl nejvíc, "
              "zjistíte otázkou typu: Kde by nejvíc pomohla zeleň?")
        return a

    def _rings(self, items: list[tuple[Street, str]]) -> list[dict]:
        """Rings for a ranked list of (street, value): on each street, as far as it can be from the rings
        before it and from the names the map always prints (past 350 m every spot is as good, and the
        busiest stretch wins). Two short streets that meet leave no such room: they share one ring with a
        line each, rather than two rings touching."""
        taken = list(self.d.label_points)
        marks: list[dict] = []
        spots: list[tuple[float, float]] = []

        def km(p, q):
            return (((p[0] - q[0]) * 72.2) ** 2 + ((p[1] - q[1]) * 111.2) ** 2) ** 0.5

        for st, value in items:
            cands = [i for i in st.edges if i in self.d.coords and (self.d.edges[i].get("length_m") or 0) >= 30] or [st.rep]
            home = self.d._mid(st.rep) if st.rep in self.d.coords else self.d._mid(cands[0])
            best = max(cands, key=lambda i: (min(min((km(self.d._mid(i), t) for t in taken), default=9.0), 0.35),
                                             -km(self.d._mid(i), home)))
            at = self.d._mid(best)
            near = [k for k, sp in enumerate(spots) if km(at, sp) < 0.25]
            if near:
                m = marks[near[0]]
                if "\n" in m["label"] and not m.get("_joined"):
                    m["label"] = m["label"].replace("\n", " ", 1)
                    m["_joined"] = True
                m["label"] += f"\n{st.name} {value}"
                continue
            marks.append({"edge_id": best, "label": f"{st.name}\n{value}"})
            spots.append(at)
            taken.append(at)
        for m in marks:
            m.pop("_joined", None)
        return marks

    # ---------- recommendations ----------
    def recommend(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"kde (by|nejvic|nejvice|se (to )?vyplati|ma smysl)|ktere ulice by|nejvic pomoh|vyplati|"
                         r"doporuc|navrhni|kam (by|dat|pridat|zasadit|vysadit)|nejvetsi efekt|nejvic zlepsi|"
                         r"kde (zacit|pomoct)"):
            return None
        levers = [(n, rep) for n, pat, rep in self.LEVERS if _any(c.t, pat)]
        if not levers:
            return None
        key = levers[0][1][0]
        delta = self.p.delta_all(self._apply_city([n for n, _ in levers]))[key]
        rows = []
        for st in self.d.streets.values():
            if st.length_m < 200:
                continue
            vals = [delta.get(i) for i in st.edges if i in delta.index]
            if vals:
                rows.append((sum(vals) / len(vals), st))
        rows.sort(key=lambda r: -r[0])
        top = [r for r in self._one_per_name(rows, lambda r: r[1])[:5] if r[0] > 0.05]
        a = Answer()
        what = " a ".join(self.CITY_WHAT[n] for n, _ in levers)
        if not top:
            a.say(f"Zkusil jsem {what} na všech ulicích a model vnímání nikde neukazuje znatelné zlepšení "
                  f"skóre {SCORE_NOM[key]}. Tenhle zásah podle něj na skóre skoro nepůsobí.")
            return a
        a.say(f"Když dám {what} na všechny ulice, {SCORE_NOM[key]} se podle modelu nejvíc zlepší tady: ")
        for i, (dv, st) in enumerate(top):
            a.say(("" if i == 0 else ", ") + f"{st.name} ").num("+" + points(dv), SRC_PERCEPTION)
            a.highlight += st.edges
        a.marks += self._rings([(st, f"+{points(dv)}") for dv, st in top])
        a.say(". Na mapě jsem je zvýraznil. Pro přesné číslo jedné ulice se zeptejte třeba: Co by udělalo víc zeleně na Dobrovského?")
        a.note = "Bral jsem ulice delší než 200 m, zlepšení je průměr přes jejich úseky."
        return a

    # ---------- explanations ----------
    def explain(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"\bproc\b|vysvetl|cim (to )?(je|to)|co (ji|to|tu|tam) (ovliv|zpusob|dela|stahuj|pomaha)|"
                         r"z ceho|jak to,? ze|co za tim|co ovlivnuje"):
            return None
        s = self._target(c)
        if s is None:
            return self._need_street("vysvětlím, co ji ovlivňuje")
        key = score_from_text(c.t, c.score)
        eid = self._edge_in(s, c)
        a = Answer(action={"type": "overview", "edge_id": eid, "score": key})
        a.highlight = s.edges
        return a

    # ---------- traffic numbers ----------
    def traffic(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"kolik (aut|vozidel|kamion|nakladnich|lidi|projede|jezdi)|provoz|intenzit|zatez|vytizen|"
                         r"aadt|scitani|kamion|nakladn|dopravn\w* (vytizen|zatez)|kolik.{0,20}(jezdi|projede)"):
            return None
        streets = c.streets or ([c.selected] if c.selected else [])
        if not streets:
            return self._rank_traffic(c)
        a = Answer()
        for s in streets[:3]:
            e = self.d.edges[self._edge_in(s, c)]
            tr = e["traffic"]
            a.say(f"{s.name}: podle modelu tu jezdí ")
            vol = tr.get("aadt_section") or tr["aadt_model"] or 0
            a.num(f"{estimate(vol)} aut", SRC_TRAFFIC).say(" za pracovní den" + (" v obou směrech" if tr.get("dual") else ""))
            if tr.get("census_aadt"):
                a.say(", celostátní sčítání 2025 tu naměřilo ").num(f"{fmt0(tr['census_aadt'])}",
                                                                    SRC_CENSUS + (f", úsek {tr['census_section']}"
                                                                                  if tr.get("census_section") else ""))
                a.say(" vozidel za průměrný den")
            a.say(". ")
            if tr.get("heavy_share") is not None:
                hv = vol * tr["heavy_share"] / 100
                a.say("Nákladní auta tvoří ").num(f"{fmt1(tr['heavy_share'])} %", SRC_CENSUS)
                if hv >= 20:
                    a.say(", to je zhruba ").num(f"{estimate(hv)} denně", SRC_TRAFFIC)
                a.say(". ")
            if e.get("administrator"):
                a.say(f"Spravuje ji {e['administrator']}. ")
            a.highlight += s.edges
        a.note = f"Model dopravy se od sčítání ŘSD liší typicky o {self.d.traffic_err_pct} %."
        return a

    def _rank_traffic(self, c: Ctx) -> Answer:
        # one entry per road: the motorway's three sections are one road to a planner
        top, seen = [], set()
        for s in sorted(self.d.streets.values(), key=lambda s: -s.aadt_max):
            if s.name in seen:
                continue
            seen.add(s.name)
            top.append(s)
            if len(top) == 5:
                break
        a = Answer().say("Nejvíc aut podle modelu jezdí po těchto silnicích: ")
        for i, s in enumerate(top):
            a.say(("" if i == 0 else ", ") + f"{s.name} ").num(estimate(s.aadt_max), SRC_TRAFFIC)
            a.highlight += s.edges
        a.marks += self._rings([(s, f"{estimate(s.aadt_max)} aut") for s in top])
        a.say(" aut za pracovní den na nejrušnějším úseku. Na mapě jsem je zvýraznil.")
        return a

    # ---------- administrator ----------
    def administrator(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"sprav|kdo (se )?(o (ni|ne|tu)? ?)?sta|komu patri|vlastn|\brsd\b|\bssok\b|kraj\w* silnic"):
            return None
        streets = c.streets or ([c.selected] if c.selected else [])
        a = Answer()
        if not streets:
            km: dict[str, float] = {}
            for e in self.d.edges.values():
                km[e.get("administrator") or "neurčeno"] = km.get(e.get("administrator") or "neurčeno", 0) + (
                    e.get("length_m") or 0) / 1000
            a.say("Z mapovaných ulic ve městě spravuje ")
            order = ["ŘSD", "SSOK (Olomoucký kraj)", "město Olomouc"]
            for i, k in enumerate(order):
                a.say(("" if i == 0 else ", ") + f"{k} ").num(f"{fmt0(km.get(k, 0))} km", "síť silnic ŘSD a kraje, "
                                                                                       "zimní údržba města")
            if km.get("neurčeno"):
                a.say(" a u ").num(f"{fmt0(km['neurčeno'])} km", "síť silnic ŘSD a kraje, zimní údržba města").say(
                    " správce v datech není, jde hlavně o účelové a soukromé cesty")
            a.say(".")
            return a
        for s in streets[:3]:
            by: dict[str, float] = {}
            for i in s.edges:
                k = self.d.edges[i].get("administrator") or "neurčeno"
                by[k] = by.get(k, 0) + (self.d.edges[i].get("length_m") or 0)
            if len(by) == 1:
                a.say(f"{s.name} spravuje {next(iter(by))}. ")
            else:
                parts = sorted(by.items(), key=lambda x: -x[1])
                a.say(f"{s.name} má víc správců: ")
                for j, (k, m) in enumerate(parts):
                    a.say(("" if j == 0 else ", ") + f"{k} ").num(f"{fmt1(m / 1000)} km", "síť silnic ŘSD a kraje")
                a.say(". ")
            a.highlight += s.edges
        return a

    # ---------- compare ----------
    def compare(self, c: Ctx) -> Answer | None:
        streets = c.streets if len(c.streets) >= 2 else (
            [c.selected] + c.streets if c.selected and len(c.streets) == 1 and c.selected.name != c.streets[0].name
            else [])
        if len(streets) < 2 or not _any(c.t, r"porovn|srovn|rozdil|versus|\bvs\b|\bproti\b|lepsi|horsi|nebo"):
            return None
        key = score_from_text(c.t, c.score)
        a = Answer()
        for s in streets[:3]:
            a.say(f"{s.name} má {SCORE_ACC[key]} ").num(fmt0(s.scores.get(key, 0)), SRC_PERCEPTION)
            if s.aadt_max:
                a.say(" a jezdí po ní až ").num(f"{estimate(s.aadt_max)} aut", SRC_TRAFFIC).say(" za pracovní den")
            a.say(". ")
            a.highlight += s.edges
        x, y = streets[0], streets[1]
        # the gap between the numbers as shown (39 and 32 make 7), not between the unrounded scores
        diff = half_up(x.scores.get(key, 0)) - half_up(y.scores.get(key, 0))
        if abs(diff) >= 1:
            better = x if diff > 0 else y
            a.say(f"Lépe vychází {better.name}, o ").num(points(diff), SRC_PERCEPTION).say(". ")
        else:
            a.say("V tomhle skóre jsou obě skoro stejné. ")
        a.note = "Skóre je průměr přes úseky ulice, od 0 (nejhorší) do 100 (nejlepší)."
        return a

    @staticmethod
    def _one_per_name(rows: list, street=lambda r: r) -> list:
        """A road split into stretches (the motorway's sections, a street broken by a square) is one road to a
        planner: it keeps its first row, the most extreme one once the rows are sorted."""
        seen, out = set(), []
        for r in rows:
            name = street(r).name
            if name not in seen:
                seen.add(name)
                out.append(r)
        return out

    # ---------- ranking ----------
    def ranking(self, c: Ctx) -> Answer | None:
        if not _any(c.t, r"\bnej\w+|zebric|\btop ?\d*|ktere ulice|kde je (nej|nejvic|nejmin)|seznam ulic|poradi"):
            return None
        if _any(c.t, r"aut|provoz|doprav|vytizen|rusn") and not _any(c.t, r"hluk|klid"):
            return self._rank_traffic(c)
        key = score_from_text(c.t, c.score)
        best = _any(c.t, r"nejlep|nejbezpec|nejklid|nejprijem|nejchlad|nejtich|nejhezc|nejpohod")
        n = int(self._num_after(c.t, r"top ?(\d+)") or self._num_after(c.t, r"(\d+) (?:nej|ulic)") or 5)
        n = max(3, min(n, 10))
        main_only = _any(c.t, r"hlavn|silnic|tridy|tride")
        pool = [s for s in self.d.streets.values() if key in s.scores and s.length_m >= 200 and (s.main or not main_only)]
        pool.sort(key=lambda s: s.scores[key], reverse=best)
        top = self._one_per_name(pool)[:n]
        word = {("bezpeci_noc", False): "Nejméně bezpečně se lidé v noci cítí na těchto ulicích",
                ("bezpeci_noc", True): "Nejbezpečněji se lidé v noci cítí na těchto ulicích",
                ("bezpeci_den", False): "Nejméně bezpečně se lidé ve dne cítí na těchto ulicích",
                ("bezpeci_den", True): "Nejbezpečněji se lidé ve dne cítí na těchto ulicích",
                ("teplo", False): "Nejhůř se v letním horku jde po těchto ulicích",
                ("teplo", True): "Nejpříjemněji se v horku jde po těchto ulicích",
                ("klid", False): "Doprava nejvíc obtěžuje na těchto ulicích",
                ("klid", True): "Nejklidnější od dopravy jsou tyto ulice",
                ("pohoda", False): "Nejméně příjemné jsou podle modelu tyto ulice",
                ("pohoda", True): "Nejpříjemnější jsou podle modelu tyto ulice"}[(key, best)]
        a = Answer().say(word + (" (jen hlavní silnice)" if main_only else "") + ": ")
        for i, s in enumerate(top):
            a.say(("" if i == 0 else ", ") + f"{s.name} ").num(fmt0(s.scores[key]), SRC_PERCEPTION)
            a.highlight += s.edges
        a.marks += self._rings([(s, fmt0(s.scores[key])) for s in top])
        a.say(". Čísla jsou skóre " + SCORE_NOM[key] + " od 0 do 100, na mapě jsem ulice zvýraznil.")
        a.note = "Bral jsem ulice delší než 200 m, skóre je průměr přes jejich úseky."
        return a

    # ---------- show ----------
    def show(self, c: Ctx) -> Answer | None:
        if not c.streets or not _any(c.t, r"ukaz|najdi|kde je|zobraz|prejdi|zamer|vyber|otevri"):
            return None
        s = c.streets[0]
        a = Answer(action={"type": "select", "edge_id": s.rep})
        a.say(f"Tady je {s.name}.")
        a.highlight = s.edges
        return a

    def street_only(self, c: Ctx) -> Answer | None:
        """Just a street name typed in: give its short profile and open it."""
        if len(c.streets) != 1 or len(c.t.split()) > 4:
            return None
        s = c.streets[0]
        a = Answer(action={"type": "select", "edge_id": s.rep})
        a.say(f"{s.name}: pohoda ").num(fmt0(s.scores.get("pohoda", 0)), SRC_PERCEPTION).say(", bezpečí v noci ").num(
            fmt0(s.scores.get("bezpeci_noc", 0)), SRC_PERCEPTION)
        if s.aadt_max:
            a.say(", až ").num(f"{estimate(s.aadt_max)} aut", SRC_TRAFFIC).say(" za pracovní den")
        a.say(". Otevřel jsem ji v panelu.")
        a.highlight = s.edges
        return a

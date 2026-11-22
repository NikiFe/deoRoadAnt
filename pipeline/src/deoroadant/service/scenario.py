"""Scenario impacts: runs the traffic simulation in the Rust backend and adds what a planner asks next.

- which streets get more or less traffic (aggregated from segments to streets)
- how the change in traffic shifts perception (calm from traffic, overall feeling) on those streets
- extra heavy-vehicle kilometres per road administrator, the driver of pavement wear (roughly the fourth
  power of axle load, so trucks matter and cars do not)
- a short summary worded from templates
"""

from __future__ import annotations

import re

import httpx
import numpy as np

from .data import Data
from .perception import Perception
from .text import Answer, date_short, estimate, fmt1, fold, plural

BACKEND = "http://127.0.0.1:8787"
SRC_SIM = "simulace provozu deoRoadAnt (průměrný pracovní den)"
SRC_PERC = "model vnímání ulic"
ADMIN_ORDER = ["ŘSD", "SSOK (Olomoucký kraj)", "město Olomouc", "neurčeno"]
STUB_M = 40.0
OTHER_MIN = 200.0  # cars a day: smaller opposite changes are noise next to the street's main change


def _canon(name: str) -> str:
    """Street name without spelling variants, for merging rows."""
    n = fold(name or "")
    n = re.sub(r"\bnam\.\s*", "namesti ", n)
    n = re.sub(r"\btr\.\s*", "trida ", n)
    return re.sub(r"\s+", " ", n).strip()


class SimulationNotReady(Exception):
    pass


class Scenarios:
    def __init__(self, data: Data, perception: Perception) -> None:
        self.d = data
        self.p = perception
        # heavy-vehicle km per weekday on each administrator's network (baseline), for relative change
        self.truck_km: dict[str, float] = {}
        for e in data.edges.values():
            tr = e["traffic"]
            if tr.get("aadt_model") and tr.get("heavy_share") is not None and e.get("length_m"):
                k = e.get("administrator") or "neurčeno"
                self.truck_km[k] = self.truck_km.get(k, 0) + tr["aadt_model"] * tr["heavy_share"] / 100 * e["length_m"] / 1000

    def status(self) -> dict:
        try:
            return httpx.get(f"{BACKEND}/api/sim/status", timeout=5).json()
        except httpx.HTTPError:
            return {"ready": False}

    def run(self, items: list[dict]) -> dict:
        closed = sorted({i for it in items if it.get("kind") != "pruh" for i in it.get("ids", [])})
        narrowed = sorted({i for it in items if it.get("kind") == "pruh" for i in it.get("ids", [])} - set(closed))
        r = httpx.post(f"{BACKEND}/api/scenario", json={"closed": closed, "narrowed": narrowed}, timeout=120)
        if r.status_code == 503:
            raise SimulationNotReady()
        r.raise_for_status()
        sim = r.json()
        return self._impacts(sim, items, set(closed), set(narrowed))

    # ---------- impacts ----------
    def _impacts(self, sim: dict, items: list[dict], closed: set[int], narrowed: set[int]) -> dict:
        edges = [e for e in sim["edges"] if e["id"] in self.d.edges or e["closed"]]
        # streets: largest change on any of the street's segments, sign kept. Junction stubs under
        # STUB_M carry single turning movements that swing to zero when a route shifts, so they count
        # only when the street has no longer changed stretch (the same 40 m rule picks a street's
        # representative stretch).
        by_street: dict[str, dict] = {}
        # largest gain and largest loss on a real stretch of each street: a street can lose its
        # turning traffic at one junction and gain through traffic further on
        swing: dict[str, list[float]] = {}
        for e in edges:
            if e["closed"]:
                continue
            s = self.d.street_for_edge(e["id"])
            if s is None:
                continue
            delta = e["new"] - e["base"]
            long = (self.d.edges[e["id"]].get("length_m") or 0) >= STUB_M
            if long:
                sw = swing.setdefault(_canon(s.name), [0.0, 0.0])
                sw[0], sw[1] = max(sw[0], delta), min(sw[1], delta)
            cur = by_street.get(s.key)
            if cur is None or (long, abs(delta)) > (cur["long"], abs(cur["delta"])):
                by_street[s.key] = {"name": s.name, "edge_id": e["id"], "base": e["base"], "new": e["new"],
                                    "delta": delta, "edges": s.edges, "long": long}
        named = {_canon(it.get("name", "")) for it in items}
        # one row per street even when the map spells it two ways ("Selské nám." and "Selské náměstí")
        merged: dict[str, dict] = {}
        for v in by_street.values():
            k = _canon(v["name"])
            if k in named:
                continue
            cur = merged.get(k)
            if cur is None or (v["long"], abs(v["delta"])) > (cur["long"], abs(cur["delta"])):
                if cur is not None and len(cur["name"]) > len(v["name"]):
                    v = v | {"name": cur["name"]}  # keep the full spelling
                merged[k] = v
            elif len(v["name"]) > len(cur["name"]):
                cur["name"] = v["name"]
        rows = []
        for k, r in merged.items():
            up, down = swing.get(k, [0.0, 0.0])
            other = down if r["delta"] > 0 else up
            row = {x: v for x, v in r.items() if x != "long"}
            # the other direction, when it is big enough to change how the row reads
            row["elsewhere"] = other if abs(other) >= max(OTHER_MIN, 0.25 * abs(r["delta"])) else None
            rows.append(row)
        more = sorted([r for r in rows if r["delta"] > 0], key=lambda r: -r["delta"])[:8]
        less = sorted([r for r in rows if r["delta"] < 0], key=lambda r: r["delta"])[:5]

        # perception on segments whose traffic changed noticeably
        ids, factor, heavy = [], [], []
        for e in edges:
            if e["closed"] or e["id"] not in self.p.X.index or e["base"] <= 0:
                continue
            if abs(e["new"] - e["base"]) < max(300, 0.1 * e["base"]):
                continue
            ids.append(e["id"])
            factor.append(max(e["new"], 1) / e["base"])
            heavy.append(e["truck_new"] / e["new"] if e["new"] > 0 else 0.0)
        # one row per street here too, under the same spelling as the traffic rows above
        spelled = {k: r["name"] for k, r in merged.items()}
        by_name: dict[str, dict] = {}
        if ids:
            res = self.p.score_traffic(ids, np.array(factor), np.array(heavy))
            for s_key, grp in self._group(ids).items():
                d_klid = float(np.mean([res[i]["klid"] for i in grp]))
                d_poh = float(np.mean([res[i]["pohoda"] for i in grp]))
                if abs(d_klid) >= 0.3 or abs(d_poh) >= 0.3:
                    st = self.d.streets[s_key]
                    k = _canon(st.name)
                    row = {"name": spelled.get(k, st.name), "klid": round(d_klid, 1), "pohoda": round(d_poh, 1),
                           "edges": st.edges}
                    cur = by_name.get(k)
                    if cur is None or abs(row["klid"]) > abs(cur["klid"]):
                        if cur is not None and len(cur["name"]) > len(row["name"]):
                            row["name"] = cur["name"]
                        by_name[k] = row
                    elif len(st.name) > len(cur["name"]):
                        cur["name"] = st.name
        perc = sorted(by_name.values(), key=lambda x: x["klid"])

        # heavy-vehicle km per administrator
        wear: dict[str, float] = {}
        for e in edges:
            f = self.d.edges.get(e["id"])
            if not f or not f.get("length_m"):
                continue
            k = f.get("administrator") or "neurčeno"
            wear[k] = wear.get(k, 0) + (e["truck_new"] - e["truck_base"]) * f["length_m"] / 1000
        wear_rows = [{"administrator": k, "truck_km_delta": round(v), "truck_km_base": round(self.truck_km.get(k, 0)),
                      "pct": round(100 * v / self.truck_km[k], 1) if self.truck_km.get(k) else None}
                     for k, v in sorted(wear.items(), key=lambda kv: ADMIN_ORDER.index(kv[0])
                                        if kv[0] in ADMIN_ORDER else 9)
                     if abs(v) >= 10]

        summary = self._summary(sim, items, more, wear_rows)
        return {
            "totals": {k: sim[k] for k in ("vehicle_km_base", "vehicle_km_new", "vehicle_hours_base",
                                           "vehicle_hours_new", "trips_shifted", "trips_unserved", "trips_slower",
                                           "avg_delay_min", "seconds", "placed_share") if k in sim},
            "edges": [{"id": e["id"], "base": e["base"], "new": e["new"], "closed": e["closed"]}
                      for e in edges[:1500]],
            "more": [{k: v for k, v in r.items() if k != "edges"} | {"edges": r["edges"]} for r in more],
            "less": [{k: v for k, v in r.items() if k != "edges"} | {"edges": r["edges"]} for r in less],
            "perception": perc[:6],
            "wear": wear_rows,
            "summary": summary.to_json(),
        }

    def _group(self, ids: list[int]) -> dict[str, list[int]]:
        out: dict[str, list[int]] = {}
        for i in ids:
            s = self.d.street_of_edge.get(i)
            if s:
                out.setdefault(s, []).append(i)
        return out

    def _summary(self, sim: dict, items: list[dict], more: list[dict], wear: list[dict]) -> Answer:
        a = Answer(intent="scenar")
        parts = [("uzavře " if it.get("kind") != "pruh" else "zúží na jeden pruh ") + it.get("name", "úsek")
                 for it in items]
        parts = list(dict.fromkeys(parts))
        what = ", ".join(parts[:-1]) + (" a " if len(parts) > 1 else "") + parts[-1]
        if more:
            a.say(f"Když se {what}, nejvíc aut se podle simulace přesune sem: ")
            for i, r in enumerate(more[:3]):
                sep = "" if i == 0 else (" a " if i == min(3, len(more)) - 1 else ", ")
                a.say(sep + f"{r['name']} ").num(f"+{estimate(r['delta'])}", SRC_SIM)
            a.say(" aut za pracovní den. ")
            # a detour street that is itself closed today: the simulation models a normal day
            # (a partial one too: a street down to one lane takes few of the cars the simulation sends it)
            for r in more[:3]:
                st = self.d.street_for_edge(r["edge_id"])
                closed = [c for c in (self.d.closures_on(st) if st else []) if c.get("typ") in ("uplna", "castecna")]
                if closed:
                    c = max(closed, key=lambda x: x.get("typ") == "uplna")
                    full = c.get("typ") == "uplna"
                    till = f" do {date_short(c['do'])}" if c.get("do") else ""
                    end = "" if till.endswith(".") else "."  # a date already ends with its own full stop
                    a.say(f"Pozor, {r['name']} má teď {'úplnou' if full else 'částečnou'} uzavírku{till}{end} "
                          "Simulace počítá s běžným pracovním dnem, bez dnešních uzavírek"
                          + (". " if full else ", takže tam ve skutečnosti projede méně aut. "))
                    # and on the map, where the orange line would otherwise speak alone
                    a.marks.append({"edge_id": r["edge_id"], "kind": "closed",
                                    "label": f"{r['name']}\ndnes {'uzavřeno' if full else 'částečně uzavřeno'}"
                                             + (f"\n{till.strip()}" if till else "")})
                    break
        else:
            a.say(f"Když se {what}, provoz se podle simulace rozloží do okolí bez výrazných přesunů. ")
        if sim["trips_slower"] > 0:
            a.say("Asi ").num(f"{estimate(sim['trips_slower'])} jízd", SRC_SIM).say(" autem se prodlouží, v průměru o ").num(
                f"{fmt1(sim['avg_delay_min'])} min", SRC_SIM).say(". ")
        if sim["trips_shifted"] >= 50:
            a.say("Zhruba ").num(f"{estimate(sim['trips_shifted'])} jízd", SRC_SIM).say(
                " denně přejde na MHD, kolo nebo pěšky. ")
        up = [w for w in wear if w["truck_km_delta"] >= 50]
        if up:
            w = max(up, key=lambda x: x["truck_km_delta"])
            a.say(f"Nákladní auta najedou navíc hlavně po silnicích, které spravuje {w['administrator']}, a to ").num(
                f"{estimate(w['truck_km_delta'])} km", SRC_SIM).say(" denně")
            if w.get("pct") is not None:
                a.say(", to je ").num(f"{fmt1(w['pct'])} %", SRC_SIM).say(" jejich dnešní zátěže")
            a.say(". ")
        if sim["trips_unserved"] >= 100:
            a.say("Některá místa zůstanou autem nedostupná, týká se to asi ").num(
                f"{estimate(sim['trips_unserved'])} {plural(sim['trips_unserved'], 'jízdy', 'jízd', 'jízd')}", SRC_SIM).say(" denně. ")
        # the simulation moves only the trips it can trace through the closed road; it never invents the rest
        share = sim.get("placed_share")
        if share is not None and share < 0.8:
            a.say("Na objížďky simulace rozdělila ").num(f"{round(100 * share)} %", SRC_SIM).say(
                " aut, která uzavřenými úseky podle modelu jezdí. Zbytek neumí přiřadit ke konkrétním cestám, "
                "a tak ho na mapě neukazuje.")
        a.note = f"Simulace přičítá změnu k modelu dopravy, který se od sčítání ŘSD liší typicky o {self.d.traffic_err_pct} %."
        return a

"""Street facts, street index (named streets split into local clusters) and current closures."""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field

import numpy as np

from ..config import PROCESSED
from .text import fold

WEB = PROCESSED / "web"
SCORE_KEYS = ["pohoda", "bezpeci_den", "bezpeci_noc", "teplo", "klid"]
GENERIC = ("trida ", "tr. ", "namesti ", "nam. ", "nabrezi ", "ulice ")
GENERIC_TAIL = (" trida", " namesti", " nabrezi", " ulice")
KM_LON, KM_LAT = 72.2, 111.2  # km per degree at 49.6° N


@dataclass
class Street:
    key: str  # unique: name, or name + district number when the name repeats
    name: str
    edges: list[int]
    length_m: float
    rep: int  # busiest edge, used when one segment has to stand for the street
    aadt_max: int
    scores: dict[str, float]  # length-weighted mean over the street's segments
    main: bool
    center: tuple[float, float]
    patterns: list[re.Pattern] = field(default_factory=list)


END = r"(?:eho|emu|ych|ymi|ym|ich|imi|im|ou|ach|ami|ovi|[aeiouy])?"
# single-word street names that are also everyday words; typed in lowercase they mean the word, not the street
COMMON = ("zelen", "strom", "svetl", "most", "park", "nov", "star", "kratk", "dlouh", "hlavn", "skoln", "lesn",
          "poln", "rychl", "klid", "tich", "jedn", "prav", "lev", "horn", "doln", "stred", "vysok", "nizk", "mal",
          "velk", "sirok", "uzk", "tepl", "chladn", "dopravn", "zahrad", "obchod", "kostel", "trh", "nadrazn",
          "prumysl", "slunecn", "vodn", "luzn", "lucn", "mezi", "kopec", "cest", "silnic", "ulic", "zimn", "letn")


def _stem(w: str) -> str:
    """Strip the Czech case ending so other cases match (Pražská → pražsk, Masarykova → masarykov)."""
    if len(w) < 4:
        return w
    return re.sub(r"(eho|emu|ych|ymi|ym|ou|[aeiouy])$", "", w) or w


def _pattern(key: str) -> re.Pattern:
    """Match a street name in folded text in any grammatical case (Pražskou, Dobrovského, Masarykově)."""
    words = key.split()
    body = r"\s+".join(re.escape(_stem(w)) + (END if len(w) >= 4 else "") for w in words)
    return re.compile(rf"(?<!\w){body}(?!\w)")


class Data:
    def __init__(self) -> None:
        raw = json.loads((WEB / "facts.json").read_text(encoding="utf-8"))
        self.city: dict = raw["city"]
        # the traffic model against the national count, out of fold (export/web_layers.py)
        self.traffic_err_pct: int = int(self.city.get("traffic_err_pct", 30))
        self.edges: dict[int, dict] = {int(k): v for k, v in raw["edges"].items()}
        roads = json.loads((WEB / "roads.geojson").read_text(encoding="utf-8"))["features"]
        self.coords: dict[int, list] = {f["properties"]["id"]: f["geometry"]["coordinates"] for f in roads}
        self.road_props: dict[int, dict] = {f["properties"]["id"]: f["properties"] for f in roads}
        self.closures_all = [f["properties"] | {"_geom": f["geometry"]} for f in
                             json.loads((WEB / "closures.geojson").read_text(encoding="utf-8"))["features"]]
        # the names the map always prints (landmarks, the big districts): a ring on one hides both
        ctx = WEB / "context.geojson"
        self.label_points: list[tuple[float, float]] = [
            tuple(f["geometry"]["coordinates"]) for f in
            (json.loads(ctx.read_text(encoding="utf-8"))["features"] if ctx.exists() else [])
            if f["properties"].get("k") == "landmark"
            or (f["properties"].get("k") == "district" and f["properties"].get("rank") == 1)
        ]
        self._build_streets()

    # ---------- streets ----------
    def _build_streets(self) -> None:
        by_name: dict[str, list[int]] = {}
        for eid, e in self.edges.items():
            if e.get("name"):
                by_name.setdefault(e["name"], []).append(eid)
        self.streets: dict[str, Street] = {}
        for name, ids in by_name.items():
            for i, cluster in enumerate(self._clusters(ids)):
                key = name if i == 0 else f"{name} ({i + 1})"
                self.streets[key] = self._street(key, name, cluster)
        self.street_of_edge = {eid: s.key for s in self.streets.values() for eid in s.edges}
        # patterns: longest names first so "Horní náměstí" wins over "Horní"
        for s in self.streets.values():
            f = fold(s.name)
            keys = {f}
            for g in GENERIC:
                if f.startswith(g) and len(f) > len(g) + 3:
                    keys.add(f[len(g):])
            for g in GENERIC_TAIL:
                if f.endswith(g) and len(f) > len(g) + 3:
                    keys.add(f[: -len(g)])
            s.patterns = [_pattern(k) for k in keys]
        self._order = sorted(self.streets.values(), key=lambda s: -len(s.name))

    def _mid(self, eid: int) -> tuple[float, float]:
        c = self.coords[eid]
        return tuple(c[len(c) // 2])

    def _clusters(self, ids: list[int]) -> list[list[int]]:
        """Split same-named segments that lie far apart (Polní in two villages)."""
        pts = {i: self._mid(i) for i in ids if i in self.coords}
        rest = sorted(pts, key=lambda i: -(self.edges[i]["traffic"].get("aadt_model") or 0))
        out: list[list[int]] = []
        while rest:
            seed = [rest.pop(0)]
            changed = True
            while changed:
                changed = False
                for i in rest[:]:
                    if any(abs(pts[i][0] - pts[j][0]) * KM_LON < 0.6 and abs(pts[i][1] - pts[j][1]) * KM_LAT < 0.6
                           for j in seed):
                        seed.append(i)
                        rest.remove(i)
                        changed = True
            out.append(seed)
        return sorted(out, key=lambda c: -sum(self.edges[i].get("length_m") or 0 for i in c))

    def _street(self, key: str, name: str, ids: list[int]) -> Street:
        lens = np.array([self.edges[i].get("length_m") or 1.0 for i in ids])
        scores = {}
        for k in SCORE_KEYS:
            vals = np.array([self.edges[i]["scores"].get(k, np.nan) for i in ids], dtype=float)
            m = ~np.isnan(vals)
            if m.any():
                scores[k] = float(np.average(vals[m], weights=lens[m]))
        aadt = [self.edges[i]["traffic"].get("aadt_section") or self.edges[i]["traffic"].get("aadt_model") or 0
                for i in ids]
        # the street's face: its busiest real stretch, not a few-metre stub inside a junction
        long_enough = [a if (self.edges[i].get("length_m") or 0) >= 40 else -1 for i, a in zip(ids, aadt)]
        rep = ids[int(np.argmax(long_enough))] if max(long_enough) >= 0 else ids[int(np.argmax(aadt))]
        mids = np.array([self._mid(i) for i in ids])
        return Street(key=key, name=name, edges=ids, length_m=float(lens.sum()), rep=rep, aadt_max=int(max(aadt)),
                      scores=scores, main=bool(self.road_props.get(rep, {}).get("m")),
                      center=(float(mids[:, 0].mean()), float(mids[:, 1].mean())))

    def find_streets(self, text: str, near_edge: int | None = None) -> list[Street]:
        """Streets named in free text, in order of appearance; nearest cluster when a name repeats."""
        t = fold(text)
        hits: list[tuple[int, int, Street]] = []
        taken: list[tuple[int, int]] = []
        for s in self._order:
            for p in s.patterns:
                m = p.search(t)
                if not m or any(a <= m.start() < b for a, b in taken):
                    continue
                single = " " not in s.name.strip()
                if single and fold(s.name).startswith(COMMON) and len(text) == len(t) and text[m.start()].islower():
                    continue  # "víc zeleně" is greenery, not the street Zelená
                hits.append((m.start(), m.end(), s))
                break
        # keep one cluster per name: the one closest to the selected edge, else the largest
        best: dict[str, tuple[int, int, Street]] = {}
        ref = self._mid(near_edge) if near_edge in self.coords else None
        for h in hits:
            s = h[2]
            cur = best.get(s.name)
            if cur is None:
                best[s.name] = h
            elif ref is not None and self._dist(s.center, ref) < self._dist(cur[2].center, ref):
                best[s.name] = h
        spans = sorted(best.values(), key=lambda h: (h[0], -(h[1] - h[0])))
        out, used = [], []
        for a, b, s in spans:
            if any(a >= x and b <= y for x, y in used):
                continue  # "Horní" inside "Horní náměstí"
            used.append((a, b))
            out.append(s)
        return out

    @staticmethod
    def _dist(a, b) -> float:
        return float(np.hypot((a[0] - b[0]) * KM_LON, (a[1] - b[1]) * KM_LAT))

    def street_for_edge(self, eid: int | None) -> Street | None:
        return self.streets.get(self.street_of_edge.get(eid, "")) if eid is not None else None

    # ---------- closures ----------
    def closures_today(self, today: dt.date | None = None) -> list[dict]:
        d = (today or dt.date.today()).isoformat()
        act = [c for c in self.closures_all if (not c["od"] or c["od"] <= d) and (not c["do"] or c["do"] >= d)]
        return sorted(act, key=lambda c: c["do"] or "9999")

    def closures_on(self, street: Street) -> list[dict]:
        f = fold(street.name)
        return [c for c in self.closures_today() if f in fold(c["misto"] or "")]

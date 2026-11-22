"""Czech formatting and the answer builder shared by all workflows."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field

NBSP = " "


def fold(s: str) -> str:
    """Lowercase without diacritics, for matching typed text."""
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()


MINUS = "\u2212"  # a real minus sign, as in the web UI; Python prints a hyphen


def half_up(v: float, digits: int = 0) -> float:
    """Round halves away from zero, as the web UI does (Python's round() goes to even: 94.5 → 94)."""
    k = 10 ** digits
    return math.copysign(math.floor(abs(v) * k + 0.5) / k, v)


def fmt0(v: float) -> str:
    return f"{int(half_up(v)):,}".replace(",", NBSP).replace("-", MINUS)


def fmt1(v: float) -> str:
    r = half_up(v, 1)
    if r == int(r):
        return fmt0(r)
    return f"{r:,.1f}".replace(",", NBSP).replace(".", ",").replace("-", MINUS)


def estimate(v: float) -> str:
    """Two significant digits for model estimates (12 237 → 12 000)."""
    if v < 100:
        return fmt0(v)
    p = 10 ** (math.floor(math.log10(v)) - 1)
    return fmt0(half_up(v / p) * p)


def plural(n: float, one: str, few: str, many: str, dec: str | None = None) -> str:
    if n != int(n):
        return dec or few
    n = abs(int(n))
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def points(v: float) -> str:
    """A change in score points to two significant digits: 4,2 bodu but 23 bodů."""
    a = abs(v)
    if a >= 9.95:
        a = int(half_up(a))
        return f"{fmt0(a)} {plural(a, 'bod', 'body', 'bodů', 'bodu')}"
    a = round(a, 1)
    return f"{fmt1(a)} {plural(a, 'bod', 'body', 'bodů', 'bodu')}"


def signed_points(v: float) -> str:
    return ("o " if abs(v) >= 0.05 else "") + points(v)


def date_cs(iso: str) -> str:
    y, m, d = iso[:10].split("-")
    return f"{int(d)}. {int(m)}. {y}"


def date_short(iso: str | None) -> str:
    if not iso:
        return ""
    _, m, d = iso[:10].split("-")
    return f"{int(d)}. {int(m)}."


@dataclass
class Answer:
    """Text pieces plus numbered sources; every number added with num() is checked by construction."""

    segs: list = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    highlight: list[int] = field(default_factory=list)
    # labelled points for the map, one per street a ranking names: {"edge_id", "label"}
    marks: list[dict] = field(default_factory=list)
    draft: dict | None = None
    action: dict | None = None
    note: str | None = None
    intent: str = ""
    engine: str = "rules"

    def say(self, text: str) -> "Answer":
        if self.segs and isinstance(self.segs[-1], str):
            self.segs[-1] += text
        else:
            self.segs.append(text)
        return self

    def num(self, text: str, source: str | None = None) -> "Answer":
        src = None
        if source:
            if source in self.sources:
                src = self.sources.index(source) + 1
            else:
                self.sources.append(source)
                src = len(self.sources)
        self.segs.append({"num": text, "src": src})
        return self

    def to_json(self) -> dict:
        segs = []
        for s in self.segs:  # tidy spaces around pills
            if isinstance(s, str):
                s = re.sub(r"\s+", " ", s)
            segs.append(s)
        return {"engine": self.engine, "intent": self.intent, "segs": segs, "sources": self.sources,
                "highlight": self.highlight, "marks": self.marks, "draft": self.draft, "action": self.action,
                "note": self.note}

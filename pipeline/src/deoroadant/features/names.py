"""Names for road segments OpenStreetMap leaves unnamed.

A bridge, an underpass or a short piece between two junctions is often its own OSM way with only a road
number on it ("635;646") and no name, so the tool called it "Ulice bez názvu" although it is plainly part of
Tovární. In order:
  1. a segment that continues a named street (straight on at a shared node, the same road number preferred)
     takes that street's name, repeated so chains of unnamed pieces fill from both ends;
  2. a ramp becomes "X, nájezd" (or "Y, sjezd" when only its start touches a named road; Czech street names
     do not decline safely by rule, so no "na X");
  3. a roundabout becomes "Kruhový objezd X / Y" after the two main roads meeting it;
  4. what still has a road number becomes "Silnice II/635" or "Dálnice D35".
Kinds: "osm" (named in OSM), "next" (continuation, a real street name), "ramp", "roundabout", "road".
The last three are descriptions, not street names: the street search leaves them out.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

RANK = {"motorway": 0, "trunk": 1, "primary": 2, "secondary": 3, "tertiary": 4, "unclassified": 5,
        "residential": 6, "living_street": 7}
MAX_TURN = np.radians(40)


def road_label(ref: str | None) -> str | None:
    """"635;646" -> "silnice II/635"; the class follows from the digits, a motorway keeps its letter."""
    if not isinstance(ref, str) or not ref.strip():
        return None
    r = ref.replace(",", ";").split(";")[0].strip()
    if r.upper().startswith("D") and r[1:].isdigit():
        return f"Dálnice {r.upper()}"
    if not r.isdigit():
        return f"Silnice {r}"
    cls = "I" if len(r) <= 2 else "II" if len(r) == 3 else "III"
    return f"Silnice {cls}/{r}"


def _refs(ref) -> set[str]:
    return {x.strip() for x in str(ref).replace(",", ";").split(";") if x.strip()} if isinstance(ref, str) else set()


def infer_names(e: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """e: edge_id, u, v, highway, name, ref, junction and geometry in a metric CRS. Returns (name, kind)."""
    n = len(e)
    names = [x.strip() if isinstance(x, str) and x.strip() else None for x in e["name"]]
    kind = ["osm" if x else "" for x in names]
    hw = [str(h) for h in e["highway"]]
    base = [h.replace("_link", "") for h in hw]
    link = [h.endswith("_link") for h in hw]
    rb = [j == "roundabout" for j in e.get("junction", pd.Series([None] * n))]
    # only roads take part: a footway or a service road along a street is not that street
    road = [b in RANK for b in base]
    refs = [_refs(r) for r in e["ref"]]
    us, vs = e["u"].to_numpy(), e["v"].to_numpy()
    geoms = list(e.geometry)

    def out_dir(i: int, node) -> np.ndarray:
        """Unit vector leaving `node` along edge i."""
        c = np.asarray(geoms[i].coords)
        d = (c[1] - c[0]) if us[i] == node else (c[-2] - c[-1])
        return d / (np.linalg.norm(d) or 1.0)

    at = defaultdict(list)
    for i in range(n):
        at[us[i]].append(i)
        at[vs[i]].append(i)

    # 1. continuation, filling from named ends inwards until nothing changes
    for _ in range(30):
        changed = 0
        for i in range(n):
            if names[i] or link[i] or rb[i] or not road[i]:
                continue
            votes: dict[str, float] = {}
            for node in (us[i], vs[i]):
                mine = -out_dir(i, node)  # the way edge i arrives at the node
                best, best_score = None, -1.0
                for j in at[node]:
                    if j == i or not names[j] or link[j] or rb[j] or not road[j]:
                        continue
                    turn = np.arccos(np.clip(float(np.dot(mine, out_dir(j, node))), -1, 1))
                    if turn > MAX_TURN:
                        continue
                    score = 1 - turn / MAX_TURN + (1.0 if refs[i] & refs[j] else 0) + (0.5 if base[i] == base[j] else 0)
                    if score > best_score:
                        best, best_score = names[j], score
                if best:
                    votes[best] = votes.get(best, 0) + best_score
            if votes:
                names[i] = max(votes, key=votes.get)
                kind[i] = "next"
                changed += 1
        if not changed:
            break

    def main_name_at(node, exclude: int) -> str | None:
        best, rank = None, 99
        for j in at[node]:
            if j != exclude and names[j] and not link[j] and not rb[j] and road[j] and kind[j] in ("osm", "next"):
                if RANK.get(base[j], 9) < rank:
                    best, rank = names[j], RANK.get(base[j], 9)
        return best

    # 2. ramps: named after where they lead, else where they start; a chain of ramp pieces shares it
    for _ in range(10):
        for i in range(n):
            if names[i] or not link[i] or not road[i]:
                continue
            to = main_name_at(vs[i], i)
            frm = main_name_at(us[i], i)
            if to:
                names[i], kind[i] = f"{to}, nájezd", "ramp"
            elif frm:
                names[i], kind[i] = f"{frm}, sjezd", "ramp"
            else:
                nxt = next((names[j] for j in at[vs[i]] + at[us[i]] if j != i and link[j] and names[j]), None)
                if nxt:
                    names[i], kind[i] = nxt, "ramp"

    # 3. roundabouts: each ring (its pieces joined at shared nodes) after the two main roads that meet it
    seen: set[int] = set()
    for i in range(n):
        if not rb[i] or not road[i] or i in seen or names[i]:
            continue
        ring, stack = set(), [i]
        while stack:
            k = stack.pop()
            if k in ring:
                continue
            ring.add(k)
            for node in (us[k], vs[k]):
                stack += [j for j in at[node] if rb[j] and j not in ring]
        seen |= ring
        meet: dict[str, int] = {}
        for k in ring:
            for node in (us[k], vs[k]):
                for j in at[node]:
                    if j not in ring and names[j] and road[j] and kind[j] in ("osm", "next"):
                        meet[names[j]] = min(meet.get(names[j], 99), RANK.get(base[j], 9))
        top = sorted(meet, key=lambda x: (meet[x], x))[:2]
        if top:
            for k in ring:
                if not names[k]:
                    names[k], kind[k] = "Kruhový objezd " + " / ".join(top), "roundabout"

    # 4. what is left with a road number
    for i in range(n):
        if not names[i] and road[i]:
            label = road_label(e["ref"].iloc[i])
            if label:
                names[i], kind[i] = label, "road"
    return pd.Series(names, index=e.index), pd.Series([k or None for k in kind], index=e.index)

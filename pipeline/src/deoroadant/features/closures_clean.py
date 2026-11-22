"""Today's closures from the city portal, cleaned for the map.

The portal has two feeds (GIS and hand-entered) and their records disagree in ways a planner sees at once:
- the hand-entered ones carry no type although the text says "Úplná uzavírka…" or "Částečná uzavírka…";
- a type can contradict the text (typed "úplná", described "částečná uzavírka"): the text is more specific;
- one event comes from both feeds, sometimes three times (Milady Horákové);
- the drawn line often runs beside the street (on the sidewalk side), not on it.

So: the type is read from the text when it says, duplicates (same place, overlapping dates, lines near each other)
merge into one with the most severe type and the longest validity, and each line is laid onto the street it
names: its ends are projected onto that street's segments within 25 m and the stretch between them is kept.
"""

from __future__ import annotations

import re
import unicodedata

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import linemerge, substring, unary_union

SEVERITY = {"uplna": 3, "castecna": 2, "dopravni-omezeni": 1}
SNAP_M = 25.0


def fold(s) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "")) if unicodedata.category(c) != "Mn").lower()


def closure_type(typ, popis, zpusob) -> str:
    """The text says it best; then the feed's type; a one-way arrangement is a partial closure."""
    p = fold(re.sub(r"<[^>]+>", " ", str(popis or "")))
    if re.search(r"\buplna uzavirka|\buplne uzavren", p):
        return "uplna"
    if re.search(r"\bcastecn\w* uzavir|\bcastecne uzavren|jednosmern", p):
        return "castecna"
    if re.search(r"omezen\w* stani|omezene parkovani|uzavirka chodnik|uzavreny chodnik|vyjezd vozidel", p) and "castecn" not in p:
        return "dopravni-omezeni"
    if isinstance(typ, str) and typ in SEVERITY:
        return typ
    if fold(zpusob) == "jednosmerna":
        return "castecna"
    return "castecna"  # the portal lists it as a closure but says no more: the milder reading


def _names(misto: str) -> list[str]:
    return [fold(x).strip() for x in re.split(r"[,;]| a ", str(misto)) if x.strip()]


def snap(geom, misto: str, roads: gpd.GeoDataFrame):
    """The stretch of the named street(s) between the closure line's projected ends, or the line as drawn."""
    if geom is None or geom.is_empty:
        return geom, False
    lines = list(geom.geoms) if isinstance(geom, MultiLineString) else [geom]
    near = roads[roads.distance(geom) < SNAP_M]
    if near.empty:
        return geom, False
    wanted = _names(misto)
    named = near[near.name.fillna("").map(fold).apply(lambda n: any(w and (w in n or n in w) for w in wanted) if n else False)]
    if named.empty:
        # no street of that name nearby: the roads running the same way as the line
        d = np.array(lines[0].coords[-1]) - np.array(lines[0].coords[0])
        def parallel(g):
            c = np.asarray(g.coords)
            v = c[-1] - c[0]
            cos = abs(np.dot(d, v)) / ((np.linalg.norm(d) * np.linalg.norm(v)) or 1)
            return cos > 0.85
        named = near[near.geometry.apply(parallel)]
        if named.empty:
            return geom, False
    # a dual road has two carriageways of one name: the closure lies on the side it was drawn on
    dist = named.distance(geom)
    named = named[dist <= dist.min() + 8]
    pts = [p for ln in lines for p in ln.coords]
    parts = []
    for g in named.geometry:
        # only the vertices that actually lie beside this segment count
        ds = [g.project(Point(x, y)) for x, y in pts if g.distance(Point(x, y)) < SNAP_M]
        if len(ds) == 0:
            continue
        a, b = min(ds), max(ds)
        if b - a < 4:  # a short closure (a crossing, a gate): keep 8 m of street around it
            m = (a + b) / 2
            a, b = max(0, m - 4), min(g.length, m + 4)
        part = substring(g, a, b)
        if part.length >= 3:
            parts.append(part)
    if not parts:
        return geom, False
    u = unary_union(parts)
    # a single stretch is already one line; several join where they touch
    u = linemerge(u) if u.geom_type == "MultiLineString" else u
    # a long line that only touches the named street at one end (a path, a cycle track under construction)
    # would shrink to a stub: then the line as the city drew it is the better picture
    # (merged duplicates overlap, so the longest single drawn line is the measure)
    drawn = max(ln.length for ln in lines)
    if drawn >= 30 and u.length < 0.6 * drawn:
        return geom, False
    return u, True


def _key(name) -> str:
    """A street name for matching: folded, with the usual abbreviations (tř., nám.) spelled one way."""
    return fold(name).replace("trida ", "tr. ").replace("namesti ", "nam. ").strip() if isinstance(name, str) else ""


def _along(edge, line, buf, min_cos: float = 0.8) -> bool:
    """Does the edge run the same way as the closure line where it lies beside it? Measured piece by piece
    inside the buffer, so a curved street counts and a road the line only crosses does not."""
    c = np.asarray(edge.coords)
    same = total = 0.0
    for p, q in zip(c[:-1], c[1:]):
        seg = LineString([p, q])
        inside = seg.intersection(buf).length
        if inside <= 0:
            continue
        mid = seg.interpolate(0.5, normalized=True)
        d = line.project(mid)
        a, b = line.interpolate(max(0.0, d - 6)), line.interpolate(min(line.length, d + 6))
        v, w = q - p, np.array([b.x - a.x, b.y - a.y])
        n = np.linalg.norm(v) * np.linalg.norm(w)
        total += inside
        if n > 0 and abs(float(np.dot(v, w))) / n >= min_cos:
            same += inside
    return total > 0 and same >= 0.5 * total


def covered_edges(geom, snapped: bool, misto: str, roads: gpd.GeoDataFrame) -> list[int]:
    """The road edges a closure takes out: at least half of the edge beside the line and running along it.

    A line laid onto its street (snapped) counts what lies within 6 m. A line the city drew beside the street
    (often 10 to 20 m off, on the plot side) counts the street it names within 20 m, or failing that what
    lies within 6 m. Where a main road and a side street share the name (Jižní), the one running along more
    of the line is the closed one. A road the line only crosses or touches at an end stays open, and a
    closed sidewalk takes out no road.
    """
    if geom is None or geom.is_empty or "chodnik" in fold(misto):
        return []
    lines = list(geom.geoms) if isinstance(geom, MultiLineString) else [geom]

    def pick(width: float) -> list[tuple[int, str, str, float]]:
        buf = geom.buffer(width)
        hit = roads[roads.intersects(buf)]
        out = []
        for i, g, name, hw in zip(hit.edge_id, hit.geometry, hit.name, hit.highway):
            inside = g.intersection(buf).length if g.length > 0 else 0.0
            if inside < 0.5 * g.length or inside <= 0:
                continue
            if _along(g, min(lines, key=lambda ln: ln.distance(g)), buf):
                out.append((int(i), _key(name), str(hw).replace("_link", ""), inside))
        return out

    if snapped:
        return sorted(i for i, *_ in pick(6.0))
    wanted = [_key(w) for w in re.split(r"[,;]| a ", str(misto)) if w.strip()]
    named = [x for x in pick(20.0) if x[1] and any(w in x[1] or x[1] in w for w in wanted)]
    if not named:
        return sorted(i for i, *_ in pick(6.0))
    by_class: dict[str, float] = {}
    for _, _, hw, inside in named:
        by_class[hw] = by_class.get(hw, 0.0) + inside
    best = max(by_class, key=by_class.get)
    return sorted(i for i, _, hw, _ in named if hw == best)


def clean(c: gpd.GeoDataFrame, roads: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """c and roads in a metric CRS; roads with a name column. Returns one row per closure."""
    c = c[c.geometry.notna()].copy()
    c["typ"] = [closure_type(t, p, z) for t, p, z in zip(c.typ, c.popis, c.get("zpusobUzavreni", [None] * len(c)))]
    # an open start or end: the record is valid from the beginning or until further notice
    c["od"] = c.platnostOd.astype("string").str[:10].fillna("0000-01-01")
    c["do"] = c.platnostDo.astype("string").str[:10].fillna("9999-12-31")
    c["popis_clean"] = c.popis.fillna("").astype(str).str.replace(r"<[^>]+>", "", regex=True).str.strip()
    c["key"] = c.misto.map(fold)

    # merge duplicates: same place, overlapping dates, lines within 60 m of each other
    rows = []
    for _, g in c.groupby("key"):
        g = g.sort_values("od")
        groups: list[list[int]] = []
        for i in g.index:
            for grp in groups:
                j = grp[0]
                overlap = not (g.at[i, "od"] > c.at[j, "do"] or g.at[i, "do"] < c.at[j, "od"])
                if overlap and g.at[i, "geometry"].distance(c.at[j, "geometry"]) < 60:
                    grp.append(i)
                    break
            else:
                groups.append([i])
        for grp in groups:
            s = c.loc[grp]
            typ = max(s.typ, key=lambda t: SEVERITY.get(t, 0))
            texts = [t for t in s.popis_clean if t]
            known = [d for d in s.do if d != "9999-12-31"]
            rows.append({
                # the latest end any record gives; open only when none gives one
                "misto": s.misto.iloc[0], "typ": typ, "od": s.od.min(), "do": max(known) if known else None,
                "mhd": bool(s.omezeniMHD.fillna(False).astype(bool).any()) if "omezeniMHD" in s else False,
                "popis": max(texts, key=len) if texts else "",
                "geometry": unary_union(list(s.geometry)),
                "records": len(s),
            })
    out = gpd.GeoDataFrame(rows, geometry="geometry", crs=c.crs)
    out["od"] = out.od.replace("0000-01-01", None)
    snapped = [snap(g, m, roads) for g, m in zip(out.geometry, out.misto)]
    out["geometry"] = [g for g, _ in snapped]
    out["snapped"] = [ok for _, ok in snapped]
    return out

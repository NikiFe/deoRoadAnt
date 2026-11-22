"""Builds presentation/data/mesto.js: the display geometry the slides draw, from the project's own
public data (data/raw, data/processed). Only thinned shapes go in, no attribute tables.

Run from the repo root:
    pipeline/.venv/bin/python -I presentation/tools/build_data.py

Coordinates are whole metres east and north of Horní náměstí (a flat local projection, north up,
as the web map shows the city). Lines and rings are delta-encoded: x0, y0, dx1, dy1, ...
"""

from __future__ import annotations

import json
import math
import pickle
import re
import sys
import warnings
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import box

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
PROC = ROOT / "data" / "processed"
OUT = ROOT / "presentation" / "data"
CACHE = Path(sys.argv[1]) if len(sys.argv) > 1 else PROC / "presentation_cache"  # data/ is git-ignored

LON0, LAT0 = 17.2509, 49.5938  # Horní náměstí
KX = 111_320.0 * math.cos(math.radians(LAT0))
KY = 111_320.0
BBOX = (17.150, 49.530, 17.410, 49.665)  # a little past the road layer on every side


def xy(lon: float, lat: float) -> tuple[int, int]:
    return round((lon - LON0) * KX), round((lat - LAT0) * KY)


def enc(coords) -> list[int]:
    """Delta-encoded whole metres, repeated points dropped."""
    out: list[int] = []
    px = py = None
    for lon, lat in coords:
        x, y = xy(lon, lat)
        if px is None:
            out += [x, y]
        elif x != px or y != py:
            out += [x - px, y - py]
        else:
            continue
        px, py = x, y
    return out


def in_bbox(lon: float, lat: float) -> bool:
    return BBOX[0] <= lon <= BBOX[2] and BBOX[1] <= lat <= BBOX[3]


def metres(g: gpd.GeoSeries | gpd.GeoDataFrame):
    return g.to_crs(32633)


def simplify(gdf: gpd.GeoDataFrame, tol_m: float, min_area_m2: float = 0.0) -> gpd.GeoDataFrame:
    m = metres(gdf)
    m["geometry"] = m.geometry.simplify(tol_m, preserve_topology=True)
    if min_area_m2:
        m = m[m.geometry.area >= min_area_m2]
    m = m[~m.geometry.is_empty]
    return m.to_crs(4326)


def rings(geom) -> list[list[int]]:
    """Outer rings only: the fills are flat tints, a hole would not be seen."""
    out = []
    polys = geom.geoms if geom.geom_type == "MultiPolygon" else [geom]
    for p in polys:
        if p.geom_type != "Polygon" or p.is_empty:
            continue
        r = enc(p.exterior.coords)
        if len(r) >= 6:
            out.append(r)
    return out


def lines(geom) -> list[list[int]]:
    out = []
    if geom is None or geom.is_empty:
        return out
    if hasattr(geom, "geoms"):  # multi-part or a mixed collection left by a clip
        for p in geom.geoms:
            out += lines(p)
    elif geom.geom_type == "LineString":
        r = enc(geom.coords)
        if len(r) >= 4:
            out.append(r)
    return out


def points(g: gpd.GeoDataFrame) -> list[int]:
    out: list[int] = []
    for p in g.geometry:
        if p is None or p.is_empty or not in_bbox(p.x, p.y):
            continue
        out += xy(p.x, p.y)
    return out


# ---------- OpenStreetMap ground: water, green, built-up, railway ----------

def osm_ground() -> dict:
    cache = CACHE / "osm_ground.pkl"
    if cache.exists():
        return pickle.loads(cache.read_bytes())
    import osmium

    wkb = osmium.geom.WKBFactory()
    water, green, built, river, rail = [], [], [], [], []
    area = box(*BBOX)
    fp = (
        osmium.FileProcessor(str(RAW / "osm" / "olomoucky-latest.osm.pbf"))
        .with_locations()
        .with_areas()
        .with_filter(osmium.filter.KeyFilter("natural", "waterway", "leisure", "landuse", "railway"))
    )
    for o in fp:
        t = o.tags
        if o.is_area():
            kind = None
            if t.get("natural") == "water" or t.get("waterway") == "riverbank" or t.get("landuse") in ("reservoir", "basin"):
                kind = water
            elif t.get("leisure") in ("park", "garden") or t.get("landuse") in ("forest", "cemetery", "recreation_ground", "village_green") or t.get("natural") == "wood":
                kind = green
            elif t.get("landuse") in ("residential", "commercial", "retail", "industrial"):
                kind = built
            if kind is None:
                continue
            try:
                g = shapely.from_wkb(wkb.create_multipolygon(o))
            except Exception:
                continue
            if g.intersects(area):
                kind.append(g)
        elif o.is_way():
            ww, rw = t.get("waterway"), t.get("railway")
            if ww in ("river", "stream", "canal") or (rw == "rail" and t.get("service") is None):
                try:
                    g = shapely.from_wkb(wkb.create_linestring(o))
                except Exception:
                    continue
                if g.intersects(area):
                    (river if ww else rail).append((g, ww or rw, t.get("name") or ""))
    out = {"water": water, "green": green, "built": built, "river": river, "rail": rail}
    CACHE.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(out))
    return out


def ground() -> dict:
    o = osm_ground()
    clip = box(*BBOX)

    def polys(geoms, tol, min_area, merge=False):
        g = gpd.GeoDataFrame(geometry=[x.intersection(clip) for x in geoms], crs=4326)
        if merge:
            m = metres(g)
            u = m.geometry.buffer(6).union_all().buffer(-6)
            g = gpd.GeoDataFrame(geometry=[u], crs=32633).explode(index_parts=False).to_crs(4326)
        g = simplify(g, tol, min_area)
        out = []
        for geom in g.geometry:
            out += rings(geom)
        return out

    rivers = []
    for g, kind, name in o["river"]:
        if kind == "stream" and not name:
            continue
        s = metres(gpd.GeoSeries([g.intersection(clip)], crs=4326)).simplify(5).to_crs(4326).iloc[0]
        if s.is_empty:
            continue
        w = 2 if (kind == "river" or "Morava" in name or "Bystřice" in name) else 1
        for ln in lines(s):
            rivers.append([w] + ln)
    rails = []
    rl = gpd.GeoSeries([g for g, _, _ in o["rail"]], crs=4326)
    merged = shapely.line_merge(metres(rl).union_all())
    merged = gpd.GeoSeries([merged], crs=32633).simplify(6).to_crs(4326).iloc[0]
    for ln in lines(merged.intersection(clip)):
        rails.append(ln)
    return {
        "water": polys(o["water"], 4, 600),
        "green": polys(o["green"], 7, 4000, merge=True),
        "built": polys(o["built"], 12, 20000, merge=True),
        "river": rivers,
        "rail": rails,
    }


# ---------- roads ----------

RANK = {"motorway": 0, "motorway_link": 0, "trunk": 0, "trunk_link": 0, "primary": 1, "primary_link": 1,
        "secondary": 2, "secondary_link": 2, "tertiary": 3, "tertiary_link": 3, "residential": 4,
        "unclassified": 4, "living_street": 4, "cycleway": 5, "pedestrian": 5}


def pct(v) -> int:
    """A 0..1 share as whole per cent; a missing value counts as none."""
    return 0 if v is None or pd.isna(v) else round(100 * float(v))


ADMIN = {"ŘSD": 1, "SSOK (Olomoucký kraj)": 2, "město Olomouc": 3}
SCORES = ("pohoda", "bezpeci_den", "bezpeci_noc", "teplo", "klid")


def street_facts(facts: dict, names: dict[str, int]) -> list:
    """Per named street, what the app's panel and answers say about it: cars per weekday on its busiest
    stretch, the five scores (length-weighted), who looks after most of it, its road number, and the two
    reasons people named most often near it."""
    from deoroadant.features.labels import REASON_CS

    by: dict[str, list[dict]] = {}
    for e in facts.values():
        if e.get("name") in names:
            by.setdefault(e["name"], []).append(e)
    out: list = [None] * len(names)
    for name, es in by.items():
        # the street's face, as the app picks it: its busiest stretch of at least 40 m
        vol = lambda e: e["traffic"].get("aadt_section") or e["traffic"].get("aadt_model") or 0
        real = [e for e in es if (e.get("length_m") or 0) >= 40] or es
        rep = max(real, key=vol)
        car = vol(rep)
        sc = [round(rep["scores"][k]) if rep.get("scores") and rep["scores"].get(k) is not None else -1 for k in SCORES]
        adm = {ADMIN.get(rep.get("administrator") or "", 0): 1}
        ref = rep.get("ref") or next((e["ref"] for e in es if e.get("ref")), "")
        top: dict[str, int] = {}
        for e in es:
            for code, n in ((e.get("reasons") or {}).get("all") or {}).get("top", []):
                if code in REASON_CS:
                    top[code] = max(top.get(code, 0), n)
        why = [[REASON_CS[c], n] for c, n in sorted(top.items(), key=lambda kv: -kv[1])[:2]]
        out[names[name]] = [int(car), sc, max(adm, key=adm.get), (ref or "").split(";")[0], why]
    return out


def roads() -> tuple[dict, dict[int, int]]:
    feats = json.loads((PROC / "web" / "roads.geojson").read_text())["features"]
    feats.sort(key=lambda f: f["properties"]["id"])
    facts = json.loads((PROC / "web" / "facts.json").read_text())["edges"]
    canopy = pd.read_parquet(PROC / "canopy_edges.parquet").set_index("edge_id")
    sun = pd.read_parquet(PROC / "sun_edges.parquet").set_index("edge_id")
    names: dict[str, int] = {}
    meta, geom, index = [], [], {}
    for i, f in enumerate(feats):
        p = f["properties"]
        index[p["id"]] = i
        n = p.get("n")
        ni = -1
        if n and not p.get("d"):
            ni = names.setdefault(n, len(names))
        eid = p["id"]
        tree = pct(canopy.canopy_15m.get(eid))
        shade = pct(sun.shade_pm_15m.get(eid))
        adm = ADMIN.get((facts.get(str(eid)) or {}).get("administrator") or "", 0)
        meta.append([RANK.get(p["h"], 4), 1 if p.get("m") else 0, int(p.get("a") or 0), *p["c"], tree, shade, ni, adm])
        geom.append(enc(f["geometry"]["coordinates"]))
    return {"meta": meta, "geom": geom, "names": list(names), "streets": street_facts(facts, names)}, index


# ---------- everything else ----------

def sensors() -> dict:
    s = json.loads((PROC / "web" / "sensors.json").read_text())
    code = {"loop": 0, "citiq": 1, "telraam": 2}
    sites, typ = [], []
    for site in s["sites"]:
        x, y = xy(site["lon"], site["lat"])
        sites.append([x, y, code[site["src"]]])
        t = s["typ"].get(site["id"]) or {}
        wd = t.get("wd") if isinstance(t, dict) else None
        typ.append([int(v or 0) for v in wd] if wd else None)
    return {"sites": sites, "wd": typ, "profiles": s["profiles"]}


def marks() -> list[int]:
    """Perception marks: x, y, kind. 0 pleasant, 1 unpleasant, 2 feels unsafe, 3 a wish (transit,
    walking, development), 4 fear at night, 5 fear by day or both."""
    out: list[int] = []
    g = gpd.read_parquet(RAW / "perception" / "pocitova_mapa_body.parquet")
    kind = {"a": 0, "b": 1, "c": 2}
    for p, t in zip(g.geometry, g["typ_ident"]):
        if p is not None and not p.is_empty and in_bbox(p.x, p.y):
            out += [*xy(p.x, p.y), kind.get(t, 3)]
    for name in ("strach_body", "pocit_nebezpeci_body"):
        g = gpd.read_parquet(RAW / "perception" / f"{name}.parquet")
        for p, d in zip(g.geometry, g["doba"]):
            if p is not None and not p.is_empty and in_bbox(p.x, p.y):
                out += [*xy(p.x, p.y), 4 if str(d).lower().startswith("noc") else 5]
    return out


def census() -> list[list[int]]:
    g = gpd.read_parquet(RAW / "rsd" / "census_2025_sections.parquet")
    g = g[g.intersects(box(*BBOX))]
    g = simplify(g, 6)
    out = []
    for geom, tv in zip(g.geometry, g["TV"]):
        for ln in lines(geom.intersection(box(*BBOX))):
            out.append([int(tv or 0)] + ln)
    return out


def zones() -> list[list[int]]:
    g = simplify(gpd.read_parquet(RAW / "microzones" / "mikrozony_v2.parquet"), 12)
    out = []
    for geom in g.geometry:
        out += rings(geom)
    return out


def demand() -> list[int]:
    d = pd.read_parquet(PROC / "demand_points.parquet")
    out: list[int] = []
    for r in d.itertuples():
        out += [*xy(r.lon, r.lat), 0 if r.kind == "cell" else 1, round(float(r.res or 0) + float(r.day or 0))]
    return out


def context() -> dict:
    feats = json.loads((PROC / "web" / "context.geojson").read_text())["features"]
    tram, stops, labels = [], [], []
    for f in feats:
        p, g = f["properties"], f["geometry"]
        k = p.get("k")
        if k == "tram":
            tram.append(enc(g["coordinates"]))
        elif k == "stop":
            stops += xy(*g["coordinates"])
        else:
            labels.append([*xy(*g["coordinates"]), k, p.get("name"), p.get("rank", 0)])
    return {"tram": tram, "tramStops": stops, "labels": labels}


def closures(index: dict[int, int]) -> list[dict]:
    feats = json.loads((PROC / "web" / "closures.geojson").read_text())["features"]
    out = []
    for f in feats:
        p = f["properties"]
        parts = f["geometry"]["coordinates"]
        if f["geometry"]["type"] == "LineString":
            parts = [parts]
        out.append({
            "typ": p["typ"], "misto": p["misto"], "od": p["od"], "do": p["do"],
            "roads": [index[e] for e in p.get("edges") or [] if e in index],
            "paths": [enc(part) for part in parts],
        })
    return out


def validation() -> dict:
    v = json.loads((PROC / "validation_closure.json").read_text())
    ctl = gpd.read_parquet(RAW / "invipo" / "controllers.parquet")
    by_code: dict[str, tuple[float, float]] = {}
    for r in ctl.itertuples():
        m = re.match(r"\s*C?(\d+)", str(r.name))
        if m:
            by_code[m.group(1)] = (r.lon, r.lat)
    out = {}
    for key, ev in v.items():
        if not isinstance(ev, dict) or "sites" not in ev:
            continue
        sites = []
        for s in ev["sites"]:
            m = re.match(r"\s*C?(\d+)\s+(.*?)(,\s*Olomouc)?\s*$", s["name"])
            pos = by_code.get(m.group(1)) if m else None
            sites.append({"name": (m.group(2) if m else s["name"]).replace(" x ", " × "),
                          "xy": list(xy(*pos)) if pos else None, "km": s["dist_km"],
                          "obs": s["observed_pct"], "sim": s["simulated_pct"], "far": s.get("far_share")})
        out[key] = {"event": ev["event"], "windows": ev.get("windows"), "clear": ev.get("junctions_with_clear_change"),
                    "agree": ev.get("sign_agreement"), "mae": ev.get("mae_pct_points"), "sites": sites}
    return out


def scenario(index: dict[int, int]) -> dict:
    """The real result of closing Pražská (asked through the app's own service), for the slides that replay it.
    Refreshed from the running service when it answers, else read from the last saved copy."""
    import urllib.request

    cache = CACHE / "prazska_scenario.json"
    try:
        def post(path: str, body: dict) -> dict:
            req = urllib.request.Request("http://127.0.0.1:8788" + path, data=json.dumps(body).encode(),
                                         headers={"content-type": "application/json"})
            return json.load(urllib.request.urlopen(req, timeout=120))

        draft = post("/svc/ai/chat", {"text": "Zavři Pražskou", "edge_id": None, "score": "pohoda"})["draft"]
        res = post("/svc/scenario", {"items": [{"kind": "uzavirka", "name": draft["name"], "ids": draft["ids"]}]})
        CACHE.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"draft": draft, "result": res}, ensure_ascii=False))
    except Exception as exc:  # the service is not running: keep the saved answer
        print("scenario: using the saved copy,", exc)
    d = json.loads(cache.read_text())
    r = d["result"]
    delta = [[index[e["id"]], round(e["new"] - e["base"])] for e in r["edges"]
             if e["id"] in index and not e["closed"] and abs(e["new"] - e["base"]) >= 150]
    return {
        "name": d["draft"]["name"], "ref": d["draft"].get("ref"),
        "closed": [index[i] for i in d["draft"]["ids"] if i in index],
        "delta": delta,
        "more": [[x["name"], round(x["delta"]), index.get(x["edge_id"], -1)] for x in r["more"][:6]],
        "less": [[x["name"], round(x["delta"]), index.get(x["edge_id"], -1)] for x in r["less"][:4]],
        "wear": [[w["administrator"], w["truck_km_delta"], w["pct"]] for w in r["wear"]],
        "totals": {k: r["totals"].get(k) for k in ("trips_slower", "trips_shifted", "avg_delay_min", "placed_share")},
        "summary": r["summary"]["segs"],
    }


def boundary() -> list[list[int]]:
    g = simplify(gpd.read_parquet(PROC / "city_boundary.parquet"), 15)
    out = []
    for geom in g.geometry:
        out += rings(geom)
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rd, index = roads()
    acc = gpd.read_parquet(RAW / "accidents" / "accidents.parquet")
    data = {
        "origin": {"lon": LON0, "lat": LAT0, "name": "Horní náměstí"},
        "ground": ground(),
        "boundary": boundary(),
        "roads": rd,
        "sensors": sensors(),
        "marks": marks(),
        "lamps": points(gpd.read_parquet(RAW / "city" / "verejne_osvetleni.parquet")),
        "accidents": points(acc),
        "census": census(),
        "context": context(),
        "scenario": scenario(index),
        "closures": closures(index),
        "validation": validation(),
    }
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    (OUT / "mesto.js").write_text("window.MESTO=" + body + ";\n", encoding="utf-8")
    sizes = {k: len(json.dumps(v, ensure_ascii=False, separators=(",", ":"))) // 1024 for k, v in data.items()}
    print("mesto.js", len(body) // 1024, "kB", sizes)
    print("roads", len(rd["meta"]), "marks", len(data["marks"]) // 3, "lamps", len(data["lamps"]) // 2,
          "accidents", len(data["accidents"]) // 2, "census", len(data["census"]), "closures", len(data["closures"]))


if __name__ == "__main__":
    main()

"""Layers and per-street facts for the web app (P2 design).

Writes to data/processed/web/:
- roads.geojson     mapped in-city streets: class, traffic, perception class per layer (0 pleasant … 4 unpleasant)
- closures.geojson  current city closures (line geometry) from the city portal
- facts.json        edge_id → fact packet (traffic, scores, evidence, top factors) served by the backend

Run after the models: uv run python -I -m deoroadant.export.web_layers
"""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd

from ..config import PROCESSED, RAW, processed_dir
from ..features.labels import FEATURE_CS, plausible
from .network import WEB_CLASSES

MAIN = {"motorway", "trunk", "primary", "secondary", "tertiary"}
TARGETS = {  # target → (UI key, label shown as "higher is better")
    "overall_neg": ("pohoda", "Pohoda"),
    "fear_day": ("bezpeci_den", "Bezpečí ve dne"),
    "fear_night": ("bezpeci_noc", "Bezpečí v noci"),
    "heat_neg": ("teplo", "Tepelný komfort"),
    "traffic_nuisance": ("klid", "Klid od dopravy"),
}
LAYER_TARGET = {"celkove": "overall_neg", "noc": "fear_night", "horko": "heat_neg", "hluk": "traffic_nuisance"}


def _volume() -> pd.DataFrame:
    p = PROCESSED / "volume_v1.parquet"
    v = pd.read_parquet(p if p.exists() else PROCESSED / "volume_v0.parquet")
    return v[["edge_id", "aadt_est", "heavy_share_est"]]


def _str(x):
    return x if isinstance(x, str) and x and x.lower() != "nan" else None


# Orientation aids drawn on top of the basemap: places people navigate by.
LANDMARKS = {  # label: substrings of the OSM name (first hit wins)
    "Horní náměstí": ["Horní náměstí"],
    "Hlavní nádraží": [],  # taken from the station node, railway land areas are huge
    "Fakultní nemocnice": ["Fakultní nemocnice Olomouc"],
    "Šantovka": ["Galerie Šantovka"],
    "Výstaviště Flora": ["Výstaviště Flora"],
    "Katedrála sv. Václava": ["Katedrála svatého Václava", "katedrála sv. Václava"],
    "Andrův stadion": ["Andrův stadion"],
    "Přírodovědecká fakulta UP": ["Přírodovědecká fakulta"],
    "Svatý Kopeček": ["Svatý Kopeček"],
}
PARKS = ["Bezručovy sady", "Smetanovy sady", "Čechovy sady", "Botanická zahrada"]


def context_layers(web) -> None:
    """context.geojson: landmarks, parks, districts, tram lines and tram stops from the OSM extract."""
    import osmium
    import shapely

    from ..config import BBOX, raw_dir

    lon0, lat0, lon1, lat1 = BBOX
    inside = lambda lon, lat: lon0 < lon < lon1 and lat0 < lat < lat1  # noqa: E731
    pbf = str(raw_dir("osm") / "olomoucky-latest.osm.pbf")
    wkb = osmium.geom.WKBFactory()
    feats: list[dict] = []
    seen: set[str] = set()

    def point(kind, name, lon, lat, **extra):
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                      "properties": {"k": kind, "name": name, **extra}})

    fp = osmium.FileProcessor(pbf).with_areas().with_filter(osmium.filter.EntityFilter(osmium.osm.AREA))
    for a in fp:
        name = a.tags.get("name", "")
        if not name:
            continue
        lab = next((k for k, pats in LANDMARKS.items() if any(p.lower() in name.lower() for p in pats)), None)
        kind = "landmark" if lab else ("park" if name in PARKS else None)
        lab = lab or name
        if kind is None or lab in seen:
            continue
        try:
            g = shapely.from_wkb(wkb.create_multipolygon(a)).representative_point()
        except RuntimeError:
            continue
        if inside(g.x, g.y):
            seen.add(lab)
            point(kind, lab, g.x, g.y)

    stops: dict[str, list[tuple[float, float]]] = {}
    fp = osmium.FileProcessor(pbf).with_locations().with_filter(osmium.filter.KeyFilter("railway", "place", "name"))
    for o in fp:
        t = o.tags
        if o.is_node():
            loc = o.location
            if not loc.valid() or not inside(loc.lon, loc.lat):
                continue
            name = t.get("name", "")
            if t.get("place") in ("suburb", "quarter", "neighbourhood", "village") and name:
                point("district", name, loc.lon, loc.lat, rank=1 if t.get("place") in ("suburb", "village") else 2)
            elif t.get("railway") == "tram_stop" and name:
                stops.setdefault(name, []).append((loc.lon, loc.lat))
            elif t.get("railway") == "station" and "hlavní nádraží" in name.lower() and "Hlavní nádraží" not in seen:
                seen.add("Hlavní nádraží")
                point("landmark", "Hlavní nádraží", loc.lon, loc.lat)
            else:
                lab = next((k for k, pats in LANDMARKS.items() if pats and any(p.lower() in name.lower() for p in pats)),
                           None)
                if lab and lab not in seen:
                    seen.add(lab)
                    point("landmark", lab, loc.lon, loc.lat)
        elif o.is_way() and t.get("railway") == "tram":
            try:
                coords = [(round(n.location.lon, 6), round(n.location.lat, 6)) for n in o.nodes]
            except osmium.InvalidLocationError:
                continue
            if any(inside(x, y) for x, y in coords):
                feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
                              "properties": {"k": "tram"}})
    for name, pts in stops.items():
        point("stop", name, float(np.mean([p[0] for p in pts])), float(np.mean([p[1] for p in pts])))
    (web / "context.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats},
                                                    ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    kinds = pd.Series([f["properties"]["k"] for f in feats]).value_counts().to_dict()
    print("context", kinds, "landmarks", sorted(n for n in seen))


def _section_volume(d: gpd.GeoDataFrame) -> np.ndarray:
    """Vehicles across the whole road: a one-way carriageway of a dual road gets its twin's volume added."""
    from scipy.spatial import cKDTree

    g = d.geometry.to_crs(32633).values
    vol = d.aadt_est.fillna(0).to_numpy(dtype=float)
    out = vol.copy()
    idx = np.where((d.oneway.fillna(0).to_numpy() != 0) & d.name.notna().to_numpy())[0]
    if len(idx) < 2:
        return out
    mids = np.array([g[i].interpolate(0.5, normalized=True).coords[0] for i in idx])
    ang = np.array([np.arctan2(g[i].coords[-1][1] - g[i].coords[0][1], g[i].coords[-1][0] - g[i].coords[0][0])
                    for i in idx])
    names = d.name.to_numpy()
    tree = cKDTree(mids)
    for k, i in enumerate(idx):
        best = 0.0
        for j in tree.query_ball_point(mids[k], 45):
            o = idx[j]
            if o == i or names[o] != names[i]:
                continue
            diff = abs((ang[k] - ang[j] + np.pi) % (2 * np.pi) - np.pi)
            if diff > np.radians(120):
                best = max(best, vol[o])
        out[i] = vol[i] + best
    return out


def _num(x, nd=1):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return None
    return round(float(x), nd)


def main() -> None:
    e = gpd.read_parquet(PROCESSED / "graph_edges.parquet",
                         columns=["edge_id", "u", "v", "name", "ref", "highway", "junction", "in_city", "lanes_total",
                                  "maxspeed_kmh", "oneway", "length_m", "geometry"])
    # segments OSM leaves unnamed (a bridge with only its road number, a ramp, a roundabout) get the name of
    # the street they continue, or a description; worked out on the whole network so ends outside the map count
    from ..features.names import infer_names

    names, kinds = infer_names(e.to_crs(32633))
    e["name"], e["name_kind"] = names.where(names.notna(), None), kinds
    e_all = e
    e = e[e.in_city & e.highway.isin(WEB_CLASSES)].copy()
    # street stretches (features/stretches.py): a named street only goes on where it goes straight on
    from ..features.stretches import build as build_stretches

    st = build_stretches(e.to_crs(32633))
    st[["edge_id", "stretch", "name"]].to_parquet(PROCESSED / "stretches.parquet", index=False)
    e = e.merge(st[["edge_id", "stretch"]], on="edge_id", how="left")
    f = pd.read_parquet(PROCESSED / "segment_features.parquet")
    # tree canopy (features/canopy.py) and July shade and sky (features/sun.py), when they were computed
    for extra in ("canopy_edges.parquet", "sun_edges.parquet", "trees_aerial_edges.parquet"):
        if (PROCESSED / extra).exists():
            f = f.merge(pd.read_parquet(PROCESSED / extra), on="edge_id", how="left")
    p = pd.read_parquet(PROCESSED / "perception_pred.parquet")
    t = pd.read_parquet(PROCESSED / "perception_targets.parquet")
    v = _volume()
    dup = [c for c in f.columns if c in e.columns and c != "edge_id"]
    d = e.merge(f.drop(columns=dup), on="edge_id", how="left").merge(p, on="edge_id", how="left") \
        .merge(v, on="edge_id", how="left").merge(t, on="edge_id", how="left")

    d["aadt_section"] = _section_volume(d)

    # perception class per layer: quintiles of the predicted score (same scheme as the maps)
    for layer, target in LAYER_TARGET.items():
        q = d[f"pred_{target}"].rank(pct=True).fillna(0.5)
        d[f"c_{layer}"] = np.minimum((q * 5).astype(int), 4)

    feats = []
    for r in d.itertuples():
        coords = [[round(x, 6), round(y, 6)] for x, y in r.geometry.coords]
        cls = r.highway.replace("_link", "")
        feats.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {
                "id": int(r.edge_id), "n": r.name if isinstance(r.name, str) else None,
                # a description ("Holická, nájezd", "Silnice II/635"), not a street name: left out of the search
                **({"d": 1} if r.name_kind in ("ramp", "roundabout", "road") else {}),
                "s": int(r.stretch),
                # one-way: the replay's moving traffic runs one way only (along the drawn line)
                **({"o": int(r.oneway)} if r.oneway in (1, -1) else {}),
                "h": r.highway, "m": cls in MAIN,
                "a": int(round(r.aadt_section)),
                "c": [int(getattr(r, f"c_{k}")) for k in LAYER_TARGET],
            },
        })
    web = processed_dir() / "web"
    web.mkdir(exist_ok=True)
    (web / "roads.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats},
                                                  ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # closures from the city portal, cleaned (features/closures_clean.py): typed from their text, duplicates
    # from the two feeds merged, each line laid onto the street it names
    from ..features.closures_clean import clean

    roads = e_all[e_all.highway.str.replace("_link", "").isin(
        ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
         "pedestrian", "service"])].to_crs(32633)
    raw = gpd.read_parquet(RAW / "closures_city" / "closures.parquet").to_crs(32633)
    c = clean(raw, roads)
    # the road edges each closure takes out (closures_clean.covered_edges), so the replay and the simulation
    # can take exactly those out
    from ..features.closures_clean import covered_edges

    car = roads[roads.highway.str.replace("_link", "") != "pedestrian"][["edge_id", "name", "highway", "geometry"]]
    covered = [covered_edges(g, ok, m, car) for g, ok, m in zip(c.geometry, c.snapped, c.misto)]
    c["edges"] = covered
    c = c.to_crs(4326)
    print("closures", len(raw), "records ->", len(c), "closures,", int(c.snapped.sum()), "laid onto their street;",
          c.typ.value_counts().to_dict())
    cf = []
    for r in c.itertuples():
        g = json.loads(gpd.GeoSeries([r.geometry]).to_json())["features"][0]["geometry"]
        cf.append({"type": "Feature", "geometry": g, "properties": {
            "misto": _str(r.misto), "typ": _str(r.typ), "od": _str(r.od), "do": _str(r.do), "mhd": bool(r.mhd),
            "popis": (r.popis or "")[:240], "edges": r.edges}})
    (web / "closures.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": cf}, allow_nan=False,
                                                     ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    context_layers(web)

    # fact packets
    x = pd.read_parquet(PROCESSED / "perception_explain.parquet")
    x = x[x.edge_id.isin(d.edge_id)]
    factors: dict[int, dict] = {}
    for (eid, target), g in x.groupby(["edge_id", "target"]):
        key = TARGETS[target][0]
        if key == "klid":
            continue  # calm from traffic is the street's noise (models/noise.py), told from the traffic itself
        # only what may be offered as a cause (features/labels.py PLAUSIBLE), at most six
        factors.setdefault(int(eid), {})[key] = [
            {"feature": row.feature, "label": FEATURE_CS.get(row.feature, (row.feature, ""))[0],
             "unit": FEATURE_CS.get(row.feature, ("", ""))[1], "value": _num(row.value, 2),
             # model scores "unpleasantness"; the UI shows the inverse, so flip the sign
             "points": _num(-row.contribution * 100, 1)}
            for row in g.sort_values("rank").itertuples() if plausible(row.feature, row.value, key)
        ][:6]
    city = {"lamps_per_100m": _num(f.lamps_per_100m.mean()), "green_share_50m": _num(f.green_share_50m.mean() * 100)}
    for k in ("canopy_15m", "shade_pm_15m", "shade_day_15m"):
        if k in f:
            city[k] = _num(f[k].mean() * 100, 0)
    rep = json.loads((PROCESSED / "perception.report.json").read_text())
    city["model_mae"] = {TARGETS[t][0]: round(m["mae_oof"] * 100, 1) for t, m in rep["targets"].items()}
    # how far the traffic model is from the national count, out of fold (models/volume.py), for the notes
    vrep = PROCESSED / "volume_v1.report.json"
    if vrep.exists():
        census = json.loads(vrep.read_text()).get("cv", {}).get("by_source", {}).get("census", {}).get("v1_oof", {})
        if census.get("median_abs_pct_err") is not None:
            city["traffic_err_pct"] = int(round(100 * census["median_abs_pct_err"]))
    # what people wrote near each segment (features/reasons_edges.py): counts by reason in four scopes,
    # and a few neutral paraphrases for the language model
    rpath = PROCESSED / "reasons_explain.json"
    reasons = json.loads(rpath.read_text()) if rpath.exists() else {}

    def reasons_of(eid: int) -> dict:
        r = reasons.get(str(eid), {})
        out = {sc: {"n": v["n"], "top": sorted(v["cats"].items(), key=lambda kv: -kv[1])[:4]}
               for sc, v in r.items() if sc in ("all", "day", "night", "heat") and v.get("n")}
        if r.get("gists"):
            out["gists"] = r["gists"]
        return out

    # what each street stretch is like (features/descriptions.py), when it has been written
    dpath = PROCESSED / "descriptions.json"
    profiles = json.loads(dpath.read_text()) if dpath.exists() else {}

    facts = {}
    for r in d.itertuples():
        facts[str(int(r.edge_id))] = {
            "id": int(r.edge_id), "name": r.name if isinstance(r.name, str) else None, "stretch": int(r.stretch),
            "ref": r.road_number if isinstance(r.road_number, str) else (r.ref if isinstance(r.ref, str) else None),
            "highway": r.highway, "administrator": r.administrator if isinstance(r.administrator, str) else None,
            "lanes": _num(r.lanes_total, 0), "maxspeed": _num(r.maxspeed_kmh, 0), "length_m": _num(r.length_m, 0),
            "traffic": {"aadt_model": int(round(r.aadt_est)) if pd.notna(r.aadt_est) else None,
                        "aadt_section": int(round(r.aadt_section)) if pd.notna(r.aadt_est) else None,
                        "dual": bool(r.aadt_section > (r.aadt_est or 0) + 1),
                        "census_aadt": _num(r.census_aadt, 0), "census_heavy": _num(r.census_aadt_heavy, 0),
                        "census_section": r.census_section if isinstance(r.census_section, str) else None,
                        "heavy_share": _num((r.heavy_share_est or 0) * 100, 1),
                        # day noise 25 m from this carriageway (RLS-90), behind the "klid od dopravy" score
                        "noise_db": _num(getattr(r, "noise_db", None), 0)},
            "scores": {TARGETS[tg][0]: int(round(100 - getattr(r, f"pred_{tg}") * 100))
                       for tg in TARGETS if pd.notna(getattr(r, f"pred_{tg}"))},
            "evidence": {"pleasant": int(r.n50_pleasant or 0), "unpleasant": int(r.n50_unpleasant or 0),
                         "unsafe": int(r.n50_unsafe_any or 0), "fear_night": int(r.n50_fear_night or 0),
                         "fear_day": int(r.n50_fear_day or 0), "heat_unpleasant": int(r.n50_heat_unpleasant or 0),
                         "traffic_nuisance": int(r.n50_traffic_nuisance or 0)},
            "context": {"lamps_per_100m": _num(r.lamps_per_100m), "green_share_50m": _num(r.green_share_50m * 100, 0),
                        "accidents_25m": int(r.acc_25m or 0), "pt_departures_150m": int(r.pt_departures_150m or 0),
                        "residents_150m": int(r.residents_150m or 0), "trees_per_100m": _num(r.trees_per_100m),
                        # shares in % (tree crowns and July shade within about 15 m), sky view 0..1
                        **{k: _num(getattr(r, k) * 100, 0) for k in ("canopy_15m", "shade_pm_15m", "shade_day_15m")
                           if hasattr(r, k) and pd.notna(getattr(r, k))},
                        **({"sky_15m": _num(r.sky_15m, 2)} if hasattr(r, "sky_15m") and pd.notna(r.sky_15m) else {})},
            "factors": factors.get(int(r.edge_id), {}),
            "reasons": reasons_of(int(r.edge_id)),
            **({"profile": profiles[str(int(r.stretch))]} if str(int(r.stretch)) in profiles else {}),
        }
    payload = {"city": city, "edges": facts}
    (web / "facts.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    sizes = {n: round((web / n).stat().st_size / 1e6, 1) for n in ("roads.geojson", "closures.geojson", "facts.json")}
    print(f"roads {len(feats)}, closures {len(cf)}, facts {len(facts)}; MB {sizes}")


if __name__ == "__main__":
    main()

"""Static features per mapped street segment (inputs to models M1 traffic volume and M3 perception).

One row per segment of the planner map (in-city, WEB_CLASSES), keyed by edge_id.
Everything is computed in metres (EPSG:32633). Traffic volume itself is added later by model M1.

Run: uv run python -I -m deoroadant.features.segment_features
"""

from __future__ import annotations

import re

import geopandas as gpd
import numpy as np
import osmium
import pandas as pd
import shapely

from ..config import CRS_WGS84, CRS_WORK, PROCESSED, processed_dir, raw_dir
from ..export.network import WEB_CLASSES

HIGHWAY_RANK = {
    "motorway": 8, "trunk": 7, "primary": 6, "secondary": 5, "tertiary": 4, "unclassified": 3,
    "residential": 2, "living_street": 1, "pedestrian": 0, "cycleway": 0,
}
SURFACE_GROUP = {
    "asphalt": "asphalt", "concrete": "concrete", "concrete:plates": "concrete", "paving_stones": "paving",
    "sett": "cobbles", "cobblestone": "cobbles", "unhewn_cobblestone": "cobbles", "compacted": "unpaved",
    "gravel": "unpaved", "fine_gravel": "unpaved", "ground": "unpaved", "dirt": "unpaved", "grass": "unpaved",
    "unpaved": "unpaved", "paved": "asphalt",
}
SMOOTHNESS = {"excellent": 0, "good": 1, "intermediate": 2, "bad": 3, "very_bad": 4, "horrible": 5, "very_horrible": 6}
SIDEWALK_STATE = {"Bezvadný": 0, "Dobrý": 1, "Vyhovující": 2, "Nedostatečný": 3}
ADMIN_RSD = "ŘSD"
ADMIN_SSOK = "SSOK (Olomoucký kraj)"
ADMIN_CITY = "město Olomouc"


# ----------------------------------------------------------------------------- helpers


def _read(source: str, name: str) -> gpd.GeoDataFrame:
    g = gpd.read_parquet(raw_dir(source) / f"{name}.parquet")
    g = g[g.geometry.notna() & ~g.geometry.is_empty]
    return g.to_crs(CRS_WORK)


def pairs_within(seg: gpd.GeoDataFrame, other: gpd.GeoDataFrame, dist: float) -> tuple[np.ndarray, np.ndarray]:
    """(segment index, other index) for every pair closer than dist metres."""
    o_idx, s_idx = seg.sindex.query(other.geometry, predicate="dwithin", distance=dist)
    return s_idx, o_idx


def count_within(seg, other, dist, weights=None) -> np.ndarray:
    s, o = pairs_within(seg, other, dist)
    w = None if weights is None else np.asarray(weights, dtype=float)[o]
    return np.bincount(s, weights=w, minlength=len(seg))


def per100m(values: np.ndarray, length: np.ndarray) -> np.ndarray:
    return values / np.maximum(length, 20.0) * 100.0


def nearest_value(points: gpd.GeoSeries, other: gpd.GeoDataFrame, col: str, max_dist: float):
    j = gpd.sjoin_nearest(
        gpd.GeoDataFrame(geometry=points.values, crs=CRS_WORK), other[[col, "geometry"]],
        max_distance=max_dist, how="left", distance_col="_d",
    )
    j = j[~j.index.duplicated()]
    return j[col].values, j["_d"].values


def refs(value) -> set[str]:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return set()
    out = set()
    for part in re.split(r"[;,]", str(value)):
        p = re.sub(r"\s+", "", part).upper()
        p = re.sub(r"^(I+/|II/|III/)", "", p)
        if p:
            out.add(p)
    return out


def road_no(value) -> str:
    """Census/ULS road id → comparable token: 'D35' stays, '635   H' → '635'."""
    s = re.sub(r"\s+", " ", str(value)).strip().upper()
    return s.split(" ")[0]


def runs_along(seg, line, min_cos: float = 0.8) -> bool:
    """Does the street piece run the same way as the ŘSD line where it lies? Checked at several points along
    the piece, so a curve counts; a piece the line only crosses (Schweitzerova over Velkomoravská) does not
    take that road's number or count."""
    if line is None or seg.length <= 0:
        return False
    if line.geom_type == "MultiLineString":
        line = min(line.geoms, key=lambda ln: ln.distance(seg))
    same = 0
    fracs = (0.5,) if seg.length < 20 else (0.1, 0.3, 0.5, 0.7, 0.9)
    for t in fracs:
        x = t * seg.length
        p, q = seg.interpolate(max(0.0, x - 5)), seg.interpolate(min(seg.length, x + 5))
        d = line.project(seg.interpolate(x))
        a, b = line.interpolate(max(0.0, d - 10)), line.interpolate(min(line.length, d + 10))
        v, w = np.array([q.x - p.x, q.y - p.y]), np.array([b.x - a.x, b.y - a.y])
        n = np.linalg.norm(v) * np.linalg.norm(w)
        same += bool(n > 0 and abs(float(v @ w)) / n >= min_cos)
    return same * 2 > len(fracs)


def unknown_refs(seg_refs: pd.Series, seg_geom: gpd.GeoSeries, rn: gpd.GeoDataFrame, radius: float = 300) -> np.ndarray:
    """OSM road numbers that no ŘSD road within `radius` carries: a tagging slip (Velkomoravská is I/35 but
    tagged 635;646), treated as no number at all."""
    by_road = rn.dissolve(by="road").geometry
    out = np.zeros(len(seg_refs), dtype=bool)
    for i, (sr, g) in enumerate(zip(seg_refs, seg_geom)):
        if sr:
            out[i] = not any(r in by_road.index and by_road[r].distance(g) <= radius for r in sr)
    return out


# ----------------------------------------------------------------------------- OSM greenery


def osm_green(pbf: str, bounds_wgs: tuple[float, float, float, float]) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Tree points and green-area polygons from the OSM extract."""
    minx, miny, maxx, maxy = bounds_wgs
    trees = []
    fp = osmium.FileProcessor(pbf).with_filter(osmium.filter.TagFilter(("natural", "tree")))
    for o in fp:
        if o.is_node() and minx <= o.location.lon <= maxx and miny <= o.location.lat <= maxy:
            trees.append((o.location.lon, o.location.lat))
    wkb = osmium.geom.WKBFactory()
    green_tags = (("leisure", "park"), ("landuse", "grass"), ("landuse", "forest"), ("natural", "wood"),
                  ("leisure", "garden"), ("landuse", "recreation_ground"), ("natural", "scrub"))
    polys = []
    fp = (
        osmium.FileProcessor(pbf)
        .with_areas(osmium.filter.TagFilter(*green_tags))
        .with_filter(osmium.filter.EntityFilter(osmium.osm.AREA))
    )
    for a in fp:
        tags = dict(a.tags)
        if not any(tags.get(k) == v for k, v in green_tags):
            continue
        try:
            geom = shapely.from_wkb(wkb.create_multipolygon(a))
        except RuntimeError:
            continue
        b = geom.bounds
        if b[2] < minx or b[0] > maxx or b[3] < miny or b[1] > maxy:
            continue
        polys.append(geom)
    t = gpd.GeoDataFrame(geometry=gpd.points_from_xy([x for x, _ in trees], [y for _, y in trees]), crs=CRS_WGS84)
    p = gpd.GeoDataFrame(geometry=polys, crs=CRS_WGS84)
    return t.to_crs(CRS_WORK), p.to_crs(CRS_WORK)


# ----------------------------------------------------------------------------- build


def build() -> pd.DataFrame:
    edges = gpd.read_parquet(PROCESSED / "graph_edges.parquet")
    seg = edges[edges.in_city & edges.highway.isin(WEB_CLASSES)].to_crs(CRS_WORK).reset_index(drop=True)
    nodes = gpd.read_parquet(PROCESSED / "graph_nodes.parquet")
    L = seg.length_m.values
    mids = seg.geometry.interpolate(0.5, normalized=True)
    f = pd.DataFrame({"edge_id": seg.edge_id.values, "length_m": L})

    # --- OSM attributes
    f["highway"] = seg.highway.values
    f["road_rank"] = seg.highway.map(lambda h: HIGHWAY_RANK.get(h.replace("_link", ""), 2)).values
    f["is_link"] = seg.highway.str.endswith("_link").values
    lanes = seg.lanes_total.astype(float)
    f["lanes_tagged"] = lanes.notna().values
    default_lanes = pd.Series(np.where(seg.oneway != 0, 1, 2), index=seg.index)
    f["lanes"] = (
        lanes.fillna(seg.groupby("highway").lanes_total.transform("median").astype(float)).fillna(default_lanes).values
    )
    f["maxspeed_kmh"] = seg.maxspeed_kmh.values
    f["oneway"] = (seg.oneway != 0).values
    f["surface"] = seg.surface.map(lambda s: SURFACE_GROUP.get(s, "other" if isinstance(s, str) else "unknown")).values
    f["smoothness"] = seg.smoothness.map(SMOOTHNESS).values
    f["lit_tag"] = seg.lit.map({"yes": 1.0, "no": 0.0, "24/7": 1.0, "automatic": 1.0}).values
    f["sidewalk_tag"] = seg.sidewalk.map(lambda s: None if s is None else float(s not in ("no", "none"))).values
    f["cycleway_tag"] = seg.cycleway.notna().values | (seg.highway == "cycleway").values
    f["signals_on"] = seg.n_interior_signals.values
    f["crossings_on"] = seg.n_interior_crossings.values
    f["calming_on"] = seg.n_traffic_calming.values
    f["bridge"] = seg.bridge.values
    f["car_ok"] = seg.car_ok.values
    f["truck_ok"] = seg.truck_ok.values
    f["maxweight_t"] = seg.maxweight_t.values
    nd = nodes.set_index("node_id")
    for end in ("u", "v"):
        f[f"{end}_degree"] = nd.loc[seg[end], "car_degree"].values
        f[f"{end}_signal"] = nd.loc[seg[end], "traffic_signals"].values
    f["intersections_at_ends"] = (f.u_degree >= 3).astype(int) + (f.v_degree >= 3).astype(int)

    # --- network importance
    c = pd.read_parquet(PROCESSED / "link_centrality.parquet")
    cmax = c.groupby("edge_id")[[x for x in c.columns if x.startswith("betweenness")]].max()
    for col in cmax.columns:
        f[col] = f.edge_id.map(cmax[col]).fillna(0).values

    # --- lights, sidewalks
    lamps = _read("city", "verejne_osvetleni")
    # lamps stand at the kerb, so a wide street needs a wider reach from its centre line (four lanes and
    # a tram track put them 25 to 35 m out); 20 m for ordinary streets
    reach = np.clip(10 + 5 * f["lanes"].to_numpy(dtype=float), 20, 35)
    s_i, o_i = pairs_within(seg, lamps, 35)
    d = shapely.distance(seg.geometry.values[s_i], lamps.geometry.values[o_i])
    keep = d <= reach[s_i]
    f["lamps_per_100m"] = per100m(np.bincount(s_i[keep], minlength=len(seg)).astype(float), L)
    sw = _read("city", "pasport_chodniky")
    sw["state"] = sw.STAV_T.str.split("-").str[0].map(SIDEWALK_STATE)
    s_i, o_i = pairs_within(seg, sw, 12)
    tmp = pd.DataFrame({"s": s_i, "area": sw.geometry.area.values[o_i], "state": sw.state.values[o_i]})
    g = tmp.groupby("s")
    f["sidewalk_m2_per_m"] = (g.area.sum().reindex(range(len(seg)), fill_value=0) / np.maximum(L, 20)).values
    f["sidewalk_worst_state"] = g.state.max().reindex(range(len(seg))).values
    f["sidewalk_mean_state"] = g.state.mean().reindex(range(len(seg))).values

    # --- buildings and people
    b = _read("city", "budova")
    b["floors"] = b.PocetPodlazi.where(b.PocetPodlazi.between(1, 40))
    b["footprint"] = b.geometry.area
    s_i, o_i = pairs_within(seg, b, 30)
    tmp = pd.DataFrame({"s": s_i, "floors": b.floors.values[o_i], "fp": b.footprint.values[o_i]})
    g = tmp.groupby("s")
    f["buildings_30m"] = g.size().reindex(range(len(seg)), fill_value=0).values
    f["floors_mean_30m"] = g.floors.mean().reindex(range(len(seg))).values
    f["floors_max_30m"] = g.floors.max().reindex(range(len(seg))).values
    buf = seg.geometry.buffer(30)
    built = b[["geometry"]].copy()
    inter = gpd.overlay(gpd.GeoDataFrame({"s": range(len(seg))}, geometry=buf, crs=CRS_WORK), built, how="intersection",
                        keep_geom_type=True)
    f["built_share_30m"] = (inter.groupby("s").geometry.apply(lambda x: x.area.sum()).reindex(range(len(seg)), fill_value=0)
                            / buf.area.values).clip(0, 1).values

    pop = _read("city", "obyv_2024_10_01")
    f["residents_150m"] = count_within(seg, pop, 150, pop.celkem.fillna(0))
    old = count_within(seg, pop, 150, pop.sum_65_.fillna(0))
    kids = count_within(seg, pop, 150, pop.sum_0_14.fillna(0))
    f["share_65plus_150m"] = np.where(f.residents_150m > 0, old / np.maximum(f.residents_150m, 1), np.nan)
    f["share_0_14_150m"] = np.where(f.residents_150m > 0, kids / np.maximum(f.residents_150m, 1), np.nan)

    # --- destinations
    poi = _read("city", "poi_merged")
    f["poi_150m"] = count_within(seg, poi, 150)
    school_types = poi.Typ.fillna("").str.contains("škola", case=False)
    f["schools_300m"] = count_within(seg, poi[school_types], 300)
    f["playgrounds_150m"] = count_within(seg, poi[poi.Typ.fillna("").str.contains("hřiště")], 150)
    health = _read("regional", "zdravotnicka_zarizeni")
    f["health_300m"] = count_within(seg, health, 300)

    # --- land price, brownfields
    price = _read("city", "cenova_mapa_2026")
    j = gpd.sjoin(gpd.GeoDataFrame(geometry=mids.values, crs=CRS_WORK), price[["cena", "geometry"]], how="left",
                  predicate="within")
    f["land_price_czk_m2"] = pd.to_numeric(j[~j.index.duplicated()].cena, errors="coerce").values
    bf = _read("city", "brownfieldy")
    f["dist_brownfield_m"] = np.minimum(mids.distance(bf.union_all()).values, 2000)

    # --- greenery (OSM trees + green areas; microzone tree cover below)
    bounds = tuple(seg.to_crs(CRS_WGS84).total_bounds)
    trees, green = osm_green(str(raw_dir("osm") / "olomoucky-latest.osm.pbf"), bounds)
    f["trees_per_100m"] = per100m(count_within(seg, trees, 15), L)
    gbuf = gpd.GeoDataFrame({"s": range(len(seg))}, geometry=seg.geometry.buffer(50), crs=CRS_WORK)
    gi = gpd.overlay(gbuf, green, how="intersection", keep_geom_type=True)
    f["green_share_50m"] = (gi.groupby("s").geometry.apply(lambda x: x.area.sum()).reindex(range(len(seg)), fill_value=0)
                            / gbuf.area.values).clip(0, 1).values

    # --- parking supply along the street (city survey 2014-16)
    spaces = np.zeros(len(seg))
    paid = np.zeros(len(seg))
    for name in ("parkovani_podelne", "parkovani_kolme", "parkovani_sikme", "parkovani_plochy"):
        p = _read("city", name)
        n = pd.to_numeric(p.Pocet_mist, errors="coerce").fillna(0).values
        is_paid = p.Placene.astype(str).str.lower().isin(["1", "ano", "a", "true"]).values
        s_i, o_i = pairs_within(seg, p, 15)
        # split each parking feature's spaces among the segments it touches
        k = np.bincount(o_i, minlength=len(p))
        w = n[o_i] / np.maximum(k[o_i], 1)
        spaces += np.bincount(s_i, weights=w, minlength=len(seg))
        paid += np.bincount(s_i, weights=w * is_paid[o_i], minlength=len(seg))
    f["parking_spaces"] = spaces
    f["parking_per_100m"] = per100m(spaces, L)
    f["parking_paid_share"] = np.where(spaces > 0, paid / np.maximum(spaces, 1), np.nan)

    # --- land-use plan hierarchy, winter maintenance priority
    up = _read("city", "uzemni_plan_doprava_linie")
    val, _ = nearest_value(mids, up, "Druh_obj", 20)
    val = pd.Series(val).fillna("")
    f["plan_main_network"] = val.eq("základní komunikační síť města").values
    f["plan_supra_city"] = val.eq("komunikace nadměstského významu").values
    f["plan_cycle"] = val.str.startswith("cyklistická").values
    f["plan_pedestrian"] = val.eq("pěší propojení").values
    f["plan_tram"] = val.eq("tramvajová trať").values
    wm = _read("city", "zimni_udrzba_komunikace")
    val, _ = nearest_value(mids, wm, "SEQUENCE", 15)
    f["winter_priority"] = pd.Series(val).map(_winter_rank).values

    # --- administrator and national census (ŘSD road network + CSD 2025)
    rn = _read("rsd", "road_network")
    rn["road"] = rn.SILNICE.map(road_no)
    rn["admin"] = np.where(rn.SPRAVCE1.astype(str) == "110", ADMIN_SSOK, ADMIN_RSD)
    j = gpd.sjoin_nearest(gpd.GeoDataFrame({"s": range(len(seg))}, geometry=mids.values, crs=CRS_WORK),
                          rn[["road", "admin", "KOD_TR_KOM", "geometry"]], max_distance=20, how="left", distance_col="d")
    j = j[~j.index.duplicated()]
    seg_refs = seg.ref.map(refs)
    # a road number OSM got wrong counts as none; either way the piece must run along the ŘSD line
    no_ref = seg_refs.map(len).eq(0).values | unknown_refs(seg_refs, seg.geometry, rn)
    main_class = seg.highway.str.split("_").str[0].isin(["motorway", "trunk", "primary", "secondary", "tertiary"]).values
    rn_line = [rn.geometry.loc[int(k)] if pd.notna(k) else None for k in j.index_right.values]
    ok = np.array([
        isinstance(r, str) and (r in sr or (nr and mc and d < 10)) and runs_along(sg, ln)
        for r, sr, nr, mc, d, sg, ln in zip(j.road.values, seg_refs, no_ref, main_class, j.d.values, seg.geometry, rn_line)
    ])
    public_city = seg.car_ok.values | seg.highway.isin(["pedestrian", "living_street"]).values
    f["administrator"] = np.where(ok, j.admin.values, np.where(public_city, ADMIN_CITY, None))
    f["road_number"] = np.where(ok, j.road.values, None)

    cs = _read("rsd", "census_2025_sections")
    cs["road"] = cs.PSILNICE.map(road_no)
    cs = cs[cs.SV > 0]
    j = gpd.sjoin_nearest(gpd.GeoDataFrame({"s": range(len(seg))}, geometry=mids.values, crs=CRS_WORK),
                          cs[["CIS_SU", "road", "SV", "TV", "O", "DOD", "A", "M", "CYKLISTE", "geometry"]],
                          max_distance=20, how="left", distance_col="d")
    j = j[~j.index.duplicated()]
    cs_line = [cs.geometry.loc[int(k)] if pd.notna(k) else None for k in j.index_right.values]
    ok = np.array([isinstance(r, str) and (r in sr or (nr and d < 8)) and runs_along(sg, ln)
                   for r, sr, nr, d, sg, ln in zip(j.road.values, seg_refs, no_ref, j.d.values, seg.geometry, cs_line)])
    for src, dst in [("CIS_SU", "census_section"), ("SV", "census_aadt"), ("TV", "census_aadt_heavy"),
                     ("O", "census_aadt_cars"), ("A", "census_aadt_bus")]:
        f[dst] = np.where(ok, j[src].values, None)
    for col in ("census_aadt", "census_aadt_heavy", "census_aadt_cars", "census_aadt_bus"):
        f[col] = pd.to_numeric(f[col], errors="coerce")

    # --- accidents 2023-2026 within 25 m
    acc = _read("accidents", "accidents")
    injured = (acc[["p13a_n", "p13b_n", "p13c_n"]].fillna(0).sum(axis=1) > 0).values
    f["acc_25m"] = count_within(seg, acc, 25)
    f["acc_injury_25m"] = count_within(seg, acc, 25, injured)
    f["acc_pedestrian_25m"] = count_within(seg, acc, 25, (acc.n_pedestrians.fillna(0) > 0).values)
    f["acc_bike_25m"] = count_within(seg, acc, 25, (acc.veh_n_bike.fillna(0) > 0).values)
    f["acc_heavy_truck_25m"] = count_within(seg, acc, 25, (acc.veh_n_truck_heavy.fillna(0) > 0).values)

    # --- public transport: weekday departures at stops within 150 m
    f["pt_departures_150m"] = count_within(seg, *_pt_departures())
    f["pt_stops_150m"] = count_within(seg, _read("gtfs", "stops_geo"), 150)

    # --- micro-zone context (61 zones)
    mz = _read("microzones", "mikrozony_v2")
    keep = ["id", "name", "TreeCoverDensity_AVG", "Termal_MEAN", "PopGrid_Denni", "PopGrid_Nocni",
            "Plocha_mikrozony_km2", "PocetParkMist"]
    j = gpd.sjoin(gpd.GeoDataFrame(geometry=mids.values, crs=CRS_WORK), mz[keep + ["geometry"]], how="left",
                  predicate="within")
    j = j[~j.index.duplicated()]
    f["zone_id"] = j["id"].values
    f["zone_name"] = j["name"].values
    f["zone_tree_cover"] = j.TreeCoverDensity_AVG.values
    f["zone_surface_temp"] = j.Termal_MEAN.values
    area = j.Plocha_mikrozony_km2.astype(float).values
    f["zone_day_pop_density"] = j.PopGrid_Denni.astype(float).values / area
    f["zone_night_pop_density"] = j.PopGrid_Nocni.astype(float).values / area
    f["zone_day_night_ratio"] = j.PopGrid_Denni.astype(float).values / np.maximum(j.PopGrid_Nocni.astype(float).values, 1)
    return f


def _winter_rank(v) -> float:
    """City winter-maintenance order → 1 (gritted first, main routes) … 5 (not maintained)."""
    if not isinstance(v, str):
        return np.nan
    s = v.lower()
    if "velkokapacitní" in s:
        return 1.0
    if s.startswith("ii."):
        return 2.0
    if s.startswith("iii."):
        return 3.0
    if s.startswith("iv."):
        return 4.0
    if "neudržováno" in s:
        return 5.0
    return np.nan


def _pt_departures():
    """Stops with the number of departures on a representative weekday (Wed 2026-11-18)."""
    d = raw_dir("gtfs")
    stops = _read("gtfs", "stops_geo")
    st = pd.read_parquet(d / "stop_times.parquet", columns=["trip_id", "stop_id"])
    trips = pd.read_parquet(d / "trips.parquet", columns=["trip_id", "service_id"])
    day = pd.Timestamp("2026-11-18")
    active: set = set()
    if (d / "calendar.parquet").exists():
        cal = pd.read_parquet(d / "calendar.parquet")
        start = pd.to_datetime(cal.start_date.astype(str))
        end = pd.to_datetime(cal.end_date.astype(str))
        on = (cal["wednesday"].astype(int) == 1) & (start <= day) & (end >= day)
        active |= set(cal.loc[on, "service_id"])
    if (d / "calendar_dates.parquet").exists():
        cd = pd.read_parquet(d / "calendar_dates.parquet")
        cd = cd[pd.to_datetime(cd.date.astype(str)) == day]
        active |= set(cd.loc[cd.exception_type.astype(int) == 1, "service_id"])
        active -= set(cd.loc[cd.exception_type.astype(int) == 2, "service_id"])
    t = trips[trips.service_id.isin(active)]
    dep = st[st.trip_id.isin(t.trip_id)].groupby("stop_id").size()
    stops["departures"] = stops.stop_id.map(dep).fillna(0).values
    return stops, 150, stops.departures.values


def main() -> None:
    f = build()
    out = processed_dir() / "segment_features.parquet"
    f.to_parquet(out, index=False)
    num = f.select_dtypes("number")
    print(f"segments {len(f)}, columns {len(f.columns)} -> {out}")
    print("coverage (non-null share):")
    cov = f.notna().mean().round(2)
    print(cov[cov < 1].to_string())
    print(num[["lamps_per_100m", "trees_per_100m", "green_share_50m", "residents_150m", "parking_spaces",
               "pt_departures_150m", "acc_25m", "census_aadt"]].describe().round(1).to_string())
    print("administrator:", f.administrator.value_counts(dropna=False).to_dict())


if __name__ == "__main__":
    main()

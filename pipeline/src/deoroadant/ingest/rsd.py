"""ŘSD geoportal: national traffic census 2025 (joined to road lines) and the road network
with property administrators, for okres Olomouc plus anything crossing the city bbox.

Outputs (data/raw/rsd/):
  census_2025_sections.parquet   census sections (lines), original fields + checks
  census_points_l0.parquet       start/end points of census sections
  census_points_l1.parquet       counter stations
  census_points_l2.parquet       sections taking values from a neighbouring section
  road_network.parquet           motorways + class I/II/III road sections with `layer`,
                                 decoded `spravce*_name`, `cestmistr_name`, `kod_tr_kom_name`
  domains.json                   coded-value domains of the road-network layers

Run: uv run python -I -m deoroadant.ingest.rsd
"""

from __future__ import annotations

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

from ..config import BBOX, OKRES_OLOMOUC_NUTS, raw_dir
from ..net import arcgis_layer_info, arcgis_query_all, get_json, save_table, write_json
from .manifest import Manifest

BASE = "https://geoportal.rsd.cz/arcgis/rest/services"
CENSUS = f"{BASE}/ScitaniDopravy/MapServer"
ULS = f"{BASE}/WMS_ULS/MapServer"
ROAD_LAYERS = {3: "dalnice", 7: "silnice_I", 9: "silnice_II", 11: "silnice_III"}
TRUCK_PARTS = ["LN", "SN", "SNP", "TN", "TNP", "NSN", "A", "Z"]  # TV = sum of these
LICENCE_CENSUS = "CC BY-SA 4.0"
LICENCE_ULS = "unstated (ŘSD public geoportal)"


def _ids(layer_url: str, where: str, bbox: bool = False) -> set[int]:
    params = {"where": where, "returnIdsOnly": "true", "f": "json"}
    if bbox:
        params.update(
            geometry=",".join(map(str, BBOX)),
            geometryType="esriGeometryEnvelope",
            inSR="4326",
            spatialRel="esriSpatialRelIntersects",
        )
    return set(get_json(f"{layer_url}/query", params).get("objectIds") or [])


def _fetch_okres_or_bbox(layer_url: str, admin_field: str) -> gpd.GeoDataFrame:
    """Features of okres Olomouc plus features of neighbouring districts that cross the city bbox."""
    ids = _ids(layer_url, f"{admin_field}='{OKRES_OLOMOUC_NUTS}'") | _ids(layer_url, "1=1", bbox=True)
    where = f"OBJECTID IN ({','.join(map(str, sorted(ids)))})"
    return arcgis_query_all(layer_url, where=where, out_sr=4326)


def _flag_bbox(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    gdf["in_bbox"] = gdf.geometry.intersects(box(*BBOX))
    return gdf


def census(man: Manifest) -> gpd.GeoDataFrame:
    out = raw_dir("rsd")
    url = f"{CENSUS}/3"
    gdf = _fetch_okres_or_bbox(url, "PADMINJ")
    gdf = _flag_bbox(gdf)
    gdf["in_okres"] = gdf["PADMINJ"].eq(OKRES_OLOMOUC_NUTS)

    # Consistency checks on the published totals (keep originals, add checks).
    num = gdf[TRUCK_PARTS + ["O", "DOD", "M", "TV", "SV", "TNV"]].apply(pd.to_numeric, errors="coerce")
    gdf["tv_calc"] = num[TRUCK_PARTS].sum(axis=1)
    gdf["sv_calc"] = num["O"] + num["DOD"] + num["TV"] + num["M"]
    gdf["tv_ok"] = gdf["tv_calc"].eq(num["TV"])
    gdf["sv_ok"] = gdf["sv_calc"].eq(num["SV"])
    gdf["tnv_tv_ratio"] = (num["TNV"] / num["TV"].where(num["TV"] > 0)).round(3)
    gdf["tnv_flag"] = "TNV undefined (~2x TV); do not use, build truck totals from LN..NSN"
    gdf["no_count"] = num["SV"].fillna(0).eq(0)

    save_table(gdf, out / "census_2025_sections.parquet")
    n_ok_tv, n_ok_sv = int(gdf["tv_ok"].sum()), int(gdf["sv_ok"].sum())
    print(
        f"census: {len(gdf)} sections ({int(gdf['in_okres'].sum())} in okres CZ0712, "
        f"{int(gdf['in_bbox'].sum())} cross city bbox); zero-count sections {int(gdf['no_count'].sum())}"
    )
    print(f"  TV == sum(LN..Z): {n_ok_tv}/{len(gdf)};  SV == O+DOD+TV+M: {n_ok_sv}/{len(gdf)}")
    print(f"  TNV/TV median {gdf['tnv_tv_ratio'].median():.2f} (min {gdf['tnv_tv_ratio'].min()}, max {gdf['tnv_tv_ratio'].max()})")
    print(f"  road classes PKOD_TR_K: {gdf['PKOD_TR_K'].value_counts().sort_index().to_dict()}")
    man.add(
        name="census_2025_sections.parquet",
        url=url,
        rows=len(gdf),
        time_from="2025-01-01",
        time_to="2025-12-31",
        note=(
            f"where PADMINJ='{OKRES_OLOMOUC_NUTS}' OR intersects city bbox; outSR=4326. "
            f"TV check ok {n_ok_tv}/{len(gdf)}, SV check ok {n_ok_sv}/{len(gdf)}; TNV ~2xTV, undefined -> flagged"
        ),
    )

    ids = sorted(gdf["CIS_SU"].dropna().unique())
    in_list = ",".join(f"'{i}'" for i in ids)
    for layer in (0, 1, 2):
        lurl = f"{CENSUS}/{layer}"
        name = arcgis_layer_info(lurl).get("name", "")
        pts = arcgis_query_all(lurl, where=f"CIS_SU IN ({in_list})", out_sr=4326)
        fname = f"census_points_l{layer}.parquet"
        save_table(pts, out / fname)
        print(f"  layer {layer} ({name}): {len(pts)} points")
        man.add(name=fname, url=lurl, rows=len(pts), note=f"{name}; CIS_SU in the census sections above")
    return gdf


def _domains(info: dict) -> dict[str, dict]:
    doms = {}
    for f in info.get("fields", []):
        dom = f.get("domain") or {}
        if dom.get("type") == "codedValue":
            doms[f["name"]] = {str(cv["code"]): cv["name"] for cv in dom["codedValues"]}
    return doms


def road_network(man: Manifest) -> gpd.GeoDataFrame:
    out = raw_dir("rsd")
    frames, all_domains = [], {}
    for layer, label in ROAD_LAYERS.items():
        url = f"{ULS}/{layer}"
        info = arcgis_layer_info(url)
        doms = _domains(info)
        all_domains[f"{layer}_{label}"] = doms
        gdf = _fetch_okres_or_bbox(url, "ADMINJ")
        gdf.insert(0, "layer", label)
        gdf.insert(1, "layer_id", layer)
        for fld in ["SPRAVCE1", "SPRAVCE2", "SPRAVCE31", "SPRAVCE32", "SPRAVCE4", "CESTMISTR", "KOD_TR_KOM", "ADMINJ"]:
            if fld in gdf.columns and fld in doms:
                gdf[f"{fld.lower()}_name"] = gdf[fld].map(lambda v, d=doms[fld]: d.get(str(v)) if pd.notna(v) else None)
        print(f"  ULS layer {layer} {label}: {len(gdf)} sections; SPRAVCE1 {gdf['spravce1_name'].value_counts().to_dict()}")
        frames.append(gdf)
    net = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs=4326)
    if "DAT_ZAZNAM" in net.columns:  # epoch ms -> ISO date
        net["DAT_ZAZNAM"] = pd.to_datetime(net["DAT_ZAZNAM"], unit="ms", errors="coerce")
    net = _flag_bbox(net)
    net["in_okres"] = net["ADMINJ"].eq(OKRES_OLOMOUC_NUTS)
    save_table(net, out / "road_network.parquet")
    write_json(all_domains, out / "domains.json")
    print(f"road network: {len(net)} sections, {int(net['in_bbox'].sum())} cross city bbox")
    man.add(
        name="road_network.parquet",
        url=f"{ULS}/{{3,7,9,11}}",
        rows=len(net),
        note=f"where ADMINJ='{OKRES_OLOMOUC_NUTS}' OR intersects city bbox; SPRAVCE* decoded from layer domains (domains.json)",
    )
    man.add(name="domains.json", url=ULS, note="coded-value domains per layer")
    return net


def main() -> None:
    man = Manifest(
        source="rsd",
        title="ŘSD: celostátní sčítání dopravy 2025 + silniční síť se správci",
        provider="Ředitelství silnic a dálnic ČR (geoportal.rsd.cz)",
        licence=f"census: {LICENCE_CENSUS}; road network: {LICENCE_ULS}",
        catalogue_id="C1, C1b",
    )
    census(man)
    road_network(man)
    print(man.save())


if __name__ == "__main__":
    main()

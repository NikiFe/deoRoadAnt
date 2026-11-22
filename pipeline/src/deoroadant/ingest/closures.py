"""City of Olomouc traffic closures (C2a): https://api-cmsol1.olomouc.eu/mapa/dopravni-uzavirky?zdroj=gis|rucni

Both sources return only the closures valid now or in the future (odKdy/archive parameters are ignored,
checked 2026-11-20), so every run stores a dated snapshot and appends to a cumulative archive that grows
with repeated runs. Geometry: the GeoJSON LineString in `geometrie` (`pozice` is only a label point).
Licence unstated (city website).

Outputs (data/raw/closures_city/):
  closures_gis.parquet, closures_rucni.parquet   current snapshot per source (GeoParquet, WGS84)
  closures.parquet                               merged, deduplicated (gis preferred; rucni-only rows kept)
  archive.parquet                                all rows ever seen (key: source + id), first/last seen
  snapshots/<UTC stamp>_<source>.json            raw responses

Run: uv run python -I -m deoroadant.ingest.closures
"""

from __future__ import annotations

from datetime import datetime, timezone

import geopandas as gpd
import pandas as pd
from shapely.geometry import shape

from .. import net
from ..config import CRS_WGS84, raw_dir
from .manifest import Manifest

SOURCE = "closures_city"
URL = "https://api-cmsol1.olomouc.eu/mapa/dopravni-uzavirky"
SOURCES = ["gis", "rucni"]


def fetch(source: str, stamp: str, out) -> gpd.GeoDataFrame:
    data = net.get_json(URL, params={"zdroj": source, "odKdy": "2020-01-01"})
    net.write_json(data, out / "snapshots" / f"{stamp}_{source}.json")
    if not (data.get("hlavicka") or {}).get("uspech", True):
        raise RuntimeError(f"{source}: {data.get('hlavicka')}")
    rows = []
    for u in data.get("uzavirky") or []:
        u = dict(u)
        geom = u.pop("geometrie", None)
        poz = u.pop("pozice", None) or {}
        prilohy = u.pop("prilohy", None)
        u["id"] = str(u["id"])
        u["pozice_lat"] = poz.get("lat") / 1e7 if poz.get("lat") else None  # stored as int degrees × 1e7
        u["pozice_lon"] = poz.get("lon") / 1e7 if poz.get("lon") else None
        u["n_prilohy"] = len(prilohy or [])
        u["geometry"] = shape(geom) if geom else None
        rows.append(u)
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_WGS84)
    for c in ["platnostOdCas", "platnostDoCas"]:
        if c in gdf:
            gdf[c] = pd.to_datetime(gdf[c], utc=True, format="ISO8601")
    if "vytvoreno" in gdf:  # local wall time (Europe/Prague)
        gdf["vytvoreno"] = (pd.to_datetime(gdf["vytvoreno"]).dt.tz_localize("Europe/Prague", ambiguous="NaT",
                                                                          nonexistent="NaT").dt.tz_convert("UTC"))
    gdf["source"] = source
    return gdf


def dedupe(gis: gpd.GeoDataFrame, rucni: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Same closure entered in both systems → keep the gis row (has typ/zpusobUzavreni); key on place, validity, shape."""
    both = pd.concat([gis, rucni], ignore_index=True)
    both["_geom_key"] = both.geometry.map(lambda g: g.wkt if g is not None else "")
    both["_place"] = both["misto"].fillna("").str.strip().str.lower()
    both["_rank"] = (both["source"] != "gis").astype(int)
    key = ["_place", "platnostOdCas", "platnostDoCas", "_geom_key"]
    both = both.sort_values("_rank")
    agg = both.groupby(key, dropna=False, sort=False).agg(
        sources=("source", lambda s: ",".join(sorted(set(s)))),
        ids=("id", lambda s: ",".join(s)),
    ).reset_index()
    first = both.drop_duplicates(key, keep="first")
    merged = first.merge(agg, on=key, how="left").drop(columns=["_geom_key", "_place", "_rank"])
    return gpd.GeoDataFrame(merged, geometry="geometry", crs=CRS_WGS84).reset_index(drop=True)


def main() -> None:
    out = raw_dir(SOURCE)
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    man = Manifest(source=SOURCE, title="Dopravní uzavírky – mapa města Olomouce", provider="statutární město Olomouc",
                   licence="unstated (city website)", catalogue_id="C2a")
    frames = {}
    for s in SOURCES:
        gdf = fetch(s, stamp, out)
        gdf["retrieved_at"] = pd.Timestamp(now)
        frames[s] = gdf
        net.save_table(gdf, out / f"closures_{s}.parquet")
        man.add(name=f"closures_{s}.parquet", url=f"{URL}?zdroj={s}", rows=len(gdf),
                time_from=str(gdf.platnostOdCas.min()), time_to=str(gdf.platnostDoCas.max()),
                note="snapshot of currently valid/announced closures")
        print(f"{s}: {len(gdf)} closures, valid {gdf.platnostOdCas.min()} → {gdf.platnostDoCas.max()}")

    merged = dedupe(frames["gis"], frames["rucni"])
    net.save_table(merged, out / "closures.parquet")
    man.add(name="closures.parquet", url=URL, rows=len(merged), note="gis + rucni deduplicated; sources/ids list the merged rows")
    print(f"merged: {len(merged)} unique ({merged.sources.value_counts().to_dict()})")

    # cumulative archive across runs
    arch_path = out / "archive.parquet"
    cur = pd.concat(frames.values(), ignore_index=True)
    cur["first_seen"] = cur["retrieved_at"]
    cur["last_seen"] = cur["retrieved_at"]
    if arch_path.exists():
        old = gpd.read_parquet(arch_path)
        cur = cur.merge(old[["source", "id", "first_seen"]].rename(columns={"first_seen": "_fs"}), on=["source", "id"], how="left")
        cur["first_seen"] = cur["_fs"].fillna(cur["first_seen"])
        cur = cur.drop(columns="_fs")
        keep_old = old.merge(cur[["source", "id"]], on=["source", "id"], how="left", indicator=True)
        keep_old = old[(keep_old["_merge"] == "left_only").to_numpy()]
        cur = pd.concat([keep_old, cur], ignore_index=True)
    arch = gpd.GeoDataFrame(cur, geometry="geometry", crs=CRS_WGS84)
    net.save_table(arch, arch_path)
    man.add(name="archive.parquet", url=URL, rows=len(arch), note="every (source, id) seen by any run, with first/last seen")
    man.save()
    print(f"archive: {len(arch)} rows")


if __name__ == "__main__":
    main()

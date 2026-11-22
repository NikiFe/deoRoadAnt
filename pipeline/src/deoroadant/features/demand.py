"""Trip ends for the traffic simulation (src/assign.rs).

Two kinds of demand points (data/processed/demand_points.parquet):

- cells: a 400 m grid over the city. `res` = residents (address register 2024), `day` = the micro-zone's day
  population spread over the zone by non-residential floor space, `truck` = floor space of large halls
  (warehouses, factories, big retail), which generate deliveries.
- gateways: where a main road crosses the city boundary. `vol` = vehicles per weekday on that road from the
  traffic model (both directions), `heavy` = truck share, `through` = assumed share of traffic that crosses
  the city without stopping (by road class).

The simulation scales internal trips so the assigned baseline matches the traffic model on counted roads.

Run: uv run python -I -m deoroadant.features.demand
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from ..config import CRS_WORK, PROCESSED, RAW, processed_dir

CELL = 400.0
MAIN = ["motorway", "trunk", "primary", "secondary", "tertiary"]
THROUGH = {"motorway": 0.6, "trunk": 0.4, "primary": 0.2, "secondary": 0.08, "tertiary": 0.04}


def cells(city) -> pd.DataFrame:
    addr = gpd.read_parquet(RAW / "city" / "obyv_2024_10_01.parquet", columns=["celkem", "geometry"]).to_crs(CRS_WORK)
    bld = gpd.read_parquet(RAW / "city" / "budova.parquet",
                           columns=["PocetBytu", "PocetPodlazi", "ZastavenaPlocha", "geometry"]).to_crs(CRS_WORK)
    zones = gpd.read_parquet(RAW / "microzones" / "mikrozony_v2.parquet",
                             columns=["id", "PopGrid_Denni", "geometry"]).to_crs(CRS_WORK)
    poi = gpd.read_parquet(RAW / "city" / "poi_merged.parquet", columns=["geometry"]).to_crs(CRS_WORK)

    bld = bld[bld.geometry.notna()].copy()
    floors = bld.PocetPodlazi.fillna(1).clip(1, 20)
    area = bld.ZastavenaPlocha.fillna(bld.geometry.area)
    nonres = bld.PocetBytu.fillna(0) <= 0
    bld["nonres_floor"] = np.where(nonres, area * floors, 0.0)
    bld["truck_floor"] = np.where(nonres & (area > 1500), area, 0.0)
    bld["geometry"] = bld.geometry.representative_point()

    def cell_id(g):
        return (np.floor(g.x / CELL).astype(int).astype(str) + "_" + np.floor(g.y / CELL).astype(int).astype(str))

    addr["cell"] = cell_id(addr.geometry)
    bld["cell"] = cell_id(bld.geometry)
    poi["cell"] = cell_id(poi.geometry)
    df = pd.concat([
        addr.groupby("cell").celkem.sum().rename("res"),
        bld.groupby("cell")[["nonres_floor", "truck_floor"]].sum(),
        poi.groupby("cell").size().rename("poi"),
    ], axis=1).fillna(0)
    ij = df.index.str.split("_", expand=True)
    df["x"] = (ij.get_level_values(0).astype(int) + 0.5) * CELL
    df["y"] = (ij.get_level_values(1).astype(int) + 0.5) * CELL
    pts = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df.x, df.y), crs=CRS_WORK)
    pts = pts[pts.within(city.buffer(200).iloc[0])]
    # day population: each zone's daytime people spread over its cells by non-residential floor space,
    # with a share left at homes (people working or studying at home, visits)
    pts = gpd.sjoin(pts, zones, how="left", predicate="within").drop(columns="index_right")
    pts["w_day"] = pts.nonres_floor + 300 * pts.poi + 40 * pts.res
    zsum = pts.groupby("id").w_day.transform("sum")
    pts["day"] = np.where(zsum > 0, pts.PopGrid_Denni.fillna(0) * pts.w_day / zsum, 0.0)
    pts = pts[(pts.res > 0) | (pts.day > 1) | (pts.truck_floor > 0)]
    out = pts.to_crs(4326)
    return pd.DataFrame({"kind": "cell", "name": out.index, "lon": out.geometry.x, "lat": out.geometry.y,
                         "res": out.res.astype(float), "day": out.day.astype(float),
                         "truck": out.truck_floor.astype(float), "vol": 0.0, "heavy": 0.0, "through": 0.0})


def gateways(city) -> pd.DataFrame:
    e = gpd.read_parquet(PROCESSED / "graph_edges.parquet",
                         columns=["edge_id", "name", "ref", "highway", "oneway", "geometry"])
    e = e[e.highway.isin(MAIN)].to_crs(CRS_WORK)
    v = pd.read_parquet(PROCESSED / "volume_v1.parquet")[["edge_id", "aadt_est", "heavy_share_est"]]
    e = e.merge(v, on="edge_id", how="left")
    ring = city.boundary
    cross = e[e.geometry.crosses(ring.iloc[0]) | e.geometry.intersects(ring.iloc[0])].copy()
    rows = []
    poly = city.iloc[0]
    for r in cross.itertuples():
        a, b = shapely.Point(r.geometry.coords[0]), shapely.Point(r.geometry.coords[-1])
        outer = a if not poly.contains(a) else b
        rows.append({"road": r.ref if isinstance(r.ref, str) else (r.name if isinstance(r.name, str) else r.highway),
                     "highway": r.highway, "oneway": r.oneway != 0, "x": outer.x, "y": outer.y,
                     "vol": r.aadt_est if pd.notna(r.aadt_est) else 0.0,
                     "heavy": r.heavy_share_est if pd.notna(r.heavy_share_est) else 0.1})
    g = pd.DataFrame(rows)
    # one gateway per road crossing: merge pieces within 400 m (dual carriageways, split segments)
    out = []
    for road, grp in g.groupby("road"):
        grp = grp.copy()
        used = np.zeros(len(grp), bool)
        for i in range(len(grp)):
            if used[i]:
                continue
            d = np.hypot(grp.x.to_numpy() - grp.x.iloc[i], grp.y.to_numpy() - grp.y.iloc[i])
            m = (d < 400) & ~used
            used |= m
            part = grp[m]
            # carriageways of a dual road each carry one direction; a two-way piece already has both
            vol = part.vol.sum() if part.oneway.all() and len(part) > 1 else part.vol.max()
            out.append({"name": road, "highway": part.highway.iloc[0], "x": part.x.mean(), "y": part.y.mean(),
                        "vol": vol, "heavy": float(np.average(part.heavy, weights=part.vol + 1))})
    gw = pd.DataFrame(out)
    gw = gw[gw.vol >= 500]
    pts = gpd.GeoSeries(gpd.points_from_xy(gw.x, gw.y), crs=CRS_WORK).to_crs(4326)
    return pd.DataFrame({"kind": "gateway", "name": gw.name.values, "lon": pts.x.values, "lat": pts.y.values,
                         "res": 0.0, "day": 0.0, "truck": 0.0, "vol": gw.vol.values, "heavy": gw.heavy.fillna(0.1).values,
                         "through": gw.highway.map(THROUGH).fillna(0.05).values})


def main() -> None:
    city = gpd.read_parquet(PROCESSED / "city_boundary.parquet").to_crs(CRS_WORK).geometry
    c = cells(city)
    g = gateways(city)
    out = pd.concat([c, g], ignore_index=True)
    out.to_parquet(processed_dir() / "demand_points.parquet", index=False)
    print(f"cells {len(c)}: residents {c.res.sum():,.0f}, day population {c.day.sum():,.0f}, "
          f"truck floor {c.truck.sum() / 1e6:.2f} km²")
    print(f"gateways {len(g)}: {g.vol.sum():,.0f} vehicles/weekday")
    print(g.sort_values("vol", ascending=False)[["name", "vol", "heavy", "through"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()

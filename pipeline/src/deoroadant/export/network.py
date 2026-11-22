"""Export the road graph for the Rust backend and the web map.

- data/processed/net_links.parquet: directed links (plain columns, no geometry) for routing.
- data/processed/net_nodes.parquet: node coordinates and signal flags.
- data/processed/web/edges.geojson: in-city segments for the map (rounded coordinates).

Run after features.graph: uv run python -I -m deoroadant.export.network
"""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd

from ..config import PROCESSED, processed_dir

# Streets shown on the planner map. Service roads, footways and paths stay in the routing graph
# (walk/bike) but are left off the map to keep the GeoJSON small.
WEB_CLASSES = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
    "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street",
    "pedestrian", "cycleway",
}


def directed_links(edges: pd.DataFrame, nodes: pd.DataFrame) -> pd.DataFrame:
    signal_nodes = set(nodes.loc[nodes.traffic_signals, "node_id"])
    base = edges[
        [
            "edge_id", "u", "v", "oneway", "lanes_fwd", "lanes_bwd", "length_m", "maxspeed_kmh",
            "cap_per_lane_vph", "highway", "car_ok", "truck_ok", "truck_destination_only", "bike_ok",
            "walk_ok", "n_interior_signals", "in_city",
        ]
    ].copy()
    base["cap_per_lane_vph"] = base["cap_per_lane_vph"].fillna(0)

    def one_dir(df: pd.DataFrame, forward: bool) -> pd.DataFrame:
        out = pd.DataFrame(
            {
                "edge_id": df.edge_id.astype("int64"),
                "dir": np.int8(1 if forward else -1),
                "from_node": (df.u if forward else df.v).astype("int64"),
                "to_node": (df.v if forward else df.u).astype("int64"),
                "lanes": (df.lanes_fwd if forward else df.lanes_bwd).fillna(1).clip(lower=1).astype("int16"),
                "length_m": df.length_m.astype("float32"),
                "maxspeed_kmh": df.maxspeed_kmh.astype("float32"),
                "cap_per_lane_vph": df.cap_per_lane_vph.astype("float32"),
                "highway": df.highway.astype(str),
                "in_city": df.in_city.astype(bool),
                "truck_destination_only": df.truck_destination_only.astype(bool),
                "walk_ok": df.walk_ok.astype(bool),
            }
        )
        # oneway applies to motor traffic; cyclists follow it unless the way allows contraflow (handled later)
        motor_allowed = (df.oneway == 0) | (df.oneway == (1 if forward else -1))
        out["car_ok"] = (df.car_ok & motor_allowed).values
        out["truck_ok"] = (df.truck_ok & motor_allowed).values
        out["bike_ok"] = (df.bike_ok & motor_allowed).values
        end = df.v if forward else df.u
        out["signals"] = (df.n_interior_signals + end.isin(signal_nodes).astype(int)).astype("int16").values
        return out

    links = pd.concat([one_dir(base, True), one_dir(base, False)], ignore_index=True)
    links = links[links.car_ok | links.truck_ok | links.bike_ok | links.walk_ok].reset_index(drop=True)
    links.insert(0, "link_id", np.arange(len(links), dtype="int32"))
    return links


def _str_or_none(v) -> str | None:
    return None if v is None or (isinstance(v, float) and np.isnan(v)) or pd.isna(v) else str(v)


def web_geojson(edges: gpd.GeoDataFrame) -> dict:
    sel = edges[edges.in_city & edges.highway.isin(WEB_CLASSES)]
    feats = []
    for r in sel.itertuples():
        coords = [[round(x, 6), round(y, 6)] for x, y in r.geometry.coords]
        feats.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coords},
                "properties": {
                    "edge_id": int(r.edge_id),
                    "highway": r.highway,
                    "name": _str_or_none(r.name),
                    "ref": _str_or_none(r.ref),
                    "lanes": int(r.lanes_total) if pd.notna(r.lanes_total) else None,
                    "maxspeed": float(r.maxspeed_kmh),
                    "oneway": int(r.oneway),
                    "car": bool(r.car_ok),
                },
            }
        )
    return {"type": "FeatureCollection", "features": feats}


def main() -> None:
    edges = gpd.read_parquet(PROCESSED / "graph_edges.parquet")
    nodes = gpd.read_parquet(PROCESSED / "graph_nodes.parquet")
    out = processed_dir()

    links = directed_links(edges, nodes)
    links.to_parquet(out / "net_links.parquet", index=False)
    pd.DataFrame(nodes.drop(columns="geometry"))[
        ["node_id", "lon", "lat", "degree", "car_degree", "traffic_signals"]
    ].to_parquet(out / "net_nodes.parquet", index=False)

    web = out / "web"
    web.mkdir(exist_ok=True)
    gj = web_geojson(edges)
    # allow_nan=False: fail loudly instead of writing invalid JSON
    (web / "edges.geojson").write_text(
        json.dumps(gj, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8"
    )

    print(
        f"links {len(links)} (car {int(links.car_ok.sum())}, truck {int(links.truck_ok.sum())}, "
        f"bike {int(links.bike_ok.sum())}, walk {int(links.walk_ok.sum())}); nodes {len(nodes)}; "
        f"web features {len(gj['features'])} ({(web / 'edges.geojson').stat().st_size / 1e6:.1f} MB)"
    )


if __name__ == "__main__":
    main()

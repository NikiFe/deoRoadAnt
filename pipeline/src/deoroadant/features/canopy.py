"""Tree canopy along every street from the open global canopy height map (Meta and WRI, 1 m, CC BY 4.0).

OpenStreetMap maps few of Olomouc's trees: half the street segments have none at all, which made the
model and the street profiles call leafy streets bare. The canopy height map covers every metre: a
pixel counts as canopy where the trees are at least 3 m tall. For each segment:

  canopy_road   share of canopy within about 5 m of the street's line (trees over the street itself)
  canopy_15m    within about 15 m (the street and its pavements)
  canopy_50m    within about 50 m (the street's surroundings)

The map is in Web Mercator (1.19 m pixels there, 0.77 m on the ground at Olomouc). Shares are box
averages around points every 5 m along each segment, worked out in horizontal bands so the city fits
in a few hundred megabytes.

Source: Tolan et al. (2024), "Very high resolution canopy height maps from RGB imagery", tile 120213220,
s3://dataforgood-fb-data/forests/v1/alsgedi_global_v6_float/chm/.
Run: uv run python -m deoroadant.features.canopy  ->  data/processed/canopy_edges.parquet
"""

from __future__ import annotations

import math

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import Window
from scipy.ndimage import uniform_filter

from ..config import PROCESSED, RAW

TILE = RAW / "canopy_meta" / "chm_120213220.tif"
OUT = PROCESSED / "canopy_edges.parquet"
TALL_M = 3  # canopy: trees at least this tall
STEP_M = 5.0  # sample spacing along a segment
REACH = {"canopy_road": 5.0, "canopy_15m": 15.0, "canopy_50m": 50.0}
BAND = 2048  # rows of the map at a time


def samples(seg: gpd.GeoDataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Points every 5 m (on the ground) along each segment, in the map's coordinates: owner, x, y."""
    owner, xs, ys = [], [], []
    ground = seg.to_crs(32633)
    merc = seg.to_crs(3857)
    for i, (g, m) in enumerate(zip(ground.geometry, merc.geometry)):
        n = max(2, int(g.length // STEP_M) + 1)
        for f in np.linspace(0, 1, n):
            p = m.interpolate(f, normalized=True)
            owner.append(i)
            xs.append(p.x)
            ys.append(p.y)
    return np.array(owner), np.array(xs), np.array(ys)


def build() -> pd.DataFrame:
    f = pd.read_parquet(PROCESSED / "segment_features.parquet", columns=["edge_id"])
    edges = gpd.read_parquet(PROCESSED / "graph_edges.parquet", columns=["edge_id", "geometry"])
    seg = edges[edges.edge_id.isin(f.edge_id)].reset_index(drop=True)
    owner, xs, ys = samples(seg)
    print(f"{len(seg)} segments, {len(xs)} points", flush=True)

    vals = {k: np.full(len(xs), np.nan, np.float32) for k in REACH}
    with rasterio.open(TILE) as r:
        inv = ~r.transform
        cols, rows = inv * (xs, ys)
        cols, rows = np.floor(cols).astype(int), np.floor(rows).astype(int)
        # a ground metre is 1/cos(latitude) mercator metres
        k = 1 / math.cos(math.radians(49.59))
        px = r.res[0]
        half = {name: max(1, int(round(m * k / px))) for name, m in REACH.items()}
        margin = max(half.values()) + 2
        c0, c1 = cols.min() - margin, cols.max() + margin + 1
        r0_all, r1_all = rows.min() - margin, rows.max() + margin + 1
        for b0 in range(r0_all, r1_all, BAND):
            b1 = min(b0 + BAND, r1_all)
            here = (rows >= b0) & (rows < b1)
            if not here.any():
                continue
            w0, w1 = max(0, b0 - margin), min(r.height, b1 + margin)
            chm = r.read(1, window=Window(c0, w0, c1 - c0, w1 - w0))
            tall = (chm >= TALL_M).astype(np.float32)
            rr, cc = rows[here] - w0, cols[here] - c0
            for name, h in half.items():
                share = uniform_filter(tall, size=2 * h + 1, mode="nearest")
                vals[name][here] = share[rr, cc]
            print(f"  rows {b0}..{b1}: {here.sum()} points", flush=True)

    out = pd.DataFrame({"edge_id": seg.edge_id.values})
    for name, v in vals.items():
        out[name] = pd.Series(v).groupby(owner).mean().reindex(range(len(seg))).values.round(3)
    out.to_parquet(OUT, index=False)
    return out


if __name__ == "__main__":
    o = build()
    print(o.describe().round(3).to_string())

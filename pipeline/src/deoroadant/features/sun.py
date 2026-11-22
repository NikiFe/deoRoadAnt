"""Shade and open sky along every street on a July day, from the sun-and-sky job (gpu/sun/sun.py).

  shade_day_15m   share of the daytime hours (8:00 to 19:00, 15 July) the ground within about 15 m of
                  the street spends in shade, from buildings and tree crowns
  shade_pm_15m    the same for the hot afternoon, 14:00 to 18:00
  sky_15m         the sky view factor at eye height within about 15 m: 1 open, 0 closed in

Building footprints are left out (the pavement and the street are what people walk). Averages are
box averages around points every 5 m along each segment, worked out in bands of the grid so memory
stays small.

Run: uv run python -m deoroadant.features.sun [path to sun.npz]  ->  data/processed/sun_edges.parquet
"""

from __future__ import annotations

import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.ndimage import uniform_filter

from ..config import CRS_SJTSK, CRS_WORK, PROCESSED, ROOT

OUT = PROCESSED / "sun_edges.parquet"
REACH_M = 15
STEP_M = 5.0
BAND = 2048


def build(src: Path) -> pd.DataFrame:
    z = np.load(src)
    hk = np.load(ROOT / "gpu" / "sun" / "input" / "heights.npz")
    x0, y1 = float(z["x0"]), float(z["y1"])
    hours, pm = float(z["hours"]), float(z["pm_hours"])
    layers = {"shade_day_15m": (z["shade_hours"], hours), "shade_pm_15m": (z["shade_pm_hours"], pm), "sky_15m": (z["sky"], 255.0)}
    open_ground = hk["kind"] != 1
    H, W = open_ground.shape

    f = pd.read_parquet(PROCESSED / "segment_features.parquet", columns=["edge_id"])
    edges = gpd.read_parquet(PROCESSED / "graph_edges.parquet", columns=["edge_id", "geometry"])
    seg = edges[edges.edge_id.isin(f.edge_id)].to_crs(CRS_SJTSK).reset_index(drop=True)
    length = seg.to_crs(CRS_WORK).length.values
    owner, xs, ys = [], [], []
    for i, (g, L) in enumerate(zip(seg.geometry, length)):
        n = max(2, int(L // STEP_M) + 1)
        for t in np.linspace(0, 1, n):
            q = g.interpolate(t, normalized=True)
            owner.append(i)
            xs.append(q.x)
            ys.append(q.y)
    owner = np.array(owner)
    cols = np.floor(np.array(xs) - x0).astype(int)
    rows = np.floor(y1 - np.array(ys)).astype(int)
    inside = (rows >= 0) & (rows < H) & (cols >= 0) & (cols < W)

    size = 2 * REACH_M + 1
    vals = {k: np.full(len(rows), np.nan, np.float32) for k in layers}
    for b0 in range(0, H, BAND):
        here = inside & (rows >= b0) & (rows < b0 + BAND)
        if not here.any():
            continue
        a0, a1 = max(0, b0 - REACH_M - 1), min(H, b0 + BAND + REACH_M + 1)
        mask = open_ground[a0:a1].astype(np.float32)
        den = uniform_filter(mask, size=size, mode="constant")
        rr, cc = rows[here] - a0, cols[here]
        for name, (arr, scale) in layers.items():
            num = uniform_filter(arr[a0:a1].astype(np.float32) / scale * mask, size=size, mode="constant")
            share = np.where(den > 0.05, num / np.maximum(den, 1e-6), np.nan)
            vals[name][here] = share[rr, cc]

    out = pd.DataFrame({"edge_id": seg.edge_id.values})
    for name, v in vals.items():
        out[name] = pd.Series(v).groupby(owner).mean().reindex(range(len(seg))).values.round(3)
    out.to_parquet(OUT, index=False)
    return out


if __name__ == "__main__":
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "gpu" / "sun" / "out" / "sun.npz"
    o = build(p)
    print(o.describe().round(3).to_string())

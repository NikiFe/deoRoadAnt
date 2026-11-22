"""Trees along every street from the aerial photo: the results of the GPU job (gpu/trees/trees.py).

  trees_aerial_per_100m   tree crowns (detector score 0.3 or more) whose centre is within 15 m of the
                          segment, per 100 m of it
  crown_15m               share of the area within about 15 m covered by those crowns
  green_aerial_50m        share of green within about 50 m (excess green of the photo)

The job leaves one CSV of crowns and one 1 m grid per 256 m tile of the national grid (EPSG:5514).
Shares are box averages around points every 5 m along each segment, worked out tile by tile with the
neighbouring tiles as margin, so memory stays small. A segment whose surroundings have no photo
(outside the tiles) gets no value.

Run: uv run python -m deoroadant.features.trees_aerial [path to gpu/trees/out or trees_out.zip]
  ->  data/processed/trees_aerial_edges.parquet
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.ndimage import uniform_filter

from ..config import CRS_SJTSK, CRS_WORK, PROCESSED, ROOT

OUT = PROCESSED / "trees_aerial_edges.parquet"
TILE_M = 256
SCORE = 0.3
STEP_M = 5.0
REACH = {"crown_15m": ("crown", 15), "green_aerial_50m": ("green", 50)}


def _source(arg: str | None) -> Path:
    p = Path(arg) if arg else ROOT / "gpu" / "trees" / "out"
    if p.suffix == ".zip":
        dest = PROCESSED / "trees_aerial_job"
        with zipfile.ZipFile(p) as z:
            z.extractall(dest)
        p = dest / "out"
    return p


def build(src: Path) -> pd.DataFrame:
    f = pd.read_parquet(PROCESSED / "segment_features.parquet", columns=["edge_id"])
    edges = gpd.read_parquet(PROCESSED / "graph_edges.parquet", columns=["edge_id", "geometry"])
    seg = edges[edges.edge_id.isin(f.edge_id)].to_crs(CRS_SJTSK).reset_index(drop=True)
    length = seg.to_crs(CRS_WORK).length.values

    # crowns within 15 m of each segment
    parts = [pd.read_csv(p) for p in sorted((src / "trees").glob("*.csv"))]
    crowns = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["x", "y", "score"])
    crowns = crowns[crowns.score >= SCORE]
    pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(crowns.x, crowns.y), crs=CRS_SJTSK)
    tree = pts.sindex
    count = np.zeros(len(seg))
    for i, g in enumerate(seg.geometry):
        count[i] = len(tree.query(g, predicate="dwithin", distance=15))

    # the 1 m grids, tile by tile
    grids: dict[tuple[int, int], dict[str, np.ndarray]] = {}
    for p in (src / "grid").glob("*.npz"):
        ix, iy = (int(v) for v in p.stem.split("_"))
        with np.load(p) as z:
            grids[(ix, iy)] = {"crown": z["crown"].astype(np.float32), "green": z["green"].astype(np.float32) / 255}
    covered = set(grids)

    # points every 5 m along each segment, grouped by the tile they fall in
    owner, xs, ys = [], [], []
    for i, (g, L) in enumerate(zip(seg.geometry, length)):
        n = max(2, int(L // STEP_M) + 1)
        for t in np.linspace(0, 1, n):
            q = g.interpolate(t, normalized=True)
            owner.append(i)
            xs.append(q.x)
            ys.append(q.y)
    owner, xs, ys = np.array(owner), np.array(xs), np.array(ys)
    tix, tiy = np.floor(xs / TILE_M).astype(int), np.floor(ys / TILE_M).astype(int)
    vals = {k: np.full(len(xs), np.nan, np.float32) for k in REACH}
    for key in {(a, b) for a, b in zip(tix, tiy)}:
        if key not in covered:
            continue
        sel = (tix == key[0]) & (tiy == key[1])
        for name, (layer, reach) in REACH.items():
            # the tile with its eight neighbours (a missing one counts as unknown, not as bare)
            big = np.full((3 * TILE_M, 3 * TILE_M), np.nan, np.float32)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    g = grids.get((key[0] + dx, key[1] + dy))
                    if g is not None:
                        r0 = (1 - dy) * TILE_M  # rows run north to south
                        c0 = (dx + 1) * TILE_M
                        big[r0:r0 + TILE_M, c0:c0 + TILE_M] = g[layer]
            known = ~np.isnan(big)
            size = 2 * reach + 1
            num = uniform_filter(np.where(known, big, 0), size=size, mode="constant")
            den = uniform_filter(known.astype(np.float32), size=size, mode="constant")
            share = np.where(den > 0.5, num / np.maximum(den, 1e-6), np.nan)
            col = np.floor(xs[sel] - (key[0] - 1) * TILE_M).astype(int)
            row = np.floor((key[1] + 2) * TILE_M - ys[sel]).astype(int)
            vals[name][sel] = share[np.clip(row, 0, 3 * TILE_M - 1), np.clip(col, 0, 3 * TILE_M - 1)]

    out = pd.DataFrame({"edge_id": seg.edge_id.values})
    # streets the photo does not reach get no count rather than a false zero
    reached = pd.Series(~np.isnan(vals["green_aerial_50m"])).groupby(owner).any().reindex(range(len(seg)), fill_value=False).values
    out["trees_aerial_per_100m"] = np.where(reached, count / np.maximum(length, 1) * 100, np.nan).round(2)
    for name, v in vals.items():
        out[name] = pd.Series(v).groupby(owner).mean().reindex(range(len(seg))).values.round(3)
    out.to_parquet(OUT, index=False)
    return out


if __name__ == "__main__":
    src = _source(sys.argv[1] if len(sys.argv) > 1 else None)
    o = build(src)
    print(f"{o.trees_aerial_per_100m.notna().sum()} of {len(o)} segments under the photo")
    print(o.describe().round(3).to_string())

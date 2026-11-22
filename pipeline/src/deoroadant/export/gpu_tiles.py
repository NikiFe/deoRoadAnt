"""The aerial photo tiles the GPU tree job needs: 256 m squares of the Czech national grid (EPSG:5514)
that touch any street, with 50 m around it.

Run: uv run python -m deoroadant.export.gpu_tiles  ->  gpu/trees/input/tiles.csv (ix, iy, x0, y0, x1, y1)
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import box
from shapely.strtree import STRtree

from ..config import CRS_SJTSK, PROCESSED, ROOT

TILE_M = 256
REACH_M = 50.0


def tiles() -> pd.DataFrame:
    roads = gpd.read_file(PROCESSED / "web" / "roads.geojson").to_crs(CRS_SJTSK)
    buf = roads.geometry.buffer(REACH_M)
    tree = STRtree(buf.values)
    minx, miny, maxx, maxy = buf.total_bounds
    rows = []
    for ix in range(int(np.floor(minx / TILE_M)), int(np.floor(maxx / TILE_M)) + 1):
        for iy in range(int(np.floor(miny / TILE_M)), int(np.floor(maxy / TILE_M)) + 1):
            b = box(ix * TILE_M, iy * TILE_M, (ix + 1) * TILE_M, (iy + 1) * TILE_M)
            if len(tree.query(b, predicate="intersects")):
                rows.append({"ix": ix, "iy": iy, "x0": ix * TILE_M, "y0": iy * TILE_M,
                             "x1": (ix + 1) * TILE_M, "y1": (iy + 1) * TILE_M})
    # the city centre first: a run stopped early has already done the streets that matter most
    out = pd.DataFrame(rows)
    cx, cy = (-547000, -1121700)
    out["d"] = np.hypot(out.x0 + TILE_M / 2 - cx, out.y0 + TILE_M / 2 - cy)
    return out.sort_values("d").drop(columns="d").reset_index(drop=True)


if __name__ == "__main__":
    t = tiles()
    dest = ROOT / "gpu" / "trees" / "input"
    dest.mkdir(parents=True, exist_ok=True)
    t.to_csv(dest / "tiles.csv", index=False)
    print(f"{len(t)} tiles of {TILE_M} m ({len(t) * TILE_M ** 2 / 1e6:.0f} km²) -> {dest / 'tiles.csv'}")

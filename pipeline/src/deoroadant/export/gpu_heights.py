"""The height of everything that casts a shadow, on a 1 m grid of the city, for the GPU sun-and-sky job.

  buildings   the city's building register (19 350 buildings): floors x 3.2 m + 1.5 m of roof. A third
              have no floor count; those are mostly sheds and garages (median 26 m2): under 40 m2 they
              count as 3 m, otherwise 2 floors. A floor count over 20 (the tallest building in town has
              about 20) is a typing error and is capped.
  trees       the canopy height map (Meta and WRI, 1 m): trees at least 3 m tall.

The grid is the Czech national grid (EPSG:5514), the extent of the tree job's tiles.
Run: uv run python -m deoroadant.export.gpu_heights  ->  gpu/sun/input/heights.npz
  h      height above ground in metres (uint8)
  kind   0 open ground, 1 building, 2 tree crown
  x0, y1 the grid's top-left corner, cell 1 m
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject

from ..config import CRS_SJTSK, RAW, ROOT

FLOOR_M = 3.2
ROOF_M = 1.5


def heights() -> dict:
    tiles = pd.read_csv(ROOT / "gpu" / "trees" / "input" / "tiles.csv")
    x0, x1 = int(tiles.x0.min()), int(tiles.x1.max())
    y0, y1 = int(tiles.y0.min()), int(tiles.y1.max())
    w, h = x1 - x0, y1 - y0
    tr = from_origin(x0, y1, 1.0, 1.0)

    b = gpd.read_parquet(RAW / "city" / "budova.parquet").to_crs(CRS_SJTSK)
    floors = b.PocetPodlazi.clip(upper=20)
    area = b.geometry.area
    height = np.where(floors.notna(), floors * FLOOR_M + ROOF_M, np.where(area < 40, 3.0, 2 * FLOOR_M + ROOF_M))
    b = b.assign(height=np.clip(height, 2, 255)).sort_values("height")  # the taller wins where two overlap
    bh = rasterize(zip(b.geometry, b.height), out_shape=(h, w), transform=tr, fill=0, dtype="float32")
    print(f"buildings rasterised: {len(b)}, grid {w} x {h}", flush=True)

    trees = np.zeros((h, w), np.uint8)
    with rasterio.open(RAW / "canopy_meta" / "chm_120213220.tif") as src:
        reproject(source=rasterio.band(src, 1), destination=trees, dst_transform=tr, dst_crs=CRS_SJTSK,
                  resampling=Resampling.max)
    trees[trees < 3] = 0
    kind = np.zeros((h, w), np.uint8)
    kind[trees > 0] = 2
    kind[bh > 0] = 1
    hh = np.maximum(np.round(bh), trees).clip(0, 255).astype(np.uint8)
    return {"h": hh, "kind": kind, "x0": float(x0), "y1": float(y1), "cell_m": 1.0}


if __name__ == "__main__":
    g = heights()
    dest = ROOT / "gpu" / "sun" / "input"
    dest.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(dest / "heights.npz", **g)
    k = g["kind"]
    print(f"saved {dest / 'heights.npz'}: buildings {(k == 1).mean():.1%}, tree crowns {(k == 2).mean():.1%} of the grid, "
          f"tallest {g['h'].max()} m", flush=True)

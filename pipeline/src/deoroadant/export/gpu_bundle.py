"""The heavy jobs for the GPU PC in one zip: the tree job, the model job, the pipeline's code and the
model's inputs.

Run: uv run python -m deoroadant.export.gpu_bundle  ->  gpu/deoroadant_gpu.zip
Unzipped, it has the same layout as this repository (gpu files at the top), so the model job finds the
data where the pipeline expects it (DEOROADANT_ROOT is set by model/run_model.ps1).
"""

from __future__ import annotations

import zipfile

from ..config import PROCESSED, ROOT

GPU = ROOT / "gpu"
INPUTS = ["segment_features", "volume_v1", "perception_targets", "reasons_edges", "canopy_edges", "graph_edges", "sun_edges"]


def bundle() -> None:
    dest = GPU / "deoroadant_gpu.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(GPU / "README.md", "deoroadant_gpu/README.md")
        for name in ("README.md", "requirements.txt", "requirements-directml.txt", "trees.py", "input/tiles.csv"):
            z.write(GPU / "trees" / name, f"deoroadant_gpu/trees/{name}")
        z.write(GPU / "model" / "run_model.ps1", "deoroadant_gpu/model/run_model.ps1")
        src = ROOT / "pipeline" / "src"
        for p in sorted(src.rglob("*.py")):
            z.write(p, f"deoroadant_gpu/pipeline/src/{p.relative_to(src).as_posix()}")
        for name in INPUTS:
            p = PROCESSED / f"{name}.parquet"
            if not p.exists():
                raise SystemExit(f"missing {p}: run its step first")
            z.write(p, f"deoroadant_gpu/data/processed/{name}.parquet")
    print(f"{dest} ({dest.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    bundle()

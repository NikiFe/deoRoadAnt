"""Bring the GPU PC's results in: model_out.zip from gpu/model/run_model.ps1.

The current model files are copied to data/processed/before_gpu/ first; the new ones are checked (every
model loads, finds its inputs in perception_X, and predicts in range) and put back if anything is off.
Then run the export (export.web_layers) and restart the backend and the service.

Run: uv run python -m deoroadant.export.gpu_import path/to/model_out.zip
"""

from __future__ import annotations

import json
import shutil
import sys
import zipfile
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from ..config import PROCESSED

FILES = ["perception_pred.parquet", "perception_X.parquet", "perception_explain.parquet", "perception.report.json",
         "trees_aerial_edges.parquet"]
TARGETS = ["overall_neg", "fear_day", "fear_night", "heat_neg", "traffic_nuisance"]


def _backup() -> Path:
    dest = PROCESSED / "before_gpu"
    (dest / "models").mkdir(parents=True, exist_ok=True)
    for name in FILES:
        if (PROCESSED / name).exists():
            shutil.copy2(PROCESSED / name, dest / name)
    for t in TARGETS:
        p = PROCESSED / "models" / f"perception_{t}.txt"
        if p.exists():
            shutil.copy2(p, dest / "models" / p.name)
    return dest


def _restore(src: Path) -> None:
    for name in FILES:
        if (src / name).exists():
            shutil.copy2(src / name, PROCESSED / name)
        elif name == "trees_aerial_edges.parquet":
            (PROCESSED / name).unlink(missing_ok=True)
    for p in (src / "models").glob("perception_*.txt"):
        shutil.copy2(p, PROCESSED / "models" / p.name)


def check() -> dict:
    X = pd.read_parquet(PROCESSED / "perception_X.parquet")
    out = {}
    for t in TARGETS:
        b = lgb.Booster(model_file=str(PROCESSED / "models" / f"perception_{t}.txt"))
        missing = [c for c in b.feature_name() if c not in X.columns]
        if missing:
            raise ValueError(f"{t}: inputs missing from perception_X: {missing[:5]}")
        p = b.predict(X[b.feature_name()].head(500), num_threads=2)
        if not np.isfinite(p).all() or p.min() < 0 or p.max() > 1:
            raise ValueError(f"{t}: predictions out of range")
        out[t] = len(b.feature_name())
    rep = json.loads((PROCESSED / "perception.report.json").read_text())
    for t, r in rep["targets"].items():
        out[f"{t}_r2"] = r.get("weighted_r2_oof")
    return out


def bring_in(zip_path: Path) -> None:
    backup = _backup()
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            base = Path(name).name
            if base.startswith("perception_") and base.endswith(".txt"):
                (PROCESSED / "models" / base).write_bytes(z.read(name))
            elif base in FILES:
                (PROCESSED / base).write_bytes(z.read(name))
    try:
        print("checked:", check())
    except Exception as e:
        _restore(backup)
        raise SystemExit(f"the new model did not pass ({e}); the previous one is back") from e
    print(f"in; the previous files are in {backup}. Next: export.web_layers, then restart backend and service")


if __name__ == "__main__":
    bring_in(Path(sys.argv[1]))

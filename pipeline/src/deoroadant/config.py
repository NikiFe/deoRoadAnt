"""Project-wide paths and constants."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(os.environ.get("DEOROADANT_ROOT", Path(__file__).resolve().parents[3]))
DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"

# Olomouc city with a small margin: (min_lon, min_lat, max_lon, max_lat), WGS84.
BBOX = (17.15, 49.53, 17.36, 49.65)

CRS_WGS84 = "EPSG:4326"
CRS_WORK = "EPSG:32633"  # UTM 33N, metres
CRS_SJTSK = "EPSG:5514"  # Czech national grid used by some sources

# Generic client name: no personal or project-identifying details.
USER_AGENT = "deoroadant-hackathon/0.1 (open-data research)"

OKRES_OLOMOUC_NUTS = "CZ0712"
OLOMOUC_MUNICIPALITY_CODE = "500496"


def raw_dir(source: str) -> Path:
    """Own directory per source: downloaded files are untrusted data and stay isolated."""
    path = RAW / source
    path.mkdir(parents=True, exist_ok=True)
    return path


def processed_dir() -> Path:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    return PROCESSED

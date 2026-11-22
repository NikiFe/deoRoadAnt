"""Perception targets per street segment (model M3 labels).

Residents' marks from the city's perception surveys are spread onto street segments with a
Gaussian kernel (sigma ~60 m) and turned into scores in [0, 1] (higher = worse), shrunk toward
the city-wide rate where evidence is thin:

- overall_neg   unpleasant vs pleasant places (pocitová mapa a/b)
- fear_day      feeling unsafe in daylight (fear surveys "den"/"obojí" + pocitová mapa c)
- fear_night    feeling unsafe after dark ("noc"/"obojí" + pocitová mapa c)
- heat_neg      unpleasant vs pleasant on hot summer days
- traffic_nuisance  car traffic and day/night noise marks (2015 environment survey), weighted
                by how bothersome; relative to how much the place is marked at all

Notes from ingest: the per-mark aspect ratings (zelen, hluk, bezpecnost…) are constant per
respondent and are NOT used as place labels. Respondents leave ~10 marks each, so evaluation
must be grouped spatially (block_id), see models/perception.py.

Run: uv run python -I -m deoroadant.features.perception_target
"""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from ..config import CRS_WORK, PROCESSED, processed_dir, raw_dir
from ..export.network import WEB_CLASSES

SIGMA_M = 60.0
RADIUS_M = 3 * SIGMA_M
ALPHA = 2.0  # pseudo-marks pulling scores toward the city-wide rate
NEAR_M = 50.0  # raw counts "within 50 m" for explanations
BLOCK_M = 500.0  # spatial blocks for grouped cross-validation

INTENSITY = {"nejméně": 0.6, "málo": 0.8, "středně": 1.0, "moc": 1.2, "nejvíce": 1.4, "neuvedeno": 1.0}
BOTHER = {
    "neobtěžující": 0.0, "velmi málo obtěžující": 0.25, "málo obtěžující": 0.5, "mírně obtěžující": 0.75,
    "výrazně obtěžující": 1.0, "silně obtěžující": 1.25, "neuvedeno": 0.75,
}
SAFETY_2026_TRAFFIC = {"bezohlední řidiči", "přechody pro chodce", "nepřehledný úsek", "světelná signalizace", "chodníky"}


def _points(name: str) -> gpd.GeoDataFrame:
    g = gpd.read_parquet(raw_dir("perception") / f"{name}.parquet")
    g = g[g.geometry.notna() & ~g.geometry.is_empty].to_crs(CRS_WORK)
    g = g[g.geometry.geom_type == "Point"]
    return g


def load_marks() -> pd.DataFrame:
    """One row per (mark, category) with x, y in metres and a weight."""
    rows: list[pd.DataFrame] = []

    def add(g: gpd.GeoDataFrame, category: str, weight=1.0, source: str = ""):
        if len(g) == 0:
            return
        w = weight if np.ndim(weight) else np.full(len(g), float(weight))
        rows.append(
            pd.DataFrame(
                {
                    "x": g.geometry.x.values,
                    "y": g.geometry.y.values,
                    "category": category,
                    "w": np.asarray(w, dtype=float),
                    "source": source,
                }
            )
        )

    pm = _points("pocitova_mapa_body")
    add(pm[pm.typ_ident == "a"], "pleasant", source="pocitova_mapa")
    add(pm[pm.typ_ident == "b"], "unpleasant", source="pocitova_mapa")
    add(pm[pm.typ_ident == "c"], "unsafe_any", source="pocitova_mapa")
    add(pm, "exposure", source="pocitova_mapa")

    for name in ("strach_body", "pocit_nebezpeci_body"):
        g = _points(name)
        w = g["intenzita"].map(INTENSITY).fillna(1.0).values
        day = g["doba"].isin(["den", "obojí"]).values
        night = g["doba"].isin(["noc", "obojí"]).values
        add(g[day], "fear_day", w[day], name)
        add(g[night], "fear_night", w[night], name)
        add(g, "exposure", source=name)

    lt = _points("letni_teplotni_body")
    add(lt[lt.typ_ident == "a"], "heat_unpleasant", source="letni_teplotni")
    add(lt[lt.typ_ident == "b"], "heat_pleasant", source="letni_teplotni")

    zp = _points("zivotni_prostredi_body")
    tr = zp[zp.typ_ident.isin(["h", "c", "d"])]
    add(tr, "traffic_nuisance", tr["mira"].map(BOTHER).fillna(0.75).values, "zivotni_prostredi")
    add(zp, "exposure_env", source="zivotni_prostredi")

    bc = _points("bezpecna_cesta_2026")
    add(bc[bc.typ_problemu.isin(SAFETY_2026_TRAFFIC)], "safety_2026_traffic", source="bezpecna_cesta_2026")
    add(bc, "safety_2026_any", source="bezpecna_cesta_2026")

    return pd.concat(rows, ignore_index=True)


def segments() -> gpd.GeoDataFrame:
    e = gpd.read_parquet(PROCESSED / "graph_edges.parquet", columns=["edge_id", "highway", "in_city", "geometry"])
    e = e[e.in_city & e.highway.isin(WEB_CLASSES)].to_crs(CRS_WORK).reset_index(drop=True)
    return e


def kernel_sums(seg_xy: np.ndarray, marks: pd.DataFrame) -> pd.DataFrame:
    seg_tree = cKDTree(seg_xy)
    out = {}
    for cat, m in marks.groupby("category"):
        tree = cKDTree(m[["x", "y"]].values)
        sdm = seg_tree.sparse_distance_matrix(tree, RADIUS_M, output_type="coo_matrix")
        k = np.exp(-(sdm.data**2) / (2 * SIGMA_M**2)) * m["w"].values[sdm.col]
        out[f"k_{cat}"] = np.bincount(sdm.row, weights=k, minlength=len(seg_xy))
    return pd.DataFrame(out)


def near_counts(seg: gpd.GeoDataFrame, marks: pd.DataFrame) -> pd.DataFrame:
    """Marks whose nearest segment (within 50 m) is this one: plain counts for explanations."""
    out = pd.DataFrame(index=seg.index)
    for cat in ["pleasant", "unpleasant", "unsafe_any", "fear_day", "fear_night", "heat_unpleasant",
                "heat_pleasant", "traffic_nuisance", "safety_2026_traffic"]:
        m = marks[marks.category == cat]
        pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(m.x, m.y), crs=CRS_WORK)
        j = gpd.sjoin_nearest(pts, seg[["geometry"]], max_distance=NEAR_M, how="inner")
        j = j[~j.index.duplicated()]
        out[f"n50_{cat}"] = j.groupby("index_right").size().reindex(seg.index, fill_value=0).values
    return out


def shrunk_ratio(num: np.ndarray, den: np.ndarray, p0: float, alpha: float = ALPHA) -> np.ndarray:
    return (num + alpha * p0) / (den + alpha)


def build() -> pd.DataFrame:
    seg = segments()
    mids = seg.geometry.interpolate(0.5, normalized=True)
    xy = np.column_stack([mids.x.values, mids.y.values])
    marks = load_marks()

    k = kernel_sums(xy, marks)
    for col in [c for c in [f"k_{x}" for x in marks.category.unique()] if c not in k]:
        k[col] = 0.0

    tot = marks.groupby("category")["w"].sum()
    p_unpl = tot["unpleasant"] / (tot["unpleasant"] + tot["pleasant"])
    p_heat = tot["heat_unpleasant"] / (tot["heat_unpleasant"] + tot["heat_pleasant"])
    p_fd = (tot["fear_day"] + tot["unsafe_any"]) / tot["exposure"]
    p_fn = (tot["fear_night"] + tot["unsafe_any"]) / tot["exposure"]
    p_tr = tot["traffic_nuisance"] / tot["exposure_env"]

    df = pd.DataFrame({"edge_id": seg.edge_id.values})
    df["overall_neg"] = shrunk_ratio(k.k_unpleasant, k.k_unpleasant + k.k_pleasant, p_unpl)
    df["fear_day"] = shrunk_ratio(k.k_fear_day + k.k_unsafe_any, k.k_exposure, p_fd).clip(upper=1)
    df["fear_night"] = shrunk_ratio(k.k_fear_night + k.k_unsafe_any, k.k_exposure, p_fn).clip(upper=1)
    df["heat_neg"] = shrunk_ratio(k.k_heat_unpleasant, k.k_heat_unpleasant + k.k_heat_pleasant, p_heat)
    df["traffic_nuisance"] = shrunk_ratio(k.k_traffic_nuisance, k.k_exposure_env, p_tr).clip(upper=1)

    # evidence = effective number of marks behind each score (model sample weight, UI confidence)
    df["ev_overall"] = k.k_unpleasant + k.k_pleasant
    df["ev_fear"] = k.k_exposure
    df["ev_heat"] = k.k_heat_unpleasant + k.k_heat_pleasant
    df["ev_traffic"] = k.k_exposure_env
    df = pd.concat([df, k.add_prefix(""), near_counts(seg, marks).reset_index(drop=True)], axis=1)

    bx = np.floor(xy[:, 0] / BLOCK_M).astype(int)
    by = np.floor(xy[:, 1] / BLOCK_M).astype(int)
    df["block_id"] = bx * 100_000 + by

    out = processed_dir() / "perception_targets.parquet"
    df.to_parquet(out, index=False)
    meta = {
        "sigma_m": SIGMA_M, "alpha": ALPHA, "city_rates": {
            "overall_neg": p_unpl, "fear_day": p_fd, "fear_night": p_fn, "heat_neg": p_heat, "traffic_nuisance": p_tr,
        },
        "marks": marks.groupby("category").size().to_dict(),
    }
    (processed_dir() / "perception_targets.meta.json").write_text(json.dumps(meta, indent=1, default=float))
    return df


def main() -> None:
    df = build()
    cols = ["overall_neg", "fear_day", "fear_night", "heat_neg", "traffic_nuisance"]
    print(f"segments {len(df)}")
    print(df[cols].describe().round(3).to_string())
    ev = {c: f"{(df[e] >= 1).mean():.0%}" for c, e in zip(cols, ["ev_overall", "ev_fear", "ev_fear", "ev_heat", "ev_traffic"])}
    print("segments with >=1 effective mark of evidence:", ev)


if __name__ == "__main__":
    main()

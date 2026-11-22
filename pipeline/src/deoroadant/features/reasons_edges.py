"""What people wrote, per street segment: for the explanations and as inputs to the perception model.

The labelled texts (features/reasons.py) are tied back to their marks and spread onto segments two ways:

- explanation counts: marks within 100 m of a segment, by reason category, in four scopes: everything
  ("all"), fear by day ("day"), fear after dark ("night") and summer heat ("heat"); plus a few short neutral
  paraphrases for the language model. Plain counts, so the panel can say "14 značek".
- model inputs: for each perception score, the share of each reason among the reasons near the segment
  (Gaussian kernel, sigma 60 m, as the scores themselves), taken only from surveys other than the score's
  own. A fear score is never fed the fear survey's own reasons, so its accuracy is not flattered.

Run: uv run python -I -m deoroadant.features.reasons_edges
"""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from shapely.geometry import Point

from ..config import CRS_WORK, PROCESSED, processed_dir, raw_dir
from .perception_target import segments

SIGMA_M, NEAR_M, STEP_M = 60.0, 100.0, 40.0
ALPHA = 2.0

FAMILY = {
    "strach_body": "fear", "pocit_nebezpeci_body": "fear",
    "strach_z_kriminality_body": "crime", "strach_z_kriminality_polygony": "crime",
    "pocitova_mapa_body": "map", "pocitova_mapa_linie": "map", "pocitova_mapa_polygony": "map",
    "letni_teplotni_body": "heat", "letni_teplotni_polygony": "heat",
    "zimni_teplotni_body": "cold", "zimni_teplotni_polygony": "cold",
    "cyklistika_body": "bike", "mesta_na_dvou_kolech_body": "bike", "mesta_na_dvou_kolech_linie": "bike",
    "mesta_na_dvou_kolech_polygony": "bike", "bezpecna_cesta_2026": "route",
}
# the surveys each perception score is built from (features/perception_target.py): never its own inputs
OWN = {"overall_neg": {"map"}, "fear_day": {"fear", "map"}, "fear_night": {"fear", "map"}, "heat_neg": {"heat"},
       "traffic_nuisance": set()}
NEG_CATS = ["lide_bez_domova", "alkohol_drogy", "obtezovani", "kradeze_napadeni", "osvetleni", "skryta_mista",
            "automobilova_doprava", "prechody_krizovatky", "chodniky_povrchy", "cyklo_infrastruktura",
            "cistota_udrzba", "zelen_stin", "voda_ochlazeni", "vitr_chlad", "mhd_zastavky"]


def _marks() -> gpd.GeoDataFrame:
    """One row per labelled text with its geometry, family and the time of day the mark is about."""
    lab = pd.read_parquet(PROCESSED / "reasons_labels.parquet")
    parts = []
    for layer, g in lab.groupby("layer"):
        raw = gpd.read_parquet(raw_dir("perception") / f"{layer}.parquet")
        raw = raw[raw.geometry.notna() & ~raw.geometry.is_empty].to_crs(CRS_WORK)
        keep = ["OBJECTID", "geometry"] + (["doba"] if "doba" in raw.columns else [])
        m = g.merge(raw[keep], left_on="objectid", right_on="OBJECTID", how="inner")
        if "doba" not in m.columns:
            m["doba"] = None
        m["family"] = FAMILY.get(layer, "other")
        parts.append(gpd.GeoDataFrame(m, geometry="geometry", crs=CRS_WORK))
    return pd.concat(parts, ignore_index=True)


def _sample(geom) -> list[Point]:
    """A point for a point; points every 40 m along a line or on a 40 m grid in a polygon (at most 80)."""
    if geom.geom_type == "Point":
        return [geom]
    if "Line" in geom.geom_type:
        n = max(1, int(geom.length // STEP_M))
        return [geom.interpolate(i / n, normalized=True) for i in range(n + 1)]
    minx, miny, maxx, maxy = geom.bounds
    step = max(STEP_M, np.sqrt((maxx - minx) * (maxy - miny) / 80))
    pts = [Point(x, y) for x in np.arange(minx + step / 2, maxx, step) for y in np.arange(miny + step / 2, maxy, step)]
    pts = [p for p in pts if geom.contains(p)]
    return pts or [geom.representative_point()]


def build() -> pd.DataFrame:
    seg = segments()
    marks = _marks()
    marks["cat_list"] = marks["cats"].fillna("jine").str.split(",")
    neg = marks[marks.polarity == "negative"]

    # --- model inputs: kernel shares per score from the other surveys --------------------------------
    mids = seg.geometry.interpolate(0.5, normalized=True)
    seg_tree = cKDTree(np.column_stack([mids.x.values, mids.y.values]))
    rows = []  # (x, y, weight, family, category)
    for r in neg.itertuples():
        pts = _sample(r.geometry)
        w = 1.0 / len(pts)
        for p in pts:
            for c in r.cat_list:
                if c in NEG_CATS:
                    rows.append((p.x, p.y, w, r.family, c))
    pts = pd.DataFrame(rows, columns=["x", "y", "w", "family", "cat"])
    out = pd.DataFrame({"edge_id": seg.edge_id.values})

    def ksum(sub: pd.DataFrame) -> np.ndarray:
        if sub.empty:
            return np.zeros(len(seg))
        sdm = seg_tree.sparse_distance_matrix(cKDTree(sub[["x", "y"]].values), 3 * SIGMA_M, output_type="coo_matrix")
        k = np.exp(-(sdm.data ** 2) / (2 * SIGMA_M ** 2)) * sub["w"].values[sdm.col]
        return np.bincount(sdm.row, weights=k, minlength=len(seg))

    for target, own in OWN.items():
        use = pts[~pts.family.isin(own)]
        tot = ksum(use)
        city = use.groupby("cat")["w"].sum() / max(use["w"].sum(), 1e-9)
        for c in NEG_CATS:
            out[f"rs_{target}_{c}"] = (ksum(use[use.cat == c]) + ALPHA * city.get(c, 0.0)) / (tot + ALPHA)
        out[f"rs_{target}_density"] = np.log1p(tot)

    # --- explanation counts: marks within 100 m, by scope ----------------------------------------------
    # an area drawn over a whole district says nothing about one street: only places, routes and areas
    # up to 0.2 km² count here (the model inputs above still take every area, spread thin)
    neg = neg[~neg.geometry.geom_type.str.contains("Polygon") | (neg.geometry.area <= 200_000)]
    buf = gpd.GeoDataFrame({"edge_id": seg.edge_id.values}, geometry=seg.geometry.buffer(NEAR_M), crs=CRS_WORK)
    scopes = {
        "all": neg,
        "day": neg[neg.family.isin(["fear", "crime"]) & neg.doba.isin(["den", "obojí"])],
        "night": neg[neg.family.isin(["fear", "crime"]) & neg.doba.isin(["noc", "obojí"])],
        "heat": neg[neg.family == "heat"],
    }
    explain: dict[int, dict] = {}
    for scope, m in scopes.items():
        j = gpd.sjoin(m[["key", "cat_list", "gist", "geometry"]].reset_index(names="mark"), buf, predicate="intersects")
        for eid, g in j.groupby("edge_id"):
            cats = pd.Series([c for cl in g.cat_list for c in cl if c in NEG_CATS]).value_counts()
            e = explain.setdefault(int(eid), {})
            e[scope] = {"n": int(g.mark.nunique()), "cats": {k: int(v) for k, v in cats.items()}}
            if scope == "all":
                gists = g.gist.dropna().str.strip()
                gists = gists[gists.str.len() > 3].value_counts()
                e["gists"] = gists.index[:4].tolist()
    out.to_parquet(processed_dir() / "reasons_edges.parquet", index=False)
    (processed_dir() / "reasons_explain.json").write_text(json.dumps(explain, ensure_ascii=False))
    return out


def main() -> None:
    out = build()
    ex = json.loads((PROCESSED / "reasons_explain.json").read_text())
    print("segments", len(out), "with reasons nearby", sum(1 for e in ex.values() if e.get("all", {}).get("n")))
    print(out.filter(like="rs_overall_neg_").describe().T[["mean", "max"]].round(3).to_string())


if __name__ == "__main__":
    main()

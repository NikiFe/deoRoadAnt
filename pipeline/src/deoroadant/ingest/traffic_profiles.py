"""Traffic-profile counts and city weather sensors from the Olomouc Region open-data GIS (#6, #4, #26).

Two non-spatial ArcGIS tables (CC0), 15-minute rows:
- profiles: per profile (gate / street section) entries, exits, vehicle classes, speed bands
- weather:  per station pressure, humidity, wind, temperatures at several heights, radiation, rain

Paging: object ids first, then contiguous OBJECTID ranges of 2000 (= maxRecordCount); this is
exact (no offset drift) and ~0.15 s per page.

Run: uv run python -I -m deoroadant.ingest.traffic_profiles
"""

from __future__ import annotations

import argparse
import time

import pandas as pd

from .. import net
from ..config import raw_dir
from .manifest import Manifest

SOURCE = "traffic_profiles"
BASE = "https://gisint.kr-olomoucky.cz/int/rest/services/OpenData"
LAYERS = {
    "profiles": "počty_průjezdů_automobilů_dopravními_profily_v_Olomouci",
    "weather": "meteorologická_data_senzorové_sítě_města_Olomouc",
}
PAGE = 2000


def fetch_table(layer_url: str, page: int = PAGE, pause: float = 0.05) -> pd.DataFrame:
    ids_resp = net._post_form(f"{layer_url}/query", {"where": "1=1", "returnIdsOnly": "true", "f": "json"})
    oid = ids_resp.get("objectIdFieldName") or "OBJECTID"
    ids = sorted(ids_resp.get("objectIds") or [])
    frames = []
    for i in range(0, len(ids), page):
        lo, hi = ids[i], ids[min(i + page, len(ids)) - 1]
        resp = net._post_form(
            f"{layer_url}/query",
            {
                "where": f"{oid} >= {lo} AND {oid} <= {hi}",
                "outFields": "*",
                "returnGeometry": "false",
                "orderByFields": oid,
                "resultRecordCount": str(page),
                "f": "json",
            },
        )
        feats = resp.get("features", [])
        frames.append(pd.DataFrame([f["attributes"] for f in feats]))
        if resp.get("exceededTransferLimit"):
            raise RuntimeError(f"page {lo}-{hi} truncated by server")
        if (i // page) % 25 == 0:
            print(f"  {i + len(feats):>7}/{len(ids)}", flush=True)
        time.sleep(pause)
    df = pd.concat(frames, ignore_index=True)
    if len(df) != len(ids) or df[oid].duplicated().any():
        raise RuntimeError(f"expected {len(ids)} unique rows, got {len(df)}")
    return df


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    ts = pd.to_datetime(df["TIMESTAMP"], utc=True, format="ISO8601")
    cas = pd.to_datetime(df["CAS"], unit="ms", utc=True)
    mismatch = int((ts != cas).sum())
    if mismatch:
        print(f"  note: TIMESTAMP != CAS on {mismatch} rows; keeping TIMESTAMP")
    df.insert(0, "ts", ts)
    df = df.drop(columns=["TIMESTAMP", "CAS"])
    df.columns = [c.lower() for c in df.columns]
    id_col = "profil_id" if "profil_id" in df.columns else "stanice_id"
    return df.sort_values([id_col, "ts"]).reset_index(drop=True)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", choices=list(LAYERS), help="fetch one table only")
    ap.add_argument("--force", action="store_true", help="re-download even if the parquet exists")
    args = ap.parse_args(argv)

    out = raw_dir(SOURCE)
    man = Manifest(
        source=SOURCE,
        title="Počty průjezdů dopravními profily + meteorologická data senzorové sítě (Olomoucký kraj OpenData)",
        provider="Olomoucký kraj / EnCLOD (CITIQ sensors), gisint.kr-olomoucky.cz",
        licence="CC0",
        catalogue_id="#6, #4, #26",
    )
    for name, service in LAYERS.items():
        url = net.arcgis_layer_url(BASE, service, 0)
        path = out / f"{name}.parquet"
        if args.only and name != args.only:
            if path.exists():
                df = pd.read_parquet(path)
                man.add(name=path.name, url=url, rows=len(df), time_from=str(df.ts.min()), time_to=str(df.ts.max()))
            continue
        if path.exists() and not args.force:
            print(f"{name}: exists, skipping download")
            df = pd.read_parquet(path)
        else:
            print(f"{name}: downloading {url}")
            df = tidy(fetch_table(url))
            net.save_table(df, path)
        id_col = "profil_id" if name == "profiles" else "stanice_id"
        print(f"{name}: {len(df)} rows, {df[id_col].nunique()} ids, {df.ts.min()} → {df.ts.max()}")
        note = (
            "15-min; vyjezd stored as negative numbers (exits); speed/class bands only from classifying sensors"
            if name == "profiles"
            else "15-min; teplota_200/80/0/m6/m30 = air 2 m, 0.8 m, surface, -6 cm, -30 cm"
        )
        man.add(name=path.name, url=url, rows=len(df), time_from=str(df.ts.min()), time_to=str(df.ts.max()), note=note)

        # Lookup of ids → names (one row per id) for joining to sensor coordinates elsewhere.
        name_col = "profil_nazev" if name == "profiles" else "stanice_nazev"
        lut = (
            df.groupby([id_col, name_col], dropna=False)
            .agg(rows=("ts", "size"), ts_min=("ts", "min"), ts_max=("ts", "max"))
            .reset_index()
        )
        lut_path = out / f"{name}_ids.parquet"
        net.save_table(lut, lut_path)
        man.add(name=lut_path.name, url=url, rows=len(lut), note=f"distinct {id_col} with name and time span")
    man.save()


if __name__ == "__main__":
    main()

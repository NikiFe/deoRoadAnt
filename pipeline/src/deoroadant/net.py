"""HTTP helpers shared by all ingest modules.

Everything fetched here is untrusted data: it is parsed, never executed.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import geopandas as gpd
import httpx
import pandas as pd

from .config import CRS_WGS84, USER_AGENT

_client: httpx.Client | None = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(120.0, connect=20.0),
            follow_redirects=True,
            transport=httpx.HTTPTransport(retries=3),
        )
    return _client


def _with_backoff(fn, *, attempts: int = 5, base: float = 2.0):
    last: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except (httpx.HTTPStatusError, httpx.TransportError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status is not None and status < 500 and status != 429:
                raise
            last = exc
            time.sleep(base * (2**i))
    assert last is not None
    raise last


def get_json(url: str, params: dict[str, Any] | None = None) -> Any:
    def go():
        r = client().get(url, params=params)
        r.raise_for_status()
        return r.json()

    return _with_backoff(go)


def post_json(url: str, body: Any, params: dict[str, Any] | None = None) -> Any:
    def go():
        r = client().post(url, json=body, params=params)
        r.raise_for_status()
        return r.json()

    return _with_backoff(go)


def download(url: str, dest: Path, params: dict[str, Any] | None = None) -> Path:
    """Stream a file to dest (overwrites). Returns dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")

    def go():
        with client().stream("GET", url, params=params) as r:
            r.raise_for_status()
            with tmp.open("wb") as fh:
                for chunk in r.iter_bytes(1 << 20):
                    fh.write(chunk)
        tmp.replace(dest)
        return dest

    return _with_backoff(go)


def drive_download(file_id: str, dest: Path) -> Path:
    """Public Google Drive file (no login). confirm=t skips the large-file warning page."""
    return download(
        "https://drive.usercontent.google.com/download",
        dest,
        params={"id": file_id, "export": "download", "confirm": "t"},
    )


# --------------------------------------------------------------------------- ArcGIS REST


def arcgis_layer_url(base: str, service: str, layer: int, kind: str = "FeatureServer") -> str:
    """base like https://services3.arcgis.com/<org>/arcgis/rest/services; service may hold Czech letters."""
    return f"{base.rstrip('/')}/{quote(service, safe='/')}/{kind}/{layer}"


def arcgis_layer_info(layer_url: str) -> dict:
    return get_json(layer_url, {"f": "json"})


def arcgis_count(layer_url: str, where: str = "1=1") -> int:
    return int(get_json(f"{layer_url}/query", {"where": where, "returnCountOnly": "true", "f": "json"})["count"])


def arcgis_query_all(
    layer_url: str,
    where: str = "1=1",
    out_fields: str = "*",
    geometry: bool = True,
    out_sr: int = 4326,
    chunk: int = 500,
) -> gpd.GeoDataFrame | pd.DataFrame:
    """Fetch every feature of a layer, also from servers without pagination.

    Gets the object ids first, then pulls them in chunks via POST (no URL length limit).
    Returns a GeoDataFrame in WGS84 when geometry=True and the layer has geometry, else a DataFrame.
    """
    query = f"{layer_url}/query"
    ids_resp = _post_form(query, {"where": where, "returnIdsOnly": "true", "f": "json"})
    oid_field = ids_resp.get("objectIdFieldName") or "OBJECTID"
    ids = sorted(ids_resp.get("objectIds") or [])
    if not ids:
        return pd.DataFrame()

    frames: list[pd.DataFrame] = []
    has_geom = False
    for i in range(0, len(ids), chunk):
        part = ids[i : i + chunk]
        form = {
            "objectIds": ",".join(map(str, part)),
            "outFields": out_fields,
            "returnGeometry": "true" if geometry else "false",
            "outSR": str(out_sr),
            "f": "geojson" if geometry else "json",
        }
        resp = _post_form(query, form)
        if geometry:
            feats = resp.get("features", [])
            if any(f.get("geometry") for f in feats):
                has_geom = True
                frames.append(gpd.GeoDataFrame.from_features(feats, crs=CRS_WGS84))
            else:
                frames.append(pd.DataFrame([f.get("properties", {}) for f in feats]))
        else:
            frames.append(pd.DataFrame([f["attributes"] for f in resp.get("features", [])]))

    df = pd.concat(frames, ignore_index=True)
    if has_geom:
        return gpd.GeoDataFrame(df, geometry="geometry", crs=CRS_WGS84)
    return df.drop(columns=["geometry"], errors="ignore")


def _post_form(url: str, form: dict[str, str]) -> dict:
    def go():
        r = client().post(url, data=form)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict) and "error" in data:
            raise httpx.HTTPStatusError(
                f"ArcGIS error {data['error']}", request=r.request, response=httpx.Response(500)
            )
        return data

    return _with_backoff(go)


def save_table(df: pd.DataFrame, path: Path) -> Path:
    """GeoParquet for spatial frames, plain Parquet otherwise."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(df, gpd.GeoDataFrame) and df.geometry.notna().any():
        df.to_parquet(path, index=False)
    else:
        pd.DataFrame(df).drop(columns=["geometry"], errors="ignore").to_parquet(path, index=False)
    return path


def write_json(obj: Any, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    return path

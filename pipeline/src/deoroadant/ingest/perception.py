"""Perception ("pocitové") maps of Olomouc from the city ArcGIS org → data/raw/perception/.

Catalogue #30/#31 (docs/plan.md, section E). One GeoParquet per layer plus a sidecar
``<stem>.fields.json`` with the field list, coded-value domains (if any) and the value
counts of low-cardinality answer fields. The survey layers carry their answers as plain
strings without ArcGIS domains, so the value counts are what decodes them.

Decoding notes (checked 2026-11-20; none of these layers has ArcGIS coded-value domains):
- pocitova_mapa_* (2016-11 .. 2017-02): typ_ident a = pleasant public space, b = unpleasant /
  unattractive space to fix, c = feels unsafe, d = improve public transport, e = improve for
  pedestrians (all the lines), f = area to develop. The ratings architektura, zelen, hluk,
  znecisteni, lide, dostupnost_mhd, bezpecnost (nejméně < málo < středně < moc < nejvíce) answer
  question g "how much does each aspect affect whether you find a place pleasant" and are
  constant per user_id: respondent attitudes, not ratings of the marked place.
- strach_body (rok 2015-2025) / pocit_nebezpeci_body (2015-2025): doba = den | noc | obojí
  (obojí only in strach); intenzita nejméně..nejvíce or neuvedeno; duvod free text.
- strach_z_kriminality_polygony: typ_ident b = unsafe now, c = unsafe 10 years ago; doba =
  "jen po setmění" | "po celý den" | "jen za bílého dne"; intenzita mírná | střední | vysoká.
  Its points are mostly typ_ident e = where a crime event happened.
- letni_teplotni_*: typ_ident a = NOT pleasant in summer heat, b = pleasant (a few marks carry
  the other question text); zimni_teplotni_*: 1 = cold / unpleasant, 2 = pleasant in winter.
- zivotni_prostredi_*: typ_ident a..h = public-space litter, air pollution, day noise, night
  noise, smell, crime / safety, bathing water, car traffic; mira = how annoying.
  znecisteni_* repeat the typ_ident a subset of zivotni_prostredi_* (same counts): do not add both.
- mesta_na_dvou_kolech_*: points dobre_nebo_spatne, lines kvalita, polygons prijemna_nebo_neprijemna.
- datum, datum_cas, startTime, endTime are epoch milliseconds (BigInteger), kept as delivered.

The second half of this module holds the generic ArcGIS-service ingest used by
city_layers, microzones and regional as well (service probing, licence lookup in the
open-data catalogues, sidecars, date handling, bbox clipping).

Run from pipeline/:  uv run python -I -m deoroadant.ingest.perception
"""

from __future__ import annotations

import html
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import quote, unquote

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

from .. import net
from ..config import BBOX, CRS_WGS84, CRS_WORK, raw_dir
from .manifest import Manifest

CITY_ROOT = "https://services3.arcgis.com/W4pu2xsRj3cVEctz/arcgis/rest/services"
CITY_HUB = "https://opendata.olomouc.eu"
AGOL_PORTAL = "https://www.arcgis.com"

# Output stems are explicit so file names stay stable even if the city renames a layer.
PERCEPTION_SERVICES: list[tuple[str, dict[int, str] | str]] = [
    ("pocitová_mapa_Olomouce_–_body", "pocitova_mapa_body"),
    ("pocitová_mapa_Olomouce_–_linie", "pocitova_mapa_linie"),
    ("pocitová_mapa_Olomouce_–_polygony", "pocitova_mapa_polygony"),
    ("strach_v_Olomouci", {0: "strach_body", 1: "strach_objects"}),
    ("pocit_nebezpečí_v_Olomouci", "pocit_nebezpeci_body"),
    ("strach_z_kriminality_v_Olomouci_–_body", "strach_z_kriminality_body"),
    ("strach_z_kriminality_v_Olomouci_–_polygony", "strach_z_kriminality_polygony"),
    ("letní_teplotní_pocitová_mapa_Olomouce_–_body", "letni_teplotni_body"),
    ("letní_teplotní_pocitová_mapa_Olomouce_–_polygony", "letni_teplotni_polygony"),
    ("zimní_teplotní_pocitová_mapa_Olomouce_–_body", "zimni_teplotni_body"),
    ("zimní_teplotní_pocitová_mapa_Olomouce_–_polygony", "zimni_teplotni_polygony"),
    ("životní_prostředí_v_Olomouci_–_body", "zivotni_prostredi_body"),
    ("životní_prostředí_v_Olomouci_–_linie", "zivotni_prostredi_linie"),
    ("životní_prostředí_v_Olomouci_–_polygony", "zivotni_prostredi_polygony"),
    ("města_na_dvou_kolech_–_body", "mesta_na_dvou_kolech_body"),
    ("města_na_dvou_kolech_–_linie", "mesta_na_dvou_kolech_linie"),
    ("města_na_dvou_kolech_–_polygony", "mesta_na_dvou_kolech_polygony"),
    ("cyklistika_v_Olomouci_–_body", "cyklistika_body"),
    ("cyklistika_v_Olomouci_–_linie", "cyklistika_linie"),
    ("znecisteni_verejnych_prostranstvi_body", "znecisteni_body"),
    ("znecisteni_verejnych_prostranstvi_linie", "znecisteni_linie"),
    ("znecisteni_verejnych_prostranstvi_poly", "znecisteni_polygony"),
    ("olomoucké_čtvrti", "olomoucke_ctvrti"),
    ("projekt_bezepecna_cesta_2026_view", "bezpecna_cesta_2026"),
]


def main() -> int:
    specs = [
        LayerSpec(name, layers=target if isinstance(target, dict) else None,
                  stem=target if isinstance(target, str) else None)
        for name, target in PERCEPTION_SERVICES
    ]
    manifest = Manifest(
        source="perception",
        title="Pocitové mapy Olomouce (city ArcGIS REST services)",
        provider="Statutární město Olomouc / Pocitové mapování (UP Olomouc)",
        licence="CC BY 4.0",
        catalogue_id="#30/#31",
    )
    licence = make_licence_resolver(CITY_HUB, portal=AGOL_PORTAL, unlisted="unstated (publicly queryable)")
    failures = ingest(specs, root=CITY_ROOT, out_dir=raw_dir("perception"), manifest=manifest,
                      licence=licence, listing=list_services(CITY_ROOT))
    return finish(manifest, failures)


# =========================================================================== shared helpers


@dataclass
class LayerSpec:
    service: str  # service name exactly as listed (Czech letters, en dash; regional ones carry "OpenData/")
    layers: dict[int, str] | None = None  # layer id → output stem; None = every non-empty layer and table
    stem: str | None = None  # stem used when layers is None (suffixed with the layer name if several)
    where: str = "1=1"
    clip: tuple[float, float, float, float] | None = None  # keep features intersecting this WGS84 box
    note: str | None = None


@dataclass
class _Done:
    stem: str
    url: str
    rows: int | None
    note: str
    time_from: str | None = None
    time_to: str | None = None
    failed: bool = False


def ascii_snake(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", text)).strip("_").lower()


def list_services(root: str, folder: str | None = None) -> dict[str, set[str]]:
    """Service name → {FeatureServer, MapServer, …}; services ending in _TEST are dropped."""
    url = f"{root.rstrip('/')}/{quote(folder)}" if folder else root
    out: dict[str, set[str]] = {}
    for s in net.get_json(url, {"f": "json"}).get("services", []):
        name = unicodedata.normalize("NFC", s["name"])
        if name.upper().endswith("_TEST"):
            continue
        out.setdefault(name, set()).add(s["type"])
    return out


def service_url(root: str, name: str, kind: str) -> str:
    return f"{root.rstrip('/')}/{quote(name, safe='/')}/{kind}"


def probe_service(root: str, name: str) -> tuple[str, dict]:
    """Return (service URL, service info), preferring FeatureServer over MapServer."""
    errors = []
    for kind in ("FeatureServer", "MapServer"):
        url = service_url(root, name, kind)
        try:
            info = net.get_json(url, {"f": "json"})
        except Exception as exc:  # noqa: BLE001 - try the other kind, report both
            errors.append(f"{kind}: {exc}")
            continue
        if isinstance(info, dict) and "error" not in info and (info.get("layers") or info.get("tables")):
            return url, info
        errors.append(f"{kind}: {str(info.get('error') if isinstance(info, dict) else info)[:200]}")
    raise RuntimeError(f"service {name!r} not reachable: {'; '.join(errors)}")


# --------------------------------------------------------------------------- licences


def clean_licence(text: str | None) -> str | None:
    """Plain text of an ArcGIS licenseInfo/description; canonical names for CC licences."""
    if not text:
        return None
    plain = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()
    if not plain:
        return None
    if re.search(r"CC[\s-]*BY[\s-]*4\.0", plain, re.I):
        return "CC BY 4.0"
    if re.search(r"\bCC[\s-]*0\b|CC[\s-]*ZERO|public domain", plain, re.I):
        return "CC0"
    return plain[:200]


def _url_key(url: str) -> str:
    """Comparable key of a service URL: no scheme, no FeatureServer/MapServer tail, NFC, lower."""
    u = unicodedata.normalize("NFC", unquote(url)).split("://", 1)[-1]
    u = re.split(r"/(?:FeatureServer|MapServer)\b", u, maxsplit=1)[0]
    return u.rstrip("/").lower()


def hub_catalogue(hub: str) -> dict[str, tuple[str | None, list[str]]]:
    """Every dataset of an ArcGIS Hub site: service-URL key → (licence, tags)."""
    out: dict[str, tuple[str | None, list[str]]] = {}
    start = 1
    while True:
        page = net.get_json(f"{hub}/api/search/v1/collections/dataset/items", {"limit": 100, "startindex": start})
        feats = page.get("features", [])
        for f in feats:
            p = f.get("properties", {})
            url = p.get("url") or ""
            if "/rest/services/" in url:
                out[_url_key(url)] = (clean_licence(p.get("licenseInfo")), list(p.get("tags") or []))
        start += len(feats)
        if not feats or start > int(page.get("numberMatched") or 0):
            return out


def item_licence(item_id: str | None, portal: str = AGOL_PORTAL) -> str | None:
    if not item_id:
        return None
    try:
        item = net.get_json(f"{portal}/sharing/rest/content/items/{item_id}", {"f": "json"})
    except Exception:  # noqa: BLE001 - licence lookup is best effort
        return None
    return clean_licence(item.get("licenseInfo")) if isinstance(item, dict) else None


LicenceFn = Callable[[str, dict, dict], str]


def make_licence_resolver(
    hub: str | None, *, portal: str | None, unlisted: str, enclod_cc0: bool = False
) -> LicenceFn:
    """Licence per service: open-data catalogue first, then the ArcGIS item, then `unlisted`."""
    catalogue: dict[str, tuple[str | None, list[str]]] = {}
    if hub:
        try:
            catalogue = hub_catalogue(hub)
        except Exception as exc:  # noqa: BLE001
            print(f"WARNING: catalogue {hub} unavailable ({exc}); licences fall back to item/unlisted", file=sys.stderr)

    item_cache: dict[str, str | None] = {}

    def resolve(svc_url: str, svc_info: dict, layer_info: dict) -> str:
        hit = catalogue.get(_url_key(svc_url))
        if hit is not None:
            lic, tags = hit
            if lic:
                return lic
            if enclod_cc0 and any(t.upper() == "ENCLOD" for t in tags):
                return "CC0"
            return "unstated (catalogued without a licence)"
        stated = None
        for text in (layer_info.get("copyrightText"), svc_info.get("copyrightText")):
            lic = clean_licence(text)
            if lic in ("CC BY 4.0", "CC0"):
                stated = lic
        if stated is None and portal:
            if svc_url not in item_cache:
                item_cache[svc_url] = item_licence(svc_info.get("serviceItemId"), portal)
            stated = item_cache[svc_url]
        if stated:
            return f"{stated} (stated on the ArcGIS item, not in the open-data catalogue)"
        return unlisted

    return resolve


# --------------------------------------------------------------------------- dates and summaries

_DATE_NAME = re.compile(r"datum|date|time|_at$", re.I)
_EPOCH_MS_MIN, _EPOCH_MS_MAX = 631_152_000_000, 2_208_988_800_000  # 1990-01-01 .. 2040-01-01


def convert_date_fields(df: pd.DataFrame, info: dict) -> pd.DataFrame:
    """esriFieldTypeDate columns arrive as epoch milliseconds; make them UTC timestamps (lossless)."""
    for f in info.get("fields", []):
        name = f["name"]
        if f.get("type") == "esriFieldTypeDate" and name in df.columns:
            col = df[name]
            if pd.api.types.is_numeric_dtype(col):
                df[name] = pd.to_datetime(col, unit="ms", utc=True, errors="coerce")
            else:
                df[name] = pd.to_datetime(col, utc=True, errors="coerce")
    return df


def epoch_ms_fields(df: pd.DataFrame, info: dict) -> list[str]:
    """Numeric (non-Date) fields that hold epoch milliseconds, e.g. datum/datum_cas/startTime in the surveys."""
    out = []
    for f in info.get("fields", []):
        name = f["name"]
        if name not in df.columns or f.get("type") == "esriFieldTypeDate" or not _DATE_NAME.search(name):
            continue
        col = df[name]
        if not pd.api.types.is_numeric_dtype(col):
            continue
        vals = col.dropna()
        if len(vals) and vals.between(_EPOCH_MS_MIN, _EPOCH_MS_MAX).all():
            out.append(name)
    return out


def date_ranges(df: pd.DataFrame, info: dict) -> dict[str, tuple[str, str]]:
    """field → (min, max) ISO strings for Date fields, epoch-ms fields and a year field `rok`."""
    out: dict[str, tuple[str, str]] = {}
    ms = set(epoch_ms_fields(df, info))
    for f in info.get("fields", []):
        name = f["name"]
        if name not in df.columns:
            continue
        if f.get("type") == "esriFieldTypeDate" or name in ms:
            col = df[name] if f.get("type") == "esriFieldTypeDate" else pd.to_datetime(df[name], unit="ms", utc=True)
            col = col.dropna()
            if len(col):
                out[name] = (col.min().isoformat(), col.max().isoformat())
        elif name.lower() == "rok" and pd.api.types.is_numeric_dtype(df[name]):
            col = df[name].dropna()
            col = col[col.between(1900, 2100)]
            if len(col):  # a survey year: widen to whole years so it compares with real dates
                out[name] = (f"{int(col.min())}-01-01", f"{int(col.max())}-12-31")
    return out


def overall_range(ranges: dict[str, tuple[str, str]]) -> tuple[str | None, str | None]:
    """Earliest and latest plausible date (1990 .. next year) across all date fields."""
    hi_cap = str(datetime.now(timezone.utc).year + 1)
    lows = [lo for lo, _ in ranges.values() if "1990" <= lo[:4] <= hi_cap]
    highs = [hi for _, hi in ranges.values() if "1990" <= hi[:4] <= hi_cap]
    return (min(lows)[:10] if lows else None, max(highs)[:10] if highs else None)


def value_counts(df: pd.DataFrame, max_distinct: int = 60) -> dict[str, dict[str, int]]:
    """Counts of every low-cardinality string or integer column (decodes survey answers)."""
    out: dict[str, dict[str, int]] = {}
    for col in df.columns:
        if col == "geometry":
            continue
        s = df[col]
        is_str = s.dtype == object or pd.api.types.is_string_dtype(s)
        is_int = pd.api.types.is_integer_dtype(s)
        if not (is_str or is_int):
            continue
        try:
            n = s.nunique(dropna=True)
        except TypeError:  # unhashable values
            continue
        if 0 < n <= (max_distinct if is_str else 30) and not (n == len(df) > 1):  # skip id-like columns
            vc = s.astype("object").where(s.notna(), "<null>").value_counts()
            out[col] = {str(k): int(v) for k, v in vc.items()}
    return out


def code_pairs(df: pd.DataFrame, code: str = "typ_ident", label: str = "typ_nazev") -> list[dict] | None:
    """Which question text belongs to which code (typ_ident → typ_nazev), with counts."""
    if code not in df.columns or label not in df.columns:
        return None
    g = df.groupby([code, label], dropna=False).size().reset_index(name="n")
    return [{code: str(r[code]), label: str(r[label]), "n": int(r["n"])} for _, r in g.iterrows()]


def sidecar(info: dict, df: pd.DataFrame, *, url: str, licence: str) -> dict:
    fields = []
    for f in info.get("fields", []):
        entry = {k: f.get(k) for k in ("name", "type", "alias", "length") if f.get(k) is not None}
        if f.get("domain"):
            entry["domain"] = f["domain"]
        fields.append(entry)
    out = {
        "url": url,
        "layer_name": info.get("name"),
        "type": info.get("type"),
        "geometryType": info.get("geometryType"),
        "objectIdField": info.get("objectIdField"),
        "licence": licence,
        "description": info.get("description") or None,
        "copyrightText": info.get("copyrightText") or None,
        "fields": fields,
        "coded_value_domains": {
            f["name"]: {str(c["code"]): c["name"] for c in f["domain"].get("codedValues", [])}
            for f in info.get("fields", [])
            if (f.get("domain") or {}).get("type") == "codedValue"
        },
        "epoch_ms_fields": epoch_ms_fields(df, info),
        "value_counts": value_counts(df),
    }
    if info.get("types"):
        out["types"] = info["types"]  # subtypes carry their own domains
    pairs = code_pairs(df)
    if pairs is not None:
        out["typ_ident_to_typ_nazev"] = pairs
    return out


# --------------------------------------------------------------------------- geometry


def bbox_with_margin(bbox: tuple[float, float, float, float] = BBOX, metres: float = 0.0):
    """WGS84 bbox grown by `metres` (computed in the metric working CRS)."""
    if not metres:
        return bbox
    g = gpd.GeoSeries([box(*bbox)], crs=CRS_WGS84).to_crs(CRS_WORK).buffer(metres, join_style=2)
    return tuple(float(v) for v in g.to_crs(CRS_WGS84).total_bounds)


def clip_to(df: pd.DataFrame, bbox: tuple[float, float, float, float]) -> pd.DataFrame:
    if not isinstance(df, gpd.GeoDataFrame) or df.geometry.isna().all():
        return df
    keep = df.intersects(box(*bbox)).fillna(False).astype(bool)  # missing/empty geometry → dropped
    return df[keep].reset_index(drop=True)


# --------------------------------------------------------------------------- the generic ingest


def _fetch_layer(
    svc_url: str, svc_info: dict, layer_id: int, stem: str, spec: LayerSpec, out_dir: Path, licence: LicenceFn
) -> _Done:
    layer_url = f"{svc_url}/{layer_id}"
    try:
        info = net.arcgis_layer_info(layer_url)
        lic = licence(svc_url, svc_info, info)
        has_geom = bool(info.get("geometryType")) and info.get("type") != "Table"
        total = net.arcgis_count(layer_url, spec.where)
        target = out_dir / f"{stem}.parquet"
        side = out_dir / f"{stem}.fields.json"
        if total == 0:
            target.unlink(missing_ok=True)
            net.write_json(sidecar(info, pd.DataFrame(), url=layer_url, licence=lic), side)
            note = f"licence: {lic}; layer {info.get('name')!r} is EMPTY on the server; no parquet written"
            return _Done(stem, layer_url, 0, note)
        chunk = max(100, min(int(info.get("maxRecordCount") or 1000), 2000))
        df = net.arcgis_query_all(layer_url, where=spec.where, geometry=has_geom, chunk=chunk)
        fetched = len(df)
        df = convert_date_fields(df, info)
        notes = [f"licence: {lic}", f"layer {info.get('name')!r}", f"geometry {info.get('geometryType') or 'none'}"]
        if spec.where != "1=1":
            notes.append(f"where {spec.where}")
        if fetched != total:
            notes.append(f"WARNING fetched {fetched} of {total} reported by the server")
        if spec.clip is not None:
            df = clip_to(df, spec.clip)
            notes.append(f"clipped to bbox {tuple(round(v, 4) for v in spec.clip)}: {len(df)} of {fetched}")
        if spec.note:
            notes.append(spec.note)
        net.save_table(df, target)
        net.write_json(sidecar(info, df, url=layer_url, licence=lic), side)
        notes.append(f"fields + value counts: {side.name}")
        lo, hi = overall_range(date_ranges(df, info))
        return _Done(stem, layer_url, len(df), "; ".join(notes), lo, hi)
    except Exception as exc:  # noqa: BLE001 - keep going with the other layers, report at the end
        return _Done(stem, layer_url, None, f"FAILED: {type(exc).__name__}: {str(exc)[:300]}", failed=True)


def resolve_name(listing: dict[str, set[str]], name: str) -> str | None:
    """Exact listed name, else the one listed name that matches ignoring case and diacritics."""
    name = unicodedata.normalize("NFC", name)
    if name in listing:
        return name
    hits = [n for n in listing if ascii_snake(n) == ascii_snake(name)]
    return hits[0] if len(hits) == 1 else None


def ingest(
    specs: list[LayerSpec],
    *,
    root: str,
    out_dir: Path,
    manifest: Manifest,
    licence: LicenceFn,
    listing: dict[str, set[str]] | None = None,
    workers: int = 4,
) -> list[str]:
    """Fetch every spec into out_dir, add manifest items, return a list of failure messages.

    With a `listing` (from list_services) names are checked against it first; _TEST services
    are never fetched.
    """
    jobs: list[tuple] = []
    failures: list[str] = []
    for spec in specs:
        if spec.service.upper().endswith("_TEST"):
            continue
        if listing is not None:
            listed = resolve_name(listing, spec.service)
            if listed is None:
                msg = f"{spec.service}: not in the service listing"
                failures.append(msg)
                manifest.add(name=f"{spec.stem or ascii_snake(spec.service)}.parquet",
                             url=service_url(root, spec.service, "FeatureServer"), note=f"FAILED: {msg}")
                continue
            if listed != spec.service:
                print(f"note: {spec.service!r} is listed as {listed!r}")
                spec.service = listed
        try:
            svc_url, svc_info = probe_service(root, spec.service)
        except Exception as exc:  # noqa: BLE001
            msg = f"{spec.service}: {exc}"
            failures.append(msg)
            manifest.add(name=f"{spec.stem or ascii_snake(spec.service)}.parquet",
                         url=service_url(root, spec.service, "FeatureServer"), note=f"FAILED: {exc}")
            continue
        available = {lay["id"]: lay.get("name", "") for lay in svc_info.get("layers", []) + svc_info.get("tables", [])}
        if spec.layers is not None:
            wanted = spec.layers
        else:
            base = spec.stem or ascii_snake(spec.service)
            wanted = {i: base if len(available) == 1 else f"{base}_{ascii_snake(n)}" for i, n in available.items()}
        for layer_id, stem in wanted.items():
            if layer_id not in available:
                msg = f"{spec.service}: layer {layer_id} not in service (has {sorted(available)})"
                failures.append(msg)
                manifest.add(name=f"{stem}.parquet", url=f"{svc_url}/{layer_id}", note=f"FAILED: {msg}")
                continue
            jobs.append((svc_url, svc_info, layer_id, stem, spec))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        done = list(pool.map(lambda j: _fetch_layer(*j, out_dir, licence), jobs))

    for d in done:
        name = f"{d.stem}.parquet"
        manifest.add(name=name, url=d.url, rows=d.rows, time_from=d.time_from, time_to=d.time_to, note=d.note)
        flag = "FAILED" if d.failed else ("empty " if d.rows == 0 else "ok    ")
        print(f"{flag} {name:45s} rows={d.rows!s:>8}  {d.time_from or ''}..{d.time_to or ''}")
        if d.failed:
            failures.append(f"{name}: {d.note}")
    return failures


def finish(manifest: Manifest, failures: list[str]) -> int:
    """Set the source-level licence from the items, save the manifest, report failures."""
    lics = sorted({m.group(1) for it in manifest.items if it.note and (m := re.match(r"licence: ([^;]+)", it.note))})
    if len(lics) == 1:
        manifest.licence = lics[0]
    elif lics:
        manifest.licence = "mixed per item: " + " | ".join(lics)
    path = manifest.save()
    print(f"manifest: {path}  ({len(manifest.items)} items, licence: {manifest.licence})")
    for f in failures:
        print(f"FAILED {f}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

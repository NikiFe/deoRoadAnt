"""ŘSD planned/completed repairs (opravy) and construction projects (stavby) from the public
map application apdos.roadmedia.cz, filtered to the Olomouc city bbox + 10 km.

Outputs (data/raw/repairs/):
  repairs.parquet        repair points (2018-2026), original fields + parsed dates, road, price
  constructions.parquet  construction projects (multilines), original fields + parsed road

Dates come as Czech text ("29. 9. 2026", "10/2026", "2025"); the raw text is kept and
`*_date` (ISO) + `*_precision` (day/month/year) are added. For month/year precision the
start ("Od") maps to the first day and the end ("Do") to the last day of the period.

Run: uv run python -I -m deoroadant.ingest.repairs
"""

from __future__ import annotations

import calendar
import json
import re
from datetime import date

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

from ..config import BBOX, CRS_WORK, raw_dir
from ..net import get_json, save_table
from .manifest import Manifest

URL_REPAIRS = "https://apdos.roadmedia.cz/data/linestring-oprava.json"
URL_BUILDS = "https://apdos.roadmedia.cz/data/linestring-stavba.json"
BUFFER_M = 10_000

_RE_DAY = re.compile(r"^\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?\s*(\d{4})\s*$")
_RE_MONTH = re.compile(r"^\s*(\d{1,2})\s*/\s*(\d{4})\s*$")
_RE_YEAR = re.compile(r"^\s*(\d{4})\s*$")
_RE_ROAD = re.compile(r"^\s*(D|I|II|III)\s*/?\s*(\d+)\s*([A-Z]?)\s*$")
_RE_PRICE = re.compile(r"([\d\s]+(?:[,.]\d+)?)\s*mil", re.I)


def parse_cz_date(text: object, end: bool = False) -> tuple[str | None, str | None]:
    """Czech date text -> (ISO date, precision). end=True maps month/year to the last day."""
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return None, None
    s = str(text).strip()
    try:
        if m := _RE_DAY.match(s):
            d, mo, y = map(int, m.groups())
            return date(y, mo, d).isoformat(), "day"
        if m := _RE_MONTH.match(s):
            mo, y = map(int, m.groups())
            d = calendar.monthrange(y, mo)[1] if end else 1
            return date(y, mo, d).isoformat(), "month"
        if m := _RE_YEAR.match(s):
            y = int(m.group(1))
            return (date(y, 12, 31) if end else date(y, 1, 1)).isoformat(), "year"
    except ValueError:
        return None, "invalid"
    return None, None


def parse_road(text: object) -> tuple[str | None, int | None, str | None]:
    """'I/46' -> ('I', 46, ''), 'D35' -> ('D', 35, ''), 'I/55J' -> ('I', 55, 'J')."""
    if not isinstance(text, str):
        return None, None, None
    m = _RE_ROAD.match(text)
    if not m:
        return None, None, None
    return m.group(1), int(m.group(2)), m.group(3) or None


def parse_price_mil(text: object) -> float | None:
    if not isinstance(text, str):
        return None
    m = _RE_PRICE.search(text)
    if not m:
        return None
    try:
        return float(m.group(1).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def _area():
    """City bbox buffered by 10 km, in the metric working CRS."""
    return gpd.GeoSeries([box(*BBOX)], crs=4326).to_crs(CRS_WORK).buffer(BUFFER_M, join_style="mitre").iloc[0]


def _flatten(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    for col in gdf.columns:
        if col != "geometry" and gdf[col].map(lambda v: isinstance(v, (dict, list))).any():
            gdf[col] = gdf[col].map(lambda v: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
    return gdf


def _add_dates(df: pd.DataFrame, col_from: str, col_to: str, prefix: str) -> None:
    f = df[col_from].map(lambda t: parse_cz_date(t, end=False))
    t = df[col_to].map(lambda t: parse_cz_date(t, end=True))
    df[f"{prefix}_from_date"] = pd.to_datetime(f.map(lambda x: x[0]), errors="coerce")
    df[f"{prefix}_from_precision"] = f.map(lambda x: x[1])
    df[f"{prefix}_to_date"] = pd.to_datetime(t.map(lambda x: x[0]), errors="coerce")
    df[f"{prefix}_to_precision"] = t.map(lambda x: x[1])


def _add_road(df: pd.DataFrame) -> None:
    r = df["Komunikace"].map(parse_road)
    df["road_class"] = r.map(lambda x: x[0])
    df["road_number"] = r.map(lambda x: x[1]).astype("Int64")
    df["road_suffix"] = r.map(lambda x: x[2])


def repairs(man: Manifest, area) -> gpd.GeoDataFrame:
    data = get_json(URL_REPAIRS)
    gdf = gpd.GeoDataFrame.from_features(data["features"], crs=4326)
    n_all = len(gdf)
    gdf = gdf[gdf.to_crs(CRS_WORK).within(area)].copy()
    gdf = _flatten(gdf)
    _add_dates(gdf, "TerminRealizaceOd", "TerminRealizaceDo", "realizace")
    _add_road(gdf)
    gdf["staniceni_km_from"] = pd.to_numeric(gdf["StaniceniOd"], errors="coerce")
    gdf["staniceni_km_to"] = pd.to_numeric(gdf["StaniceniDo"], errors="coerce")
    gdf["price_mil_czk"] = gdf["CenaBezDph"].map(parse_price_mil)
    gdf["in_bbox"] = gdf.within(box(*BBOX))
    gdf = gdf.sort_values("realizace_from_date").reset_index(drop=True)
    save_table(gdf, raw_dir("repairs") / "repairs.parquet")

    unparsed = gdf.loc[gdf["realizace_from_date"].isna(), "TerminRealizaceOd"].tolist()
    tmin, tmax = gdf["realizace_from_date"].min(), gdf["realizace_to_date"].max()
    print(f"repairs: {len(gdf)}/{n_all} features within bbox+10 km ({int(gdf['in_bbox'].sum())} in bbox)")
    print(f"  realisation {tmin:%Y-%m-%d} -> {tmax:%Y-%m-%d}; Stav {gdf['Stav'].value_counts().to_dict()}")
    print(f"  roads {gdf['Komunikace'].value_counts().to_dict()}")
    print(f"  date precision from {gdf['realizace_from_precision'].value_counts(dropna=False).to_dict()}; unparsed {unparsed}")
    man.add(
        name="repairs.parquet",
        url=URL_REPAIRS,
        rows=len(gdf),
        time_from=f"{tmin:%Y-%m-%d}",
        time_to=f"{tmax:%Y-%m-%d}",
        note=f"{n_all} national point features filtered to city bbox + {BUFFER_M // 1000} km; dates parsed from Czech text (raw kept)",
    )
    return gdf


def constructions(man: Manifest, area) -> gpd.GeoDataFrame:
    data = get_json(URL_BUILDS)
    feats = [f for f in data["features"] if f.get("geometry")]
    gdf = gpd.GeoDataFrame.from_features(feats, crs=4326)
    n_all = len(data["features"])
    gdf = gdf[gdf.to_crs(CRS_WORK).intersects(area)].copy()
    gdf = _flatten(gdf)
    _add_road(gdf)
    for c in ("BudeZahajeno", "BudeDokonceno"):
        gdf[f"{c.lower()}_year"] = pd.to_numeric(gdf[c].astype(str).str.extract(r"(\d{4})")[0], errors="coerce").astype("Int64")
    gdf["in_bbox"] = gdf.intersects(box(*BBOX))
    save_table(gdf, raw_dir("repairs") / "constructions.parquet")
    print(f"constructions: {len(gdf)}/{n_all} within bbox+10 km ({int(gdf['in_bbox'].sum())} cross bbox); Stav {gdf['Stav'].value_counts().to_dict()}")
    for _, r in gdf.iterrows():
        print(f"   {r['Komunikace']:>6} {r['Stav']:<12} {r['BudeZahajeno']}-{r['BudeDokonceno']}  {r['Nazev'][:70]}")
    man.add(
        name="constructions.parquet",
        url=URL_BUILDS,
        rows=len(gdf),
        time_from=str(gdf["budezahajeno_year"].min()),
        time_to=str(gdf["budedokonceno_year"].max()),
        note=f"{n_all} national features (MultiLineString, CRS84) filtered to intersect city bbox + {BUFFER_M // 1000} km",
    )
    return gdf


def main() -> None:
    man = Manifest(
        source="repairs",
        title="ŘSD: opravy a stavby (mapa apdos.roadmedia.cz)",
        provider="Ředitelství silnic a dálnic ČR",
        licence="unstated (ŘSD public map data)",
        catalogue_id="C2d",
    )
    area = _area()
    repairs(man, area)
    constructions(man, area)
    print(man.save())


if __name__ == "__main__":
    main()

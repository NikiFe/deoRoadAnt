"""ČHMÚ open climate data for station Olomouc-Holice (WSI 0-203-0-11742), 2025-06-01 → now,
plus an Open-Meteo archive series for the same point that fills ČHMÚ gaps.

ČHMÚ layout (read from the directory indexes on opendata.chmi.cz/meteorology/climate/):
  historical_csv/data/10min/<group>/<YYYY>/10m-<WSI>-<EL>-<YYYYMM>.csv   QC'd, up to the last full year
  historical_csv/data/1hour/precipitation/<YYYY>/1h-<WSI>-SRA1H-<YYYYMM>.csv
  recent/data/{10min,1hour}/<MM>/{10m,1h}-<WSI>-<YYYYMM>.json            last 12 months (one per MM folder)
  now/data/{10m,1h}-<WSI>-<YYYYMMDD>.json                                 last ~3 days
The hourly product only carries E, SRA1H (precipitation) and SSV1H (sunshine), so temperature,
humidity and wind come from the 10-minute product (T, H, F, Fmax, D …) and are aggregated.
Between the end of the last published month and the "now" window there is a gap of up to
~3 weeks; it is filled from Open-Meteo (source column says so).

Outputs (data/raw/chmi/):
  chmi_10min_tidy.parquet  ts (UTC, as published = end of 10-min interval), element, value, flag, quality, source
  chmi_1h_tidy.parquet     same for the hourly product (SRA1H, SSV1H, E)
  openmeteo_hourly.parquet Open-Meteo archive, hourly, same point (ts = start of hour)
  weather_hourly.parquet   wide hourly table, ts = start of hour UTC (+ ts_local), columns
                           temp_c, rh_pct, wind_ms, wind_gust_ms, precip_mm, snowfall_cm, source
  station_meta.parquet     meta1 rows for the station

Run: uv run python -I -m deoroadant.ingest.chmi
"""

from __future__ import annotations

import io
import re
from datetime import date, datetime, timezone

import pandas as pd

from ..config import raw_dir
from ..net import client, get_json, save_table
from .manifest import Manifest

BASE = "https://opendata.chmi.cz/meteorology/climate"
WSI = "0-203-0-11742"
START = date(2025, 6, 1)
LAT, LON = 49.5939, 17.2509
OPEN_METEO = "https://archive-api.open-meteo.com/v1/archive"
OM_VARS = ["temperature_2m", "precipitation", "rain", "snowfall", "wind_speed_10m", "relative_humidity_2m"]
GROUPS_10M = {"temperature": ["T", "TMA", "TMI"], "humidity": ["H"], "wind": ["F", "Fmax", "D"], "precipitation": ["SRA10M"]}
SOURCE_RANK = {"chmi_historical_csv": 0, "chmi_recent": 1, "chmi_now": 2}


def _index(path: str) -> list[str]:
    """File/dir names in an nginx-style directory listing (parsed as text only)."""
    r = client().get(f"{BASE}/{path}")
    if r.status_code == 404:
        return []
    r.raise_for_status()
    return [h for h in re.findall(r'href="([^"?/][^"]*)"', r.text) if h not in ("../",)]


def _get_text(path: str) -> str | None:
    r = client().get(f"{BASE}/{path}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.text


def _months(start: date, end: date) -> list[tuple[int, int]]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _json_values(path: str, source: str) -> pd.DataFrame:
    doc = get_json(f"{BASE}/{path}")
    data = doc["data"]["data"]
    cols = [c.strip().lower() for c in data["header"].split(",")]
    df = pd.DataFrame(data["values"], columns=cols)
    df["source"] = source
    df["file"] = path
    return df


def _csv_values(path: str, source: str) -> pd.DataFrame | None:
    text = _get_text(path)
    if text is None:
        return None
    df = pd.read_csv(io.StringIO(text), dtype=str)
    df = df.loc[:, [c for c in df.columns if not c.startswith("Unnamed")]]
    df.columns = [c.strip().lower() for c in df.columns]
    df = df.rename(columns={"value": "val"})
    df["source"] = source
    df["file"] = path
    return df


def _tidy(frames: list[pd.DataFrame]) -> pd.DataFrame:
    df = pd.concat(frames, ignore_index=True)
    df = df.rename(columns={"dt": "ts", "val": "value"})
    df["ts"] = pd.to_datetime(df["ts"], utc=True, format="ISO8601")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df["quality"] = pd.to_numeric(df["quality"], errors="coerce")
    df["flag"] = df["flag"].fillna("").astype(str)
    df["rank"] = df["source"].map(SOURCE_RANK)
    df = df.sort_values(["element", "ts", "rank"]).drop_duplicates(["element", "ts"], keep="first")
    df = df[df["ts"] >= pd.Timestamp(START, tz="UTC")]
    return df[["ts", "element", "value", "flag", "quality", "source", "file"]].reset_index(drop=True)


def fetch_chmi(today: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    f10, f1h = [], []
    recent_10 = {mm: _index(f"recent/data/10min/{mm:02d}/") for mm in range(1, 13)}
    recent_1h = {mm: _index(f"recent/data/1hour/{mm:02d}/") for mm in range(1, 13)}
    hist_dirs = set(_index("historical_csv/data/10min/temperature/"))
    hist_years = {y: f"{y}/" in hist_dirs for y in range(START.year, today.year + 1)}
    for y, m in _months(START, today):
        ym = f"{y}{m:02d}"
        name10, name1h = f"10m-{WSI}-{ym}.json", f"1h-{WSI}-{ym}.json"
        got10 = got1h = False
        if name10 in recent_10[m]:
            f10.append(_json_values(f"recent/data/10min/{m:02d}/{name10}", "chmi_recent"))
            got10 = True
        if name1h in recent_1h[m]:
            f1h.append(_json_values(f"recent/data/1hour/{m:02d}/{name1h}", "chmi_recent"))
            got1h = True
        if hist_years.get(y):  # quality-controlled yearly archive wins where present
            for group, els in GROUPS_10M.items():
                for el in els:
                    d = _csv_values(f"historical_csv/data/10min/{group}/{y}/10m-{WSI}-{el}-{ym}.csv", "chmi_historical_csv")
                    if d is not None:
                        f10.append(d)
                        got10 = True
            d = _csv_values(f"historical_csv/data/1hour/precipitation/{y}/1h-{WSI}-SRA1H-{ym}.csv", "chmi_historical_csv")
            if d is not None:
                f1h.append(d)
                got1h = True
        print(f"  {ym}: 10min {'ok' if got10 else 'MISSING'}, 1h {'ok' if got1h else 'MISSING'}")
    now_files = _index("now/data/")
    for fn in sorted(now_files):
        if fn.startswith(f"10m-{WSI}-") and fn.endswith(".json"):
            f10.append(_json_values(f"now/data/{fn}", "chmi_now"))
        elif fn.startswith(f"1h-{WSI}-") and fn.endswith(".json"):
            f1h.append(_json_values(f"now/data/{fn}", "chmi_now"))
    print(f"  now/: {sum(1 for f in now_files if WSI in f)} daily files")
    return _tidy(f10), _tidy(f1h)


def fetch_open_meteo(start: date, end: date) -> pd.DataFrame:
    js = get_json(
        OPEN_METEO,
        {
            "latitude": LAT,
            "longitude": LON,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "hourly": ",".join(OM_VARS),
            "timezone": "GMT",
            "wind_speed_unit": "ms",
        },
    )
    h = pd.DataFrame(js["hourly"])
    # Open-Meteo values describe the hour ending at `time` (precipitation: preceding-hour sum).
    h["ts"] = pd.to_datetime(h.pop("time"), utc=True) - pd.Timedelta(hours=1)
    return h.dropna(subset=["temperature_2m"]).reset_index(drop=True)


def hourly_from_10min(t10: pd.DataFrame) -> pd.DataFrame:
    """Hour-start labelled table; a 10-min value stamped t (end of interval) belongs to hour floor(t - 1 min)."""
    w = t10.pivot_table(index="ts", columns="element", values="value", aggfunc="first")
    hour = (w.index - pd.Timedelta(minutes=1)).floor("h")
    g = w.groupby(hour)
    out = pd.DataFrame(
        {
            "temp_c": g["T"].mean(),
            "temp_min_c": g["TMI"].min() if "TMI" in w else None,
            "temp_max_c": g["TMA"].max() if "TMA" in w else None,
            "rh_pct": g["H"].mean(),
            "wind_ms": g["F"].mean(),
            "wind_gust_ms": g["Fmax"].max() if "Fmax" in w else None,
            "precip_10min_sum_mm": g["SRA10M"].sum(min_count=1),
            "n_10min": g["T"].count(),
        }
    )
    out.index.name = "ts"
    return out.round(2)


def main() -> None:
    out = raw_dir("chmi")
    now = datetime.now(timezone.utc)
    today = now.date()
    man = Manifest(
        source="chmi",
        title="ČHMÚ klimatologická data – Olomouc-Holice (10 min / 1 h) + Open-Meteo doplnění",
        provider="Český hydrometeorologický ústav; Open-Meteo (gap fill)",
        licence="ČHMÚ: CC BY 4.0; Open-Meteo: CC BY 4.0",
        catalogue_id="C7",
    )

    meta_txt = _get_text("historical_csv/metadata/meta1.csv") or ""
    meta = pd.read_csv(io.StringIO(meta_txt), dtype=str)
    meta = meta.loc[meta["WSI"].eq(WSI), [c for c in meta.columns if not c.startswith("Unnamed")]]
    save_table(meta, out / "station_meta.parquet")
    last = meta.iloc[-1]
    print(f"station {WSI}: {last['FULL_NAME']} lon {last['GEOGR1']} lat {last['GEOGR2']} elev {last['ELEVATION']} ({len(meta)} metadata periods)")
    man.add(name="station_meta.parquet", url=f"{BASE}/historical_csv/metadata/meta1.csv", rows=len(meta))

    t10, t1h = fetch_chmi(today)
    save_table(t10, out / "chmi_10min_tidy.parquet")
    save_table(t1h, out / "chmi_1h_tidy.parquet")
    for name, t in (("chmi_10min_tidy.parquet", t10), ("chmi_1h_tidy.parquet", t1h)):
        print(f"{name}: {len(t)} rows, {t['ts'].min()} -> {t['ts'].max()}, elements {sorted(t['element'].unique())}")
        man.add(
            name=name,
            url=f"{BASE}/(historical_csv|recent|now)/",
            rows=len(t),
            time_from=t["ts"].min().isoformat(),
            time_to=t["ts"].max().isoformat(),
            note=f"station {WSI}; sources {t['source'].value_counts().to_dict()}; ts = end of interval (UTC)",
        )

    om = fetch_open_meteo(START, today)
    om = om[om["ts"] <= pd.Timestamp(now).floor("h")]
    save_table(om, out / "openmeteo_hourly.parquet")
    man.add(
        name="openmeteo_hourly.parquet",
        url=OPEN_METEO,
        rows=len(om),
        time_from=om["ts"].min().isoformat(),
        time_to=om["ts"].max().isoformat(),
        note=f"lat {LAT} lon {LON}; {','.join(OM_VARS)}; ts = start of hour UTC; licence CC BY 4.0",
    )

    # Wide hourly: ČHMÚ 10-min aggregates; precipitation from the hourly product where present.
    wide = hourly_from_10min(t10)
    p1h = t1h[t1h["element"].eq("SRA1H")].set_index("ts")["value"]
    p1h.index = p1h.index - pd.Timedelta(hours=1)  # SRA1H stamped at the end of its hour
    # Check the stamping convention: 10-min sums should match SRA1H on the same hour label.
    both = pd.concat([wide["precip_10min_sum_mm"], p1h.rename("sra1h")], axis=1).dropna()
    if len(both):
        exact = (both["precip_10min_sum_mm"] - both["sra1h"]).abs().le(0.11).mean()
        print(f"  precip check: 10-min sums vs SRA1H agree within 0.1 mm on {exact:.1%} of {len(both)} hours")
    wide = wide.join(p1h.rename("precip_1h_mm"), how="outer")
    wide["precip_mm"] = wide["precip_1h_mm"].combine_first(wide["precip_10min_sum_mm"])
    wide["source"] = "chmi"
    wide.loc[wide["temp_c"].isna() & wide["precip_mm"].notna(), "source"] = "chmi_precip_only"

    full = pd.date_range(pd.Timestamp(START, tz="UTC"), pd.Timestamp(now).floor("h") - pd.Timedelta(hours=1), freq="h", name="ts")
    wide = wide.reindex(full)
    omi = om.set_index("ts")
    wide["snowfall_cm"] = omi["snowfall"].reindex(full)  # ČHMÚ station gives no hourly snowfall
    gap = wide["temp_c"].isna()
    wide.loc[gap, "temp_c"] = omi["temperature_2m"].reindex(full)[gap]
    wide.loc[gap, "rh_pct"] = omi["relative_humidity_2m"].reindex(full)[gap]
    wide.loc[gap, "wind_ms"] = omi["wind_speed_10m"].reindex(full)[gap]
    pgap = wide["precip_mm"].isna()
    wide.loc[pgap, "precip_mm"] = omi["precipitation"].reindex(full)[pgap]
    wide.loc[gap, "source"] = "open-meteo"
    wide.loc[~gap & pgap & wide["precip_mm"].notna(), "source"] = "chmi+open-meteo precip"
    wide = wide.reset_index()
    wide.insert(1, "ts_local", wide["ts"].dt.tz_convert("Europe/Prague").dt.tz_localize(None))
    save_table(wide, out / "weather_hourly.parquet")

    src = wide["source"].value_counts(dropna=False).to_dict()
    om_rows = wide[wide["source"].eq("open-meteo")]
    gaps = ""
    if len(om_rows):
        runs = (om_rows["ts"].diff() != pd.Timedelta(hours=1)).cumsum()
        gaps = "; ".join(f"{g['ts'].min():%Y-%m-%d %H}h..{g['ts'].max():%Y-%m-%d %H}h" for _, g in om_rows.groupby(runs) if len(g) > 2)
    print(f"weather_hourly: {len(wide)} hours {wide['ts'].min()} -> {wide['ts'].max()}; source {src}")
    print(f"  Open-Meteo filled spans (>2 h): {gaps or 'none'}")
    print(
        f"  sanity: temp {wide['temp_c'].min():.1f}..{wide['temp_c'].max():.1f} C, rh {wide['rh_pct'].min():.0f}..{wide['rh_pct'].max():.0f} %, "
        f"wind max {wide['wind_ms'].max():.1f} m/s, precip total {wide['precip_mm'].sum():.0f} mm, missing temp {int(wide['temp_c'].isna().sum())} h"
    )
    man.add(
        name="weather_hourly.parquet",
        url=f"{BASE}/ + {OPEN_METEO}",
        rows=len(wide),
        time_from=wide["ts"].min().isoformat(),
        time_to=wide["ts"].max().isoformat(),
        note=f"ts = start of hour UTC; ČHMÚ 10-min aggregated, precip from SRA1H; Open-Meteo fills: {gaps or 'none'}; source counts {src}",
    )
    print(man.save())


if __name__ == "__main__":
    main()

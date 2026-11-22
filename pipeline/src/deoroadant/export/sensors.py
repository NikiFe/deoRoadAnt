"""Hourly sensor replay for the web app (data/processed/web/sensors.json).

The city's sensors, replayed hour by hour as if live: junction loop detectors (Invipo, vehicles entering the
junction), road counters (CITIQ) and Telraam. For each site and hour the measured vehicles and the usual value
for that hour (median of the same day type over the window), so the map can show what is unusual right now.

Run: uv run python -I -m deoroadant.export.sensors
"""

from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd

from ..config import PROCESSED, processed_dir

DAYS = 35
TZ = "Europe/Prague"
HOLIDAYS = {"2026-10-28", "2026-11-17", "2026-12-24", "2026-12-25", "2026-12-26"}


# loop names exported without diacritics or with internal codes, written out by hand
NAME_FIX = {"K212": "Masarykova × Dukelská, přechod", "C113": "Hraniční × Čajkovského",
            "C112": "Brněnská × Hraniční", "C115": "Hraniční × I. P. Pavlova",
            "211": "Slavonínská, přechod u Topolové", "202": "Zikova, přechod u Werichovy"}


def clean_name(name: str, source: str, edge_name) -> str:
    n = re.sub(r",\s*Olomouc$", "", str(name)).strip()
    code = re.match(r"^([A-Z]?\d+)[\s_]", n)
    if source == "loop" and code and code.group(1) in NAME_FIX:
        return f"{NAME_FIX[code.group(1)]} (křižovatka {code.group(1)})"
    if source == "loop":
        n = n.replace(" + přechod", "")
        n = re.sub(r"\s+-\s+", " × ", n)
        n = re.sub(r"\s+x\s+", " × ", n)
        n = n.replace("_", " ")
        n = re.sub(r"\s*\(([^)]+)\)", r", \1", n)
        m = re.match(r"^([A-Z]?\d+)\s+(.*)$", n)
        return f"{m.group(2)} (křižovatka {m.group(1)})" if m else n
    if isinstance(edge_name, str) and edge_name:
        return edge_name
    return n


def main() -> None:
    sites = pd.read_parquet(PROCESSED / "count_sites.parquet")
    sites = sites[sites.source.isin(["loop", "citiq", "telraam"])]
    obs = pd.read_parquet(PROCESSED / "count_obs_hourly.parquet", columns=["site_id", "ts", "veh", "valid"])
    end = obs.ts.max().tz_convert(TZ).normalize()
    start = end - pd.Timedelta(days=DAYS - 1)
    obs = obs[obs.site_id.isin(sites.site_id) & obs.valid & (obs.ts >= start.tz_convert("UTC"))].copy()
    loc = obs.ts.dt.tz_convert(TZ)
    obs["day"] = loc.dt.strftime("%Y-%m-%d")
    obs["hour"] = loc.dt.hour
    days = pd.date_range(start, end, freq="D").strftime("%Y-%m-%d").tolist()
    weekend = {d: (pd.Timestamp(d).day_of_week >= 5 or d in HOLIDAYS) for d in days}

    keep = obs.groupby("site_id").size()
    keep = keep[keep >= 300].index
    obs = obs[obs.site_id.isin(keep)]
    sites = sites[sites.site_id.isin(keep)]

    out_sites, values, typical = [], {}, {}
    for s in sites.itertuples():
        o = obs[obs.site_id == s.site_id]
        piv = o.pivot_table(index="day", columns="hour", values="veh", aggfunc="sum").reindex(index=days,
                                                                                              columns=range(24))
        vals = [[None if pd.isna(v) else int(round(v)) for v in row] for row in piv.to_numpy()]
        wd = piv[[not weekend[d] for d in days]].median()
        we = piv[[weekend[d] for d in days]].median()
        if wd.isna().all():
            continue
        values[s.site_id] = vals
        typical[s.site_id] = {"wd": [None if pd.isna(v) else int(round(v)) for v in wd],
                              "we": [None if pd.isna(v) else int(round(v)) for v in we]}
        out_sites.append({"id": s.site_id, "name": clean_name(s.name, s.source, s.edge_name), "src": s.source,
                          "lon": round(float(s.lon), 6), "lat": round(float(s.lat), 6),
                          "edge": int(s.edge_id) if pd.notna(s.edge_id) else None})
    # how a day's traffic spreads over its hours, per road group (from all count sites): the replay map
    # turns each street's daily volume into cars per hour with it. Shares of a weekday's total, so a
    # weekend's are already scaled down by its day factor.
    prof = pd.read_parquet(PROCESSED / "hourly_profiles.parquet")
    profiles = {}
    for (grp, dt), g in prof.groupby(["group", "day_type"]):
        g = g.sort_values("hour")
        profiles.setdefault(grp, {})["wd" if dt == "weekday" else "we"] = [
            round(float(v), 5) for v in g.share * g.day_factor]
    payload = {"days": days, "weekend": [weekend[d] for d in days], "sites": out_sites, "v": values,
               "typ": typical, "profiles": profiles}
    path = processed_dir() / "web" / "sensors.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    by = pd.Series([s["src"] for s in out_sites]).value_counts().to_dict()
    print(f"sites {len(out_sites)} {by}, days {days[0]}..{days[-1]}, {path.stat().st_size / 1e6:.1f} MB")
    print([s["name"] for s in out_sites if s["src"] == "loop"][:12])


if __name__ == "__main__":
    main()

"""Police of the Czech Republic road-accident open data (yearly RAR archives), filtered to the
Olomouc city bbox, with the GPS table joined and the most useful codes decoded.

Archive content (checked on 2025): five HTML tables named *.xls (cp1250), keyed by `p1`:
  Inehody  accidents (p2a date, p2b time hhmm, p5a..p39), IntGPS (d, e coordinates + place text),
  IVozidla vehicles (p44 type …), Inasledky persons in vehicles (p59*), Ichodci pedestrians (p29..p33*).
Coordinates `d`/`e` are S-JTSK (EPSG:5514) with x = e, y = d (both negative); this is detected
from the value ranges and verified by the share of points that fall inside Czechia.

Outputs (data/raw/accidents/):
  data<YYYY>.rar                    archives as downloaded (extracted copies are deleted after parsing)
  codebook.xlsx, codebook.parquet   field codebook (item, code, label, detail)
  accidents.parquet                 accidents in bbox: original p* fields + d/e, decoded *_txt columns,
                                    ts_local, vehicle/person summaries, point geometry (WGS84)
  vehicles.parquet, persons.parquet, pedestrians.parquet   rows for those accidents only

Run: uv run python -I -m deoroadant.ingest.accidents
"""

from __future__ import annotations

import html
import re
import shutil
from datetime import date
from pathlib import Path, PurePosixPath

import geopandas as gpd
import libarchive
import openpyxl
import pandas as pd
from shapely.geometry import box

from ..config import BBOX, CRS_SJTSK, raw_dir
from ..net import client, download, save_table
from .manifest import Manifest

YEAR_PAGE = "https://policie.gov.cz/statistiky-dopravni-nehodovosti-za-rok-{year}"
FIRST_YEAR = 2023
MAX_EXTRACT = 1_500_000_000
CZ_BOUNDS = (12.0, 48.5, 19.0, 51.1)

# Items decoded with the codebook -> new column <item>_txt.
DECODE = {
    "p5a": "lokalita",
    "p6": "druh_nehody",
    "p7": "druh_srazky",
    "p8": "druh_prekazky",
    "p9": "charakter",
    "p10": "zavineni",
    "p12": "hlavni_pricina",
    "p15": "povrch",
    "p16": "stav_povrchu",
    "p18": "pocasi",
    "p19": "viditelnost",
    "p21": "deleni_komunikace",
    "p23": "rizeni_provozu",
    "p27": "specificke_misto",
    "p28": "smerove_pomery",
    "p36": "druh_komunikace",
}
TRUCK_CODES = {5, 6, 7}  # p44: lorry, lorry + trailer, lorry + semi-trailer


# --------------------------------------------------------------------------- discovery


def find_links(year: int) -> dict[str, str]:
    r = client().get(YEAR_PAGE.format(year=year))
    if r.status_code != 200:
        return {}
    links = {}
    for href, text in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', r.text, re.S | re.I):
        label = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split()).lower()
        if "/documents/" not in href:
            continue
        if label.startswith("data za rok") or re.search(r"/documents/data(web)?\d", href):
            links.setdefault("data", href)
        elif "položky formuláře" in label or "polozkyformulare" in href:
            links.setdefault("codebook", href)
    return links


# --------------------------------------------------------------------------- archive + tables


def safe_extract(archive: Path, dest: Path) -> list[Path]:
    """Regular files only, flattened by basename into an empty folder."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    out, total = [], 0
    with libarchive.file_reader(str(archive)) as arc:
        for entry in arc:
            if not entry.isfile:
                continue
            name = PurePosixPath(entry.pathname.replace("\\", "/")).name
            if not name or name.startswith("."):
                continue
            total += entry.size or 0
            if total > MAX_EXTRACT:
                raise RuntimeError("archive expands beyond the size limit")
            target = dest / name
            with target.open("wb") as fh:
                for block in entry.get_blocks():
                    fh.write(block)
            out.append(target)
    return out


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1250")


_CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.I | re.S)


def read_html_table(path: Path, keep_ids: set[str] | None = None) -> pd.DataFrame:
    """Parse the police 'xls' (an HTML table). Optionally keep only rows whose first cell is in keep_ids."""
    text = _decode(path.read_bytes())
    rows = re.split(r"<tr>", text, flags=re.I)[1:]
    header = [html.unescape(c).strip() for c in _CELL.findall(rows[0])]
    data = []
    for row in rows[1:]:
        if keep_ids is not None:
            m = re.match(r"\s*<td[^>]*>(.*?)</td>", row, re.I | re.S)
            if not m or m.group(1).strip() not in keep_ids:
                continue
        cells = [html.unescape(c).strip() for c in _CELL.findall(row)]
        data.append(cells[: len(header)] + [""] * (len(header) - len(cells)))
    df = pd.DataFrame(data, columns=header, dtype=str)
    return df.replace({"": None})


def classify(files: list[Path]) -> dict[str, Path]:
    kinds = {}
    for p in files:
        head = _decode(p.read_bytes()[:4000]).lower()
        hdr = re.findall(r"<th>(.*?)</th>", head)
        if {"d", "e"} <= set(hdr):
            kinds["gps"] = p
        elif "p2a" in hdr:
            kinds["accidents"] = p
        elif "p44" in hdr:
            kinds["vehicles"] = p
        elif "p59g" in hdr:
            kinds["persons"] = p
        elif "p29" in hdr:
            kinds["pedestrians"] = p
    return kinds


def gps_to_points(gps: pd.DataFrame) -> tuple[gpd.GeoDataFrame, str]:
    """Detect the coordinate system of d/e and return WGS84 points."""
    d = pd.to_numeric(gps["d"].str.replace(",", ".", regex=False), errors="coerce")
    e = pd.to_numeric(gps["e"].str.replace(",", ".", regex=False), errors="coerce")
    cz = box(*CZ_BOUNDS)
    best = None
    candidates = []
    if d.abs().median() > 1000:
        candidates += [("EPSG:5514 x=e y=d", e, d, CRS_SJTSK), ("EPSG:5514 x=d y=e", d, e, CRS_SJTSK)]
    else:
        candidates += [("EPSG:4326 lon=e lat=d", e, d, "EPSG:4326"), ("EPSG:4326 lon=d lat=e", d, e, "EPSG:4326")]
    for label, x, y, crs in candidates:
        g = gpd.GeoDataFrame(gps.copy(), geometry=gpd.points_from_xy(x, y), crs=crs).to_crs(4326)
        share = g.geometry.within(cz).mean()
        if best is None or share > best[0]:
            best = (share, label, g)
    share, label, g = best
    g["x_sjtsk"], g["y_sjtsk"] = (e, d) if label.endswith("x=e y=d") else (d, e)
    return g, f"{label} ({share:.1%} of points inside CZ)"


# --------------------------------------------------------------------------- codebook


def parse_codebook(path: Path) -> pd.DataFrame:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    recs, item, title = [], None, None
    for row in ws.iter_rows(values_only=True):
        a, b, c, d = (list(row) + [None] * 4)[:4]
        if isinstance(b, str) and re.fullmatch(r"p\d+[a-z]?", b.strip()):
            item, title = b.strip(), (str(c).strip() if c else None)
            recs.append({"item": item, "code": None, "label": title, "detail": str(d).strip() if d else None})
            continue
        if item and b is not None and re.fullmatch(r"\d+(-\d+)?", str(b).strip()):
            recs.append(
                {
                    "item": item,
                    "code": str(b).strip(),
                    "label": " ".join(str(c).split()) if c else None,
                    "detail": " ".join(str(d).split()) if d else None,
                }
            )
    return pd.DataFrame(recs)


def code_maps(cb: pd.DataFrame) -> dict[str, dict[int, str]]:
    maps: dict[str, dict[int, str]] = {}
    for item, g in cb[cb["code"].notna()].groupby("item"):
        m: dict[int, str] = {}
        for _, r in g.iterrows():
            if "-" in r["code"]:
                continue
            txt = " – ".join(x for x in (r["label"], r["detail"]) if isinstance(x, str) and x)
            k = int(r["code"])
            m[k] = f"{m[k]} / {txt}" if k in m and item != "p45a" else m.get(k, txt)
        maps[item] = m
    return maps


def _decode_col(s: pd.Series, m: dict[int, str]) -> pd.Series:
    return pd.to_numeric(s, errors="coerce").map(lambda v: m.get(int(v)) if pd.notna(v) else None)


# --------------------------------------------------------------------------- per year


def process_year(year: int, url: str, out: Path) -> dict[str, pd.DataFrame] | None:
    rar = out / f"data{year}.rar"
    download(url, rar)
    ex = out / f"extract_{year}"
    files = safe_extract(rar, ex)
    kinds = classify(files)
    if not {"gps", "accidents"} <= kinds.keys():
        print(f"  {year}: unexpected archive content {[p.name for p in files]}")
        shutil.rmtree(ex)
        return None
    gps = read_html_table(kinds["gps"])
    pts, crs_note = gps_to_points(gps)
    inb = pts[pts.geometry.within(box(*BBOX))].copy()
    keep = set(inb["p1"])
    tabs = {"gps": inb}
    for k in ("accidents", "vehicles", "persons", "pedestrians"):
        if k in kinds:
            tabs[k] = read_html_table(kinds[k], keep_ids=keep)
    shutil.rmtree(ex)  # national tables are large; only the filtered rows are kept
    print(f"  {year}: {len(gps)} GPS rows nationally, {len(keep)} in bbox; coordinates {crs_note}")
    for t in tabs.values():
        t["year_file"] = year
    tabs["_crs_note"] = crs_note  # type: ignore[assignment]
    tabs["_n_national"] = len(gps)  # type: ignore[assignment]
    return tabs


def main() -> None:
    out = raw_dir("accidents")
    man = Manifest(
        source="accidents",
        title="Policie ČR: dopravní nehody (otevřená data) – Olomouc",
        provider="Policie České republiky",
        licence="unstated (Police CR open data)",
        catalogue_id="C6",
    )
    this_year = date.today().year
    links = {y: find_links(y) for y in range(FIRST_YEAR, this_year + 1)}
    cb_url = next((links[y]["codebook"] for y in sorted(links, reverse=True) if "codebook" in links[y]), None)
    if cb_url is None:
        raise RuntimeError("codebook link not found on the yearly pages")
    download(cb_url, out / "codebook.xlsx")
    cb = parse_codebook(out / "codebook.xlsx")
    save_table(cb, out / "codebook.parquet")
    maps = code_maps(cb)
    man.add(name="codebook.xlsx", url=cb_url, rows=len(cb), note=f"{cb['item'].nunique()} items parsed into codebook.parquet")

    parts: dict[str, list[pd.DataFrame]] = {k: [] for k in ("gps", "accidents", "vehicles", "persons", "pedestrians")}
    for y in sorted(links):
        url = links[y].get("data")
        if not url:
            print(f"  {y}: no data link on {YEAR_PAGE.format(year=y)}")
            continue
        tabs = process_year(y, url, out)
        if tabs is None:
            continue
        for k in parts:
            if k in tabs:
                parts[k].append(tabs[k])
        man.add(
            name=f"data{y}.rar",
            url=url,
            rows=len(tabs["accidents"]),
            note=f"{tabs['_n_national']} accidents nationally; {len(tabs['accidents'])} in bbox; GPS {tabs['_crs_note']}",
        )

    gps = gpd.GeoDataFrame(pd.concat(parts["gps"], ignore_index=True), geometry="geometry", crs=4326)
    acc = pd.concat(parts["accidents"], ignore_index=True)
    veh = pd.concat(parts["vehicles"], ignore_index=True) if parts["vehicles"] else pd.DataFrame()
    per = pd.concat(parts["persons"], ignore_index=True) if parts["persons"] else pd.DataFrame()
    ped = pd.concat(parts["pedestrians"], ignore_index=True) if parts["pedestrians"] else pd.DataFrame()

    # Same accident id can appear in two yearly files (late corrections): keep the newest.
    acc = acc.sort_values("year_file").drop_duplicates("p1", keep="last")
    gps = gps.sort_values("year_file").drop_duplicates("p1", keep="last")
    gcols = [c for c in ("d", "e", "h", "i", "j", "k", "x_sjtsk", "y_sjtsk", "geometry") if c in gps.columns]
    acc = acc.merge(gps[["p1"] + gcols], on="p1", how="left")

    # Time.
    acc["date"] = pd.to_datetime(acc["p2a"], format="%d.%m.%Y", errors="coerce")
    # p2b = hhmm; mm == 60 -> minute unknown, hh == 25 -> time unknown.
    hhmm = pd.to_numeric(acc["p2b"], errors="coerce")
    hour, minute = hhmm // 100, hhmm % 100
    hour_ok = hour.between(0, 23)
    min_ok = hour_ok & minute.between(0, 59)
    acc["hour"] = hour.where(hour_ok).astype("Int64")
    acc["time_precision"] = pd.Series("unknown", index=acc.index).mask(hour_ok, "hour").mask(min_ok, "minute")
    acc["ts_local"] = (
        acc["date"] + pd.to_timedelta(hour.where(hour_ok), unit="h") + pd.to_timedelta(minute.where(min_ok, 0), unit="m")
    )
    for c in ("p13a", "p13b", "p13c", "p34"):
        acc[c + "_n"] = pd.to_numeric(acc[c], errors="coerce").astype("Int64")
    # Column header "p14*100": the form holds hundreds of CZK, the file already holds CZK.
    acc["damage_czk"] = pd.to_numeric(acc["p14*100"].str.replace(",", ".", regex=False), errors="coerce")
    for item, name in DECODE.items():
        if item in acc.columns and item in maps:
            acc[f"{item}_{name}_txt"] = _decode_col(acc[item], maps[item])

    # Vehicle summary per accident.
    if len(veh):
        veh["p44_txt"] = _decode_col(veh["p44"], maps.get("p44", {}))
        if "p48a" in veh and "p48a" in maps:
            veh["p48a_txt"] = _decode_col(veh["p48a"], maps["p48a"])
        v = pd.to_numeric(veh["p44"], errors="coerce")
        weight_t = pd.to_numeric(veh["p45b"].str.replace(",", ".", regex=False), errors="coerce")  # lorries: total weight t
        veh["is_truck"] = v.isin(TRUCK_CODES)  # p44=5 includes vans <= 3.5 t
        veh["is_truck_heavy"] = v.isin({6, 7}) | (v.eq(5) & weight_t.gt(3.5))
        s = veh.assign(
            n_veh=1,
            n_truck=veh["is_truck"].astype(int),
            n_truck_heavy=veh["is_truck_heavy"].astype(int),
            n_bus=v.eq(8).astype(int),
            n_moto=v.eq(2).astype(int),
            n_bike=v.eq(13).astype(int),
            n_tram=v.eq(10).astype(int),
        ).groupby("p1")[["n_veh", "n_truck", "n_truck_heavy", "n_bus", "n_moto", "n_bike", "n_tram"]].sum()
        s["vehicle_types"] = veh.groupby("p1")["p44_txt"].agg(lambda x: "; ".join(sorted(set(map(str, x.dropna())))))
        acc = acc.merge(s.add_prefix("veh_"), left_on="p1", right_index=True, how="left")
    if len(ped):
        acc["n_pedestrians"] = acc["p1"].map(ped.groupby("p1").size()).fillna(0).astype(int)
    if len(per):
        conseq = pd.to_numeric(per["p59g"], errors="coerce")
        acc["persons_in_vehicles"] = acc["p1"].map(per.groupby("p1").size()).fillna(0).astype(int)
        acc["persons_injured"] = acc["p1"].map(per[conseq.isin([1, 2, 3])].groupby("p1").size()).fillna(0).astype(int)

    acc = gpd.GeoDataFrame(acc, geometry="geometry", crs=4326).sort_values("ts_local").reset_index(drop=True)
    save_table(acc, out / "accidents.parquet")
    for name, t in (("vehicles", veh), ("persons", per), ("pedestrians", ped)):
        if len(t):
            t = t[t["p1"].isin(acc["p1"])]
            save_table(t, out / f"{name}.parquet")
            man.add(name=f"{name}.parquet", url="(from the yearly archives)", rows=len(t), note="rows for accidents in bbox")

    tmin, tmax = acc["date"].min(), acc["date"].max()
    print(f"accidents in bbox: {len(acc)} ({tmin:%Y-%m-%d} -> {tmax:%Y-%m-%d}); per year {acc['date'].dt.year.value_counts().sort_index().to_dict()}")
    print(
        f"  killed {int(acc['p13a_n'].sum())}, serious {int(acc['p13b_n'].sum())}, light {int(acc['p13c_n'].sum())}; "
        f"with lorry {int((acc['veh_n_truck'] > 0).sum())}, with lorry > 3.5 t {int((acc['veh_n_truck_heavy'] > 0).sum())}"
    )
    print(f"  time precision {acc['time_precision'].value_counts().to_dict()}; damage median {acc['damage_czk'].median():.0f} CZK")
    print(f"  road type: {acc.get('p36_druh_komunikace_txt', pd.Series(dtype=str)).value_counts().to_dict()}")
    print(f"  missing time {int(acc['hour'].isna().sum())}, missing geometry {int(acc.geometry.isna().sum())}")
    man.add(
        name="accidents.parquet",
        url=YEAR_PAGE.format(year="YYYY"),
        rows=len(acc),
        time_from=f"{tmin:%Y-%m-%d}",
        time_to=f"{tmax:%Y-%m-%d}",
        note="accidents + GPS joined on p1, filtered to city bbox; S-JTSK d/e kept as x_sjtsk/y_sjtsk; codes decoded in *_txt",
    )
    print(man.save())


if __name__ == "__main__":
    main()

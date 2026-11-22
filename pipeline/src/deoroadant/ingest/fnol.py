"""University Hospital Olomouc (FN Olomouc) vehicle movements in its grounds, 2024 hackathon data (#29).

Public Drive folder, listed via the embedded folder view (HTML, parsed for file ids and names); the xlsx
and the docx description are downloaded with net.drive_download. Every sheet → one parquet; the docx text
is extracted (XML parse only) to description.txt. Licence unstated (hackathon-provided).

Run: uv run python -I -m deoroadant.ingest.fnol
"""

from __future__ import annotations

import html
import re
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

import pandas as pd

from .. import net
from ..config import raw_dir
from .manifest import Manifest

SOURCE = "fnol"
FOLDER = "1OecLfG-UyxkymMd-g98GN0gSVjV0xucD"
LIST_URL = "https://drive.google.com/embeddedfolderview"


def ascii_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "sheet"


def list_folder(folder: str) -> list[tuple[str, str]]:
    r = net.client().get(LIST_URL, params={"id": folder})
    r.raise_for_status()
    pat = re.compile(r'id="entry-([A-Za-z0-9_-]+)".*?class="flip-entry-title">(.*?)</div>', re.S)
    return [(fid, html.unescape(title).strip()) for fid, title in pat.findall(r.text)]


def docx_text(path) -> str:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    paras = []
    for p in root.iter(f"{{{ns['w']}}}p"):
        t = "".join(x.text or "" for x in p.iter(f"{{{ns['w']}}}t"))
        if t.strip():
            paras.append(t)
    return "\n".join(paras)


def _clean_columns(df: pd.DataFrame) -> pd.DataFrame:
    cols, seen = [], {}
    for c in df.columns:
        n = ascii_name(str(c))
        seen[n] = seen.get(n, 0) + 1
        cols.append(n if seen[n] == 1 else f"{n}_{seen[n]}")
    df.columns = cols
    for c in df.columns:  # mixed object columns → string, so Parquet accepts them
        if df[c].dtype == object:
            kinds = {type(v).__name__ for v in df[c].dropna().head(5000)}
            if len(kinds) > 1:
                df[c] = df[c].map(lambda v: None if pd.isna(v) else str(v))
    return df


def main() -> None:
    out = raw_dir(SOURCE)
    files = list_folder(FOLDER)
    print("folder:", files)
    man = Manifest(source=SOURCE, title="Pohyb vozidel v areálu FN Olomouc (Hackathon UP 2024)",
                   provider="Fakultní nemocnice Olomouc", licence="unstated (hackathon-provided)", catalogue_id="#29")
    fdir = out / "files"
    fdir.mkdir(exist_ok=True)
    for fid, title in files:
        ext = title.rsplit(".", 1)[-1].lower() if "." in title else "bin"
        if ext not in ("xlsx", "docx", "xls", "csv"):
            print("skipping", title)
            continue
        dest = fdir / f"{ascii_name(title.rsplit('.', 1)[0])}.{ext}"
        if not dest.exists():
            net.drive_download(fid, dest)
        url = f"https://drive.google.com/file/d/{fid}"
        man.add(name=f"files/{dest.name}", url=url, note=title)
        if ext == "docx":
            txt = docx_text(dest)
            (out / "description.txt").write_text(txt, encoding="utf-8")
            man.add(name="description.txt", url=url, note="plain text of the docx description")
            print(f"docx: {len(txt)} chars")
        elif ext in ("xlsx", "xls"):
            sheets = pd.read_excel(dest, sheet_name=None)
            for sname, df in sheets.items():
                df = _clean_columns(df.dropna(how="all").dropna(axis=1, how="all"))
                if {"datum", "cas"} <= set(df.columns):
                    # gate events: local wall time (Europe/Prague) → UTC-aware ts; local kept in ts_local
                    local = pd.to_datetime(df["datum"].dt.strftime("%Y-%m-%d") + " " + df["cas"].astype(str),
                                           errors="coerce")
                    df.insert(0, "ts_local", local)
                    df.insert(0, "ts", local.dt.tz_localize("Europe/Prague", ambiguous="NaT",
                                                            nonexistent="shift_forward").dt.tz_convert("UTC"))
                    df["cas"] = df["cas"].astype(str)
                name = f"{ascii_name(sname)}.parquet"
                net.save_table(df, out / name)
                tf = str(df["ts"].min()) if "ts" in df else None
                tt = str(df["ts"].max()) if "ts" in df else None
                note = f"sheet {sname!r}"
                if "ts" in df:
                    note += "; ts = UTC, ts_local = Europe/Prague wall time; cislo = anonymised vehicle id"
                man.add(name=name, url=url, rows=len(df), time_from=tf, time_to=tt, note=note)
                print(f"sheet {sname!r} → {name}: {len(df)} rows × {df.shape[1]} cols {tf} → {tt}")
    man.save()


if __name__ == "__main__":
    main()

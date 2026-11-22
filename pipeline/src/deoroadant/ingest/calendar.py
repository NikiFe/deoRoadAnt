"""Calendar features for Olomouc, one row per date 2025-06-01 → 2027-01-31.

Columns: date, weekday, is_weekend, is_public_holiday, public_holiday_name, is_school_holiday,
school_holiday_name, is_school_day, up_semester (teaching / exam / break), up_day_off,
up_note, event, sigma_home_match, sources.

Sources (all public; URLs in sources.json and, per row, the `sources` column):
  * public holidays: date.nager.at API (machine-readable).
  * school holidays: MŠMT "Organizace školního roku" 2024/25, 2025/26, 2026/27 (official PDFs; the
    MŠMT site is now a JS app, so the archived copies on web.archive.org are fetched; the 2026/27
    dates were cross-checked against the MŠMT Infoservis 09/2026 bulletin on edu.gov.cz).
    Spring break follows okres Olomouc.
  * UP semester: no central UP schedule could be retrieved; the Faculty of Arts (FF UP, the largest
    faculty in the centre) schedules 2024/25 to 2026/27 are used. Other faculties differ (e.g. LF).
  * events: Flora Olomouc (organiser site, city tourism calendar), Christmas markets (city news 2025,
    organiser site 2026).
  * sigma_home_match: not determined (no reliable fixture list found quickly) -> left empty ("unknown").
The dates below were read from these documents; on each run the documents are downloaded into
sources/ and every date is checked for in their text (verified flag in sources.json).

Run: uv run python -I -m deoroadant.ingest.calendar
"""

from __future__ import annotations

import html
import re
import shutil
import subprocess
from datetime import date

import pandas as pd

from ..config import raw_dir
from ..net import client, download, get_json, write_json
from .manifest import Manifest

START, END = date(2025, 6, 1), date(2027, 1, 31)
WB = "https://web.archive.org/web/{ts}id_/https://www.msmt.cz/uploads/O201/Organizace_skolniho_roku_{y}.pdf"
FF = "https://www.ff.upol.cz/fileadmin/userdata/FF/studium/harmonogram/Harmonogram_FF-{y}.pdf"

SOURCES = {
    "nager": ("https://date.nager.at/api/v3/PublicHolidays/{year}/CZ", "api", "public holidays CZ"),
    "msmt_2024_25": (WB.format(ts="20240422083337", y="2024_2025"), "pdf", "MŠMT Organizace školního roku 2024/2025 (archived copy)"),
    "msmt_2025_26": (WB.format(ts="20221127084714", y="2025_2026"), "pdf", "MŠMT Organizace školního roku 2025/2026 (archived copy)"),
    "msmt_2026_27": (WB.format(ts="20220619114454", y="2026_2027"), "pdf", "MŠMT Organizace školního roku 2026/2027 (archived copy)"),
    "msmt_infoservis_09_2026": ("https://edu.gov.cz/wp-content/uploads/2026/08/INFOSERVIS_09_2026.pdf", "pdf", "MŠMT Infoservis 09/2026 (cross-check 2026/27)"),
    "ff_up_2024_25": (FF.format(y="2024-2025"), "pdf", "Harmonogram FF UP 2024/2025"),
    "ff_up_2025_26": (FF.format(y="2025-2026"), "pdf", "Harmonogram FF UP 2025/2026"),
    "ff_up_2026_27": (FF.format(y="2026-2027_final"), "pdf", "Harmonogram FF UP 2026/2027"),
    "flora_2025_podzim": ("https://tourism.olomouc.eu/en/akce/flora-olomouc-hortikomplex-3/", "html", "Flora Olomouc – Hortikomplex 2025"),
    "flora_2026_jaro": ("https://akce.flora-ol.cz/flora-olomouc-2026/en", "html", "Flora Olomouc 2026 (spring)"),
    "flora_2026_podzim": ("https://tourism.olomouc.eu/en/akce/flora-olomouc-hortikomplex-2026", "html", "Flora Olomouc – Hortikomplex 2026"),
    "trhy_2025": ("https://www.olomouc.eu/aktualni-informace/aktuality/30549", "html", "Olomouc Christmas markets 2025 (city news 13 Nov 2025)"),
    "trhy_2026": ("https://www.vanocnitrhy.eu/", "html", "Olomouc Christmas markets 2026 (organiser Kulturní Olomouc o.p.s.)"),
}

# (from, to, name, source id, evidence text that must appear in the source)
SCHOOL_HOLIDAYS = [
    ("2025-07-01", "2025-08-31", "hlavní prázdniny", "msmt_2024_25", "1. července 2025 do 31. srpna 2025"),
    ("2025-10-27", "2025-10-27", "podzimní prázdniny", "msmt_2025_26", "pondělí 27. října a středu 29. října 2025"),
    ("2025-10-29", "2025-10-29", "podzimní prázdniny", "msmt_2025_26", "pondělí 27. října a středu 29. října 2025"),
    ("2025-12-22", "2026-01-02", "vánoční prázdniny", "msmt_2025_26", "pondělí 22. prosince 2025 a končí v pátek 2. ledna 2026"),
    ("2026-01-30", "2026-01-30", "pololetní prázdniny", "msmt_2025_26", "pátek 30. ledna 2026"),
    ("2026-02-02", "2026-02-08", "jarní prázdniny (okres Olomouc)", "msmt_2025_26", "2. 2. - 8. 2. 2026 Mladá Boleslav, Příbram, Tábor, Prachatice, Strakonice, Ústí nad Labem, Chomutov, Most, Jičín, Rychnov nad Kněžnou, Olomouc"),
    ("2026-04-02", "2026-04-02", "velikonoční prázdniny", "msmt_2025_26", "čtvrtek 2. dubna 2026"),
    ("2026-07-01", "2026-08-31", "hlavní prázdniny", "msmt_2025_26", "1. července 2026 do 31. srpna 2026"),
    ("2026-10-29", "2026-10-30", "podzimní prázdniny", "msmt_2026_27", "čtvrtek 29. října a pátek 30. října 2026"),
    ("2026-12-23", "2027-01-03", "vánoční prázdniny", "msmt_2026_27", "středu 23. prosince 2026 a končí v neděli 3. ledna 2027"),
    ("2027-01-29", "2027-01-29", "pololetní prázdniny", "msmt_2026_27", "pátek 29. ledna 2027"),
]
CROSS_CHECKS = [  # extra evidence only (not used to build rows)
    ("msmt_infoservis_09_2026", "29. - 30. 10. 2026"),
    ("msmt_infoservis_09_2026", "23. 12. 2026 - 2. 1. 2027"),
    ("msmt_infoservis_09_2026", "29. 1. 2027"),
    ("msmt_2026_27", "8. 2. - 14. 2. 2027 Mladá Boleslav, Příbram, Tábor, Prachatice, Strakonice, Ústí nad Labem, Chomutov, Most, Jičín, Rychnov nad Kněžnou, Olomouc"),
]
# UP (FF) periods; days not covered are "break".
UP_PERIODS = [
    ("2025-05-12", "2025-06-30", "exam", "ff_up_2024_25", "12. 5. - 30. 6. 2025"),
    ("2025-09-22", "2025-12-19", "teaching", "ff_up_2025_26", "22. 9. - 19. 12. 2025"),
    ("2026-01-05", "2026-02-06", "exam", "ff_up_2025_26", "5. 1. - 6. 2. 2026"),
    ("2026-02-09", "2026-05-07", "teaching", "ff_up_2025_26", "9. 2. - 7. 5. 2026"),
    ("2026-05-11", "2026-06-30", "exam", "ff_up_2025_26", "11. 5. - 30. 6. 2026"),
    ("2026-09-21", "2026-12-18", "teaching", "ff_up_2026_27", "21. 9. - 18. 12. 2026"),
    ("2027-01-04", "2027-02-05", "exam", "ff_up_2026_27", "4. 1. - 5. 2. 2027"),
]
UP_DAYS_OFF = [  # university-wide (rektorské volno / sports day)
    ("2025-12-23", "2025-12-23", "rektorské volno", "ff_up_2025_26", "23. 12. 2025 rektorské volno"),
    ("2025-12-30", "2025-12-31", "rektorské volno", "ff_up_2025_26", "30.-31. 12. 2025 rektorské volno"),
    ("2026-05-13", "2026-05-13", "Sportovní den UP (rektorské volno)", "ff_up_2025_26", "13. 5. 2026 Sportovní den UP"),
    ("2026-12-23", "2026-12-23", "rektorské volno", "ff_up_2026_27", "23. 12. 2026 rektorské volno"),
    ("2026-12-28", "2026-12-31", "rektorské volno", "ff_up_2026_27", "28. -31. 12. 2026 rektorské volno"),
]
EVENTS = [
    ("2025-10-02", "2025-10-05", "Flora Olomouc – Hortikomplex (podzim)", "flora_2025_podzim", "2. 10. 2025, 09:00 - 5"),
    ("2025-11-04", "2026-01-04", "Vánoční tržnice s kluzištěm", "trhy_2025", "Vánoční tržnice s kluzištěm: 4. 11. 2025 - 4"),
    ("2025-11-21", "2025-12-23", "Vánoční trhy (Horní a Dolní náměstí)", "trhy_2025", "21. 11. - 23. 12. 2025"),
    ("2025-12-26", "2025-12-31", "Vánoční trhy – omezený provoz", "trhy_2025", "omezený provoz 26. 12. - 31. 12. 2025"),
    ("2026-04-23", "2026-04-26", "Flora Olomouc (jaro)", "flora_2026_jaro", "April 23-26, 2026"),
    ("2026-10-08", "2026-10-11", "Flora Olomouc – Hortikomplex (podzim)", "flora_2026_podzim", "8. 10. 2026, 09:00 - 11"),
    ("2026-11-22", "2026-12-24", "Vánoční trhy (Horní a Dolní náměstí)", "trhy_2026", "22. LISTOPADU - 24. PROSINCE 2026"),
]


def _norm(text: str) -> str:
    text = text.replace("\u2013", "-").replace("\u2014", "-").replace(" ", " ")
    text = re.sub(r"\s*-\s*", " - ", text)
    return " ".join(text.split())


def _norm_ev(s: str) -> str:
    return _norm(s)


def fetch_source_texts(src_dir) -> dict[str, str | None]:
    """Download each document into sources/ and return its text (PDF via pdftotext, HTML stripped)."""
    if src_dir.exists():
        shutil.rmtree(src_dir)
    src_dir.mkdir(parents=True)
    pdftotext = shutil.which("pdftotext")
    texts: dict[str, str | None] = {}
    for sid, (url, kind, _) in SOURCES.items():
        if kind == "api":
            continue
        try:
            if kind == "pdf":
                path = download(url, src_dir / f"{sid}.pdf")
                if path.read_bytes()[:5] != b"%PDF-":
                    texts[sid] = None
                    continue
                if pdftotext is None:
                    texts[sid] = None
                    continue
                # Plain mode keeps wrapped paragraphs together, -layout keeps table rows together.
                parts = []
                for extra in ([], ["-layout"]):
                    res = subprocess.run([pdftotext, *extra, str(path), "-"], capture_output=True, timeout=60, check=False)
                    parts.append(_norm(res.stdout.decode("utf-8", "replace")))
                texts[sid] = " || ".join(parts)
            else:
                r = client().get(url)
                r.raise_for_status()
                (src_dir / f"{sid}.html").write_text(r.text, encoding="utf-8")
                txt = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", r.text, flags=re.S | re.I)
                texts[sid] = _norm(html.unescape(txt))
        except Exception as exc:  # noqa: BLE001 - a missing source must not stop the calendar
            print(f"  source {sid}: fetch failed ({exc})")
            texts[sid] = None
    return texts


def _expand(rows):
    for a, b, name, sid, ev in rows:
        for d in pd.date_range(a, b, freq="D"):
            yield d.date(), name, sid, ev


def main() -> None:
    out = raw_dir("calendar")
    man = Manifest(
        source="calendar",
        title="Kalendář: svátky, školní prázdniny (okres Olomouc), semestr UP, akce",
        provider="date.nager.at; MŠMT; Univerzita Palackého (FF); Výstaviště Flora Olomouc; Statutární město Olomouc; Kulturní Olomouc",
        licence="public documents / factual dates (nager.at data: MIT-licensed API)",
        catalogue_id="C8",
    )
    texts = fetch_source_texts(out / "sources")
    checks: dict[str, list[dict]] = {sid: [] for sid in SOURCES}

    def check(sid: str, ev: str) -> bool | None:
        t = texts.get(sid)
        ok = None if t is None else _norm_ev(ev) in t
        checks[sid].append({"evidence": ev, "found": ok})
        return ok

    for rows in (SCHOOL_HOLIDAYS, UP_PERIODS, UP_DAYS_OFF, EVENTS):
        for a, b, name, sid, ev in rows:
            ok = check(sid, ev)
            if ok is not True:
                print(f"  WARNING {sid}: evidence {'not checked' if ok is None else 'NOT FOUND'} for {name} {a}..{b}: {ev!r}")
    for sid, ev in CROSS_CHECKS:
        if check(sid, ev) is not True:
            print(f"  WARNING cross-check {sid}: {ev!r} not confirmed")

    days = pd.DataFrame({"date": pd.date_range(START, END, freq="D")})
    days["weekday"] = days["date"].dt.day_name()
    days["is_weekend"] = days["date"].dt.day_of_week >= 5
    src_col: dict[date, set[str]] = {d.date(): set() for d in days["date"]}

    # Public holidays.
    hol = {}
    for year in sorted({START.year, END.year} | set(range(START.year, END.year + 1))):
        for h in get_json(SOURCES["nager"][0].format(year=year)):
            if "Public" in (h.get("types") or ["Public"]):
                hol[date.fromisoformat(h["date"])] = h["localName"]
    days["is_public_holiday"] = days["date"].dt.date.map(lambda d: d in hol)
    days["public_holiday_name"] = days["date"].dt.date.map(hol.get)
    for d in hol:
        if d in src_col:
            src_col[d].add("nager")

    # School holidays (okres Olomouc).
    sh: dict[date, str] = {}
    for d, name, sid, _ in _expand(SCHOOL_HOLIDAYS):
        sh[d] = name
        if d in src_col:
            src_col[d].add(sid)
    days["is_school_holiday"] = days["date"].dt.date.map(lambda d: d in sh)
    days["school_holiday_name"] = days["date"].dt.date.map(sh.get)
    days["is_school_day"] = ~(days["is_weekend"] | days["is_public_holiday"] | days["is_school_holiday"])

    # UP semester (FF UP).
    up: dict[date, str] = {}
    for d, name, sid, _ in _expand(UP_PERIODS):
        up[d] = name
        if d in src_col:
            src_col[d].add(sid)
    days["up_semester"] = days["date"].dt.date.map(lambda d: up.get(d, "break"))
    off: dict[date, str] = {}
    for d, name, sid, _ in _expand(UP_DAYS_OFF):
        off[d] = name
        if d in src_col:
            src_col[d].add(sid)
    days["up_day_off"] = days["date"].dt.date.map(lambda d: d in off) | days["is_public_holiday"]
    days["up_note"] = days["date"].dt.date.map(off.get)

    # Events (several can overlap -> joined with "; ").
    ev: dict[date, list[str]] = {}
    for d, name, sid, _ in _expand(EVENTS):
        ev.setdefault(d, []).append(name)
        if d in src_col:
            src_col[d].add(sid)
    days["event"] = days["date"].dt.date.map(lambda d: "; ".join(ev[d]) if d in ev else None)
    days["sigma_home_match"] = "unknown"  # not determined: no reliable fixture list found quickly

    days["sources"] = days["date"].dt.date.map(lambda d: " ".join(sorted(src_col[d])) or None)
    days["date"] = days["date"].dt.date
    days.to_csv(out / "calendar.csv", index=False)

    write_json(
        {
            "sources": {
                sid: {
                    "url": url,
                    "kind": kind,
                    "title": title,
                    "checks": checks.get(sid, []),
                    "verified": (all(c["found"] for c in checks[sid]) if checks.get(sid) else None),
                }
                for sid, (url, kind, title) in SOURCES.items()
            },
            "unknowns": {
                "sigma_home_match": "not determined - no reliable machine-readable fixture list found within the time box",
                "up_semester": "Faculty of Arts schedule used; central UP schedule (rector's directive) not retrievable; LF/PdF differ",
                "events_other": "no other large events with a reliable machine-readable source were added",
                "flora_2027_spring": "outside range / not published",
            },
            "notes": "MŠMT site is a JS app since 2026; its PDFs were read from web.archive.org copies of the official URLs.",
        },
        out / "sources.json",
    )

    n_ok = sum(1 for s in checks.values() for c in s if c["found"])
    n_all = sum(len(s) for s in checks.values())
    print(f"calendar.csv: {len(days)} days {days['date'].min()} -> {days['date'].max()}")
    print(
        f"  public holidays {int(days['is_public_holiday'].sum())}, school-holiday days {int(days['is_school_holiday'].sum())}, "
        f"school days {int(days['is_school_day'].sum())}, event days {int(days['event'].notna().sum())}"
    )
    print(f"  up_semester {days['up_semester'].value_counts().to_dict()}")
    print(f"  evidence found in source text: {n_ok}/{n_all}")
    man.add(
        name="calendar.csv",
        url="see sources.json",
        rows=len(days),
        time_from=str(START),
        time_to=str(END),
        note=f"dates checked against downloaded source text: {n_ok}/{n_all} found; sigma_home_match unknown",
    )
    man.add(name="sources.json", url="-", note="source URLs, evidence checks, explicit unknowns")
    print(man.save())


if __name__ == "__main__":
    main()

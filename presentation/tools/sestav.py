"""Složí prezentaci k odevzdání do jednoho souboru: presentation/nahrat/index.html.

Do souboru se vloží styl, písmo, data mapy i všechny skripty, takže k běhu nepotřebuje nic dalšího než
obě videa, která leží vedle něj ve složce media/. Všechny odkazy jsou relativní, složku nahrat/ jde
proto zkopírovat kamkoli, na jiný počítač i na web, a otevřít index.html.

Odevzdávaná kopie nemá text pro řečníka ani odpočet: věty z verze.js se do ní vůbec nedostanou
a klávesy N, T a R v ní nic nedělají. Na zkoušení slouží presentation/index.html, kde obojí zůstává.

    python3 presentation/tools/sestav.py
"""
import base64
import re
import shutil
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent      # presentation/
OUT = SRC / "nahrat"
STR = r'"(?:[^"\\]|\\.)*"'                         # jeden řetězec v uvozovkách


def font_uri(match):
    path = SRC / match.group(1)
    return "url(data:font/woff2;base64," + base64.b64encode(path.read_bytes()).decode("ascii") + ")"


def without_notes(js: str) -> str:
    """verze.js bez vět pro řečníka: v poznámkách zůstanou jen délky kroků, v kapitolách videa jen názvy."""
    head, rest = js[: js.index("window.VYCHOZI")], js[js.index("window.VYCHOZI"):]
    a, b = rest.index("window.POZNAMKY"), rest.index("window.KAPITOLY")
    verze, notes, chapters = rest[:a], rest[a:b], rest[b:]
    verze = re.sub(r"\n +(?:hlavni|duraz): " + STR + ",", "", verze)
    verze = re.sub(r"/\*.*?\*/\s*", "", verze, flags=re.S)
    notes = re.sub(r"\[(\d+), " + STR + r"\]", r'[\1, ""]', notes)
    notes = re.sub(r"/\*.*?\*/\s*", "", notes, flags=re.S)
    chapters = re.sub(r"(\[\s*[\d.]+,\s*" + STR + r",\s*)" + STR + r"(\s*\])", r'\1""\2', chapters)
    chapters = re.sub(r"/\*.*?\*/\s*", "", chapters, flags=re.S)
    out = '"use strict";\n' + verze + notes + chapters
    assert not re.search(r'\[\d+, "[^"]', notes), "v poznámkách zůstal text"
    assert not re.search(r'",\s*"[^"]', chapters), "v kapitolách zůstal text"
    assert "hlavni" not in out and "duraz" not in out
    return out


html = (SRC / "index.html").read_text(encoding="utf-8")

# styl i s písmem
css = (SRC / "deck.css").read_text(encoding="utf-8")
css, fonts = re.subn(r"url\((assets/fonts/[^)]+\.woff2)\)", font_uri, css)
html, links = re.subn(r'<link rel="stylesheet" href="deck\.css">', lambda m: "<style>\n" + css + "\n</style>", html)

# skripty v pořadí, v jakém je stránka načítá
scripts = 0


def inline(match):
    global scripts
    scripts += 1
    code = (SRC / match.group(1)).read_text(encoding="utf-8")
    if match.group(1) == "verze.js":
        code = without_notes(code)
    return "<script>\n" + code.replace("</script", "<\\/script") + "\n</script>"


html = re.sub(r'<script src="([^"]+)"></script>', inline, html)
assert links == 1 and fonts == 4 and scripts == 4, (links, fonts, scripts)

# odevzdávaná kopie: bez textu pro řečníka a bez odpočtu
html, n1 = re.subn(r"<!--\s*deoRoadAnt, prezentace týmu NIL.*?-->",
                   "<!-- deoRoadAnt, prezentace týmu NIL (Jan Holub, Nicolas Zelenda), Hackathon Olomouckého kraje 2026.\n"
                   "  Ovládání: šipka vpravo, mezerník nebo kliknutí = další krok, šipka vlevo = zpět, F = celá obrazovka.\n"
                   "  Videa leží vedle tohoto souboru ve složce media/. -->", html, count=1, flags=re.S)
html, n2 = re.subn(r'<div id="help">[^<]*</div>', '<div id="help">→ další krok, ← zpět, F celá obrazovka</div>', html, count=1)
html, n3 = re.subn(r"<script>\n", "<script>window.EXPORT = true;</script>\n<script>\n", html, count=1)
assert (n1, n2, n3) == (1, 1, 1), (n1, n2, n3)

left = re.findall(r'(?:src|href)="(?!data:|#)([^"]+)"', html)
assert not left, f"odkaz na další soubor: {left}"

OUT.mkdir(exist_ok=True)
# zbytky starší podoby složky (víc souborů) pryč, ať v ní není nic navíc
for name in ("deck.css", "deck.js", "mapa.js", "verze.js"):
    (OUT / name).unlink(missing_ok=True)
for name in ("data", "assets"):
    if (OUT / name).is_dir():
        shutil.rmtree(OUT / name)
(OUT / "index.html").write_text(html, encoding="utf-8")
(OUT / "media").mkdir(exist_ok=True)
for video in ("demo.mp4", "smycka.mp4"):
    src, dst = SRC / "media" / video, OUT / "media" / video
    if not dst.exists() or dst.stat().st_size != src.stat().st_size or dst.stat().st_mtime < src.stat().st_mtime:
        shutil.copy2(src, dst)

print(f"nahrat/index.html  {len(html.encode('utf-8')) / 1e6:.1f} MB (styl, písmo, data a skripty uvnitř, bez textu pro řečníka)")
for f in sorted(OUT.rglob("*")):
    if f.is_file():
        print(f"  {f.relative_to(OUT)}  {f.stat().st_size / 1e6:.1f} MB")

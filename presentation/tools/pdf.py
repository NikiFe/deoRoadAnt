"""Vyrobí z prezentace PDF pro případ, že na místě nepůjde pustit HTML: presentation/nahrat/zaloha/deoRoadAnt-NIL.pdf.

Každý krok prezentace je jedna stránka 16:9 (1920 x 1080 bodů obrazu), takže listováním v PDF se snímky
skládají stejně jako při přehrávání. Video nahrazuje šest záběrů z nahrávky s popiskem. Stránky jsou
snímky obrazovky z bezhlavého Chromia, které otevře odevzdávanou kopii nahrat/index.html.

Potřebuje: chromium (nebo google-chrome) a pythonové balíčky websockets a pillow.

    python3 presentation/tools/sestav.py && python3 presentation/tools/pdf.py
"""
import asyncio
import base64
import io
import json
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

import websockets
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "nahrat" / "index.html"
OUT = ROOT / "nahrat" / "zaloha" / "deoRoadAnt-NIL.pdf"
PORT = 9467
STILLS = [(5, "Mapa celého města"), (21, "Jedna ulice zblízka"), (33, "Otázka na zeleň"), (44, "Uzavírka Pražské, návrh a odpověď"),
          (55, "Uzavírka Pražské, dopad"), (65, "Provoz v čase")]
QUIET = "(() => { const s = document.createElement('style'); s.textContent = '#help{display:none!important} *{cursor:none!important}'; document.head.appendChild(s); })()"


class Tab:
    def __init__(self, ws):
        self.ws, self.n = ws, 0

    async def call(self, method, **params):
        self.n += 1
        mid = self.n
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == mid:
                return msg.get("result", {})

    async def js(self, expr):
        r = await self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")

    async def shot(self):
        r = await self.call("Page.captureScreenshot", format="png")
        return Image.open(io.BytesIO(base64.b64decode(r["data"]))).convert("RGB")

    async def open(self, at):
        await self.call("Page.navigate", url="about:blank")
        await asyncio.sleep(0.15)
        await self.call("Page.navigate", url=f"{PAGE.as_uri()}#{at}")
        for _ in range(80):
            await asyncio.sleep(0.15)
            if await self.js("!!(window.Deck && document.querySelector('.slide.on'))"):
                break
        await self.js(QUIET)
        await asyncio.sleep(1.7)


async def main():
    exe = next(x for x in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome") if shutil.which(x))
    profile = tempfile.mkdtemp(prefix="deoroadant-pdf-")
    proc = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
                             "--hide-scrollbars", "--window-size=1280,720", "--autoplay-policy=no-user-gesture-required", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=1))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                await asyncio.sleep(0.2)
        tab = Tab(await websockets.connect(page["webSocketDebuggerUrl"], max_size=None))
        await tab.call("Page.enable")
        await tab.call("Runtime.enable")
        await tab.call("Emulation.setDeviceMetricsOverride", width=1280, height=720, deviceScaleFactor=1.5, mobile=False)

        await tab.open("1.1")
        counts = json.loads(await tab.js("JSON.stringify(Deck.notes.map(s => s.length))"))
        ids = json.loads(await tab.js("JSON.stringify(Deck.slides.map(s => s.id))"))
        pages = []
        for i, n in enumerate(counts):
            if ids[i] == "video":
                await tab.open(f"{i + 1}.1")
                for t, title in STILLS:
                    await tab.js(f"""(async () => {{ const v = document.querySelector('#demo'); v.pause();
                        await new Promise((ok) => {{ v.addEventListener('seeked', ok, {{ once: true }}); v.currentTime = {t}; setTimeout(ok, 3000); }});
                        let c = document.querySelector('#pdf-chip'); if (!c) {{ c = document.createElement('div'); c.id = 'pdf-chip';
                          c.style.cssText = 'position:absolute;left:22px;bottom:18px;z-index:60;background:#fff;color:#15181c;border:1.5px solid #d5d9de;border-radius:999px;padding:5px 18px;font-size:20px;font-weight:600;box-shadow:0 4px 16px rgba(20,25,31,.18)';
                          document.querySelector('#stage').appendChild(c); }}
                        c.textContent = 'Ukázka aplikace, záběr z videa: ' + {json.dumps(title, ensure_ascii=False)}; }})()""")
                    await asyncio.sleep(0.5)
                    pages.append(await tab.shot())
                    print(f"  video {t} s: {title}")
                continue
            for s in range(n):
                await tab.open(f"{i + 1}.{s + 1}")
                if ids[i] == "titul":
                    await asyncio.sleep(1.5)
                pages.append(await tab.shot())
            print(f"  {ids[i]}: {n}")
        OUT.parent.mkdir(exist_ok=True)
        pages[0].save(OUT, "PDF", save_all=True, append_images=pages[1:], resolution=144.0, quality=90,
                      title="deoRoadAnt, tým NIL", author="Jan Holub, Nicolas Zelenda")
        print(f"{OUT.relative_to(ROOT)}: {len(pages)} stran, {OUT.stat().st_size / 1e6:.1f} MB, {pages[0].size[0]} x {pages[0].size[1]}")
    finally:
        proc.terminate()
        shutil.rmtree(profile, ignore_errors=True)


asyncio.run(main())

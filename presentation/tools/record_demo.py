"""Records the presentation's screen recording from the running app.

    pipeline/.venv/bin/python -I presentation/tools/record_demo.py            # demo.mp4, smycka.mp4, demo.json
    pipeline/.venv/bin/python -I presentation/tools/record_demo.py --dry      # walk the shots without filming
    pipeline/.venv/bin/python -I presentation/tools/record_demo.py --only loop

The app must be running (web on 5173, backend 8787, service 8788). A headless Chromium drives it over the
DevTools protocol. The page's clock is replaced by one the recorder steps a thirtieth of a second at a time,
so the film is smooth however slowly the software renderer draws a frame. Waiting for the server is cut to
about a second. Needs /usr/bin/chromium and ffmpeg.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[2]
MEDIA = ROOT / "presentation" / "media"
APP = "http://localhost:5173/"
PORT = 9347
FPS = 30
# 1440 x 810 CSS pixels at 4/3 scale gives a 1920 x 1080 film whose interface is a third larger
# than at scale 1, so the labels stay readable on a projector.
CSS_W, CSS_H, SCALE = 1440, 810, 4 / 3

# ---------------------------------------------------------------------------------------------
# The shot list. Each step is (action, arguments...):
#   click target            move the pointer there and click ("text=…" a button's label, "aria=…" its
#                           aria-label, otherwise a CSS selector)
#   type target text        click the field and type
#   hold seconds            a still moment (filmed sparsely, stretched or squeezed to fit the length)
#   live seconds            film every frame (the map is moving)
#   wait condition          wait until the JavaScript condition holds; at most a second of it is filmed
#   scroll selector to sec  scroll a box (to: pixels, or a selector inside it to bring to the top)
#   slider selector value sec
#   move target             move the pointer only
# ---------------------------------------------------------------------------------------------
SHOTS = [
    {
        "id": "mapa",
        "title": "Mapa celého města",
        "say": "Šířka čáry jsou auta za pracovní den a barva říká, jak se lidem v ulici žije, celkově, v noci, v horku a v hluku.",
        "steps": [
            ("hold", 1.6),
            ("click", "text=V noci"), ("hold", 1.2),
            ("click", "text=Horko"), ("hold", 1.2),
            ("click", "text=Hluk"), ("hold", 1.2),
            ("click", "text=Celkově"), ("hold", 0.8),
        ],
    },
    {
        "id": "ulice",
        "title": "Jedna ulice zblízka",
        "say": "Každá ulice má svůj panel s provozem, pěti skóre a profilem, a když přidám zeleň, skóre se hned přepočítá.",
        "steps": [
            ("type", "#q", "Dobrovského"),
            ("live", 2.6),
            ("wait", "!!document.querySelector('.panel .stats--5 .mid')"),
            ("hold", 2.0),
            ("scroll", ".panel", ".profile", 1.2),
            ("hold", 2.2),
            ("scroll", ".panel", ".stats--5", 1.0),
            ("slider", "#sl-green", 70, 1.6),
            ("wait", "!!document.querySelector('.panel .delta')"),
            ("hold", 2.4),
        ],
    },
    {
        "id": "zelen",
        "title": "Otázka na zeleň",
        "say": "Zeptám se vlastními slovy, kde by zeleň pomohla nejvíc, a dostanu pět ulic s čísly ověřenými proti datům.",
        "steps": [
            ("click", "aria=Zavřít panel"),
            ("type", ".ask-input", "Kde by zeleň pomohla nejvíc?"),
            ("click", ".ask-send"),
            ("wait", "document.querySelectorAll('.chat .msg--ai .pill').length >= 3"),
            ("live", 1.8),
            ("hold", 3.4),
        ],
    },
    {
        "id": "uzavirka",
        "title": "Uzavírka Pražské",
        "say": "Napíšu Zavři Pražskou, návrh se nakreslí čárkovaně a po potvrzení simulace ukáže, kam se auta přesunou a komu přibudou nákladní kilometry.",
        "steps": [
            ("type", "#chat-q", "Zavři Pražskou"),
            ("click", ".send-btn"),
            ("wait", "!!document.querySelector('.chat .draft .btn--ai')"),
            ("live", 2.2),
            ("hold", 2.0),
            ("click", ".chat .draft .btn--ai"),
            # the simulation takes about a quarter of a minute; its summary then lands in the conversation
            ("wait", "[...document.querySelectorAll('.chat .msg--ai')].some(e => e.textContent.includes('se podle simulace'))", 120),
            ("live", 2.4),
            ("hold", 3.2),
            ("click", "aria=Zavřít rozhovor"),
            ("wait", "!!document.querySelector('.impact .impact-row')"),
            ("live", 1.0),
            ("hold", 2.6),
            ("scroll", ".impact", ".impact-row--static", 1.4),
            ("hold", 3.2),
        ],
    },
    {
        "id": "provoz",
        "title": "Provoz v čase",
        "say": "Záznam z čidel přehraje poslední měsíc hodinu po hodině, auta jezdí jako tečky a čidla hlásí, kde je provoz jiný než obvykle.",
        "steps": [
            ("click", "aria=Zrušit scénář Pražská"),
            ("live", 1.0),
            ("click", "aria=Provoz v čase"),
            ("wait", "!!document.querySelector('#replay-hour')"),
            ("live", 1.8),
            ("slider", "#replay-hour", 13, 1.1),
            ("live", 0.8),
            ("click", "aria=Přehrát"),  # one hour every second and a quarter
            ("live", 5.4),
        ],
    },
    {
        "id": "zaver",
        "title": "Zpět na mapu",
        "say": "Všechno to stojí na jedné mapě Olomouce a na otevřených datech.",
        "steps": [
            ("click", "aria=Zavřít přehrávání"),
            ("live", 1.0),
            ("click", ".maplibregl-ctrl-zoom-out"),
            ("live", 0.5),
            ("click", ".maplibregl-ctrl-zoom-out"),
            ("live", 1.4),
            ("hold", 2.6),
        ],
    },
]
TARGET = [76.0, 80.5]  # the film's length in seconds; still moments are scaled to land inside it

# The loop behind the title: the replay at city zoom, the busy centre at two thirds of the width.
LOOP_SECONDS = 13.5
LOOP_FADE = 0.6
LOOP_ZOOM = 150  # wheel units towards the city centre before the loop is filmed

# ---------------------------------------------------------------------------------------------
# Page side: a clock the recorder steps, and a drawn pointer (headless Chromium has none).
# ---------------------------------------------------------------------------------------------
TIMEWARP = r"""
(() => {
  if (window.__vt) return;
  const realNow = performance.now.bind(performance), realRAF = window.requestAnimationFrame.bind(window);
  const realTimeout = window.setTimeout.bind(window), realInterval = window.setInterval.bind(window);
  let vt = realNow();
  // the header shows the time: the film says the morning of the presentation, whenever it is recorded
  const RealDate = Date, dateOffset = new RealDate(2026, 10, 22, 10, 24, 0).getTime() - vt;
  const timers = new Map(), rafs = new Map();
  let nextId = 1, free = true, last = realNow();
  performance.now = () => vt;
  class FilmDate extends RealDate {
    constructor(...a) { if (a.length) super(...a); else super(Math.round(dateOffset + vt)); }
    static now() { return Math.round(dateOffset + vt); }
  }
  window.Date = FilmDate;
  window.setTimeout = (fn, ms, ...a) => { const id = nextId++; timers.set(id, { t: vt + Math.max(0, +ms || 0), fn, a, every: null }); return id; };
  window.setInterval = (fn, ms, ...a) => { const id = nextId++; const e = Math.max(1, +ms || 0); timers.set(id, { t: vt + e, fn, a, every: e }); return id; };
  window.clearTimeout = window.clearInterval = (id) => { timers.delete(id); };
  window.requestAnimationFrame = (fn) => { const id = nextId++; rafs.set(id, fn); return id; };
  window.cancelAnimationFrame = (id) => { rafs.delete(id); };
  const run = (fn, a) => { try { typeof fn === "function" ? fn(...a) : (0, eval)(fn); } catch (e) { console.error(e); } };
  const advance = (ms) => {
    const target = vt + ms;
    for (let guard = 0; guard < 20000; guard++) {
      let id = null, best = null;
      for (const [k, t] of timers) if (t.t <= target && (best === null || t.t < best.t)) { id = k; best = t; }
      if (best === null) break;
      vt = Math.max(vt, best.t);
      if (best.every !== null) best.t = vt + best.every; else timers.delete(id);
      run(best.fn, best.a);
    }
    vt = target;
    const cbs = [...rafs.values()]; rafs.clear();
    for (const f of cbs) run(f, [vt]);
    if (window.__cursorTick) window.__cursorTick(vt);
  };
  window.__vt = () => vt;
  window.__free = (on) => { free = on; last = realNow(); };
  // one step of the film: move the clock, then let the browser really paint what changed
  window.__step = (ms) => { advance(ms); return new Promise((r) => realRAF(() => realTimeout(r, 0))); };
  realInterval(() => { const n = realNow(); if (free) advance(Math.min(100, n - last)); last = n; }, 16);
})();
"""

CURSOR = r"""
(() => {
  if (document.getElementById("__cur")) return;
  const box = document.createElement("div");
  box.id = "__cur";
  box.style.cssText = "position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;will-change:transform";
  box.innerHTML = '<div id="__ring" style="position:absolute;left:-17px;top:-17px;width:34px;height:34px;border-radius:50%;border:3px solid #15181c;background:rgba(255,255,255,.35);opacity:0"></div>' +
    '<svg width="26" height="26" viewBox="0 0 24 24" style="position:absolute;left:-3px;top:-2px;filter:drop-shadow(0 1px 2px rgba(0,0,0,.35))"><path d="M4 2.5 L4 19.5 L8.6 15.4 L11.6 22 L14.4 20.8 L11.5 14.3 L17.6 14.1 Z" fill="#15181c" stroke="#ffffff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  document.documentElement.appendChild(box);
  const ring = box.firstChild;
  let t0 = -1e9;
  window.__cursor = (x, y) => { box.style.transform = `translate(${x}px, ${y}px)`; };
  window.__cursorShow = (on) => { box.style.display = on ? "" : "none"; };
  window.__click = () => { t0 = window.__vt(); };
  window.__cursorTick = (vt) => {
    const age = vt - t0;
    if (age < 0 || age > 420) { ring.style.opacity = 0; return; }
    const k = age / 420;
    ring.style.opacity = String(1 - k);
    ring.style.transform = `scale(${0.45 + 0.9 * k})`;
  };
})();
"""

FIND = r"""
((t) => {
  let el;
  if (t.startsWith("text=")) el = [...document.querySelectorAll("button, a, [role=button]")].find((e) => e.textContent.trim() === t.slice(5) && e.getClientRects().length);
  else if (t.startsWith("aria=")) el = [...document.querySelectorAll(`[aria-label="${t.slice(5)}"]`)].find((e) => e.getClientRects().length);
  else el = [...document.querySelectorAll(t)].find((e) => e.getClientRects().length);
  if (!el) return null;
  el.scrollIntoView({ block: "nearest", inline: "nearest" });
  const r = el.getBoundingClientRect();
  return [r.x + r.width / 2, r.y + r.height / 2, r.x, r.y, r.width, r.height];
})
"""


class CDP:
    def __init__(self, ws) -> None:
        self.ws = ws
        self.n = 0
        self.pending: dict[int, asyncio.Future] = {}
        self.errors: list[str] = []
        self.task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        async for raw in self.ws:
            m = json.loads(raw)
            if "id" in m:
                f = self.pending.pop(m["id"], None)
                if f and not f.done():
                    f.set_result(m)
            elif m.get("method") == "Runtime.exceptionThrown":
                self.errors.append(m["params"]["exceptionDetails"].get("text", "")[:200])

    async def send(self, method: str, **params):
        self.n += 1
        f = asyncio.get_running_loop().create_future()
        self.pending[self.n] = f
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        m = await asyncio.wait_for(f, 120)
        if "error" in m:
            raise RuntimeError(f"{method}: {m['error']}")
        return m.get("result", {})

    async def js(self, expr: str, wait: bool = False):
        r = await self.send("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=wait)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", str(r["exceptionDetails"]))[:400])
        return r["result"].get("value")


class Film:
    """Frames as (file, repeats, still): a still frame may be shown longer or shorter when fitting the length."""

    def __init__(self, cdp: CDP, work: Path, dry: bool) -> None:
        self.cdp, self.work, self.dry = cdp, work, dry
        self.frames: list[list] = []
        self.x, self.y = CSS_W * 0.55, CSS_H * 0.62
        self.n = 0
        self.t_real = time.time()

    def count(self) -> int:
        return sum(f[1] for f in self.frames)

    async def step(self, ms: float) -> None:
        await self.cdp.js(f"__step({ms})", wait=True)

    async def grab(self, repeats: int, still: bool) -> None:
        if self.dry:
            self.frames.append([None, repeats, still])
            return
        r = await self.cdp.send("Page.captureScreenshot", format="jpeg", quality=93, optimizeForSpeed=True)
        p = self.work / f"f{self.n:06d}.jpg"
        p.write_bytes(base64.b64decode(r["data"]))
        self.n += 1
        self.frames.append([p, repeats, still])

    async def live(self, seconds: float) -> None:
        n = max(1, round(seconds * FPS))
        if self.dry:  # walk through quickly, a tenth of a second at a time
            for _ in range(max(1, round(seconds * 10))):
                await self.step(100)
            self.frames.append([None, n, False])
            return
        for _ in range(n):
            await self.step(1000 / FPS)
            await self.grab(1, False)

    async def hold(self, seconds: float, every: int = 6) -> None:
        n = max(1, round(seconds * FPS))
        i = 0
        while i < n:
            k = min(every, n - i)
            await self.step(k * 1000 / FPS)
            await self.grab(k, True)
            i += k

    async def skip(self, ms: float) -> None:
        for _ in range(max(1, round(ms / 100))):
            await self.step(100)

    async def wait(self, cond: str, timeout: float = 45, show: float = 1.1) -> None:
        t0, shown = time.time(), 0.0
        while not await self.cdp.js(f"!!({cond})"):
            if time.time() - t0 > timeout:
                raise TimeoutError(f"waited {timeout} s for: {cond}")
            if shown < show:
                await self.live(0.2)
                shown += 0.2
            else:
                await self.skip(100)
                await asyncio.sleep(0.12)  # the server answers in real time

    async def find(self, target: str):
        for _ in range(40):
            r = await self.cdp.js(f"{FIND}({json.dumps(target)})")
            if r:
                return r
            await self.skip(100)
            await asyncio.sleep(0.05)
        raise LookupError(f"nothing on the page matches {target}")

    async def pointer(self, x: float, y: float, kind: str = "mouseMoved", **kw) -> None:
        await self.cdp.send("Input.dispatchMouseEvent", type=kind, x=x, y=y, **kw)
        await self.cdp.js(f"__cursor({x:.1f},{y:.1f})")

    async def move_to(self, x: float, y: float, pressed: bool = False) -> None:
        d = math.hypot(x - self.x, y - self.y)
        frames = max(4, round((0.38 + min(0.32, d / 2600)) * FPS))
        x0, y0 = self.x, self.y
        extra = {"button": "left", "buttons": 1} if pressed else {}
        for i in range(1, frames + 1):
            u = i / frames
            e = u * u * (3 - 2 * u)
            await self.pointer(x0 + (x - x0) * e, y0 + (y - y0) * e, **extra)
            if self.dry:
                continue
            await self.step(1000 / FPS)
            await self.grab(1, False)
        if self.dry:
            await self.step(frames * 1000 / FPS)
            self.frames.append([None, frames, False])
        self.x, self.y = x, y

    async def click(self, target: str) -> None:
        cx, cy, *_ = await self.find(target)
        await self.move_to(cx, cy)
        await self.live(0.12)
        await self.pointer(cx, cy, "mousePressed", button="left", buttons=1, clickCount=1)
        await self.cdp.js("__click()")
        await self.live(0.07)
        await self.pointer(cx, cy, "mouseReleased", button="left", buttons=0, clickCount=1)
        await self.live(0.3)

    async def type(self, target: str, text: str) -> None:
        await self.click(target)
        for i, ch in enumerate(text):
            await self.cdp.send("Input.insertText", text=ch)
            await self.live(0.1 if i % 3 == 0 else 0.067)
        await self.live(0.25)

    async def scroll(self, box: str, to, seconds: float) -> None:
        cx, cy, *_ = await self.find(box)
        await self.move_to(cx, min(cy, CSS_H * 0.6))
        start = await self.cdp.js(f"document.querySelector({json.dumps(box)}).scrollTop")
        if isinstance(to, str):
            end = await self.cdp.js(
                f"(() => {{ const b = document.querySelector({json.dumps(box)}), e = b.querySelector({json.dumps(to)}) || document.querySelector({json.dumps(to)});"
                " if (!e) return b.scrollTop; const v = b.scrollTop + e.getBoundingClientRect().top - b.getBoundingClientRect().top - 12;"
                " return Math.max(0, Math.min(v, b.scrollHeight - b.clientHeight)); })()")
        else:
            end = to
        n = max(2, round(seconds * FPS))
        for i in range(1, n + 1):
            u = i / n
            e = u * u * (3 - 2 * u)
            await self.cdp.js(f"document.querySelector({json.dumps(box)}).scrollTop = {start + (end - start) * e}")
            if not self.dry:
                await self.step(1000 / FPS)
                await self.grab(1, False)
        if self.dry:
            await self.step(n * 1000 / FPS)
            self.frames.append([None, n, False])

    async def slider(self, sel: str, value: float, seconds: float) -> None:
        """Drags a range input: the pointer follows the thumb, the value goes in through the input's own setter."""
        q = json.dumps(sel)
        info = await self.cdp.js(f"(() => {{ const e = document.querySelector({q}); e.scrollIntoView({{block:'nearest'}}); const r = e.getBoundingClientRect();"
                                 " return [r.x, r.y + r.height / 2, r.width, +e.min, +e.max, +e.value, +e.step || 1]; })()")
        x, y, w, lo, hi, cur, stp = info
        at = lambda v: x + 8 + (w - 16) * (v - lo) / (hi - lo)  # noqa: E731  (the thumb is 16 px wide)
        await self.move_to(at(cur), y)
        await self.pointer(at(cur), y, "mousePressed", button="left", buttons=1, clickCount=1)
        await self.cdp.js("__click()")
        n = max(2, round(seconds * FPS))
        for i in range(1, n + 1):
            u = i / n
            e = u * u * (3 - 2 * u)
            v = round((cur + (value - cur) * e) / stp) * stp
            await self.cdp.js(f"(() => {{ const e = document.querySelector({q}); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;"
                              f" if (+e.value !== {v}) {{ set.call(e, {v}); e.dispatchEvent(new Event('input', {{bubbles: true}})); }} }})()")
            await self.cdp.js(f"__cursor({at(v):.1f},{y:.1f})")
            if not self.dry:
                await self.step(1000 / FPS)
                await self.grab(1, False)
        if self.dry:
            await self.step(n * 1000 / FPS)
            self.frames.append([None, n, False])
        self.x = at(value)
        self.y = y
        await self.pointer(self.x, y, "mouseReleased", button="left", buttons=0, clickCount=1)
        await self.live(0.2)

    async def run(self, step: tuple) -> None:
        a = step[0]
        if a == "hold":
            await self.hold(step[1])
        elif a == "live":
            await self.live(step[1])
        elif a == "click":
            await self.click(step[1])
        elif a == "move":
            cx, cy, *_ = await self.find(step[1])
            await self.move_to(cx, cy)
        elif a == "type":
            await self.type(step[1], step[2])
        elif a == "wait":
            await self.wait(step[1], *(step[2:3] or [45]))
        elif a == "scroll":
            await self.scroll(step[1], step[2], step[3])
        elif a == "slider":
            await self.slider(step[1], step[2], step[3])
        else:
            raise ValueError(a)


def launch(profile: Path) -> subprocess.Popen:
    profile.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen(
        ["/usr/bin/chromium", "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
         f"--window-size={CSS_W},{CSS_H}", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
         "--no-first-run", "--hide-scrollbars", "--mute-audio", "--disable-background-timer-throttling",
         "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def open_app(dry: bool, work: Path) -> tuple[CDP, Film, object]:
    for _ in range(50):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list"))
            break
        except OSError:
            await asyncio.sleep(0.2)
    page = next(t for t in tabs if t["type"] == "page")
    ws = await websockets.connect(page["webSocketDebuggerUrl"], max_size=None)
    cdp = CDP(ws)
    await cdp.send("Page.enable")
    await cdp.send("Runtime.enable")
    await cdp.send("Emulation.setDeviceMetricsOverride", width=CSS_W, height=CSS_H, deviceScaleFactor=SCALE, mobile=False)
    await cdp.send("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"},
                                                           {"name": "prefers-reduced-motion", "value": "no-preference"}])
    await cdp.send("Page.addScriptToEvaluateOnNewDocument", source=TIMEWARP)
    await cdp.send("Page.navigate", url=APP)
    # the page loads on its own clock, in real time
    for _ in range(120):
        await asyncio.sleep(0.5)
        try:
            if await cdp.js("!!document.querySelector('.legend') && !!document.querySelector('.maplibregl-canvas') && !!window.__vt"):
                break
        except RuntimeError:
            pass
    await asyncio.sleep(7)  # tiles and the street layer
    await cdp.js("localStorage.setItem('theme','light'); document.documentElement.dataset.theme === 'dark' && [...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Světlý')?.click()")
    await cdp.js(CURSOR)
    await cdp.js("__free(false)")
    # interface transitions run on the browser's own clock: slow them to the pace frames are filmed at
    try:
        await cdp.send("Animation.enable")
        await cdp.send("Animation.setPlaybackRate", playbackRate=1.0 if dry else 0.12)
    except RuntimeError:
        pass
    film = Film(cdp, work, dry)
    await cdp.js(f"__cursor({film.x},{film.y})")
    await film.pointer(film.x, film.y)
    return cdp, film, ws


def fit(frames: list[list], lo: float, hi: float) -> None:
    """Stretches or squeezes the still moments so the film's length lands between lo and hi seconds."""
    total = sum(f[1] for f in frames) / FPS
    still = sum(f[1] for f in frames if f[2]) / FPS
    if lo <= total <= hi or still <= 0:
        return
    want = (lo + hi) / 2
    k = max(0.45, min(2.2, (want - (total - still)) / still))
    for f in frames:
        if f[2]:
            f[1] = max(1, round(f[1] * k))


def encode(frames: list[list], work: Path, out: Path, extra: list[str] | None = None) -> float:
    seq = work / "seq"
    shutil.rmtree(seq, ignore_errors=True)
    seq.mkdir(parents=True)
    i = 0
    for p, n, _ in frames:
        for _ in range(n):
            os.link(p, seq / f"{i:06d}.jpg")
            i += 1
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(seq / "%06d.jpg"), *(extra or []),
           "-vf", "scale=1920:1080:flags=lanczos:in_range=pc:out_range=tv,format=yuv420p", "-color_range", "tv",
           "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-r", str(FPS), "-an",
           "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    shutil.rmtree(seq, ignore_errors=True)
    return i / FPS


async def film_demo(work: Path, dry: bool, shots_dir: Path | None) -> None:
    cdp, film, ws = await open_app(dry, work)
    marks = []
    for shot in SHOTS:
        marks.append(len(film.frames))
        t = time.time()
        for st in shot["steps"]:
            await film.run(st)
        print(f"  {shot['id']}: {sum(f[1] for f in film.frames[marks[-1]:]) / FPS:.1f} s of film in {time.time() - t:.0f} s", flush=True)
        if shots_dir:
            r = await cdp.send("Page.captureScreenshot", format="png")
            (shots_dir / f"{shot['id']}.png").write_bytes(base64.b64decode(r["data"]))
    if cdp.errors:
        print("  page errors:", cdp.errors[:5])
    await ws.close()
    if dry:
        print(f"dry run: {film.count() / FPS:.1f} s before fitting")
        return
    fit(film.frames, *TARGET)
    starts = [sum(f[1] for f in film.frames[:m]) / FPS for m in marks]
    dur = encode(film.frames, work, MEDIA / "demo.mp4")
    chapters = [{"t": round(s, 1), "title": sh["title"], "say": sh["say"]} for s, sh in zip(starts, SHOTS)]
    (MEDIA / "demo.json").write_text(json.dumps({"duration": round(dur, 2), "chapters": chapters}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"demo.mp4: {dur:.1f} s", [(c["t"], c["title"]) for c in chapters])


async def film_loop(work: Path, dry: bool, shots_dir: Path | None) -> None:
    cdp, film, ws = await open_app(dry, work)
    await cdp.js("__cursorShow(false)")
    # the side cards would sit over the city: the loop is a background, so they are hidden for it
    await cdp.js("(() => { const s = document.createElement('style'); s.textContent = '.ov-right,.ov-left{display:none!important}'; document.head.appendChild(s); })()")
    pos = await film.find("aria=Provoz v čase")
    await film.pointer(pos[0], pos[1], "mousePressed", button="left", buttons=1, clickCount=1)
    await film.pointer(pos[0], pos[1], "mouseReleased", button="left", buttons=0, clickCount=1)
    film.frames.clear()
    for _ in range(200):
        if await cdp.js("!!document.querySelector('#replay-hour')"):
            break
        await film.skip(100)
        await asyncio.sleep(0.1)
    await film.skip(1500)
    # drag the map so the centre of the city sits at two thirds of the width
    x0, y0, dx = CSS_W * 0.4, CSS_H * 0.5, CSS_W * 0.27
    await film.pointer(x0, y0, "mousePressed", button="left", buttons=1, clickCount=1)
    for i in range(1, 21):
        await film.pointer(x0 + dx * i / 20, y0 + 10 * i / 20, button="left", buttons=1)
        await film.skip(34)
    await film.skip(300)
    await film.pointer(x0 + dx, y0 + 10, "mouseReleased", button="left", buttons=0, clickCount=1)
    await film.skip(1500)
    # a little closer, around the centre of the city, so the moving cars can be seen
    await film.cdp.send("Input.dispatchMouseEvent", type="mouseWheel", x=CSS_W * 0.655, y=CSS_H * 0.5, deltaX=0, deltaY=-LOOP_ZOOM)
    await film.skip(2500)
    # start in the morning and let the replay run
    await cdp.js("(() => { const e = document.querySelector('#replay-hour'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(e, 6); e.dispatchEvent(new Event('input', {bubbles: true})); })()")
    await film.skip(1200)
    play = await cdp.js(f"{FIND}('aria=Přehrát')")
    if play:
        await film.pointer(play[0], play[1], "mousePressed", button="left", buttons=1, clickCount=1)
        await film.pointer(play[0], play[1], "mouseReleased", button="left", buttons=0, clickCount=1)
    # park the pointer on an empty part of the header: over the map it would raise a street's hover card
    await film.pointer(CSS_W * 0.695, 28)
    await film.skip(600)
    film.frames.clear()
    await film.live(LOOP_SECONDS + LOOP_FADE)
    if shots_dir:
        r = await cdp.send("Page.captureScreenshot", format="png")
        (shots_dir / "loop.png").write_bytes(base64.b64decode(r["data"]))
    await ws.close()
    if dry:
        return
    raw = work / "loop_raw.mp4"
    total = encode(film.frames, work, raw)
    body = total - LOOP_FADE
    # the first moments fade in from the last ones, so the end runs into the start without a jump
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-filter_complex",
                    f"[0:v]trim=start={body:.4f},setpts=PTS-STARTPTS[a];[0:v]trim=end={body:.4f},setpts=PTS-STARTPTS[b];"
                    f"[a][b]xfade=transition=fade:duration={LOOP_FADE}:offset=0,format=yuv420p[v]",
                    "-map", "[v]", "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-r", str(FPS), "-an",
                    "-movflags", "+faststart", str(MEDIA / "smycka.mp4")], check=True)
    print(f"smycka.mp4: {body:.1f} s")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="walk the shots without filming, save a picture after each")
    ap.add_argument("--only", choices=["demo", "loop"])
    ap.add_argument("--shots", help="film only these shots, by id and in order (for trying things out)")
    ap.add_argument("--port", type=int, default=PORT, help="DevTools port of the recorder's own Chromium")
    # frames take a few hundred MB while filming: they go to the git-ignored data folder, not to /tmp
    ap.add_argument("--work", type=Path, default=ROOT / "data" / "processed" / "presentation_cache" / "video")
    ap.add_argument("--keep-frames", action="store_true", help="leave the filmed frames on disk afterwards")
    a = ap.parse_args()
    globals()["PORT"] = a.port
    if a.shots:
        SHOTS[:] = [s for s in SHOTS if s["id"] in a.shots.split(",")]
        TARGET[:] = [0, 1e9]
    a.work.mkdir(parents=True, exist_ok=True)
    shots_dir = a.work / "shots"
    shots_dir.mkdir(exist_ok=True)
    for part, fn in (("demo", film_demo), ("loop", film_loop)):
        if a.only and a.only != part:
            continue
        work = a.work / part
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        chrome = launch(a.work / f"profile-{part}")
        try:
            asyncio.run(fn(work, a.dry, shots_dir))
        finally:
            chrome.terminate()
            try:
                chrome.wait(10)
            except subprocess.TimeoutExpired:
                chrome.kill()
            shutil.rmtree(a.work / f"profile-{part}", ignore_errors=True)
            if not a.keep_frames:
                shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

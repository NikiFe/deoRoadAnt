"use strict";
/* deoRoadAnt, presentation: the slides and how they play.
   A slide is a list of steps. A step is a small script that shows cards, moves the map and may run an
   animation. Going back replays the slide's earlier steps without their waits, so any step can be reached
   from any other and looks the same either way. Which slides play, and in what order, comes from the
   chosen version in verze.js (?v=ulice, data, strom, oprava or hlas). */
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const el = (id) => document.getElementById(id);
  const stage = $("#stage"), M = Mapa.data;
  const params = new URLSearchParams(location.search);
  const VKEY = window.VERZE[params.get("v")] ? params.get("v") : window.VYCHOZI, V = window.VERZE[VKEY];
  const LOGO = (s) => `<svg width="${s}" height="${s}" viewBox="-10 -10 130 132" aria-hidden="true"><g transform="translate(24 0) skewX(-12)"><path d="M0,100 V58 A18,18 0 0 1 36,58 V100 A12,12 0 0 0 60,100 V46 V100 A12,12 0 0 0 84,100 V0" fill="none" stroke="currentColor" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/><circle cx="60" cy="24" r="9" fill="var(--accent)"/></g></svg>`;
  $$("[data-logo]").forEach((e) => { e.innerHTML = LOGO(+e.dataset.logo); e.style.display = "inline-flex"; });

  /** Czech typography: a one-letter preposition never ends a line. */
  function cz(root) {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), re = /(^|[\s(„])([ksvzouaiKSVZOUAI])\s+(?=\S)/g;
    for (let n = w.nextNode(); n; n = w.nextNode()) if (re.test(n.nodeValue)) n.nodeValue = n.nodeValue.replace(re, "$1$2 ");
  }
  const num = (v) => Math.round(v).toLocaleString("cs-CZ");
  const est = (v) => { v = Math.abs(v); if (v < 100) return String(Math.round(v)); const p = 10 ** (Math.floor(Math.log10(v)) - 1); return num(Math.round(v / p) * p); };
  const pill = (t, cls = "") => `<span class="s-pill ${cls}">${t}&nbsp;<i class="ck">✓</i></span>`;
  const mk = (id, html) => { const s = document.createElement("section"); s.className = "slide"; s.id = "s-" + id; s.innerHTML = html; stage.insertBefore(s, el("street-names")); return s; };
  const SCALE = `<span class="lg-scale"><i style="background:var(--s0)"></i><i style="background:var(--s1)"></i><i style="background:var(--s2)"></i><i style="background:var(--s3)"></i><i style="background:var(--s4)"></i></span>`;
  const WIDTHS = `<span class="lg-i"><span class="lg-w"><i style="height:3px"></i><i style="height:5px"></i><i style="height:8px"></i><i style="height:11px"></i></span> aut za pracovní den</span>`;
  const IMPACT_LEG = `<span class="lg-i"><b>Dopad scénáře:</b> <span class="lg-line" style="background:var(--less)"></span> méně aut</span><span class="lg-i"><span class="lg-line" style="background:var(--more)"></span> více aut</span><span class="lg-i"><span class="lg-line lg-closed"></span> uzavřená</span>`;

  // ---------- map views ----------
  // The city sits right of centre so a card can stand on the left; the header takes the top 66 px.
  const VL = { cx: -3350, cy: 300, mpp: 15.5 };
  const BASE = { roads: "traffic" }; // streets keep their width and lose their colour until they are the subject
  const full = (layer) => ({ roads: "perception", layer, closures: true, tram: true });
  function fitView(box, atX = 950, atY = 400, room = 470, lo = 2.6, hi = 9) {
    const [x0, y0, x1, y1] = box, mpp = Math.max(lo, Math.min(hi, Math.max((x1 - x0) / room, (y1 - y0) / (room * 0.82))));
    return { cx: (x0 + x1) / 2 - (atX - 640) * mpp, cy: (y0 + y1) / 2 + (atY - 360) * mpp, mpp };
  }
  const streetView = (name, atX, atY, room) => fitView(Mapa.extentOf(name), atX, atY, room);
  const ADM = ["", "ŘSD", "SSOK (Olomoucký kraj)", "město Olomouc"];
  function streetCard(node, name) {
    const f = Mapa.streets[Mapa.names.indexOf(name)];
    if (!f) return false;
    const [cars, sc, adm, ref] = f;
    node.innerHTML = `<div class="street-head">${ref && ref.length <= 4 ? `<span class="s-shield">${ref}</span>` : ""}<h2>${name}</h2></div>
      <div class="stats"><div><div class="big">${cars >= 100 ? est(cars) : "do 100"}</div><div class="cap">aut za pracovní den</div></div>
      ${sc[0] >= 0 ? `<div><div class="big">${sc[0]}</div><div class="cap">pohoda ze 100, jak ulici vnímají lidé</div></div>` : ""}</div>
      ${adm ? `<p class="s-muted s-small" style="margin-top:10px">Spravuje ji ${ADM[adm]}.</p>` : ""}`;
    cz(node);
    return true;
  }
  function pickStreet(name, card, instant) {
    if (!Mapa.streets[Mapa.names.indexOf(name)]) return false;
    Mapa.cars(false);
    Mapa.set({ ...BASE, ...streetView(name), subject: [name], hl: [{ name }], tram: true }, { instant });
    streetCard(card, name);
    card.classList.add("in");
    return true;
  }
  $("#street-names").innerHTML = Mapa.names.filter((n, i) => Mapa.streets[i]).sort((a, b) => a.localeCompare(b, "cs")).map((n) => `<option value="${n}">`).join("");
  for (const [inp, card] of [["#q-in", "#q-street"], ["#z-in", "#z-street"]]) {
    const node = $(inp), act = () => { if (pickStreet(node.value.trim(), $(card), false)) node.blur(); };
    node.addEventListener("input", () => { if (Mapa.names.includes(node.value.trim())) act(); });
    node.addEventListener("change", act);
  }

  // ---------- the engine ----------
  const SECT = ["Úvod", "Data", "Jak to počítá", "Ukázka", "AI", "Pro koho"];
  const LIB = {}, def = (s) => (LIB[s.id] = s);
  let slides = [], cur = -1, step = 0, gen = 0, running = 0;
  class Cancel extends Error {}
  const all = (sel, root) => (typeof sel === "string" ? $$(sel, root) : sel instanceof Element ? [sel] : [...sel]);
  function makeCtx(instant, tk, sl, pend) {
    const alive = () => tk === gen;
    const c = {
      instant, alive, el: sl.el,
      wait: (ms) => (instant ? Promise.resolve() : new Promise((r) => setTimeout(r, ms)).then(() => { if (!alive()) throw new Cancel(); })),
      show: (sel) => all(sel, sl.el).forEach((e) => e.classList.add("in")),
      hide: (sel) => all(sel, sl.el).forEach((e) => e.classList.remove("in")),
      scene: (id) => $$(".scene", sl.el).forEach((s) => s.classList.toggle("on", s.id === id)),
      /** Move the map. While earlier steps are being replayed only the last state is drawn. */
      map: (o, opts = {}) => { const state = { ...VL, ...BASE, ...o }; if (instant && pend) { pend.state = state; return Promise.resolve(); } return Mapa.set(state, { ...opts, instant }); },
      async stagger(sel, gap = 120) { for (const e of all(sel, sl.el)) { e.classList.add("in"); await c.wait(gap); } },
      async type(node, text, ms = 75) {
        node.classList.add("typing");
        if (instant) node.textContent = text;
        else for (let i = 1; i <= text.length; i++) { node.textContent = text.slice(0, i); await c.wait(ms + (text[i - 1] === " " ? 45 : 0)); }
        node.classList.remove("typing");
      },
      /** Run fn(t) with t from 0 to 1 over ms, eased. */
      async tween(ms, fn) {
        if (instant) return fn(1);
        const t0 = performance.now();
        for (;;) { const t = Math.min(1, (performance.now() - t0) / ms); fn(1 - Math.pow(1 - t, 3)); if (t >= 1) return; await c.wait(16); }
      },
      /** Add markup that fades in. */
      add(parent, html) { const t = document.createElement("template"); t.innerHTML = html.trim(); const n = t.content.firstElementChild; cz(n); parent.append(n);
        if (!instant) n.getBoundingClientRect(); n.classList.add("in"); parent.scrollTop = parent.scrollHeight; return n; },
    };
    return c;
  }
  function resetSlide(sl) {
    $$(".in", sl.el).forEach((e) => e.classList.remove("in"));
    $$(".scene.on, .src-row.on:not(.keep), .hot, .flat, .hit", sl.el).forEach((e) => e.classList.remove("on", "hot", "flat", "hit"));
    sl.reset && sl.reset();
  }
  async function go(i, s, fwd) {
    i = Math.max(0, Math.min(slides.length - 1, i));
    const sl = slides[i];
    s = Math.max(0, Math.min(sl.steps.length - 1, s));
    const same = i === cur, carryOn = fwd && same && s === step + 1 && !running; // the plain next step on a settled slide
    const tk = ++gen;
    if (!same && cur >= 0) { slides[cur].el.classList.remove("on"); slides[cur].leave && slides[cur].leave(); }
    cur = i; step = s; running = tk;
    sl.el.classList.add("on");
    chrome();
    try {
      if (!carryOn) {
        resetSlide(sl); Mapa.cars(false); Mapa.draft(null); loop(false); stage.classList.remove("bare");
        const pend = {};
        for (let k = 0; k < (fwd ? s : s + 1); k++) await sl.steps[k](makeCtx(true, tk, sl, pend));
        if (pend.state) Mapa.set(pend.state, { instant: true });
      }
      if (fwd) await sl.steps[s](makeCtx(false, tk, sl));
    } catch (e) { if (!(e instanceof Cancel)) throw e; }
    if (running === tk) running = 0;
  }
  const next = () => { const n = slides[cur].steps.length; if (step < n - 1) go(cur, step + 1, true); else if (cur < slides.length - 1) go(cur + 1, 0, true); };
  const prev = () => { if (step > 0) go(cur, step - 1, false); else if (cur > 0) go(cur - 1, slides[cur - 1].steps.length - 1, false); };

  // the silent loop under the title, and the demo recording
  const loopEl = $("#loop"), demo = $("#demo");
  let loopOk = false, loopWanted = false, demoMissing = false;
  function loop(on) { loopWanted = on; const show = on && loopOk; loopEl.classList.toggle("in", show); stage.classList.toggle("looping", show); if (show) { Mapa.cars(false); loopEl.play().catch(() => {}); } else loopEl.pause(); }
  loopEl.addEventListener("canplay", () => { loopOk = true; if (loopWanted) loop(true); });
  loopEl.addEventListener("error", () => { loopOk = false; });
  loopEl.src = "media/smycka.mp4";
  demo.addEventListener("error", () => { demoMissing = true; $("#v-missing").hidden = false; demo.hidden = true; });
  demo.src = "media/demo.mp4";

  // ================= slides =================

  def({ id: "titul", sec: 0, el: el("s-titul"), steps: [
    async (c) => { c.map({ roads: "flow" }); Mapa.cars(true); loop(true); c.show(".a"); },
  ] });
  $("#s-titul .s-sub").textContent = V.podtitul;
  // a version may word a line on a shared slide its own way (verze.js, pole texty)
  for (const [sel, text] of Object.entries(V.texty || {})) { const n = $(sel); if (n) n.textContent = text; }

  // ----- openings, one per version -----
  const typeInto = async (c, inp, text) => { if (c.instant) inp.value = text; else for (let i = 1; i <= text.length; i++) { inp.value = text.slice(0, i); await c.wait(80); } };
  const STREET = params.get("ulice") && Mapa.streets[Mapa.names.indexOf(params.get("ulice"))] ? params.get("ulice") : "Dobrovského";
  def({ id: "otazka-ulice", sec: 0, el: el("s-otazka"),
    reset() { el("q-in").value = ""; },
    steps: [
      async (c) => { c.map({}); c.show("#q-card"); },
      async (c) => {
        c.show("#q-search"); await c.wait(350);
        await typeInto(c, el("q-in"), STREET); await c.wait(250);
        c.map({ ...streetView(STREET), subject: [STREET], hl: [{ name: STREET }], tram: true });
        streetCard(el("q-street"), STREET);
        await c.wait(500); c.show("#q-street");
      },
    ] });

  async function countUp(c, nodes, ms) { await c.tween(ms, (t) => nodes.forEach((n) => (n.textContent = num(+n.dataset.count * t)))); }
  const LOOPS = M.sensors.sites.filter((s) => s[2] === 0).map((s) => [s[0], s[1]]);
  def({ id: "otazka-data", sec: 0, el: mk("otazka-data", `
    <div class="s-card a" id="qd-card" style="left:56px;top:96px;width:640px">
      <p class="s-head">Město a kraj už hodně měří. Co všechno se z toho dá vyčíst?</p>
      <p class="s-muted">Čidla města, Datový portál Olomouckého kraje a to, co o ulicích řekli sami lidé.</p>
      <div class="stats three a grow" id="qd-stats" style="margin-top:18px">
        <div><div class="mid" data-count="95">0</div><div class="cap">míst, kde se měří provoz</div></div>
        <div><div class="mid" data-count="30176">0</div><div class="cap">značek od obyvatel v pocitových mapách</div></div>
        <div><div class="mid" data-count="12666">0</div><div class="cap">lamp veřejného osvětlení</div></div>
      </div>
    </div>`),
    reset() { $$("#s-otazka-data [data-count]").forEach((n) => (n.textContent = "0")); },
    steps: [
      async (c) => { c.map({}); c.show("#qd-card"); },
      async (c) => { c.show("#qd-stats"); c.map({ sensors: true, marks: true }, { wipe: true }); if (!c.instant) Mapa.pulse(LOOPS);
        await countUp(c, $$("#s-otazka-data [data-count]"), 1300); },
    ] });

  def({ id: "otazka-strom", sec: 0, el: mk("otazka-strom", `
    <div class="s-card a" style="left:56px;top:96px;width:600px">
      <p class="s-head">Kde by ve městě nejvíc pomohl strom?</p>
      <p class="s-muted">Mapa letního horka, jak ho v ulicích vnímají lidé. Vychází z pocitových map města a z toho, co je kolem ulice: zeleň, stromy a teplota povrchu.</p>
    </div>
    <div class="s-card s-legend a" style="left:56px;bottom:36px"><span class="lg-i"><b>Horko:</b> chladná ${SCALE} rozpálená</span>${WIDTHS}</div>`),
    steps: [async (c) => { c.map({ roads: "perception", layer: 2 }, { wipe: true }); await c.wait(350); c.show(".a"); }] });

  def({ id: "otazka-oprava", sec: 0, el: mk("otazka-oprava", `
    <div class="s-card a" style="left:56px;top:96px;width:610px">
      <p class="s-head">Silnice se opravovat musí. Dá se předem vědět, kudy pojedou auta?</p>
      <p class="s-muted">Na dnešní mapě města je 28 uzavírek a 8 omezení. Každá oprava pošle auta jinudy a správce to chce vědět dřív, než ji naplánuje.</p>
    </div>
    <div class="s-card s-legend a" style="left:56px;bottom:36px"><span class="lg-i"><span class="lg-ring"></span> dnešní uzavírka z mapy města</span>${WIDTHS}</div>`),
    steps: [async (c) => { c.map({ closures: true }, { wipe: true }); await c.wait(300); c.show(".a"); }] });

  const GREEN5 = [["Křižíkova", "+3,1"], ["Dolní náměstí", "+2,4"], ["Zeyerova", "+2,2"], ["Uhelná", "+1,9"], ["Kopretinová", "+1,8"]];
  const G5V = (() => { let b = [1e9, 1e9, -1e9, -1e9]; for (const [n] of GREEN5.slice(0, 4)) { const e = Mapa.extentOf(n); b = [Math.min(b[0], e[0]), Math.min(b[1], e[1]), Math.max(b[2], e[2]), Math.max(b[3], e[3])]; } return fitView(b, 960, 400, 380, 2.6, 6); })();
  const WOLK = streetView("Wolkerova", 960, 400, 300);
  const ENGINE = `<span class="s-engine" style="display:block;margin-top:6px">Spočítaly modely strojového učení z dat, bez jazykového modelu</span>`;
  def({ id: "otazka-hlas", sec: 0, el: mk("otazka-hlas", `
    <div class="s-card a" id="qh-card" style="left:56px;top:96px;width:640px">
      <p class="s-head">Když data promluví, na co se jich zeptáte?</p>
      <p class="s-muted">Letošní motto jsme vzali doslova. Mapy se dá zeptat česky a každé číslo v odpovědi má svůj podklad.</p>
    </div>
    <div class="s-ask a" id="qh-ask" style="position:absolute;left:56px;top:286px;width:640px"><span class="s-ai">AI</span><span class="txt" id="qh-txt"></span><span class="s-send" id="qh-send" style="width:42px;height:42px">↑</span></div>
    <div class="s-card a" id="qh-ans" style="left:56px;top:368px;width:640px;padding:18px 24px;font-size:23px;line-height:1.7"></div>`),
    reset() { el("qh-txt").textContent = ""; el("qh-ans").innerHTML = ""; },
    steps: [
      async (c) => { c.map({}); c.show("#qh-card"); },
      async (c) => { c.show("#qh-ask"); await c.wait(300); await c.type(el("qh-txt"), "Kolik aut jezdí po Wolkerově?"); await c.wait(200);
        el("qh-send").classList.add("hit"); await c.wait(180); el("qh-send").classList.remove("hit");
        el("qh-ans").innerHTML = `Podle modelu tu jezdí ${pill("30 000 aut", "a pop")} za pracovní den v obou směrech, celostátní sčítání 2025 tu naměřilo ${pill("30 448", "a pop")} vozidel. Nákladní auta tvoří ${pill("6 %", "a pop")}.${ENGINE}`;
        cz(el("qh-ans")); c.map({ ...WOLK, subject: ["Wolkerova"], hl: [{ name: "Wolkerova", ai: true }], tram: true, landmarks: false });
        await c.wait(450); c.show("#qh-ans"); await c.wait(300); await c.stagger($$("#qh-ans .s-pill"), 200); },
      async (c) => { c.hide("#qh-ans"); await c.wait(200); el("qh-txt").textContent = ""; await c.type(el("qh-txt"), "Kde by zeleň pomohla nejvíc?"); await c.wait(200);
        el("qh-send").classList.add("hit"); await c.wait(180); el("qh-send").classList.remove("hit");
        el("qh-ans").innerHTML = `Chládek se podle modelu nejvíc zlepší tady: ${GREEN5.map(([n, v]) => `${n} ${pill(v + " bodu", "a pop")}`).join(", ")}.${ENGINE}`;
        cz(el("qh-ans")); c.map({ ...G5V, roads: "perception", layer: 2, hl: GREEN5.slice(0, 4).map(([n]) => ({ name: n, ai: true })), landmarks: false });
        await c.wait(450); c.show("#qh-ans"); await c.wait(300); await c.stagger($$("#qh-ans .s-pill"), 160); },
    ] });

  // ----- greenery: where it helps, and what it does on one street -----
  function setGreen(t) { const f = (v) => v.toFixed(1).replace(".", ","); el("z2-val").textContent = Math.round(43 + 20 * t) + " %"; el("z2-fill").style.width = el("z2-knob").style.left = 43 + 20 * t + "%";
    el("z2-a").textContent = "+" + f(0.4 * t); el("z2-b").textContent = "+" + f(1.9 * t); }
  def({ id: "zelen", sec: 0, el: mk("zelen", `
    <div class="scene" id="zl-1">
      <div class="s-card a" id="zl-card" style="left:56px;top:96px;width:560px">
        <p class="s-head">Pět ulic, kde by zeleň přidala nejvíc chládku</p>
        <p class="s-muted s-small">Model zkusil na každou ulici přidat 20 procentních bodů zeleně. Zlepšení je v bodech ze 100.</p>
        <div id="zl-rows" style="margin-top:6px">${GREEN5.map(([n, v]) => `<div class="row a"><span class="l" style="font-size:24px;font-weight:600">${n}</span><span class="v">${v}</span></div>`).join("")}</div>
      </div>
      <div class="s-card s-legend a" id="zl-leg" style="left:56px;bottom:36px"><span class="lg-i"><b>Horko:</b> chladná ${SCALE} rozpálená</span><span class="lg-i"><span class="lg-sel"></span> vybraná ulice</span></div>
    </div>
    <div class="scene" id="zl-2">
      <div class="s-card a" id="z2-card" style="left:56px;top:96px;width:600px">
        <div class="street-head"><span class="s-shield">448</span><h2>Dobrovského</h2></div>
        <p class="s-muted" style="margin-top:6px">Co by tu udělalo víc zeleně</p>
        <div class="slider"><span>Zeleň v okolí</span><div class="track"><div class="fill" id="z2-fill"></div><div class="knob" id="z2-knob"></div></div><b id="z2-val">43 %</b></div>
        <div class="stats"><div><div class="big" id="z2-a">+0,0</div><div class="cap">bodu chládku</div></div><div><div class="big" id="z2-b">+0,0</div><div class="cap">bodu pohody</div></div></div>
        <p class="s-muted s-small" style="margin-top:12px">Podle modelu vnímání. Stejný posuvník má v aplikaci každá ulice, i pro osvětlení.</p>
      </div>
    </div>`),
    reset() { setGreen(0); },
    steps: [
      async (c) => { c.scene("zl-1"); c.map({ ...G5V, roads: "perception", layer: 2, hl: GREEN5.slice(0, 4).map(([n]) => ({ name: n })), landmarks: false }); c.show("#zl-card"); c.show("#zl-leg"); await c.wait(500); await c.stagger("#zl-rows .row", 220); },
      async (c) => { c.scene("zl-2"); c.map({ ...streetView("Dobrovského"), roads: "perception", layer: 2, hl: [{ name: "Dobrovského" }], tram: true }); c.show("#z2-card"); await c.wait(900); await c.tween(1500, setGreen); },
    ] });

  // ----- the perception map -----
  const LOW = ["příjemná", "bezpečná", "chladná", "klidná"], HIGH = ["nepříjemná", "nebezpečná", "rozpálená", "hlučná"], LNAME = ["Celkově", "V noci", "Horko", "Hluk"];
  function setLayer(i, instant) {
    $$("#m-seg button").forEach((b, j) => b.classList.toggle("on", i === j));
    el("m-lname").textContent = LNAME[i] + ":"; el("m-low").textContent = LOW[i]; el("m-high").textContent = HIGH[i];
    return Mapa.set({ ...VL, ...full(i) }, { instant });
  }
  $("#m-seg").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { gen++; running = 0; setLayer($$("#m-seg button").indexOf(b), false); } });
  def({ id: "mapa", sec: 0, el: el("s-mapa"),
    reset() { $$("#m-seg button").forEach((b, j) => b.classList.toggle("on", j === 0)); el("m-lname").textContent = "Celkově:"; el("m-low").textContent = LOW[0]; el("m-high").textContent = HIGH[0]; },
    steps: [
      async (c) => { c.map(full(0), { wipe: true }); await c.wait(350); c.show("#m-card"); c.show("#m-leg"); c.show("#m-seg"); },
      async (c) => { if (c.instant) return; for (const l of [1, 2, 3, 0]) { await c.wait(l === 1 ? 500 : 1500); setLayer(l, false); } },
    ] });

  // ----- data: five sheets above each other, then the same five as a list that fills the map -----
  const SHEETS = [
    ["Silniční síť", "OpenStreetMap", { roads: "neutral", labels: false }],
    ["Auta", "detektory na křižovatkách, sčítače CITIQ a Telraam, sčítání ŘSD 2025", { roads: "none", census: true, sensors: true, ground: false, labels: false, dot: 1.7 }],
    ["Pocity lidí", "přes 30 000 značek z pocitových map města", { roads: "none", marks: true, ground: false, labels: false, dot: 1.7 }],
    ["Okolí ulice", "12 666 lamp, chodníky, budovy, koruny stromů, nehody", { roads: "none", lamps: true, accidents: true, ground: false, labels: false, dot: 1.7 }],
    ["Uzavírky a události", "město Olomouc, NDIC", { roads: "none", closures: "all", ground: false, labels: false }],
  ];
  el("d-stack").innerHTML = SHEETS.map((s, i) => `<div class="sheet" style="top:${14 + i * 96}px;z-index:${9 - i};--y:${i * 96}px"></div>`).join("");
  el("d-stack").insertAdjacentHTML("afterend", SHEETS.map((s, i) => `<div class="sheet-l a" style="top:${140 + i * 96}px"><b>${s[0]}</b><small>${s[1]}</small></div>`).join(""));
  let sheetsDrawn = false;
  function drawSheets() { if (sheetsDrawn) return; sheetsDrawn = true;
    $$("#d-stack .sheet").forEach((n, i) => { n.style.backgroundImage = `url(${Mapa.image({ cx: VL.cx, cy: VL.cy, mpp: VL.mpp * 2, ...SHEETS[i][2] })})`; }); }
  const dot = (col) => `<span class="lg-dot" style="background:${col}"></span>`;
  const DLEG = [null,
    `<span class="lg-i"><span class="lg-w"><i style="height:3px"></i><i style="height:6px"></i><i style="height:10px"></i></span> sčítání ŘSD</span><span class="lg-i"><span class="lg-ring" style="box-shadow:inset 0 0 0 3px var(--ink)"></span> křižovatka s detektory</span><span class="lg-i">${dot("var(--usual)")} sčítač</span>`,
    `<span class="lg-i">${dot("var(--s0)")} příjemné místo</span><span class="lg-i">${dot("var(--s4)")} nepříjemné</span><span class="lg-i">${dot("var(--s3)")} strach</span><span class="lg-i">${dot("#5F33AE")} strach v noci</span>`,
    `<span class="lg-i">${dot("#D9A300")} lampa</span><span class="lg-i">${dot("var(--closed)")} nehoda, 2023 až 2026</span>`,
    `<span class="lg-i"><span class="lg-line lg-closed"></span> uzavírka nebo omezení z mapy města</span>`,
  ];
  const DMAP = [{ roads: "neutral" }, { census: true, sensors: true }, { marks: true }, { lamps: true, accidents: true }, { closures: "all" }];
  const dataRow = (n) => async (c) => {
    $$("#d-list .src-row").forEach((r, i) => r.classList.toggle("on", i <= n));
    const leg = el("d-leg"); leg.classList.remove("in");
    c.map(DMAP[n], { wipe: true });
    if (n === 1 && !c.instant) Mapa.pulse(LOOPS);
    await c.wait(250);
    if (DLEG[n]) { leg.innerHTML = DLEG[n]; leg.classList.add("in"); }
  };
  def({ id: "data", sec: 1, el: el("s-data"), steps: [
    async (c) => { drawSheets(); c.map({ roads: "neutral", veil: 0.78, labels: false }); c.show("#d-h");
      const sh = $$("#d-stack .sheet"), lb = $$(".sheet-l", c.el);
      for (let i = 0; i < sh.length; i++) { await c.wait(i ? 420 : 250); sh[i].classList.add("in"); lb[i].classList.add("in"); } },
    async (c) => { const sh = $$("#d-stack .sheet"); c.hide(".sheet-l"); c.hide("#d-h");
      for (let i = sh.length - 1; i >= 0; i--) { sh[i].classList.add("flat"); await c.wait(90); }
      c.map({ roads: "neutral" }); await c.wait(950); c.show("#d-list"); await c.wait(200);
      $$("#d-list .src-row")[0].classList.add("on"); },
    dataRow(1), dataRow(2), dataRow(3), dataRow(4),
    async (c) => { el("d-leg").classList.remove("in"); c.map(full(0), { wipe: true }); await c.wait(500); c.show("#d-foot"); },
  ] });

  // ----- the sensors through one working day -----
  const WD = M.sensors.profiles.major.wd, WMAX = Math.max(...WD);
  const curve = WD.map((v, i) => `${i ? "L" : "M"}${((i / 23) * 1000).toFixed(1)} ${(46 - (v / WMAX) * 42).toFixed(1)}`).join(" ");
  function setHour(h) { el("pv-h").textContent = h + ":00"; const x = (h / 23) * 1000; el("pv-ph").setAttribute("x1", x); el("pv-ph").setAttribute("x2", x); }
  def({ id: "provoz", sec: 1, el: mk("provoz", `
    <div class="s-card a" id="pv-card" style="left:56px;top:96px;width:540px">
      <p class="s-head">Čidla po hodinách</p>
      <p class="s-muted">34 křižovatek s detektory, 59 míst se sčítači CITIQ a 2 úseky Telraam. Běžný pracovní den.</p>
      <div class="pv-row"><div class="big" id="pv-h">5:00</div><div class="cap">Tečky jsou auta. Barva a šířka ulice říkají, kolik jich jede za hodinu.</div></div>
    </div>
    <div class="s-card rbar a" id="pv-bar"><svg viewBox="0 0 1000 50" preserveAspectRatio="none"><path d="${curve} L1000 50 L0 50 Z" fill="var(--page)"/><path d="${curve}" fill="none" stroke="var(--muted)" stroke-width="2" vector-effect="non-scaling-stroke"/><line id="pv-ph" x1="0" x2="0" y1="0" y2="50" stroke="var(--sel)" stroke-width="5" vector-effect="non-scaling-stroke"/></svg>
      <span class="rb-ax"><span>0:00</span><span>6:00</span><span>12:00</span><span>18:00</span><span>23:00</span></span></div>`),
    reset() { setHour(5); },
    steps: [async (c) => { c.show(".a");
      if (c.instant) { setHour(16); c.map({ roads: "flow", hour: 16 }); Mapa.cars(true); return; }
      c.map({ roads: "flow", hour: 5 }); Mapa.cars(true);
      for (let h = 5; h <= 16; h++) { setHour(h); Mapa.set({ ...VL, roads: "flow", hour: h }, { dur: 380 }); await c.wait(h === 5 ? 900 : 560); } }] });

  // ----- the schema: what comes in, which model reads it, what the planner sees -----
  let schemaFocus = () => {}, schemaClear = () => {};
  (function buildSchema() {
    const L = [["Detektory na křižovatkách", "portál senzorů města, po 10 minutách", [2, 3]], ["Sčítače CITIQ a Telraam", "auta po 15 minutách", [0, 3]], ["Sčítání dopravy ŘSD 2025", "celá silniční síť, i nákladní auta", [0]],
      ["Pocitové mapy města", "přes 30 000 značek, 2015 až 2025", [1]], ["Lampy, chodníky, budovy, stromy", "vrstvy města, Meta a WRI", [1]], ["Nehody, jízdní řády", "Policie ČR, DPMO", [1]],
      ["Silniční síť, obyvatelé", "OpenStreetMap, město Olomouc", [0, 2]], ["Uzavírky a události", "město Olomouc, NDIC", [2]]];
    const Mo = [["Model dopravy", "auta za pracovní den na každé ulici, typická odchylka 18 % od sčítání", [0, 1, 2]], ["Model vnímání", "pohoda, bezpečí, chládek a klid, průměrná chyba 13 bodů ze 100", [0, 1, 2]],
      ["Simulace provozu", "kudy pojedou auta po uzavírce, zkontrolováno na skutečné opravě", [2]], ["Provoz v čase", "čidla hodinu po hodině, poslední měsíc", [3]]];
    const O = [["Mapa ulic", "šířka jsou auta, barva je pocit"], ["Panel ulice", "čísla, profil, co napsali lidé"], ["Scénáře", "uzavírka, jeden pruh, víc zeleně"], ["Záznam provozu", "poslední měsíc po hodinách"]];
    const ly = (i) => 122 + i * 72, my = (j) => 128 + j * 142, oy = (i) => 140 + i * 142, mh = 102;
    const w = (x1, y1, x2, y2, cls, a) => `<path class="${cls}" ${a} d="M${x1} ${y1} C${x1 + 55} ${y1} ${x2 - 55} ${y2} ${x2} ${y2}"/>`;
    let w1 = "", w2 = "";
    L.forEach((n, i) => n[2].forEach((m) => { w1 += w(396, ly(i) + 31, 500, my(m) + 18 + ((i * 11) % 66), i === 3 ? "ai" : "", `data-l="${i}" data-m="${m}"`); }));
    Mo.forEach((m, j) => m[2].forEach((o) => { w2 += w(868, my(j) + mh / 2 - 12 + o * 12, 930, oy(o) + 39, "", `data-m="${j}" data-o="${o}"`); }));
    el("s-schema").innerHTML = `<p class="colhead a" style="left:56px;top:88px">Veřejná data</p><p class="colhead a" style="left:500px;top:88px">Co z nich počítáme</p><p class="colhead a" style="left:930px;top:88px">Co vidí plánovač</p>
      <svg class="wires" id="w1">${w1}</svg><svg class="wires" id="w2">${w2}</svg>
      ${L.map((n, i) => `<div class="node a left" data-l="${i}" style="left:56px;top:${ly(i)}px;width:340px;height:62px;padding:7px 14px"><b style="font-size:19px">${n[0]}</b><small style="font-size:16px">${n[1]}</small></div>`).join("")}
      ${Mo.map((m, j) => `<div class="node model a" data-m="${j}" style="left:500px;top:${my(j)}px;width:368px;height:${mh}px"><b>${m[0]}</b><small>${m[1]}</small></div>`).join("")}
      ${O.map((o, i) => `<div class="node out a" data-o="${i}" style="left:930px;top:${oy(i)}px;width:294px;height:78px"><b>${o[0]}</b><small>${o[1]}</small></div>`).join("")}
      <span class="s-ai a" id="sc-ai" style="position:absolute;left:412px;top:${ly(3) + 2}px;font-size:16px;padding:0 9px">AI</span>
      <p class="s-muted a" id="sc-tech" style="position:absolute;left:930px;top:655px;font-size:17px">Python, Rust, React a MapLibre</p>`;
    // lights one box with everything it is joined to and dims the rest; the mouse plays no part in it
    const root = el("s-schema");
    schemaFocus = (key, id) => {
      const n = $(`.node[data-${key}="${id}"]`, root), keep = new Set([n]);
      for (const p of $$(".wires path", root)) { const on = p.dataset[key] === String(id); p.classList.toggle("dim", !on); if (on) for (const k of ["l", "m", "o"]) if (p.dataset[k] != null) keep.add($(`.node[data-${k}="${p.dataset[k]}"]`, root)); }
      $$(".node", root).forEach((x) => x.classList.toggle("dim", !keep.has(x)));
    };
    schemaClear = () => $$(".dim", root).forEach((x) => x.classList.remove("dim"));
  })();
  def({ id: "schema", sec: 2, el: el("s-schema"), reset() { schemaClear(); }, steps: [
    async (c) => { schemaClear(); c.map({ ...full(0), veil: 0.88, labels: false }); c.show(".colhead");
      await c.stagger(".node[data-l]", 60); c.show("#sc-ai"); await c.wait(150); c.show("#w1"); await c.wait(450);
      await c.stagger(".node.model", 110); c.show("#w2"); await c.wait(400); await c.stagger(".node.out", 110); c.show("#sc-tech");
      if (c.instant) return;
      try { await c.wait(650); for (let j = 0; j < 4; j++) { schemaFocus("m", j); await c.wait(480); } } finally { schemaClear(); } },
  ] });

  // ----- the check against a real repair -----
  const WV = (() => { const [x, y] = Mapa.centreOf("Wolkerova"), mpp = 7.2; return { cx: x - (940 - 640) * mpp, cy: y + (400 - 360) * mpp, mpp }; })();
  (function buildBars() {
    const sites = M.validation.wolkerova.sites.filter((s) => s.xy);
    el("o-bars").innerHTML = sites.map((s, i) => { const [x, y] = Mapa.project(s.xy[0], s.xy[1], WV);
      if (x < 640 || x > 1260 || y < 90 || y > 700) return "";
      if (Math.max(Math.abs(s.obs), Math.abs(s.sim)) < 2.5) return `<div class="bar0" style="left:${x.toFixed(0)}px;top:${y.toFixed(0)}px"></div>`;
      const lab = i === 0 ? `<b class="s-halo">${s.name}</b>` : "";
      return `<div class="bar2" style="left:${x.toFixed(0)}px;top:${y.toFixed(0)}px"><i class="obs${s.obs < 0 ? " neg" : ""}" data-h="${Math.abs(s.obs) * 3.6}"></i><i class="sim${s.sim < 0 ? " neg" : ""}" data-h="${Math.abs(s.sim) * 3.6}"></i>${lab}</div>`; }).join("");
  })();
  def({ id: "over", sec: 2, el: el("s-over"),
    reset() { $$("#o-bars i").forEach((b) => (b.style.height = "0")); },
    steps: [
      async (c) => { const landed = c.map({ ...WV, closedNames: ["Wolkerova"], landmarks: false }); c.show("#o-card");
        if (!c.instant) await landed; c.show("#o-bars"); await c.wait(250);
        $$("#o-bars i").forEach((b) => (b.style.height = Math.max(4, +b.dataset.h) + "px")); c.show("#o-leg"); },
      async (c) => { c.show("#o-models"); },
    ] });

  // ----- the recording of the app -----
  def({ id: "video", sec: 3, el: el("s-video"),
    leave() { demo.pause(); },
    steps: [async (c) => { stage.classList.add("bare"); if (demoMissing) return; try { demo.currentTime = 0; } catch (e) {} if (!c.instant) demo.play().catch(() => {}); }],
  });

  // ----- a closure tried out, without the conversation (version D) -----
  const PV = (() => { const [x0, y0, x1, y1] = Mapa.extentOf("Pražská"), mpp = 8.2; return { cx: (x0 + x1) / 2 - (360 - 640) * mpp, cy: (y0 + y1) / 2 + 40 * mpp, mpp, landmarks: false }; })();
  const SCN = M.scenario, WHO = { "ŘSD": "ŘSD", "SSOK (Olomoucký kraj)": "kraji", "město Olomouc": "městu" };
  const wearStats = () => `<div class="stats three" style="margin-top:6px">${SCN.wear.map((w) => `<div><div class="mid">${est(w[1])} km</div><div class="cap">${w[1] >= 0 ? "přibude" : "ubude"} ${WHO[w[0]] || w[0]}</div></div>`).join("")}</div>`;
  def({ id: "scenar", sec: 0, el: mk("scenar", `
    <div class="s-chip a" id="sn-chip" style="left:36px;top:92px"><span style="width:34px;border-top:5px dashed var(--ai)"></span>návrh uzavírky, zatím jen náhled</div>
    <div class="s-card s-legend a" id="sn-leg" style="left:36px;bottom:36px">${IMPACT_LEG}</div>
    <div class="s-card a" id="sn-card" style="right:36px;top:84px;width:560px">
      <p class="s-head">Co kdyby se zavřela Pražská</p>
      <p class="s-muted s-small">Silnice II/635, na nejrušnějším úseku 19 000 aut za pracovní den.</p>
      <div id="sn-more" class="a grow">${SCN.more.slice(0, 3).map((m) => `<div class="row"><span class="l" style="font-size:23px;font-weight:600">${m[0]}</span><span class="v" style="color:var(--more)">+${est(m[1])}</span></div>`).join("")}
        <p class="s-muted s-small" style="margin-top:4px">aut navíc za pracovní den, nejvíc zatížené ulice</p>
        <div class="stats" style="margin-top:12px"><div><div class="mid">${est(SCN.totals.trips_slower)} jízd</div><div class="cap">se prodlouží, v průměru o ${String(SCN.totals.avg_delay_min).replace(".", ",")}&nbsp;min</div></div><div><div class="mid">${est(SCN.totals.trips_shifted)} jízd</div><div class="cap">místo autem MHD, na kole nebo pěšky</div></div></div></div>
      <div id="sn-wear" class="a grow"><div style="margin-top:10px;border-top:1.5px solid var(--border);padding-top:10px"><p style="font-weight:700">Nákladní kilometry za den podle správce</p>${wearStats()}</div></div>
    </div>`),
    steps: [
      async (c) => { c.map({ ...PV, tram: true }); Mapa.draft("Pražská"); await c.wait(400); c.show("#sn-chip"); c.show("#sn-card"); },
      async (c) => { Mapa.draft(null); c.hide("#sn-chip"); c.map({ ...PV, impact: true, tram: true }, { wipe: [360, 400] }); c.show("#sn-leg"); await c.wait(500); c.show("#sn-more"); },
      async (c) => { Mapa.draft(null); c.show("#sn-wear"); },
    ] });

  // ----- AI: a conversation, the two ways a question can go, the check of one number, what was read beforehand -----
  function summaryHtml() { // the app's own answer, up to the sentence about slower trips
    let out = "";
    for (const s of SCN.summary) { out += typeof s === "string" ? s : pill(s.num, "a pop"); if (typeof s !== "string" && s.num.includes("min")) break; }
    return out.replace(/^Když se uzavře Pražská, n/, "N") + ".";
  }
  function cursorTo(target, c) {
    const cu = el("ai-cursor"), sr = stage.getBoundingClientRect(), k = sr.width / 1280, r = target.getBoundingClientRect();
    cu.style.transform = `translate(${(r.left - sr.left + r.width * 0.55) / k}px, ${(r.top - sr.top + r.height * 0.55) / k}px)`;
    return c.wait(720);
  }
  async function hit(node, c) { const cu = el("ai-cursor"); cu.classList.add("hit"); node.classList.add("hit"); await c.wait(260); node.classList.remove("hit"); cu.classList.remove("hit"); }
  function checkWires() {
    const sr = stage.getBoundingClientRect(), k = sr.width / 1280, box = (n) => { const r = n.getBoundingClientRect(); return { l: (r.left - sr.left) / k, t: (r.top - sr.top) / k, w: r.width / k, h: r.height / k }; };
    const a = box(el("c-ans")), s = box(el("c-src"));
    el("c-w").innerHTML = [0, 1, 2, 3].map((i) => { const p = box(el("c-p" + i)), r = box(el("c-r" + i)), x1 = a.l + a.w, y1 = p.t + p.h / 2, x2 = s.l, y2 = r.t + r.h / 2;
      return `<path class="ai" id="c-w${i}" style="stroke-dashoffset:600" d="M${x1} ${y1} C${x1 + 50} ${y1} ${x2 - 50} ${y2} ${x2} ${y2}"/>`; }).join("");
  }
  const AI = {
    chat: async (c) => {
      const body = el("ai-body"), input = el("ai-input"), cu = el("ai-cursor");
      c.scene("ai-chat"); c.map({ ...PV, tram: true });
      await c.wait(500);
      await c.type(input, "Zavři Pražskou");
      await c.wait(250); el("ai-send").classList.add("hit"); await c.wait(180); el("ai-send").classList.remove("hit");
      input.textContent = ""; c.show("#ai-topic");
      c.add(body, `<p class="s-user a">Zavři Pražskou</p>`);
      const sys = c.add(body, `<p class="s-sys a">Počítám…</p>`);
      await c.wait(750); sys.remove();
      const a1 = c.add(body, `<div class="s-aimsg a"><span class="s-ai s-ai--sm">AI</span><div><p class="s-aitext">Pražská má na nejrušnějším úseku podle modelu ${pill("19 000 aut", "a pop")} za pracovní den a spravuje ji SSOK (Olomoucký kraj).</p></div></div>`);
      await c.wait(350); c.show($$(".s-pill", a1));
      await c.wait(450);
      Mapa.draft("Pražská"); c.show("#ai-chip");
      const draft = c.add($("div", a1), `<div class="s-draft a"><strong>Návrh scénáře</strong><span>Pražská, úplně uzavřená v běžný pracovní den. Na mapě je zatím jen náhled, objížďky spočítám po potvrzení.</span><div style="display:flex;gap:10px"><span class="s-btn s-btn--ai" id="ai-ok">Potvrdit a spočítat</span><span class="s-btn">Upravit</span></div></div>`);
      body.scrollTop = body.scrollHeight;
      await c.wait(1300);
      if (!c.instant) { cu.style.transform = "translate(700px, 640px)"; cu.getBoundingClientRect(); cu.classList.add("in"); await cursorTo($("#ai-ok"), c); await hit($("#ai-ok"), c); }
      draft.classList.add("done"); draft.innerHTML = `<p class="s-done">✓ Přidáno do scénáře. Výsledek simulace je níže a na mapě.</p>`;
      cu.classList.remove("in");
      const sys2 = c.add(body, `<p class="s-sys a">Počítám objížďky…</p>`);
      await c.wait(900); sys2.remove();
      Mapa.draft(null); c.hide("#ai-chip");
      c.map({ ...PV, impact: true, tram: true }, { wipe: [360, 400] }); c.show("#ai-leg");
      const a2 = c.add(body, `<div class="s-aimsg a"><span class="s-ai s-ai--sm">AI</span><div><p class="s-aitext">${summaryHtml()}</p><p class="s-engine">Spočítaly modely strojového učení z dat, bez jazykového modelu</p><p class="s-check">✓ všechna čísla sedí s daty, ukázat podklady</p></div></div>`);
      await c.wait(400); await c.stagger($$(".s-pill", a2), 170);
      body.scrollTop = body.scrollHeight;
    },
    paths: async (c) => {
      c.scene("ai-paths"); Mapa.draft(null); c.map({ ...PV, veil: 0.88, labels: false });
      await c.wait(250); c.show("#p-q1"); await c.wait(500); c.show("#p-w"); c.show("#p-l1"); await c.wait(450); c.show("#p-a1");
      await c.wait(900); c.show("#p-q2"); await c.wait(500); c.show("#p-l2"); await c.wait(450); c.show("#p-code"); await c.wait(700); c.show("#p-a2");
    },
    check: async (c) => {
      c.scene("ai-check"); Mapa.draft(null); c.show("#c-ans"); c.show("#c-src"); c.map({ ...PV, veil: 0.88, labels: false });
      await c.wait(450); checkWires();
      for (let i = 0; i < 4; i++) { const p = el("c-p" + i); p.classList.add("hot"); await c.wait(260); el("c-w" + i).style.strokeDashoffset = "0"; await c.wait(420);
        $(".tick", el("c-r" + i)).classList.add("in"); await c.wait(240); p.classList.remove("hot"); }
      await c.wait(200); c.show("#c-note");
    },
    batch: async (c) => {
      c.scene("ai-batch"); Mapa.draft(null); c.map({ marks: true, veil: 0.8, labels: false });
      await c.wait(250); await c.stagger(".notecard", 260); await c.wait(200); c.show("#b-w"); c.show("#b-reasons"); await c.wait(350); await c.stagger(".rchip", 180);
      await c.wait(700); c.show("#b-sheet"); await c.wait(550); c.show("#b-profile"); await c.wait(900); c.show("#b-strike");
    },
  };
  const aiReset = () => { el("ai-body").innerHTML = ""; el("ai-input").textContent = ""; el("ai-input").classList.remove("typing"); el("c-w").innerHTML = ""; $$(".tick", el("s-ai")).forEach((t) => t.classList.remove("in")); };
  def({ id: "ai", sec: 4, el: el("s-ai"), reset: aiReset, aiKeys: V.ai, steps: V.ai.map((k) => AI[k]) });
  def({ id: "ai-chat", sec: 4, el: el("s-ai"), reset: aiReset, steps: [AI.chat] });

  // ----- who it is for -----
  (function buildKoho() {
    el("u-ex").insertAdjacentHTML("afterend", `<div class="a grow" id="u-nums"><p class="s-muted s-small" style="margin-top:10px">Uzavírka Pražské podle simulace, nákladní kilometry za den:</p>${wearStats()}</div>`);
    const rows = [["Doprava a plánování města", "Zavři Pražskou", `Nejvíc aut se podle simulace přesune sem: Na Šibeníku ${pill("+5 300")}, tř. Míru ${pill("+4 500")} a Brněnská ${pill("+4 100")} aut za pracovní den.`],
      ["Zeleň a veřejný prostor", "Kde by zeleň pomohla nejvíc?", `Chládek se podle modelu nejvíc zlepší tady: Křižíkova ${pill("+3,1 bodu")}, Dolní náměstí ${pill("+2,4 bodu")}.`],
      ["Kraj, správa silnic", "Kdo spravuje Holickou?", `Holická má víc správců: SSOK (Olomoucký kraj) ${pill("2 km")}, město Olomouc ${pill("0,5 km")}.`]];
    el("u-2").innerHTML = rows.map((r, i) => { const t = 100 + i * 200;
      return `<div class="a urow"><p class="s-eyebrow s-halo" style="position:absolute;left:56px;top:${t}px">${r[0]}</p><div class="s-ask" style="position:absolute;left:56px;top:${t + 34}px;width:540px"><span class="s-ai">AI</span><span class="txt">${r[1]}</span><span class="s-send" style="width:40px;height:40px">↑</span></div><div class="s-card" style="left:630px;top:${t + 14}px;width:594px;padding:16px 22px;font-size:22px;line-height:1.7">${r[2]}</div></div>`; }).join("");
    el("u-2").insertAdjacentHTML("afterend", `<div class="scene" id="u-3">
      <div class="s-card a" id="u3-a" style="left:56px;top:124px;width:580px">
        <p class="s-head">Stojí na veřejných datech</p>
        <p class="s-muted s-small">Co potřebuje další město, aby mělo totéž:</p>
        <div class="src" style="margin-top:4px">
          <div class="src-row on keep"><i></i><span><b>Silniční síť</b><small>OpenStreetMap, má ji každé město</small></span></div>
          <div class="src-row on keep"><i></i><span><b>Sčítání dopravy ŘSD</b><small>pokrývá celou republiku</small></span></div>
          <div class="src-row on keep"><i></i><span><b>Vlastní čidla nebo sčítače</b><small>čím víc jich je, tím přesnější model</small></span></div>
          <div class="src-row on keep"><i></i><span><b>Pocitová mapa</b><small>město ji sbírá od svých obyvatel</small></span></div>
        </div>
      </div>
      <div class="s-card a" id="u3-b" style="left:668px;top:124px;width:556px">
        <p class="s-head">Co stojí provoz</p>
        <div class="row" style="border-top:none"><span class="v">0 Kč</span><span class="l">běžné otázky<small>zodpoví je pevné postupy přímo z dat</small></span></div>
        <div class="row"><span class="v">0,02 USD</span><span class="l">neobvyklá otázka<small>jedna odpověď jazykového modelu, pak už je uložená</small></span></div>
        <div class="row"><span class="v">55 USD</span><span class="l">jednorázově<small>přečtení 10 445 poznámek a profily 1 111 ulic</small></span></div>
        <p class="s-muted s-small" style="margin-top:10px">Data se stahují skripty, takže se mapa dá kdykoli přepočítat na nová.</p>
      </div></div>`);
  })();
  def({ id: "koho", sec: 5, el: el("s-koho"), steps: [
    async (c) => { c.scene("u-1"); c.map({ roads: "admin" }, { wipe: true }); await c.wait(300); c.show("#u-card"); await c.wait(900); c.show("#u-ex"); await c.wait(500); c.show("#u-nums"); },
    async (c) => { c.scene("u-2"); c.map({ roads: "admin", veil: 0.82, labels: false }); await c.wait(250); await c.stagger(".urow", 550); },
    async (c) => { c.scene("u-3"); c.map({ roads: "admin", veil: 0.82, labels: false }); await c.wait(250); c.show("#u3-a"); await c.wait(450); c.show("#u3-b"); },
  ] });

  def({ id: "zaver", sec: 5, el: el("s-zaver"),
    reset() { el("z-in").value = ""; },
    steps: [async (c) => { c.map({ roads: "flow" }); Mapa.cars(true); c.show("#z-card"); }] });

  // ================= the chosen version =================
  const pickSteps = (id, arr) => (V.kroky && V.kroky[id] ? V.kroky[id].map((k) => arr[k]) : arr);
  slides = V.order.map((id) => { if (!LIB[id]) throw new Error("unknown slide " + id);
    return { ...LIB[id], steps: pickSteps(id, LIB[id].steps), sec: V.sec && V.sec[id] != null ? V.sec[id] : LIB[id].sec }; });
  const secOrder = [...new Set(slides.map((s) => s.sec))];
  const NOTES = slides.map((s) => { const n = (V.notes && V.notes[s.id]) || window.POZNAMKY[s.id]; return s.aiKeys ? s.aiKeys.map((k) => n[k]) : pickSteps(s.id, n); });
  const planned = (i, s) => { let t = 0; for (let a = 0; a <= i; a++) for (let b = 0; b < slides[a].steps.length; b++) { if (a === i && b > s) break; t += (NOTES[a][b] || [0])[0]; } return t; };

  // header: parts of the talk, the clock, the speaker's line
  const seg = $("#seg"), clock = $("#clock"), notes = el("notes");
  // the copy that is handed over (tools/sestav.py sets window.EXPORT) has no speaker's line and no clock at all
  const EXPORT = !!window.EXPORT; if (EXPORT) { clock.remove(); notes.remove(); }
  seg.innerHTML = secOrder.map((s) => `<button type="button" data-sec="${s}">${SECT[s]}</button>`).join("");
  seg.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) go(slides.findIndex((s) => s.sec === +b.dataset.sec), 0, true); });
  let t0 = 0;
  const mmss = (s) => `${Math.floor(Math.abs(s) / 60)}:${String(Math.abs(s) % 60).padStart(2, "0")}`;
  function chrome() {
    $$("button", seg).forEach((b) => b.classList.toggle("on", +b.dataset.sec === slides[cur].sec));
    try { history.replaceState(null, "", `${location.pathname}${location.search}#${cur + 1}.${step + 1}`); } catch (e) {}
    if (!t0 && cur > 0) t0 = Date.now();
    const n = NOTES[cur][step] || [0, ""];
    notes.innerHTML = `<b>${V.kod} ${cur + 1}.${step + 1}</b><span>${n[1]}</span><i>${n[0]} s, podle plánu do ${mmss(planned(cur, step))}</i>`;
  }
  setInterval(() => { const left = 300 - (t0 ? Math.floor((Date.now() - t0) / 1000) : 0);
    clock.textContent = `${left < 0 ? "přes čas " : "zbývá "}${mmss(left)}`; clock.classList.toggle("late", left < 30); }, 500);

  demo.addEventListener("timeupdate", () => { if (!slides[cur] || slides[cur].id !== "video") return;
    const ch = [...window.KAPITOLY].reverse().find((k) => demo.currentTime >= k[0]); if (!ch) return;
    notes.innerHTML = `<b>${V.kod} video</b><span>${ch[2]}</span><i>${ch[1]}, ${mmss(Math.round(demo.currentTime))} z ${mmss(Math.round(demo.duration || 0))}</i>`; });

  // the scale bar follows the view
  Mapa.onView = (v) => { const L = [100, 200, 500, 1000, 2000, 5000].find((m) => m / v.mpp >= 70) || 5000;
    el("scale-bar").style.width = L / v.mpp + "px"; el("scale-txt").textContent = L >= 1000 ? L / 1000 + " km" : L + " m"; };

  // ---------- controls ----------
  const video = () => slides[cur].id === "video" && !demoMissing;
  addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT") { if (e.key === "Escape") e.target.blur(); return; }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    if (k === " " && video()) { if (demo.paused) { const p = demo.play(); if (p && p.catch) p.catch(() => {}); } else demo.pause(); e.preventDefault(); }
    else if (["ArrowRight", "PageDown", " ", "Enter", "ArrowDown"].includes(k)) { next(); e.preventDefault(); }
    else if (["ArrowLeft", "PageUp", "Backspace", "ArrowUp"].includes(k)) { prev(); e.preventDefault(); }
    else if (k === "Home") go(0, 0, false);
    else if (k === "End") go(slides.length - 1, 0, false);
    else if (k === "f" || k === "F") { const d = document, de = d.documentElement;
      if (d.fullscreenElement || d.webkitFullscreenElement) (d.exitFullscreen || d.webkitExitFullscreen).call(d);
      else { const ask = de.requestFullscreen || de.webkitRequestFullscreen; const p = ask && ask.call(de); if (p && p.catch) p.catch(() => {}); } }
    else if (!EXPORT && (k === "t" || k === "T")) clock.classList.toggle("on");
    else if (!EXPORT && (k === "n" || k === "N")) notes.classList.toggle("on");
    else if (!EXPORT && (k === "r" || k === "R")) t0 = Date.now();
    else if (k >= "1" && k <= "6" && secOrder[+k - 1] != null) go(slides.findIndex((s) => s.sec === secOrder[+k - 1]), 0, true);
  });
  stage.addEventListener("click", (e) => { if (!e.target.closest("button, input, label, a")) next(); });
  function fit() { const k = Math.min(innerWidth / 1280, innerHeight / 720); stage.style.transform = `scale(${k})`; Mapa.resize(); }
  addEventListener("resize", fit);

  // ---------- start ----------
  cz(stage);
  document.title = "deoRoadAnt, tým NIL";
  Mapa.init($("#map"), $("#fx"));
  fit();
  if (!EXPORT && params.has("poznamky")) notes.classList.add("on");
  if (!EXPORT && params.has("cas")) clock.classList.add("on");
  const start = () => {
    const m = /^#(\d+)(?:\.(\d+))?$/.exec(location.hash);
    if (m) go(+m[1] - 1, m[2] ? +m[2] - 1 : 0, false); else go(0, 0, true);
    if (params.has("pak")) setTimeout(next, 250); // for checking a step mid-animation: land on #x.y, then play the next step
    const help = el("help"); if (EXPORT) help.textContent = "→ další krok, ← zpět, F celá obrazovka"; help.classList.add("in"); setTimeout(() => help.classList.remove("in"), 5000);
    // a resting mouse pointer disappears after two seconds, so it never sits on a slide
    const fit = el("fit"); let rest = 0;
    const quiet = () => { fit.classList.remove("quiet"); clearTimeout(rest); rest = setTimeout(() => fit.classList.add("quiet"), 2000); };
    addEventListener("mousemove", quiet); quiet();
  };
  const fonts = document.fonts ? Promise.race([Promise.all([document.fonts.load('600 17px "Source Sans 3"'), document.fonts.load('900 40px "Source Sans 3"')]), new Promise((r) => setTimeout(r, 2000))]) : Promise.resolve();
  fonts.then(start, start);
  window.Deck = { go, next, prev, get slides() { return slides; }, get busy() { return running !== 0; }, version: VKEY, notes: NOTES };
})();

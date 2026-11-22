"use strict";
/* The slides' map. Drawn from data/mesto.js with the web app's own styling rules (web/src/MapView.tsx
   and theme.ts): outlined main roads, width by cars per weekday, the five-step perception scale.
   A map state is drawn once into a bitmap; moving between states blends or wipes bitmaps, so a step
   costs one full drawing. Things that move every frame (cars, a draft closure, pulses) go on a second canvas. */
(function () {
  const M = window.MESTO;
  const W = 1280, H = 720;
  const dec = (a, o = 0) => {
    const n = (a.length - o) >> 1, p = new Float32Array(n * 2);
    let x = 0, y = 0;
    for (let i = 0; i < n; i++) { x += a[o + 2 * i]; y += a[o + 2 * i + 1]; p[2 * i] = x; p[2 * i + 1] = y; }
    return p;
  };
  const R = M.roads.meta.map((m, i) => ({ i, rank: m[0], main: m[1], a: m[2], c: m.slice(3, 7), name: m[9], adm: m[10], p: dec(M.roads.geom[i]) }));
  const G = {
    built: M.ground.built.map((r) => dec(r)), green: M.ground.green.map((r) => dec(r)), water: M.ground.water.map((r) => dec(r)),
    river: M.ground.river.map((r) => ({ w: r[0], p: dec(r, 1) })), rail: M.ground.rail.map((r) => dec(r)),
  };
  const CENSUS = M.census.map((r) => ({ tv: r[0], p: dec(r, 1) }));
  const TRAM = M.context.tram.map((r) => dec(r));
  const TODAY = "2026-11-22";
  const CLOSURES = M.closures.map((c) => ({ typ: c.typ, today: (!c.od || c.od <= TODAY) && (!c.do || c.do >= TODAY), paths: c.paths.map((p) => dec(p)) }));
  const PROF = M.sensors.profiles;
  const hourly = (r, h) => r.a * (h == null ? 0.078 : PROF[r.rank <= 2 ? "major" : r.rank === 3 ? "tertiary" : "local"].wd[h]);
  const SC = M.scenario;
  const scDelta = new Map(SC.delta), scClosed = new Set(SC.closed);
  const nameIdx = (n) => M.roads.names.indexOf(n);
  const byName = (n) => { const k = nameIdx(n); return k < 0 ? [] : R.filter((r) => r.name === k); };
  function centreOf(n) {
    let sx = 0, sy = 0, c = 0;
    for (const r of byName(n)) for (let i = 0; i < r.p.length; i += 2) { sx += r.p[i]; sy += r.p[i + 1]; c++; }
    return c ? [sx / c, sy / c] : [0, 0];
  }
  function extentOf(n) {
    let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
    for (const r of byName(n)) for (let i = 0; i < r.p.length; i += 2) { x0 = Math.min(x0, r.p[i]); x1 = Math.max(x1, r.p[i]); y0 = Math.min(y0, r.p[i + 1]); y1 = Math.max(y1, r.p[i + 1]); }
    return [x0, y0, x1, y1];
  }

  // theme.ts, light
  const T = {
    bg: "#F4F5F2", water: "#D6E3EA", waterLine: "#AFC6D3", park: "#E2EADC", built: "#EEEEEA", rail: "#C2C4BF", label: "#23272C",
    halo: "#F4F5F2", district: "#5A5D61", tram: "#3D4A57", outline: "#1E1E1C", closed: "#C8102E", ai: "#5B3FD9", sel: "#FF5B14",
    scale: ["#1D5FA6", "#5E9ED3", "#A3A097", "#E7834F", "#B2182B"], neutral: "#C4C6C0", usual: "#7A8591", night: "#5F33AE", lamp: "#D9A300",
    more: "#D9480F", less: "#1971C2", flow: ["#CFC5E6", "#B09BDD", "#8D6BCF", "#5F33AE", "#370E73"],
    adm: ["#C4C6C0", "#B2182B", "#1D5FA6", "#A3A097"],
  };
  const FONT = '"Source Sans 3",system-ui,sans-serif';
  const zoomOf = (mpp) => Math.log2(101460 / mpp);
  const zf = (mpp) => { const z = zoomOf(mpp); return (z <= 11 ? 0.55 : z < 14 ? 0.55 + ((z - 11) / 3) * 0.6 : 1.15 + ((z - 14) / 3) * 1.05) * 1.3; };
  const minorW = (mpp) => { const z = zoomOf(mpp); return (z <= 11 ? 0.8 : z < 14 ? 0.8 + ((z - 11) / 3) * 0.8 : 1.6 + ((z - 14) / 3) * 1.8) * 1.3; };
  const wOf = (a, k) => (a >= 20000 ? 5.8 : a >= 12000 ? 4.4 : a >= 6000 ? 3.2 : 2.2) * k;
  const impactW = (d) => { d = Math.abs(d); return d < 150 ? 0 : d < 1000 ? 1.6 + ((d - 150) / 850) * 1 : d < 3000 ? 2.6 + ((d - 1000) / 2000) * 1.8 : 4.4 + Math.min(1, (d - 3000) / 5000) * 3.1; };

  /** One map state, drawn in stage units (1280 x 720); the caller sets the canvas transform. */
  function drawStatic(g, o) {
    const mpp = o.mpp, k = zf(mpp), mw = minorW(mpp);
    const X = (x) => W / 2 + (x - o.cx) / mpp, Y = (y) => H / 2 - (y - o.cy) / mpp;
    const path = (p) => { g.moveTo(X(p[0]), Y(p[1])); for (let i = 2; i < p.length; i += 2) g.lineTo(X(p[i]), Y(p[i + 1])); };
    const mx = (W / 2) * mpp + 1600, my = (H / 2) * mpp + 1600;
    const near = (p) => Math.abs(p[0] - o.cx) < mx && Math.abs(p[1] - o.cy) < my;
    const fillAll = (arr, col) => { g.beginPath(); for (const p of arr) if (near(p)) { path(p); g.closePath(); } g.fillStyle = col; g.fill(); };
    const stroke = (arr, col, w, dash) => { if (!arr.length) return; g.beginPath(); for (const p of arr) path(p); g.strokeStyle = col; g.lineWidth = w; g.setLineDash(dash || []); g.stroke(); g.setLineDash([]); };
    g.lineJoin = g.lineCap = "round";
    g.fillStyle = T.bg; g.fillRect(0, 0, W, H);
    if (o.ground !== false) {
      fillAll(G.built, T.built); fillAll(G.green, T.park); fillAll(G.water, T.water);
      for (const w of [1, 2]) stroke(G.river.filter((r) => r.w === w && near(r.p)).map((r) => r.p), T.waterLine, (w === 2 ? 2.6 : 1.1) * Math.max(0.7, k));
      stroke(G.rail.filter(near), T.rail, 1.3);
    }
    const mode = o.roads || "traffic", layer = o.layer || 0;
    const vis = R.filter((r) => near(r.p));
    const subj = o.subject ? new Set(o.subject.map(nameIdx)) : null;
    const colOf = (r) =>
      mode === "perception" || (subj && subj.has(r.name)) ? T.scale[r.c[layer]]
      : mode === "admin" ? T.adm[r.adm]
      : T.neutral;
    if (mode === "flow") {
      const hour = (r) => hourly(r, o.hour), fw = (f) => (f < 50 ? 0.9 : f < 250 ? 1.5 : f < 600 ? 2.4 : f < 1100 ? 3.4 : f < 2000 ? 4.6 : 6) * k * 1.2;
      const idx = (f) => (f < 150 ? 0 : f < 425 ? 1 : f < 850 ? 2 : f < 1550 ? 3 : 4), gr = new Map();
      for (const r of vis) { if (r.rank === 5) continue; const f = hour(r), key = idx(f) + "|" + fw(f); (gr.get(key) || gr.set(key, []).get(key)).push(r.p); }
      for (const [key, arr] of [...gr].sort((a, b) => a[0].localeCompare(b[0]))) stroke(arr, T.flow[+key[0]], +key.split("|")[1]);
    } else if (mode !== "none") {
      const groups = new Map();
      for (const r of vis) if (!r.main || mode === "neutral") { const key = colOf(r) + (r.main ? "|m" : ""); (groups.get(key) || groups.set(key, []).get(key)).push(r.p); }
      for (const [key, arr] of groups) stroke(arr, key.split("|")[0], key.endsWith("|m") ? mw * 2.1 : mw);
      if (mode !== "neutral") {
        const mains = vis.filter((r) => r.main), byW = new Map();
        for (const r of mains) { const w = wOf(r.a, k); (byW.get(w) || byW.set(w, []).get(w)).push(r); }
        const sorted = [...byW].sort((a, b) => a[0] - b[0]);
        g.globalAlpha = o.impact ? 0.35 : 1;
        for (const [w, arr] of sorted) stroke(arr.map((r) => r.p), T.outline, w + 1.8 * Math.max(0.8, k * 0.8));
        g.globalAlpha = 1;
        for (const [w, arr] of sorted) {
          const byC = new Map();
          for (const r of arr) { const c = colOf(r); (byC.get(c) || byC.set(c, []).get(c)).push(r.p); }
          for (const [c, ps] of byC) stroke(ps, c, w);
        }
      }
    }
    if (o.tram) stroke(TRAM.filter(near), T.tram, 1.2);
    if (o.census) for (const s of CENSUS) if (near(s.p)) stroke([s.p], T.outline, 1.5 + Math.sqrt(s.tv) / 34);
    const dots = (arr, step, col, r, alpha) => { g.fillStyle = col; g.globalAlpha = alpha; g.beginPath();
      for (let i = 0; i < arr.length; i += step) { const x = X(arr[i]), y = Y(arr[i + 1]); if (x < -4 || x > W + 4 || y < -4 || y > H + 4) continue; g.moveTo(x + r, y); g.arc(x, y, r, 0, 6.3); }
      g.fill(); g.globalAlpha = 1; };
    const dr = Math.max(1.2, Math.min(3.2, 20 / mpp)) * (o.dot || 1);
    if (o.accidents) dots(M.accidents, 2, T.closed, dr * 0.9, 0.4);
    if (o.lamps) dots(M.lamps, 2, T.lamp, dr, 0.78);
    if (o.marks) { const K = M.marks, cols = [T.scale[0], T.scale[4], T.scale[3], T.scale[2], T.night, T.scale[3]];
      g.globalAlpha = 0.62;
      for (let c = 0; c < 6; c++) { g.fillStyle = cols[c]; g.beginPath();
        for (let i = 0; i < K.length; i += 3) if (K[i + 2] === c) { const x = X(K[i]), y = Y(K[i + 1]); if (x < -4 || x > W + 4 || y < -4 || y > H + 4) continue; g.moveTo(x + dr * 1.1, y); g.arc(x, y, dr * 1.1, 0, 6.3); }
        g.fill(); }
      g.globalAlpha = 1; }
    if (o.impact) {
      const more = new Map(), less = new Map();
      for (const r of vis) { const d = scDelta.get(r.i); if (!d) continue; const w = Math.round(impactW(d) * k * 10) / 10; const m = d > 0 ? more : less; (m.get(w) || m.set(w, []).get(w)).push(r.p); }
      for (const m of [less, more]) for (const [w, arr] of m) stroke(arr, T.halo, w + 2.4);
      for (const [w, arr] of less) stroke(arr, T.less, w);
      for (const [w, arr] of more) stroke(arr, T.more, w);
    }
    const barrier = (ps) => { stroke(ps, "#fff", 2.8 * k + 3); g.lineCap = "butt"; stroke(ps, T.closed, 2.4 * k, [8, 6]); g.lineCap = "round"; };
    if (o.closures) for (const c of CLOSURES) {
      if (c.typ === "dopravni-omezeni" || (o.closures !== "all" && !c.today)) continue;
      const ps = c.paths.filter(near); if (!ps.length) continue;
      if (mpp > 9 && o.closures !== "all") { const p = ps[0], m = (p.length >> 2) * 2; g.beginPath(); g.arc(X(p[m]), Y(p[m + 1]), 6.5, 0, 6.3); g.fillStyle = "#fff"; g.fill(); g.lineWidth = 3; g.strokeStyle = T.closed; g.stroke(); }
      else barrier(ps);
    }
    if (o.impact) barrier(vis.filter((r) => scClosed.has(r.i)).map((r) => r.p));
    for (const n of o.closedNames || []) barrier(byName(n).map((r) => r.p));
    for (const h of o.hl || []) { const rs = byName(h.name).filter((r) => near(r.p)), w = Math.max(5, 6 * k);
      stroke(rs.map((r) => r.p), h.ai ? T.ai : T.outline, w + 9); stroke(rs.map((r) => r.p), T.bg, w + 4.4);
      for (const r of rs) stroke([r.p], T.scale[r.c[layer]], w); }
    if (o.sensors) for (const s of M.sensors.sites) { const x = X(s[0]), y = Y(s[1]);
      g.beginPath(); g.arc(x, y, (s[2] === 0 ? 7 : 4.6) * (o.dot || 1), 0, 6.3); g.fillStyle = s[2] === 0 ? "#fff" : T.usual; g.fill(); g.lineWidth = s[2] === 0 ? 3 : 1.6; g.strokeStyle = T.outline; g.stroke(); }
    if (o.labels !== false) { g.textAlign = "center"; g.textBaseline = "middle";
      for (const l of M.context.labels) { const x = X(l[0]), y = Y(l[1]); if (x < 20 || x > W - 20 || y < 80 || y > H - 14) continue;
        if (l[2] === "district") { if (l[4] > (mpp > 9 ? 1 : 2)) continue; g.font = "600 17px " + FONT; try { g.letterSpacing = "2px"; } catch (e) {}
          const s = l[3].toUpperCase(); g.lineWidth = 5; g.strokeStyle = T.halo; g.strokeText(s, x, y); g.fillStyle = T.district; g.fillText(s, x, y); try { g.letterSpacing = "0px"; } catch (e) {} }
        else if (mpp <= 9 && o.landmarks !== false) { g.font = "600 18px " + FONT; g.lineWidth = 5; g.strokeStyle = T.halo; g.strokeText(l[3], x, y); g.fillStyle = T.label; g.fillText(l[3], x, y); } } }
    if (o.veil) { g.globalAlpha = o.veil; g.fillStyle = T.bg; g.fillRect(0, 0, W, H); g.globalAlpha = 1; }
  }

  /** A state drawn into a data URL, for the tilted sheets of the data slide. */
  function image(o, w = 640, h = 360) {
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const g = c.getContext("2d"); g.setTransform(w / W, 0, 0, h / H, 0, 0); drawStatic(g, o);
    return c.toDataURL("image/jpeg", 0.9);
  }

  // ---------- the live map ----------
  let cv, fx, g, f, q = 1;
  let cur = null, curState = null, curKey = "";
  let tr = null; // running transition
  let fxState = { cars: false, draft: null, pulses: [] };
  let carTracks = null, carKey = "";
  let raf = 0;
  const still = false;
  const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
  const bitmap = (state) => { const c = document.createElement("canvas"); c.width = cv.width; c.height = cv.height;
    const x = c.getContext("2d"); x.setTransform(q, 0, 0, q, 0, 0); drawStatic(x, state); return c; };
  const viewNow = () => {
    if (!tr || !tr.move) return curState;
    const t = ease(tr.t), a = tr.from, b = tr.to;
    return { cx: a.cx + (b.cx - a.cx) * t, cy: a.cy + (b.cy - a.cy) * t, mpp: Math.exp(Math.log(a.mpp) + (Math.log(b.mpp) - Math.log(a.mpp)) * t) };
  };
  function blit(bmp, from, v, alpha) {
    const s = from.mpp / v.mpp;
    g.save(); g.globalAlpha = alpha;
    g.translate((W / 2 + (from.cx - v.cx) / v.mpp) * q, (H / 2 - (from.cy - v.cy) / v.mpp) * q); g.scale(s, s); g.translate((-W / 2) * q, (-H / 2) * q);
    g.drawImage(bmp, 0, 0); g.restore();
  }
  function paint() {
    g.setTransform(1, 0, 0, 1, 0, 0);
    if (!tr) { if (cur) g.drawImage(cur, 0, 0); return; }
    const t = ease(tr.t);
    if (tr.move) {
      const a = tr.from, b = tr.to, zin = b.mpp < a.mpp, same = b.mpp === a.mpp, C = [W / 2, H / 2];
      const lim = (p) => [Math.max(-200, Math.min(W + 200, p[0])), Math.max(-120, Math.min(H + 120, p[1]))];
      const fo = zin || same ? lim([W / 2 + (b.cx - a.cx) / a.mpp, H / 2 - (b.cy - a.cy) / a.mpp]) : C; // where the new view sits on the old picture
      const fn = zin || same ? C : lim([W / 2 + (a.cx - b.cx) / b.mpp, H / 2 - (a.cy - b.cy) / b.mpp]);
      const so = same ? 1 : zin ? 1 + 0.42 * t : 1 - 0.24 * t, sn = same ? 1 : zin ? 1 - 0.24 * (1 - t) : 1 + 0.42 * (1 - t);
      const drift = [(fn[0] - fo[0]) * 0.45, (fn[1] - fo[1]) * 0.45], sm = (x) => { x = Math.max(0, Math.min(1, x)); return x * x * (3 - 2 * x); };
      const put = (bmp, f, sc, al, dx, dy) => { g.save(); g.globalAlpha = al; g.translate((f[0] + dx) * q, (f[1] + dy) * q); g.scale(sc, sc); g.translate(-f[0] * q, -f[1] * q); g.drawImage(bmp, 0, 0); g.restore(); };
      g.fillStyle = T.bg; g.fillRect(0, 0, cv.width, cv.height);
      put(tr.old, fo, so, 1 - sm(t / 0.72), drift[0] * t, drift[1] * t);
      put(tr.next, fn, sn, sm((t - 0.12) / 0.8), -drift[0] * (1 - t), -drift[1] * (1 - t));
    }
    else if (tr.wipe) { const r = Math.max(0, t) * tr.rad * q, ring = (rad, al) => { g.save(); g.globalAlpha = al; g.beginPath(); g.arc(tr.fx * q, tr.fy * q, rad, 0, Math.PI * 2); g.clip(); g.drawImage(tr.next, 0, 0); g.restore(); };
      g.drawImage(tr.old, 0, 0); ring(r + 46 * q, 0.3); ring(r + 20 * q, 0.55); ring(r, 1); }
    else { g.drawImage(tr.old, 0, 0); g.globalAlpha = t; g.drawImage(tr.next, 0, 0); g.globalAlpha = 1; }
  }
  function buildCars(state) {
    const key = [state.cx, state.cy, state.mpp, state.hour].join();
    if (key === carKey && carTracks) return;
    carKey = key; carTracks = [];
    let seed = 11; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    const mx = (W / 2) * state.mpp + 400, my = (H / 2) * state.mpp + 400;
    for (const r of R) {
      const flow = hourly(r, state.hour); if (flow < 200 || r.rank === 5) continue;
      if (Math.abs(r.p[0] - state.cx) > mx || Math.abs(r.p[1] - state.cy) > my) continue;
      const cum = [0]; for (let i = 2; i < r.p.length; i += 2) cum.push(cum[cum.length - 1] + Math.hypot(r.p[i] - r.p[i - 2], r.p[i + 1] - r.p[i - 1]));
      const len = cum[cum.length - 1]; if (len < 20) continue;
      const n = Math.floor((len / (30 * state.mpp)) * Math.min(1.5, flow / 900) + rnd());
      for (let j = 0; j < n; j++) carTracks.push({ p: r.p, cum, len, off: rnd() * len, v: (10 + rnd() * 8) * state.mpp });
    }
  }
  function paintFx(now) {
    f.setTransform(q, 0, 0, q, 0, 0); f.clearRect(0, 0, W, H);
    const v = viewNow(); if (!v || (tr && tr.move)) return false;
    const X = (x) => W / 2 + (x - v.cx) / v.mpp, Y = (y) => H / 2 - (y - v.cy) / v.mpp;
    let live = false;
    if (fxState.cars && !tr) {
      buildCars(curState); live = !still; const tsec = still ? 0 : now / 1000;
      f.fillStyle = "#fff"; f.strokeStyle = "rgba(30,30,28,.9)"; f.lineWidth = 1.1;
      for (const c of carTracks) { let d = (c.off + c.v * tsec) % c.len, i = 1; while (c.cum[i] < d) i++;
        const u = (d - c.cum[i - 1]) / (c.cum[i] - c.cum[i - 1] || 1), x = c.p[2 * i - 2] + (c.p[2 * i] - c.p[2 * i - 2]) * u, y = c.p[2 * i - 1] + (c.p[2 * i + 1] - c.p[2 * i - 1]) * u;
        f.beginPath(); f.arc(X(x), Y(y), 2.2, 0, 6.3); f.fill(); f.stroke(); }
    }
    if (fxState.draft) { live = !still; const rs = byName(fxState.draft);
      const run = (col, w, dash, offs) => { f.beginPath(); for (const r of rs) { f.moveTo(X(r.p[0]), Y(r.p[1])); for (let i = 2; i < r.p.length; i += 2) f.lineTo(X(r.p[i]), Y(r.p[i + 1])); }
        f.strokeStyle = col; f.lineWidth = w; f.setLineDash(dash); f.lineDashOffset = offs; f.stroke(); f.setLineDash([]); };
      f.lineCap = "round"; run("#fff", 9, [], 0); f.lineCap = "butt"; run(T.ai, 6, [12, 8], still ? 0 : -(now / 45) % 20); }
    if (fxState.pulses.length) { const keep = [];
      for (const p of fxState.pulses) { const t = (now - p.t0) / 900; if (t >= 1) continue; keep.push(p); live = true; if (t < 0) continue;
        f.beginPath(); f.arc(X(p.x), Y(p.y), 6 + t * 26, 0, 6.3); f.strokeStyle = `rgba(30,30,28,${0.55 * (1 - t)})`; f.lineWidth = 2.5; f.stroke(); }
      fxState.pulses = keep; }
    return live;
  }
  function tick(now) {
    raf = 0; let live = false;
    try { live = frame(now); }
    catch (e) { console.error(e); if (tr) { tr.t0 = now - tr.dur; live = true; } } // never freeze mid-way: land on the new picture
    if (live) raf = requestAnimationFrame(tick);
  }
  function frame(now) {
    let live = false;
    if (tr) { tr.t = Math.max(0, Math.min(1, (now - tr.t0) / tr.dur)); paint();
      if (tr.t >= 1) { cur = tr.next; curState = tr.to; const done = tr.done; tr = null; paint(); done && done(); } live = true; }
    if (paintFx(now)) live = true;
    return live;
  }
  const kick = () => { if (!raf) raf = requestAnimationFrame(tick); };

  const Mapa = {
    T, R, names: M.roads.names, streets: M.roads.streets, data: M, centreOf, extentOf, image, W, H,
    init(canvas, overlay) { cv = canvas; fx = overlay; g = cv.getContext("2d"); f = fx.getContext("2d"); this.resize(); },
    resize() {
      const box = cv.getBoundingClientRect(), dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.max(640, Math.min(2560, Math.round(box.width * dpr))) || 1280;
      if (w === cv.width) return;
      q = w / W; for (const c of [cv, fx]) { c.width = w; c.height = Math.round(H * q); }
      if (curState) { tr = null; cur = bitmap(curState); paint(); kick(); }
    },
    /** Move to a state. opts: instant, wipe (true or [x, y] in stage px), dur. Resolves when it has landed. */
    set(state, opts = {}) {
      const key = JSON.stringify(state);
      if (key === curKey) return Promise.resolve();
      curKey = key;
      if (this.onView) this.onView(state);
      const next = bitmap(state);
      if (tr) { cur = tr.next; curState = tr.to; tr.done && tr.done(); tr = null; }
      if (!cur || opts.instant || still) { cur = next; curState = state; paint(); kick(); return Promise.resolve(); }
      const move = state.cx !== curState.cx || state.cy !== curState.cy || state.mpp !== curState.mpp;
      return new Promise((res) => {
        const focus = Array.isArray(opts.wipe) ? opts.wipe : [W * 0.66, H * 0.52];
        tr = { old: cur, next, from: curState, to: state, move, wipe: !move && !!opts.wipe, fx: focus[0], fy: focus[1],
          rad: Math.hypot(Math.max(focus[0], W - focus[0]), Math.max(focus[1], H - focus[1])) + 20,
          t: 0, t0: performance.now(), dur: opts.dur || (move ? 1050 : opts.wipe ? 1100 : 450), done: res };
        kick();
      });
    },
    state: () => curState,
    project(x, y, v = curState) { return [W / 2 + (x - v.cx) / v.mpp, H / 2 - (y - v.cy) / v.mpp]; },
    cars(on) { fxState.cars = !!on; kick(); },
    draft(name) { fxState.draft = name || null; kick(); },
    pulse(points) { const t0 = performance.now(); points.forEach((p, i) => fxState.pulses.push({ x: p[0], y: p[1], t0: t0 + i * 14 })); kick(); },
  };
  window.Mapa = Mapa;
})();

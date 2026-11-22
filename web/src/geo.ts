import type { LngLatBoundsLike } from "maplibre-gl";
import type { LonLat, Road } from "./types";

export type Geo = { type: string; coordinates: unknown };

export function boundsOf(paths: LonLat[][]): LngLatBoundsLike | null {
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const p of paths)
    for (const [x, y] of p) {
      if (x < x0) x0 = x;
      if (y < y0) y0 = y;
      if (x > x1) x1 = x;
      if (y > y1) y1 = y;
    }
  return Number.isFinite(x0) ? [x0, y0, x1, y1] : null;
}

export function distKm(a: LonLat, b: LonLat): number {
  const dx = (a[0] - b[0]) * 72.2; // km per degree of longitude at 49.6° N
  const dy = (a[1] - b[1]) * 111.2;
  return Math.hypot(dx, dy);
}

/** Length of a path in metres (equirectangular, fine at city scale). */
export function pathLength(p: LonLat[]): number {
  let m = 0;
  for (let i = 1; i < p.length; i++) m += distKm(p[i - 1], p[i]) * 1000;
  return m;
}

/**
 * The pieces of a street that read as the street: the run of connected segments the pointer is on,
 * and any other run of at least 120 m (the other carriageway of a dual road). A short piece of the
 * same name standing apart (a forecourt lane, a footpath beside the road) would draw as a lone stub.
 */
export function streetPieces(segs: { id: number; path: LonLat[] }[], clicked: number, minM = 120): number[] {
  const key = (p: LonLat) => `${p[0].toFixed(6)},${p[1].toFixed(6)}`;
  const parent = new Map<number, number>();
  const find = (i: number): number => {
    let r = i;
    while (parent.get(r) !== r) r = parent.get(r)!;
    parent.set(i, r);
    return r;
  };
  segs.forEach((_, i) => parent.set(i, i));
  const at = new Map<string, number>();
  segs.forEach((sg, i) => {
    for (const end of [sg.path[0], sg.path[sg.path.length - 1]]) {
      const k = key(end);
      const j = at.get(k);
      if (j == null) at.set(k, i);
      else parent.set(find(i), find(j));
    }
  });
  const len = new Map<number, number>();
  segs.forEach((sg, i) => len.set(find(i), (len.get(find(i)) ?? 0) + pathLength(sg.path)));
  const home = segs.findIndex((sg) => sg.id === clicked);
  const homeRoot = home >= 0 ? find(home) : -1;
  return segs.filter((_, i) => find(i) === homeRoot || (len.get(find(i)) ?? 0) >= minM).map((sg) => sg.id);
}

/** Shorter stretches are junction stubs: they carry single turning movements, not the street. */
export const STUB_M = 40;

/** The street's face: its busiest stretch of at least 40 m, not a stub inside a junction. */
export function representative(rs: Road[]): Road | undefined {
  const long = rs.filter((r) => pathLength(r.path) >= STUB_M);
  return (long.length ? long : rs).slice().sort((a, b) => b.p.a - a.p.a)[0];
}

/** The most changed stretch of a street, real stretches before junction stubs. */
export function mostChanged<T extends { base: number; new: number }>(items: T[], lengthOf: (x: T) => number): T | undefined {
  const long = items.filter((x) => lengthOf(x) >= STUB_M);
  return (long.length ? long : items).reduce<T | undefined>(
    (a, x) => (!a || Math.abs(x.new - x.base) > Math.abs(a.new - a.base) ? x : a),
    undefined,
  );
}

/** The point halfway along the longest of the paths (a closure's marker), or null for none. */
export function midpoint(paths: LonLat[][]): LonLat | null {
  const p = paths.reduce<LonLat[] | null>((a, x) => (!a || pathLength(x) > pathLength(a) ? x : a), null);
  if (!p?.length) return null;
  let left = pathLength(p) / 2;
  for (let i = 1; i < p.length; i++) {
    const step = distKm(p[i - 1], p[i]) * 1000;
    if (step >= left && step > 0) {
      const t = left / step;
      return [p[i - 1][0] + (p[i][0] - p[i - 1][0]) * t, p[i - 1][1] + (p[i][1] - p[i - 1][1]) * t];
    }
    left -= step;
  }
  return p[0];
}

export function linesOf(g: Geo): LonLat[][] {
  if (g.type === "LineString") return [g.coordinates as LonLat[]];
  if (g.type === "MultiLineString") return g.coordinates as LonLat[][];
  return [];
}

/**
 * Padding for a fit, scaled down where the cards would leave too little map (a phone with the street
 * sheet up, a short laptop screen): at least 30 % of each side stays for the streets themselves.
 */
export function fitPadding(pad: { top: number; bottom: number; left: number; right: number }, box: { clientWidth: number; clientHeight: number }) {
  const sx = Math.min(1, (0.7 * box.clientWidth) / Math.max(1, pad.left + pad.right));
  const sy = Math.min(1, (0.7 * box.clientHeight) / Math.max(1, pad.top + pad.bottom));
  return { top: pad.top * sy, bottom: pad.bottom * sy, left: pad.left * sx, right: pad.right * sx };
}

export type Anchor = "left" | "right" | "top" | "bottom";

/** The label side away from something at (dx, dy) km: text anchored on the side facing it. */
const awayFrom = (dx: number, dy: number): Anchor =>
  Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "right" : "left") : dy > 0 ? "top" : "bottom";

/**
 * Which side of its dot a map note goes (MapLibre text-anchor: "left" puts the text on the right).
 * Away from the nearest other note and off a selected street, so a name never covers another dot or
 * runs along the selection outline; on a selected street it goes beside it, above one that runs
 * across, right of one that runs up and down.
 */
export function labelAnchor(at: LonLat, others: LonLat[], streets: LonLat[][], reachKm = 0.5): Anchor {
  const kx = 72.2, ky = 111.2; // km per degree at 49.6° N
  let near = reachKm;
  let anchor: Anchor = "left";
  for (const p of streets)
    for (let i = 1; i < p.length; i++) {
      const ax = (p[i - 1][0] - at[0]) * kx, ay = (p[i - 1][1] - at[1]) * ky;
      const bx = (p[i][0] - at[0]) * kx, by = (p[i][1] - at[1]) * ky;
      const sx = bx - ax, sy = by - ay;
      const len2 = sx * sx + sy * sy;
      const t = len2 > 0 ? Math.max(0, Math.min(1, -(ax * sx + ay * sy) / len2)) : 0;
      const cx = ax + t * sx, cy = ay + t * sy;
      const d = Math.hypot(cx, cy);
      if (d >= near) continue;
      near = d;
      anchor = d < 0.03 ? (Math.abs(sx) >= Math.abs(sy) ? "bottom" : "left") : awayFrom(cx, cy);
    }
  for (const o of others) {
    const dx = (o[0] - at[0]) * kx, dy = (o[1] - at[1]) * ky;
    const d = Math.hypot(dx, dy);
    if (d > 0 && d < near) {
      near = d;
      anchor = awayFrom(dx, dy);
    }
  }
  return anchor;
}

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Where a w×h label goes beside a dot at (x, y) for a text anchor, `off` pixels from the dot. */
export function labelBox(x: number, y: number, w: number, h: number, anc: Anchor, off = 14): Box {
  if (anc === "left") return { x: x + off, y: y - h / 2, w, h };
  if (anc === "right") return { x: x - off - w, y: y - h / 2, w, h };
  if (anc === "top") return { x: x - w / 2, y: y + off, w, h };
  return { x: x - w / 2, y: y - off - h, w, h };
}

const overlap = (a: Box, b: Box) =>
  Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));

/**
 * Sides for a few map notes on screen, one after another: each takes the side whose label covers the
 * least of the labels already placed, the other notes' dots, the cards and the space past the map
 * edge; a tie goes to the side it prefers (away from its neighbours, off the selected street).
 */
export function placeLabels(
  notes: { x: number; y: number; w: number; h: number; pref: Anchor }[],
  view: { w: number; h: number },
  blocked: Box[] = [],
): Anchor[] {
  const placed: Box[] = [];
  const dots: Box[] = notes.map((n) => ({ x: n.x - 10, y: n.y - 10, w: 20, h: 20 }));
  return notes.map((n, i) => {
    const order = [n.pref, ...(["left", "right", "bottom", "top"] as Anchor[]).filter((a) => a !== n.pref)];
    let best: Anchor = n.pref;
    let bestScore = Infinity;
    for (const a of order) {
      const b = labelBox(n.x, n.y, n.w, n.h, a);
      const inside = Math.max(0, Math.min(b.x + b.w, view.w) - Math.max(b.x, 0)) * Math.max(0, Math.min(b.y + b.h, view.h) - Math.max(b.y, 0));
      let score = 2 * (b.w * b.h - inside);
      // two labels side by side need a clear gap (10 px), or "−1,8 %" runs straight into the next name
      const roomy = { x: b.x - 10, y: b.y - 6, w: b.w + 20, h: b.h + 12 };
      for (const o of placed) score += 3 * overlap(roomy, o);
      dots.forEach((d, j) => {
        if (j !== i) score += 3 * overlap(b, d);
      });
      for (const c of blocked) score += 2 * overlap(b, c);
      if (score < bestScore - 0.5) {
        bestScore = score;
        best = a;
      }
    }
    placed.push(labelBox(n.x, n.y, n.w, n.h, best));
    return best;
  });
}

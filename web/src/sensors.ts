import type { SensorNow } from "./types";

/** A sensor worth pointing at: a real flow (100+ vehicles in a usual hour) at least a quarter off its usual. */
export const isUnusual = (s: SensorNow): boolean => s.ratio != null && (s.typ ?? 0) >= 100 && Math.abs(s.ratio - 1) >= 0.25;

/** "Pavlovická × Roháče z Dubé, Pila (křižovatka 128)" and "Pavlovická × Roháče z Dubé (Pila)" name one junction. */
export const junctionKey = (name: string): string => name.replace(/\s*\(.*$/, "").replace(/,.*$/, "").trim();

/**
 * One reading per place: a counter that counts each direction apart (CITIQ "A" and "B") stands where
 * the other one does, and two dots on one spot read as one odd ring. The place shows the direction
 * furthest off its usual hour: a detour often loads one direction only, and adding both up would
 * hide it.
 */
export function bySpot(sensors: SensorNow[]): SensorNow[] {
  // one place: within 45 m of the first counter found there (two counters at one junction, or the two
  // sides of a dual carriageway like Lazecká, read as one dot at a city zoom)
  const groups: SensorNow[][] = [];
  for (const s of sensors) {
    const g = groups.find((g) => Math.hypot((g[0].site.lon - s.site.lon) * 72_200, (g[0].site.lat - s.site.lat) * 111_200) < 45);
    if (g) g.push(s);
    else groups.push([s]);
  }
  const off = (s: SensorNow) => (s.ratio != null && (s.typ ?? 0) >= 100 ? Math.abs(s.ratio - 1) : -1);
  return groups.map((g) => {
    if (g.length === 1) return g[0];
    const measured = g.filter((s) => s.v != null);
    if (!measured.length) return g[0];
    // the most telling direction; where none carries real traffic, the busiest
    return measured.reduce((a, b) => (off(b) > off(a) || (off(b) === off(a) && (b.typ ?? 0) > (a.typ ?? 0)) ? b : a));
  });
}

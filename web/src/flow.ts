import type { Road, SensorData, SensorNow, SensorSite } from "./types";

/**
 * Traffic on every street in a given hour of the replay.
 *
 * A street's usual hour is its daily volume (the model's cars per weekday) times the share of the day's
 * traffic that falls into that hour on streets of its kind (the city's counters, pipeline
 * export/sensors.py). The sensors near it then move it by what they measured against their own usual
 * hour: a street 300 m from a junction counting 40 % less than usual carries less too, one 2 km away
 * keeps its usual hour.
 */

export type Group = "major" | "tertiary" | "local";

const MAJOR = new Set([
  "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link",
]);
const TERTIARY = new Set(["tertiary", "tertiary_link"]);
const LOCAL = new Set(["unclassified", "residential", "living_street"]);

/** The profile a street follows through the day; null for a path no car drives on. */
export function groupOf(highway: string): Group | null {
  if (MAJOR.has(highway)) return "major";
  if (TERTIARY.has(highway)) return "tertiary";
  if (LOCAL.has(highway)) return "local";
  return null;
}

/** How far a sensor's measurement reaches, and how much a street keeps its usual hour without one. */
export const REACH_KM = 1.2;
const PRIOR = 1.0; // the weight of "as usual": a sensor 0.85 km away counts as much

const KM_LON = 72.2; // km per degree of longitude at Olomouc
const KM_LAT = 111.2;

export interface Near {
  i: number; // index into the sensor sites
  w: number; // weight, nearer counts more
}

function midOf(path: [number, number][]): [number, number] {
  return path[Math.floor(path.length / 2)];
}

/** For each drivable street, the sensors within reach and their weights (inverse square of distance). */
export function nearSensors(roads: Road[], sites: SensorSite[]): Near[][] {
  return roads.map((r) => {
    if (!groupOf(r.p.h)) return [];
    const [x, y] = midOf(r.path);
    const out: Near[] = [];
    sites.forEach((s, i) => {
      const d = Math.hypot((s.lon - x) * KM_LON, (s.lat - y) * KM_LAT);
      if (d < REACH_KM) out.push({ i, w: 1 / (d + 0.15) ** 2 });
    });
    return out;
  });
}

/** A sensor's hour against its usual one, or null where it did not measure or barely sees traffic. */
export function ratioOf(s: SensorNow): number | null {
  if (s.v == null || s.typ == null || s.typ < 20) return null;
  return Math.min(3, Math.max(0.2, s.v / s.typ));
}

/** Vehicles in the hour on each street (both directions), aligned to roads. */
export function hourFlows(
  roads: Road[],
  near: Near[][],
  profiles: SensorData["profiles"],
  now: SensorNow[],
  weekend: boolean,
  hour: number,
  /** per road: 0 where the day's closures shut it, else the simulated change from the detours (1 = none) */
  closureFactor?: Float32Array | null,
): Float32Array {
  const ratios = now.map(ratioOf);
  const out = new Float32Array(roads.length);
  const kind = weekend ? "we" : "wd";
  const share: Record<Group, number> = {
    major: profiles.major?.[kind]?.[hour] ?? 0,
    tertiary: profiles.tertiary?.[kind]?.[hour] ?? 0,
    local: profiles.local?.[kind]?.[hour] ?? 0,
  };
  for (let k = 0; k < roads.length; k++) {
    const g = groupOf(roads[k].p.h);
    if (!g) continue;
    let num = PRIOR;
    let den = PRIOR;
    for (const n of near[k]) {
      const q = ratios[n.i];
      if (q == null) continue;
      num += n.w * q;
      den += n.w;
    }
    out[k] = roads[k].p.a * share[g] * (num / den);
    // a closed street carries nothing; a detour shows where no sensor measured it (a sensor near the street
    // already counts the real detour)
    const f = closureFactor?.[k];
    if (f != null && Number.isFinite(f) && (f === 0 || den === PRIOR)) out[k] *= f;
  }
  return out;
}

/** The whole city against its usual hour: all measuring sensors together. */
/** One simulated scenario edge, as /api/scenario returns it. */
export type ScenarioEdge = { id: number; base: number; new: number; closed: boolean };

/**
 * Per road, how a day's closures change its traffic (new / usual, at most 4×). Only a closed road goes to
 * zero: an open one keeps at least a trickle, and where a sensor watches it the measurement decides
 * (hourFlows applies the factor only to closed roads and to roads without sensor data).
 */
export function closureFactors(edges: ScenarioEdge[], index: Map<number, number>, n: number): Float32Array {
  const f = new Float32Array(n).fill(1);
  for (const e of edges) {
    const i = index.get(e.id);
    if (i == null) continue;
    f[i] = e.closed ? 0 : e.base > 0 ? Math.min(Math.max(e.new / e.base, 0.05), 4) : 1;
  }
  return f;
}

export function cityRatio(now: SensorNow[]): number | null {
  let v = 0;
  let t = 0;
  for (const s of now) {
    if (ratioOf(s) == null) continue;
    v += s.v!;
    t += s.typ!;
  }
  return t > 0 ? v / t : null;
}

/**
 * The day at a glance: the usual traffic of each hour (all sensors' usual hours added up) and that
 * day's, the usual scaled by what the sensors measuring at that hour counted against their own usual.
 * The set of measuring sensors changes from hour to hour; the ratio does not care.
 */
export function dayCurve(sd: SensorData, day: number): { usual: number[]; day: (number | null)[] } {
  const kind = sd.weekend[day] ? "we" : "wd";
  const usual: number[] = [];
  const dayV: (number | null)[] = [];
  for (let h = 0; h < 24; h++) {
    let u = 0;
    let v = 0;
    let t = 0;
    for (const s of sd.sites) {
      const typ = sd.typ[s.id]?.[kind]?.[h] ?? null;
      if (typ == null) continue;
      u += typ;
      const x = sd.v[s.id]?.[day]?.[h] ?? null;
      if (x != null && typ >= 20) {
        v += x;
        t += typ;
      }
    }
    usual.push(u);
    dayV.push(t > 0 ? (u * v) / t : null);
  }
  return { usual, day: dayV };
}

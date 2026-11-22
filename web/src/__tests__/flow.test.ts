import { describe, expect, it } from "vitest";
import { cityRatio, closureFactors, dayCurve, groupOf, hourFlows, nearSensors, ratioOf } from "../flow";
import type { Road, SensorData, SensorNow, SensorSite } from "../types";

const road = (id: number, h: string, a: number, at: [number, number]): Road => ({
  p: { id, n: null, h, m: h !== "residential", a, c: [2, 2, 2, 2] },
  path: [at, [at[0] + 0.001, at[1]]],
});
const site = (id: string, lon: number, lat: number): SensorSite => ({ id, name: id, src: "loop", lon, lat, edge: null });
const flat = (v: number) => Array.from({ length: 24 }, () => v);
const profiles: SensorData["profiles"] = {
  major: { wd: flat(1 / 24), we: flat(0.5 / 24) },
  tertiary: { wd: flat(1 / 24), we: flat(0.5 / 24) },
  local: { wd: flat(1 / 24), we: flat(0.5 / 24) },
};
const now = (s: SensorSite, v: number | null, typ: number | null): SensorNow => ({ site: s, v, typ, ratio: v != null && typ ? v / typ : null });

describe("street groups", () => {
  it("follows the counters' street kinds and leaves paths out", () => {
    expect(groupOf("primary_link")).toBe("major");
    expect(groupOf("tertiary")).toBe("tertiary");
    expect(groupOf("residential")).toBe("local");
    expect(groupOf("cycleway")).toBeNull();
    expect(groupOf("pedestrian")).toBeNull();
  });
});

describe("hour flows", () => {
  const sites = [site("a", 17.25, 49.6)];
  const roads = [
    road(1, "secondary", 24000, [17.2505, 49.6]), // beside the sensor
    road(2, "secondary", 24000, [17.4, 49.6]), // 11 km away
    road(3, "cycleway", 24000, [17.2505, 49.6]),
  ];
  const near = nearSensors(roads, sites);

  it("finds only the sensors within reach of drivable streets", () => {
    expect(near[0]).toHaveLength(1);
    expect(near[1]).toHaveLength(0);
    expect(near[2]).toHaveLength(0);
  });

  it("is the hour's share of the day where the sensors count as usual", () => {
    const f = hourFlows(roads, near, profiles, [now(sites[0], 400, 400)], false, 8);
    expect(f[0]).toBeCloseTo(1000);
    expect(f[1]).toBeCloseTo(1000);
    expect(f[2]).toBe(0);
  });

  it("follows a nearby sensor that counts less, and leaves a far street alone", () => {
    const f = hourFlows(roads, near, profiles, [now(sites[0], 200, 400)], false, 8);
    expect(f[0]).toBeLessThan(600);
    expect(f[0]).toBeGreaterThan(500);
    expect(f[1]).toBeCloseTo(1000);
  });

  it("gives a closed street no cars and moves only the streets no sensor watches by the detour", () => {
    const f = hourFlows(roads, near, profiles, [now(sites[0], 400, 400)], false, 8, Float32Array.from([0, 1.5, 1]));
    expect(f[0]).toBe(0);
    expect(f[1]).toBeCloseTo(1500);
    const g = hourFlows(roads, near, profiles, [now(sites[0], 400, 400)], false, 8, Float32Array.from([2, 1, 1]));
    expect(g[0]).toBeCloseTo(1000); // the sensor beside it already measured the day
  });

  it("uses the weekend profile on a weekend day or holiday", () => {
    const f = hourFlows(roads, near, profiles, [now(sites[0], null, null)], true, 8);
    expect(f[0]).toBeCloseTo(500);
  });

  it("ignores a sensor that barely sees traffic or did not measure", () => {
    expect(ratioOf(now(sites[0], 30, 10))).toBeNull();
    expect(ratioOf(now(sites[0], null, 400))).toBeNull();
    expect(ratioOf(now(sites[0], 4000, 400))).toBe(3); // capped
  });
});

describe("the city and its day", () => {
  const a = site("a", 17.25, 49.6);
  const b = site("b", 17.26, 49.6);
  it("adds the sensors up before comparing", () => {
    expect(cityRatio([now(a, 300, 200), now(b, 100, 200)])).toBeCloseTo(1);
    expect(cityRatio([now(a, null, 200)])).toBeNull();
  });

  it("scales the usual day by what was measured, hour by hour", () => {
    const sd: SensorData = {
      days: ["2026-11-19"],
      weekend: [false],
      sites: [a, b],
      v: { a: [[...flat(150).slice(0, 12), ...flat(null as unknown as number).slice(12)]], b: [flat(null as unknown as number)] },
      typ: { a: { wd: flat(100), we: flat(50) }, b: { wd: flat(100), we: flat(50) } },
      profiles,
    };
    const c = dayCurve(sd, 0);
    expect(c.usual[8]).toBe(200);
    // sensor a counted half as much again as usual; b did not measure: the city's usual times 1.5
    expect(c.day[8]).toBeCloseTo(300);
    expect(c.day[18]).toBeNull();
  });
});

describe("one reading per place", () => {
  it("shows the direction of one counter that is furthest off usual", async () => {
    const { bySpot } = await import("../sensors");
    const a = site("citiq:1:A", 17.25, 49.6);
    const b = site("citiq:1:B", 17.25, 49.6);
    const c = site("loop:2", 17.26, 49.6);
    // a detour loads one direction: +60 % there would vanish in the sum of both
    const out = bySpot([now(a, 160, 100), now(b, 300, 320), now(c, null, 50)]);
    expect(out).toHaveLength(2);
    expect(out[0].site.id).toBe("citiq:1:A");
    expect(out[0].ratio).toBeCloseTo(1.6);
    expect(out[1].ratio).toBeNull();
  });
});

describe("closureFactors", () => {
  it("darkens only closed roads and keeps open ones at least a trickle", () => {
    const index = new Map([[10, 0], [11, 1], [12, 2], [13, 3]]);
    const f = closureFactors(
      [
        { id: 10, base: 4000, new: 0, closed: true },
        { id: 11, base: 3000, new: 0, closed: false }, // emptied by the closure next to it, still open
        { id: 12, base: 1000, new: 9000, closed: false },
        { id: 99, base: 500, new: 800, closed: false }, // not on the map
      ],
      index,
      5,
    );
    expect(Array.from(f)).toEqual([0, Math.fround(0.05), 4, 1, 1]);
    expect(Array.from(f).filter((x) => x === 0)).toHaveLength(1);
  });
});

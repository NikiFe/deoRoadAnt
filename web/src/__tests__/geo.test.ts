import { describe, expect, it } from "vitest";
import { boundsOf, distKm, fitPadding, mostChanged, pathLength, representative, streetPieces } from "../geo";
import { isUnusual, junctionKey } from "../sensors";
import type { Road } from "../types";

const road = (id: number, a: number, path: [number, number][]): Road => ({ p: { id, n: "X", h: "tertiary", m: true, a, c: [2, 2, 2, 2] }, path });

describe("geometry helpers", () => {
  it("measures distances at Olomouc latitude", () => {
    expect(distKm([17.25, 49.59], [17.25, 49.6])).toBeCloseTo(1.112, 2);
    expect(pathLength([[17.25, 49.59], [17.26, 49.59]])).toBeCloseTo(722, -1);
  });

  it("bounds a set of paths", () => {
    expect(boundsOf([[[17.2, 49.5], [17.3, 49.6]], [[17.1, 49.55]]])).toEqual([17.1, 49.5, 17.3, 49.6]);
    expect(boundsOf([])).toBeNull();
  });

  it("represents a street by its busiest real stretch, not a junction stub", () => {
    const stub = road(1, 6000, [[17.25, 49.59], [17.2501, 49.59]]); // about 7 m
    const real = road(2, 4500, [[17.25, 49.59], [17.252, 49.59]]); // about 144 m
    const quiet = road(3, 900, [[17.25, 49.59], [17.255, 49.59]]);
    expect(representative([stub, real, quiet])?.p.id).toBe(2);
    expect(representative([stub])?.p.id).toBe(1); // nothing longer: take what there is
  });
});

describe("mostChanged", () => {
  const len = (x: { len: number }) => x.len;
  it("skips junction stubs when the street has a real stretch", () => {
    const xs = [
      { id: 1, base: 1600, new: 0, len: 11 },
      { id: 2, base: 5000, new: 4600, len: 150 },
      { id: 3, base: 3000, new: 3100, len: 80 },
    ];
    expect(mostChanged(xs, len)?.id).toBe(2);
  });
  it("falls back to stubs when nothing longer changed", () => {
    expect(mostChanged([{ id: 1, base: 900, new: 0, len: 8 }], len)?.id).toBe(1);
    expect(mostChanged([], len)).toBeUndefined();
  });
});

describe("isUnusual", () => {
  const s = (v: number, typ: number) => ({ site: {} as never, v, typ, ratio: v / typ });
  it("flags real flows a quarter off their usual", () => {
    expect(isUnusual(s(134, 100))).toBe(true);
    expect(isUnusual(s(60, 100))).toBe(true);
    expect(isUnusual(s(110, 100))).toBe(false);
  });
  it("ignores quiet hours, where a few cars make big ratios", () => {
    expect(isUnusual(s(12, 4))).toBe(false);
  });
});

describe("fitPadding", () => {
  it("keeps the padding where the map has room", () => {
    expect(fitPadding({ top: 30, bottom: 70, left: 400, right: 360 }, { clientWidth: 1440, clientHeight: 830 })).toEqual({ top: 30, bottom: 70, left: 400, right: 360 });
  });
  it("shrinks it on a phone with the street sheet up, leaving 30 % for the streets", () => {
    const p = fitPadding({ top: 30, bottom: 520, left: 30, right: 30 }, { clientWidth: 375, clientHeight: 700 });
    expect(p.top + p.bottom).toBeCloseTo(490);
    expect(p.left).toBe(30);
  });
});

describe("junctionKey", () => {
  it("matches the report's junction names to the sensor list", () => {
    expect(junctionKey("Pavlovická × Roháče z Dubé, Pila (křižovatka 128)")).toBe(junctionKey("Pavlovická × Roháče z Dubé (Pila)"));
    expect(junctionKey("Železniční × Chválkovická (křižovatka 129)")).toBe("Železniční × Chválkovická");
  });
});

describe("closure marker", () => {
  it("sits halfway along the longest stretch, not on a vertex", async () => {
    const { midpoint } = await import("../geo");
    // a two-point line: the middle is between its ends
    const two = midpoint([[[17.25, 49.6], [17.26, 49.6]]])!;
    expect(two[0]).toBeCloseTo(17.255, 9);
    expect(two[1]).toBeCloseTo(49.6, 9);
    // the longer of two paths wins; an uneven path is split by length
    const m = midpoint([[[17.2, 49.6], [17.2001, 49.6]], [[17.25, 49.6], [17.27, 49.6], [17.28, 49.6]]])!;
    expect(m[0]).toBeCloseTo(17.265, 6);
    expect(midpoint([])).toBeNull();
  });
});

describe("map note placement", () => {
  it("puts a note away from its neighbour and beside a selected street", async () => {
    const { labelAnchor } = await import("../geo");
    const at: [number, number] = [17.25, 49.6];
    // nothing near: text to the right of the dot
    expect(labelAnchor(at, [], [])).toBe("left");
    // a neighbour 200 m east: the text goes west of the dot
    expect(labelAnchor(at, [[17.2528, 49.6]], [])).toBe("right");
    // a neighbour 200 m north: the text goes below
    expect(labelAnchor(at, [[17.25, 49.6018]], [])).toBe("top");
    // on a street running east to west: the text goes above it, not along it
    expect(labelAnchor(at, [], [[[17.24, 49.6], [17.26, 49.6]]])).toBe("bottom");
    // a selected street 150 m to the east: the text goes west, off the outline
    expect(labelAnchor(at, [], [[[17.252, 49.59], [17.252, 49.61]]])).toBe("right");
    // the nearer of the two wins
    expect(labelAnchor(at, [[17.25, 49.6009]], [[[17.252, 49.59], [17.252, 49.61]]])).toBe("top");
  });
});

describe("placing several map notes", () => {
  it("keeps three stacked notes from printing over each other", async () => {
    const { placeLabels, labelBox } = await import("../geo");
    // three dots on a diagonal 60 px apart, each with a three-line label, on a 375 × 320 map
    const notes = [
      { x: 210, y: 70, w: 110, h: 49, pref: "left" as const },
      { x: 165, y: 135, w: 117, h: 65, pref: "left" as const },
      { x: 135, y: 190, w: 117, h: 65, pref: "left" as const },
    ];
    const sides = placeLabels(notes, { w: 375, h: 320 });
    const boxes = notes.map((n, i) => labelBox(n.x, n.y, n.w, n.h, sides[i]));
    for (let i = 0; i < boxes.length; i++)
      for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i], b = boxes[j];
        const ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
        const oy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
        expect(ox <= 0 || oy <= 0).toBe(true);
      }
  });

  it("keeps the preferred side when nothing is in the way", async () => {
    const { placeLabels } = await import("../geo");
    expect(placeLabels([{ x: 100, y: 100, w: 80, h: 30, pref: "right" }], { w: 400, h: 400 })).toEqual(["right"]);
    // but not past the map edge
    expect(placeLabels([{ x: 30, y: 100, w: 80, h: 30, pref: "right" }], { w: 400, h: 400 })[0]).not.toBe("right");
  });
});

describe("streetPieces", () => {
  // a street of two joined segments, its 300 m second carriageway beside it, and a 50 m lane apart
  const segs = [
    { id: 1, path: [[17.25, 49.59], [17.252, 49.59]] as [number, number][] },
    { id: 2, path: [[17.252, 49.59], [17.254, 49.59]] as [number, number][] },
    { id: 3, path: [[17.25, 49.5903], [17.2541, 49.5903]] as [number, number][] },
    { id: 4, path: [[17.26, 49.5905], [17.2607, 49.5905]] as [number, number][] },
  ];
  it("keeps the run the pointer is on and a long parallel carriageway, not a lone short piece", () => {
    expect(streetPieces(segs, 1).sort()).toEqual([1, 2, 3]);
  });
  it("keeps a short piece when it is the one picked", () => {
    expect(streetPieces(segs, 4).sort()).toEqual([1, 2, 3, 4]);
  });
});


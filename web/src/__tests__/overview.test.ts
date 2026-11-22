import { describe, expect, it } from "vitest";
import { buildOverview } from "../overview";
import type { CityFacts, EdgeFacts } from "../types";

const city: CityFacts = { lamps_per_100m: 9.7, green_share_50m: 18.2, model_mae: { pohoda: 13.1, bezpeci_noc: 9.8 } };

function edge(partial: Partial<EdgeFacts> = {}): EdgeFacts {
  return {
    id: 1,
    name: "Dobrovského",
    ref: "448",
    highway: "secondary",
    administrator: "SSOK (Olomoucký kraj)",
    lanes: 2,
    maxspeed: 50,
    length_m: 120,
    traffic: { aadt_model: 17703, census_aadt: 11695, census_heavy: 400, census_section: "7-1234", heavy_share: 3.5 },
    scores: { pohoda: 45, bezpeci_den: 75, bezpeci_noc: 71, teplo: 66, klid: 63 },
    evidence: { pleasant: 1, unpleasant: 6, unsafe: 9, fear_night: 14, fear_day: 4, heat_unpleasant: 0, traffic_nuisance: 0 },
    context: { lamps_per_100m: 3.6, green_share_50m: 43, accidents_25m: 6, pt_departures_150m: 0, residents_150m: 68, trees_per_100m: 0 },
    factors: {
      pohoda: [
        { feature: "green_share_50m", label: "Zeleň do 50 m", unit: "%", value: 0.43, points: 2.1 },
        { feature: "log_aadt", label: "Intenzita automobilové dopravy", unit: "voz./den", value: Math.log1p(17703), points: -2.7 },
        { feature: "acc_25m", label: "Dopravní nehody", unit: "", value: 6, points: -2.2 },
      ],
    },
    ...partial,
  };
}

const text = (segs: ReturnType<typeof buildOverview> extends infer O ? (O extends { segs: infer S } ? S : never) : never) =>
  segs.map((s) => (typeof s === "string" ? s : `[${s.num}]`)).join("");

describe("street overview without the language model", () => {
  it("asks the question with the score and explains with checked numbers", () => {
    const o = buildOverview(edge(), city, "pohoda")!;
    expect(o.question).toBe("Proč má pohodu jen 45?");
    const t = text(o.segs);
    expect(t).toContain("Podle modelu jí pomáhá");
    expect(t).toContain("[18 000 aut za pracovní den]");
    expect(t).toContain("[6 nehod]");
    expect(t).toContain("Po setmění sem lidé dali [14 značek]");
  });

  it("cites one source per number, starting with the model's error", () => {
    const o = buildOverview(edge(), city, "pohoda")!;
    expect(o.sources[0]).toContain("plete průměrně o 13 bodů");
    const refs = o.segs.filter((s) => typeof s !== "string" && s.src).length;
    expect(refs).toBe(o.sources.length - 1);
  });

  it("never uses dashes in the text", () => {
    const t = text(buildOverview(edge(), city, "pohoda")!.segs);
    expect(t).not.toMatch(/[\u2013\u2014]/);
  });

  it("returns nothing when the score is missing", () => {
    expect(buildOverview(edge({ scores: {} }), city, "pohoda")).toBeNull();
  });

  it("never offers a trait of the area as the reason", () => {
    // the share of seniors, an area's surface temperature and a far brownfield are left out of the text
    const proxies = edge({
      factors: {
        pohoda: [
          { feature: "share_65plus_150m", label: "Podíl seniorů", unit: "%", value: 0.21, points: 1.4 },
          { feature: "zone_surface_temp", label: "Teplota povrchu", unit: "°C", value: 30, points: -3 },
          { feature: "dist_brownfield_m", label: "Brownfield", unit: "m", value: 977, points: -2 },
          { feature: "log_aadt", label: "Provoz", unit: "", value: Math.log1p(17703), points: -2.7 },
        ],
      },
    });
    const t = text(buildOverview(proxies, city, "pohoda")!.segs);
    expect(t).not.toContain("senior");
    expect(t).not.toContain("teplota");
    expect(t).not.toContain("brownfield");
    expect(t).toContain("[18\u00a0000 aut za pracovní den]");
  });

  it("makes the verb agree with a plural reason", () => {
    const helps = (fs: { feature: string; label: string; unit: string; value: number; points: number }[]) =>
      text(buildOverview(edge({ factors: { pohoda: fs } }), city, "pohoda")!.segs);
    const crowns = { feature: "canopy_15m", label: "Koruny", unit: "%", value: 0.33, points: 2.4 };
    const green = { feature: "green_share_50m", label: "Zeleň", unit: "%", value: 0.43, points: 2.1 };
    expect(helps([crowns])).toContain("Podle modelu jí pomáhají koruny stromů");
    expect(helps([green])).toContain("Podle modelu jí pomáhá zeleň");
    // two reasons joined by "a" take the plural too
    expect(helps([green, { ...crowns, points: 1.9 }])).toContain("pomáhají");
  });

  it("never prints an empty number", () => {
    const missing = edge({ factors: { teplo: [{ feature: "zone_tree_cover", label: "Stromy", unit: "%", value: null, points: -2 }] } });
    const o = buildOverview(missing, city, "teplo");
    expect(o === null || !o.segs.some((s) => typeof s !== "string" && !s.num.trim())).toBe(true);
  });

  it("leads with what people wrote near the street", () => {
    const station = edge({
      reasons: { all: { n: 40, top: [["lide_bez_domova", 26], ["alkohol_drogy", 8], ["jine", 5]] }, night: { n: 12, top: [["lide_bez_domova", 7], ["osvetleni", 5], ["skryta_mista", 3]] } },
    });
    const t = text(buildOverview(station, city, "pohoda")!.segs);
    expect(t.startsWith("V pocitových mapách tu lidé nejčastěji uvádějí lidi bez domova [26×] a alkohol a drogy [8×].")).toBe(true);
    // the plain mark count would only repeat it
    expect(t).not.toContain("Po setmění sem lidé dali");
    const night = text(buildOverview(station, city, "bezpeci_noc")!.segs);
    expect(night).toContain("Jako důvod strachu po setmění tu lidé v pocitových mapách nejčastěji uvádějí lidi bez domova [7×] a tmu a slabé osvětlení [5×].");
    // three mentions are too few to call "most often"
    expect(night).not.toContain("skrytá místa");
  });

  it("tells calm from traffic by the street's own noise", () => {
    const busy = edge({ traffic: { aadt_model: 16000, aadt_section: 32000, dual: true, census_aadt: null, census_heavy: null, census_section: null, heavy_share: 6, noise_db: 66 }, scores: { klid: 31 } });
    const o = buildOverview(busy, city, "klid")!;
    const t = text(o.segs);
    expect(t).toContain("Hluk silnice tu podle výpočtu dosahuje ve 25 m kolem [66 dB]: v jednom směru tu jezdí [16\u00a0000 aut] za pracovní den, z toho [6 %] nákladních, a povolená rychlost je [50 km/h].");
    expect(o.sources[0]).toContain("RLS-90");
  });

  it("drops the word 'jen' for good scores", () => {
    expect(buildOverview(edge({ scores: { pohoda: 82 } }), city, "pohoda")!.question).toBe("Proč má pohodu 82?");
  });
});

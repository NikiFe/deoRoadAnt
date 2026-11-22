import { describe, expect, it } from "vitest";
import { clock, dateShort, dayLabel, draftKey, fmt0, fmt1, fmtEstimate, fold, highwayCs, plural, points, signed, cz, estimateNum } from "../format";

const NB = " ";

describe("Czech number formatting", () => {
  it("groups thousands and uses a decimal comma", () => {
    expect(fmt0(12345)).toBe(`12${NB}345`);
    expect(fmt1(3.64)).toBe("3,6");
    expect(fmt1(10)).toBe("10");
  });
  it("rounds model estimates to two significant digits", () => {
    expect(fmtEstimate(12237)).toBe(`12${NB}000`);
    expect(fmtEstimate(18885)).toBe(`19${NB}000`);
    expect(fmtEstimate(87)).toBe("87");
  });
  it("picks Czech plural forms", () => {
    expect(plural(1, "nehoda", "nehody", "nehod")).toBe("nehoda");
    expect(plural(3, "nehoda", "nehody", "nehod")).toBe("nehody");
    expect(plural(12, "nehoda", "nehody", "nehod")).toBe("nehod");
    expect(plural(3.6, "lampa", "lampy", "lamp")).toBe("lampy");
    expect(points(2)).toBe("2 body");
    expect(points(-1.24)).toBe("1,2 bodu");
  });
});

describe("text helpers", () => {
  it("folds diacritics for matching", () => {
    expect(fold("Pražská Žižkovo")).toBe("prazska zizkovo");
  });
  it("formats dates and the clock", () => {
    expect(dateShort("2026-11-30")).toBe("30.\u00a011.");
    expect(dateShort(null)).toBe("");
    expect(clock(new Date(2026, 10, 21, 8, 5))).toBe("so 21. 11. 2026, 8:05");
  });
  it("names road classes in Czech", () => {
    expect(highwayCs("primary")).toBe("silnice I. třídy");
    expect(highwayCs("primary_link")).toBe("silnice I. třídy, nájezd");
  });
});

describe("scenario and replay helpers", () => {
  it("labels replay days in Czech", () => {
    expect(dayLabel("2026-11-19")).toBe("čt 19.\u00a011.");
  });
  it("tells drafts apart by kind, street and dates", () => {
    const a = { kind: "uzavirka", name: "Pražská", from: "2026-11-22", to: "2026-12-22" };
    expect(draftKey(a)).toBe(draftKey({ ...a }));
    expect(draftKey(a)).not.toBe(draftKey({ ...a, kind: "pruh" }));
    expect(draftKey({ name: "Pražská", from: "x", to: "y" })).toBe("uzavirka|Pražská|x|y");
  });
});

describe("signed", () => {
  it("uses a real minus sign and keeps zero bare", () => {
    expect(signed(3)).toBe("+3");
    expect(signed(-1.2, fmt1)).toBe("−1,2");
    expect(signed(0)).toBe("0");
  });
});

describe("cz", () => {
  it("keeps short words, dates and units with their neighbours", () => {
    expect(cz("zlepšení v horku")).toBe("zlepšení v horku");
    expect(cz("v průměru o 1 min")).toBe("v průměru o 1 min");
    expect(cz("od 22. 11. 2026 do 30. 11.")).toBe("od 22. 11. 2026 do 30. 11.");
    expect(cz("na 30 křižovatkách")).toBe("na 30 křižovatkách");
    expect(cz("Svatoplukova a Na trati")).toBe("Svatoplukova a Na trati");
  });
});

describe("estimateNum", () => {
  it("rounds to two significant digits so start + change = end on screen", () => {
    expect(estimateNum(6512)).toBe(6500);
    expect(estimateNum(7891)).toBe(7900);
    expect(estimateNum(6512) + estimateNum(7891)).toBe(14400);
    expect(estimateNum(87.4)).toBe(87);
  });
});

describe("road numbers", () => {
  it("writes the class the way Czech road signs do", async () => {
    const { roadRef } = await import("../format");
    expect(roadRef("35")).toBe("silnice I/35");
    expect(roadRef("635")).toBe("silnice II/635");
    expect(roadRef("4434")).toBe("silnice III/4434");
    expect(roadRef("635;E442")).toBe("silnice II/635");
    expect(roadRef("D35")).toBe("dálnice D35");
    expect(roadRef(null)).toBeNull();
    expect(roadRef("")).toBeNull();
  });
});

describe("junction names", () => {
  it("never break around the ×", async () => {
    const { cz } = await import("../format");
    expect(cz("Na křižovatce Železniční × Chválkovická ubylo")).toContain("Železniční\u00a0×\u00a0Chválkovická");
  });
});

describe("highwayCs", () => {
  it("reads the class from the road number where there is one", () => {
    expect(highwayCs("secondary", "46")).toBe("silnice I. třídy");
    expect(highwayCs("secondary", "435")).toBe("silnice II. třídy");
    expect(highwayCs("tertiary", "4436")).toBe("silnice III. třídy");
    expect(highwayCs("motorway_link", "D35")).toBe("dálnice, nájezd");
  });
  it("falls back to the street's own kind", () => {
    expect(highwayCs("tertiary", null)).toBe("sběrná ulice");
    expect(highwayCs("residential")).toBe("obytná ulice");
  });
});


describe("askedOf", () => {
  it("says which number the question explains once the scores moved", async () => {
    const { askedOf } = await import("../components/StreetPanel");
    expect(askedOf("Proč má klid od dopravy jen 52?", "bez scénáře")).toBe("Proč má klid od dopravy bez scénáře jen 52?");
    expect(askedOf("Proč má pohodu 82?", "bez úprav")).toBe("Proč má pohodu bez úprav 82?");
    expect(askedOf("Proč má pohodu jen 42?", null)).toBe("Proč má pohodu jen 42?");
  });
});

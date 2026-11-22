import { describe, expect, it } from "vitest";
import { profileSegs, profileSources } from "../components/StreetPanel";

const nb = (s: string) => s.replace(/ /g, " ");

describe("a street profile's figures", () => {
  const sum = { text: "Jen 1 000 aut na nejrušnějším úseku, hluk 50 dB", nums: { "1 000": "traffic", "50": "noise" } };
  const lamps = { text: "Jen 6,3 lampy na 100 m, ve městě 9,8", nums: { "6,3": "lamps", "9,8": "lamps" } };
  const green = { text: "V okolí 50 m chybí zeleň, ve městě je jí 18,2 %", nums: { "18,2": "green" } };
  const years = { text: "Žádné nehody v letech 2023 až 2026", nums: { "2023": "accidents", "2026": "accidents" } };

  it("numbers the sources in the order the figures appear", () => {
    expect(profileSources([sum, lamps, green])).toEqual(["traffic", "noise", "lamps", "green"]);
  });

  it("turns each figure with its unit into a checked pill and leaves a reach or a year as text", () => {
    const order = profileSources([sum, lamps, green, years]);
    expect(profileSegs(sum, order)).toEqual(["Jen ", { num: nb("1 000 aut"), src: 1 }, " na nejrušnějším úseku, hluk ", { num: nb("50 dB"), src: 2 }]);
    expect(profileSegs(lamps, order)).toEqual(["Jen ", { num: nb("6,3 lampy"), src: 3 }, " na 100 m, ve městě ", { num: "9,8", src: 3 }]);
    expect(profileSegs(green, order)).toEqual(["V okolí 50 m chybí zeleň, ve městě je jí ", { num: nb("18,2 %"), src: 4 }]);
    expect(profileSegs(years, order)).toEqual(["Žádné nehody v letech 2023 až 2026"]);
  });

  it("shows no pill for a figure with no known source", () => {
    expect(profileSegs({ text: "Hluk 50 dB" }, [])).toEqual(["Hluk 50 dB"]);
  });
});

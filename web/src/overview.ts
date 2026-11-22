/**
 * Quick overview for the street panel, built from the street's fact packet.
 * Until the language model service runs, this template is the fallback text; every number in it comes
 * from the packet, so each one is shown as checked and gets a footnote with its source.
 */
import { fmt0, fmt1, fmtEstimate, plural, points } from "./format";
import type { CityFacts, EdgeFacts, Factor, ScoreKey, Seg } from "./types";
import { SCORES } from "./types";

export interface Overview {
  question: string;
  segs: Seg[];
  sources: string[];
}

const SOURCE: Record<string, string> = {
  green_share_50m: "OpenStreetMap",
  trees_per_100m: "OpenStreetMap",
  canopy_road: "mapa výšky korun stromů (Meta a WRI)",
  canopy_15m: "mapa výšky korun stromů (Meta a WRI)",
  canopy_50m: "mapa výšky korun stromů (Meta a WRI)",
  trees_aerial_per_100m: "letecký snímek ČÚZK",
  crown_15m: "letecký snímek ČÚZK",
  green_aerial_50m: "letecký snímek ČÚZK",
  maxspeed_kmh: "OpenStreetMap",
  lanes: "OpenStreetMap",
  lamps_per_100m: "veřejné osvětlení města",
  acc_25m: "nehody Policie ČR 2023 až 2026, do 25 m",
  acc_pedestrian_25m: "nehody Policie ČR 2023 až 2026, do 25 m",
  log_aadt: "model dopravy (sčítání ŘSD, smyčky, CITIQ)",
  heavy_share: "sčítání dopravy ŘSD 2025",
  zone_day_pop_density: "mikrozóny města",
  zone_night_pop_density: "mikrozóny města",
  zone_tree_cover: "mikrozóny města",
  zone_surface_temp: "mikrozóny města",
  log_residents: "obyvatelé podle adres, město 2024",
  share_65plus_150m: "obyvatelé podle adres, město 2024",
  share_0_14_150m: "obyvatelé podle adres, město 2024",
  dist_brownfield_m: "databáze brownfieldů",
  pt_departures_150m: "jízdní řády DPMO",
  poi_150m: "body zájmu města",
  land_price_czk_m2: "cenová mapa pozemků",
  sidewalk_mean_state: "pasport chodníků",
  sidewalk_m2_per_m: "pasport chodníků",
  buildings_30m: "budovy města",
  built_share_30m: "budovy města",
  floors_mean_30m: "budovy města",
  parking_per_100m: "parkovací stání města",
};

// What can honestly be offered as a reason for each score. The model also leans on traits that only tell
// the kind of place (who lives there, an area's averages, a position in the network, a brownfield a
// kilometre away); those shape its numbers but are never given as the reason a street feels the way it does.
const TRAFFIC = ["log_aadt", "heavy_share", "maxspeed_kmh", "lanes", "road_rank", "calming_on", "signals_on", "crossings_on"];
const BUILT = ["buildings_30m", "built_share_30m", "floors_mean_30m"];
const GREEN = ["green_share_50m", "trees_per_100m", "canopy_road", "canopy_15m", "canopy_50m", "trees_aerial_per_100m", "crown_15m", "green_aerial_50m"];
const WALK = ["sidewalk_mean_state", "sidewalk_m2_per_m", "is_pedestrian_street", "lamps_per_100m"];
const SAFETY = ["acc_25m", "acc_pedestrian_25m", "dist_brownfield_m"];
// (departures and shop counts mostly stand for a hub such as the station, so they are not offered as causes)
const ACTIVITY = ["parking_per_100m"];
const PLAUSIBLE: Record<ScoreKey, Set<string>> = {
  pohoda: new Set([...TRAFFIC, ...BUILT, ...GREEN, ...WALK, ...SAFETY, ...ACTIVITY]),
  bezpeci_den: new Set([...TRAFFIC, ...WALK, ...SAFETY, ...ACTIVITY, "built_share_30m", "buildings_30m"]),
  bezpeci_noc: new Set([...TRAFFIC, ...WALK, ...SAFETY, ...ACTIVITY, "built_share_30m", "buildings_30m"]),
  teplo: new Set([...GREEN, ...BUILT, "zone_surface_temp", "zone_tree_cover", "sidewalk_m2_per_m"]),
  klid: new Set([...TRAFFIC, ...BUILT, ...GREEN, "is_pedestrian_street"]),
};

/** A factor the text may name for this score: a plausible cause, near enough to matter. What people wrote
 * (the model's rs_ inputs) is told first, in their own sentence, so it is not repeated among the factors. */
export function plausible(f: Factor, key: ScoreKey): boolean {
  if (!PLAUSIBLE[key]?.has(f.feature)) return false;
  if (f.feature === "dist_brownfield_m" && (f.value ?? Infinity) > 400) return false;
  return true;
}

const FRACTION = new Set([
  "green_share_50m", "built_share_30m", "share_65plus_150m", "share_0_14_150m", "heavy_share",
  "canopy_road", "canopy_15m", "canopy_50m", "crown_15m", "green_aerial_50m",
]);

interface Phrase {
  segs: (string | { num: string })[];
  value?: string; // for the footnote
  /** a plural subject ("koruny stromů", "3 nehody"): the verb before it agrees ("pomáhají") */
  plural?: boolean;
}

/** Czech counts 2 to 4 take a plural verb ("3 nehody stahují"); 1 and 5 or more a singular one. */
const few = (v: number) => Number.isInteger(v) && v >= 2 && v <= 4;

/** Nominative phrase for one factor, so it reads after both "Pomáhá jí" and "Stahuje ji". */
function phrase(f: Factor): Phrase | null {
  const v = f.value;
  // a phrase built around a number has nothing to say without one (no empty pill)
  if (v == null && !["road_rank", "log_btw_walk", "log_btw_bike", "intersections_at_ends"].includes(f.feature)) return null;
  const pct = v == null ? "" : `${fmt0(FRACTION.has(f.feature) ? v * 100 : v)} %`;
  switch (f.feature) {
    case "green_share_50m":
      return { segs: ["zeleň v okolí", { num: pct }], value: pct };
    case "green_aerial_50m":
      return { segs: ["zeleň v okolí", { num: pct }], value: pct };
    case "canopy_road":
      return { segs: ["koruny stromů nad ulicí,", { num: pct }], value: pct, plural: true };
    case "canopy_15m":
    case "crown_15m":
      return { segs: ["koruny stromů do 15 m,", { num: pct }], value: pct, plural: true };
    case "canopy_50m":
      return { segs: ["koruny stromů v okolí,", { num: pct }], value: pct, plural: true };
    case "trees_aerial_per_100m":
      return v == null ? null : { segs: [{ num: `${fmt1(v)} ${plural(v, "strom", "stromy", "stromů", "stromu")} na 100 m` }, "podél ulice"], plural: few(v) };
    case "zone_tree_cover":
      return { segs: ["stromy, které pokrývají", { num: pct }, "čtvrti"], value: pct, plural: true };
    case "trees_per_100m":
      return v == null ? null : { segs: [{ num: `${fmt1(v)} ${plural(v, "strom", "stromy", "stromů", "stromu")} na 100 m` }, "podél ulice"], plural: few(v) };
    case "lamps_per_100m":
      return v == null ? null : { segs: ["osvětlení,", { num: `${fmt1(v)} ${plural(v, "lampa", "lampy", "lamp")} na 100 m` }] };
    case "acc_25m":
      return v == null ? null : { segs: [{ num: `${fmt0(v)} ${plural(v, "nehoda", "nehody", "nehod")}` }, "přímo u ulice"], plural: few(v) };
    case "acc_pedestrian_25m":
      return v == null ? null : { segs: [{ num: `${fmt0(v)} ${plural(v, "nehoda", "nehody", "nehod")} s chodci` }], plural: few(v) };
    case "log_aadt": {
      if (v == null) return null;
      const n = fmtEstimate(Math.expm1(v));
      return { segs: ["provoz,", { num: `${n} aut za pracovní den` }] };
    }
    case "heavy_share":
      return { segs: ["podíl nákladních aut", { num: pct }], value: pct };
    case "maxspeed_kmh":
      return v == null ? null : { segs: ["povolená rychlost", { num: `${fmt0(v)} km/h` }], value: `${fmt0(v)} km/h` };
    case "log_residents": {
      if (v == null) return null;
      const n = fmt0(Math.round(Math.expm1(v)));
      return { segs: [{ num: `${n} obyvatel` }, "do 150 m"] };
    }
    case "zone_day_pop_density":
      return v == null ? null : { segs: ["denní hustota lidí ve čtvrti,", { num: `${fmtEstimate(v)} na km²` }], value: `${fmtEstimate(v)} na km²` };
    case "zone_night_pop_density":
      return v == null ? null : { segs: ["noční hustota lidí ve čtvrti,", { num: `${fmtEstimate(v)} na km²` }], value: `${fmtEstimate(v)} na km²` };
    case "zone_surface_temp":
      return v == null ? null : { segs: ["letní povrchová teplota čtvrti", { num: `${fmt0(v)} °C` }], value: `${fmt0(v)} °C` };
    case "dist_brownfield_m":
      return v == null ? null : { segs: ["brownfield", { num: `${fmt0(v)} m` }, "od ulice"], value: `${fmt0(v)} m` };
    case "pt_departures_150m":
      if (v == null) return null;
      if (v === 0) return { segs: ["to, že do 150 m nejezdí MHD"] };
      return { segs: [{ num: `${fmt0(v)} odjezdů MHD` }, "denně poblíž"] };
    case "poi_150m":
      return v == null ? null : { segs: [{ num: `${fmt0(v)} obchodů a služeb` }, "v okolí"] };
    case "land_price_czk_m2":
      return v == null ? null : { segs: ["cena pozemků", { num: `${fmtEstimate(v)} Kč/m²` }], value: `${fmtEstimate(v)} Kč/m²` };
    case "sidewalk_mean_state":
      return v == null ? null : { segs: ["stav chodníků,", { num: `${fmt1(v)} ze 3` }], value: `${fmt1(v)} ze 3` };
    case "buildings_30m":
      return v == null ? null : { segs: ["zástavba do 30 m,", { num: `${fmt0(v)} ${plural(v, "budova", "budovy", "budov")}` }] };
    case "built_share_30m":
      return { segs: ["zastavěnost do 30 m", { num: pct }], value: pct };
    case "floors_mean_30m":
      return v == null ? null : { segs: ["výška domů,", { num: `${fmt1(v)} ${plural(v, "podlaží", "podlaží", "podlaží")}` }] };
    case "parking_per_100m":
      return v == null ? null : { segs: ["parkování,", { num: `${fmt1(v)} stání na 100 m` }] };
    case "sidewalk_m2_per_m":
      return v == null ? null : { segs: ["chodníky,", { num: `${fmt1(v)} m² na metr ulice` }], plural: true };
    case "share_65plus_150m":
      return { segs: ["podíl seniorů v okolí", { num: pct }], value: pct };
    case "share_0_14_150m":
      return { segs: ["podíl dětí v okolí", { num: pct }], value: pct };
    case "lanes":
      return v == null ? null : { segs: [{ num: `${fmt0(v)} ${plural(v, "pruh", "pruhy", "pruhů")}` }], plural: few(v) };
    case "road_rank":
      return { segs: ["typ silnice"] };
    case "log_btw_walk":
      return { segs: ["poloha v síti pěších cest"] };
    case "log_btw_bike":
      return { segs: ["poloha v síti cyklotras"] };
    case "intersections_at_ends":
      return { segs: ["křižovatky na koncích úseku"], plural: true };
    default: {
      const label = f.label.charAt(0).toLowerCase() + f.label.slice(1);
      if (v == null || !f.unit) return { segs: [label] };
      const val = `${f.unit === "%" ? fmt0(v) : fmt1(v)} ${f.unit}`;
      return { segs: [label, { num: val }], value: val };
    }
  }
}

/** Each reason as the object of "uvádějí" (Czech street words do not decline by rule, so by hand). */
export const REASON_ACC: Record<string, string> = {
  lide_bez_domova: "lidi bez domova",
  alkohol_drogy: "alkohol a drogy",
  obtezovani: "obtěžování a nepříjemné skupiny lidí",
  kradeze_napadeni: "krádeže a napadení",
  osvetleni: "tmu a slabé osvětlení",
  skryta_mista: "podchody a skrytá místa",
  automobilova_doprava: "provoz a chování řidičů",
  prechody_krizovatky: "přechody a křižovatky",
  chodniky_povrchy: "stav chodníků",
  cyklo_infrastruktura: "chybějící cyklostezky",
  cistota_udrzba: "nepořádek a zanedbanost",
  zelen_stin: "nedostatek zeleně a stínu",
  voda_ochlazeni: "nedostatek vody a ochlazení",
  vitr_chlad: "vítr a chlad",
  mhd_zastavky: "MHD a zastávky",
};
const TRAFFIC_REASONS = new Set(["automobilova_doprava", "prechody_krizovatky"]);
const REASON_SRC = "zmínky v pocitových mapách města do 100 m, důvody roztřídil jazykový model";

/** People's own reasons for this score near the street: the sentence's lead and the reasons it names. */
function reasonsFor(e: EdgeFacts, key: ScoreKey): { lead: string; top: [string, number][] } | null {
  const r = e.reasons;
  if (!r) return null;
  const pick = (scope: "all" | "day" | "night" | "heat", lead: string, only?: Set<string>) => {
    // "most often" needs a few mentions behind it: two or three people are an anecdote
    const top = (r[scope]?.top ?? []).filter(([c, n]) => n >= 5 && REASON_ACC[c] && (!only || only.has(c))).slice(0, 2);
    return top.length ? { lead, top } : null;
  };
  const all = "V pocitových mapách tu lidé nejčastěji uvádějí ";
  if (key === "bezpeci_noc") return pick("night", "Jako důvod strachu po setmění tu lidé v pocitových mapách nejčastěji uvádějí ") ?? pick("all", all);
  if (key === "bezpeci_den") return pick("day", "Jako důvod strachu ve dne tu lidé v pocitových mapách nejčastěji uvádějí ") ?? pick("all", all);
  if (key === "teplo") return pick("heat", "Jako důvod horka tu lidé v pocitových mapách nejčastěji uvádějí ");
  // both traffic reasons read the same in the nominative ("vadí provoz…", "vadí přechody…")
  if (key === "klid") return pick("all", "Na dopravě tu lidem v pocitových mapách nejvíc vadí ", TRAFFIC_REASONS);
  return pick("all", all);
}

export function buildOverview(e: EdgeFacts, city: CityFacts, scoreKey: ScoreKey): Overview | null {
  const score = e.scores[scoreKey];
  if (score == null) return null;
  const meta = SCORES.find((s) => s.key === scoreKey)!;
  const sources: string[] = [];
  const cite = (text: string) => sources.push(text);
  const mae = city.model_mae?.[scoreKey];
  const noise = scoreKey === "klid" ? e.traffic.noise_db : null;
  cite(
    `${meta.label.charAt(0).toUpperCase() + meta.label.slice(1)} ${score}: ` +
      (noise != null
        ? "odhad hluku silnice podle metodiky RLS-90 z provozu, podílu nákladních aut a povolené rychlosti; 45 dB a méně je plný klid, 75 dB a více žádný, pocitová mapa z roku 2015 skóre mění nejvýš o 10 bodů"
        : "model vnímání" + (mae != null ? `, na čtvrtích, které při učení neviděl, se plete průměrně o ${fmt0(mae)} bodů` : "")) +
      // a factor such as the share of seniors is a pattern in people's marks, not a proven cause
      `. Co skóre pomáhá a co ho stahuje, se model naučil z toho, jak lidé v pocitových mapách hodnotí podobná místa; jde o souvislost, ne nutně o příčinu`,
  );

  const segs: Seg[] = [];
  const say = (parts: (string | { num: string })[], footnote?: string) => {
    for (const p of parts) {
      if (typeof p === "string") segs.push(p);
      else {
        segs.push({ num: p.num, src: footnote ? sources.length + 1 : undefined });
        if (footnote) cite(footnote);
        footnote = undefined; // one footnote per phrase
      }
    }
  };
  const mentioned = new Set<string>();
  const note = (f: Factor, ph: Phrase) => {
    const pill = ph.segs.find((x): x is { num: string } => typeof x !== "string")?.num ?? "";
    const what = /\p{L}{3,}/u.test(pill) ? pill : `${f.label} ${ph.value ?? pill}`;
    return `${what}: ${SOURCE[f.feature] ?? "data města"}, ${(f.points ?? 0) >= 0 ? "přidává" : "ubírá"} ${points(f.points ?? 0)}`;
  };

  const factors = (e.factors[scoreKey] ?? []).filter((f) => f.points != null && Math.abs(f.points) >= 0.3 && plausible(f, scoreKey));
  const ups = factors.filter((f) => f.points! > 0).slice(0, 2);
  const downs = factors.filter((f) => f.points! < 0).slice(0, 2);

  const clause = (fs: Factor[], lead: (plural: boolean) => string, joiner: string) => {
    // a "to, že…" clause reads best at the end of the list
    const phs = fs
      .map((f) => [f, phrase(f)] as const)
      .filter((x): x is readonly [Factor, Phrase] => x[1] != null)
      .sort((a, b) => Number(String(a[1].segs[0]).startsWith("to, že")) - Number(String(b[1].segs[0]).startsWith("to, že")));
    if (!phs.length) return;
    // "A a B pomáhají" (two subjects joined), "A, potom B" agrees with A alone
    segs.push(lead(joiner === " a " ? phs.length > 1 || !!phs[0][1].plural : !!phs[0][1].plural));
    phs.forEach(([f, ph], i) => {
      if (i > 0) segs.push(String(ph.segs[0]).startsWith("to, že") && joiner === " a " ? ", a " : joiner);
      say(ph.segs, ph.segs.some((x) => typeof x !== "string") ? note(f, ph) : undefined);
      mentioned.add(f.feature);
    });
    segs.push(". ");
  };
  // "podle modelu": these are what the perception model weighs, patterns in people's marks
  // what people wrote comes first: the most direct evidence of why the street feels as it does
  const told = reasonsFor(e, scoreKey);
  if (told) {
    segs.push(told.lead);
    told.top.forEach(([c, n], i) => {
      if (i > 0) segs.push(" a ");
      say([REASON_ACC[c], { num: `${n}×` }], `${n}× ${REASON_ACC[c]}: ${REASON_SRC}`);
    });
    segs.push(". ");
  }
  // calm from traffic is the street's own noise: say how loud, and from what
  if (noise != null) {
    const cars = e.traffic.aadt_model;
    segs.push("Hluk silnice tu podle výpočtu dosahuje ve 25 m kolem ");
    say([{ num: `${fmt0(noise)} dB` }], `${fmt0(noise)} dB ve dne ve 25 m: metodika RLS-90 z provozu, nákladních aut a rychlosti`);
    if (cars != null) {
      // a dual road's segment carries one direction: say so, a reader would double it otherwise
      segs.push(e.traffic.dual ? ": v jednom směru tu jezdí " : ": jezdí tu ");
      say([{ num: `${fmtEstimate(cars)} aut` }], `${fmtEstimate(cars)} aut za pracovní den${e.traffic.dual ? " v jednom směru" : ""}: model dopravy`);
      segs.push(" za pracovní den");
      if (e.traffic.heavy_share != null && e.traffic.heavy_share >= 1) {
        segs.push(", z toho ");
        say([{ num: `${fmt1(e.traffic.heavy_share)} %` }], `${fmt1(e.traffic.heavy_share)} % nákladních: sčítání dopravy ŘSD 2025 a model dopravy`);
        segs.push(" nákladních");
      }
      if (e.maxspeed != null) {
        segs.push(", a povolená rychlost je ");
        say([{ num: `${fmt0(e.maxspeed)} km/h` }], `povolená rychlost ${fmt0(e.maxspeed)} km/h: OpenStreetMap`);
      }
    }
    segs.push(". ");
  }
  clause(ups, (pl) => `Podle modelu jí ${pl ? "pomáhají" : "pomáhá"} `, " a ");
  clause(downs, (pl) => `${ups.length ? "Nejvíc ji" : "Podle modelu ji nejvíc"} ${pl ? "stahují" : "stahuje"} `, ", potom ");

  // how many marks people left, when there is no reason to tell (the reasons sentence above says it better)
  const ev = e.evidence;
  const marks = (n: number) => `${fmt0(n)} ${plural(n, "značku", "značky", "značek")}`;
  if (told) {
    // told above
  } else if ((scoreKey === "bezpeci_noc" || scoreKey === "pohoda") && ev.fear_night > 0) {
    segs.push("Po setmění sem lidé dali ");
    say([{ num: marks(ev.fear_night) }], `${marks(ev.fear_night)} strachu po setmění do 50 m: pocitové mapy Olomouce`);
    segs.push(" strachu");
    const lamps = e.context.lamps_per_100m;
    if (lamps != null && !mentioned.has("lamps_per_100m")) {
      segs.push(" a lamp je tu ");
      say([{ num: fmt1(lamps) }], `${fmt1(lamps)} lampy na 100 m, průměr města ${fmt1(city.lamps_per_100m)}: veřejné osvětlení města`);
      segs.push(" na 100 m");
    }
    segs.push(". ");
  } else if (scoreKey === "bezpeci_den" && ev.fear_day > 0) {
    segs.push("Ve dne sem lidé dali ");
    say([{ num: marks(ev.fear_day) }], `${marks(ev.fear_day)} strachu ve dne do 50 m: pocitové mapy Olomouce`);
    segs.push(" strachu. ");
  } else if (scoreKey === "teplo" && ev.heat_unpleasant > 0) {
    segs.push("V létě sem lidé dali ");
    say([{ num: marks(ev.heat_unpleasant) }], `${marks(ev.heat_unpleasant)} nepříjemného horka do 50 m: letní pocitová mapa`);
    segs.push(" nepříjemného horka. ");
  } else if (scoreKey === "klid" && ev.traffic_nuisance > 0) {
    segs.push("Kvůli dopravě a hluku sem lidé dali ");
    say([{ num: marks(ev.traffic_nuisance) }], `${marks(ev.traffic_nuisance)} kvůli dopravě do 50 m: pocitové mapy Olomouce`);
    segs.push(". ");
  }
  if (segs.length === 0) segs.push("Žádný jednotlivý údaj tu skóre výrazně neposouvá, ulice je blízko průměru podobných ulic.");

  const question = `Proč má ${meta.acc} ${score < 60 ? "jen " : ""}${score}?`;
  return { question, segs: tidy(segs), sources };
}

/** Join text pieces with sensible spaces around the number pills. */
function tidy(segs: Seg[]): Seg[] {
  const out: Seg[] = [];
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    if (typeof s !== "string") {
      out.push(s);
      continue;
    }
    let t = s;
    const prev = out[out.length - 1];
    if (prev !== undefined && typeof prev !== "string" && !/^[ ,.:;)]/.test(t)) t = " " + t;
    const next = segs[i + 1];
    if (next !== undefined && typeof next !== "string" && !/ $/.test(t)) t = t + " ";
    out.push(t);
  }
  const last = out[out.length - 1];
  if (typeof last === "string") out[out.length - 1] = last.trimEnd();
  return out;
}

const nf0 = new Intl.NumberFormat("cs-CZ", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("cs-CZ", { maximumFractionDigits: 1 });

export const fmt0 = (v: number) => nf0.format(v);
export const fmt1 = (v: number) => nf1.format(v);
/** "+3", "−1,2": a typographic minus, as everywhere else in the UI (Intl gives a hyphen). */
export const signed = (v: number, f: (n: number) => string = fmt0) => `${v > 0 ? "+" : v < 0 ? "\u2212" : ""}${f(Math.abs(v))}`;

/** Round to two significant digits for model estimates (12 237 → 12 000). */
/** Two significant digits, as a number (12 237 → 12 000); fmtEstimate prints it. */
export function estimateNum(v: number): number {
  if (v < 100) return Math.round(v);
  const p = Math.pow(10, Math.floor(Math.log10(v)) - 1);
  return Math.round(v / p) * p;
}

export function fmtEstimate(v: number): string {
  return fmt0(estimateNum(v));
}

/** Czech plural: 1 nehoda, 2 až 4 nehody, 5+ nehod; decimals take the genitive singular (3,6 lampy, 2,1 bodu). */
export function plural(n: number, one: string, few: string, many: string, dec: string = few): string {
  if (!Number.isInteger(n)) return dec;
  if (n === 1) return one;
  if (n >= 2 && n <= 4) return few;
  return many;
}

/** A change in score points to two significant digits: 4,2 but 23 (no reader weighs the 0,6 of 22,6). */
export function pts(v: number): string {
  const a = Math.abs(v);
  return a >= 9.95 ? fmt0(Math.round(a)) : fmt1(Math.round(a * 10) / 10);
}

export function points(v: number): string {
  const a = Math.abs(v) >= 9.95 ? Math.round(Math.abs(v)) : Math.round(Math.abs(v) * 10) / 10;
  return `${pts(a)} ${plural(a, "bod", "body", "bodů", "bodu")}`;
}

// non-breaking space inside dates so "22. 11." never splits across lines
const MONTHS_SHORT = (d: Date) => `${d.getDate()}.\u00a0${d.getMonth() + 1}.`;

export function dateShort(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : MONTHS_SHORT(d);
}

export function dateLong(d: Date): string {
  return `${d.getDate()}. ${d.getMonth() + 1}. ${d.getFullYear()}`;
}

export function isoDay(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

const DAYS = ["ne", "po", "út", "st", "čt", "pá", "so"];
export function clock(d: Date): string {
  return `${DAYS[d.getDay()]} ${dateLong(d)}, ${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** Lowercase, no diacritics: for matching typed street names. */
export function fold(s: string): string {
  return s.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
}

export const HIGHWAY_CS: Record<string, string> = {
  motorway: "dálnice",
  trunk: "silnice pro motorová vozidla",
  primary: "silnice I. třídy",
  secondary: "silnice II. třídy",
  tertiary: "sběrná ulice",
  unclassified: "místní komunikace",
  residential: "obytná ulice",
  living_street: "obytná zóna",
  pedestrian: "pěší zóna",
  cycleway: "cyklostezka",
};

/**
 * The road's class in words. A numbered road says it best: in Czechia one or two digits are a first
 * class road (46 is I/46), three digits the second class, four or five the third, "D" a motorway.
 * OpenStreetMap's own class follows how a road works in town and can disagree (I/46 through Olomouc is
 * tagged secondary).
 */
export function highwayCs(h: string, ref?: string | null): string {
  const link = h.endsWith("_link") ? ", nájezd" : "";
  const num = roadNumbers(ref)[0];
  if (num && /^D\d/.test(num)) return "dálnice" + link;
  if (num && /^\d+$/.test(num)) {
    const cls = num.length <= 2 ? "I." : num.length === 3 ? "II." : "III.";
    return `silnice ${cls} třídy${link}`;
  }
  const base = h.replace(/_link$/, "");
  return (HIGHWAY_CS[base] ?? base) + link;
}

export const CLOSURE_TYPE: Record<string, string> = {
  uplna: "úplná uzavírka",
  castecna: "částečná uzavírka",
  "dopravni-omezeni": "omezení provozu",
};

/** Identity of a scenario draft, to tell whether it has been confirmed. */
export function draftKey(d: { kind?: string; name: string; from: string; to: string }): string {
  return `${d.kind ?? "uzavirka"}|${d.name}|${d.from}|${d.to}`;
}

/** "čt 19. 11." for a day of the sensor replay. */
export function dayLabel(iso: string): string {
  const d = new Date(`${iso}T12:00:00`);
  return `${DAYS[d.getDay()]} ${d.getDate()}.\u00a0${d.getMonth() + 1}.`;
}

/**
 * Czech line breaking: a one-letter preposition or conjunction never ends a line ("v horku",
 * "o 1 min"), a date stays whole ("22. 11. 2026") and a number keeps its unit ("30 křižovatkách").
 */
export function cz(t: string): string {
  return t
    .replace(/(^|[\s(„"])([kvszouaiKVSZOUAI]) +/g, "$1$2 ")
    .replace(/(\d\.) +(?=\d)/g, "$1 ")
    // up to three digits: a quantity (or the last group of "1 500"), never a year ("2026 do")
    .replace(/(?<!\d)(\d{1,3}) +(?=[%°\p{L}])/gu, "$1 ")
    // a junction's name stays whole: "Železniční × Chválkovická"
    .replace(/ × /g, " × ");
}

/**
 * A road number as Czechs write it: the class follows from the digits (I/35, II/635, III/4434),
 * a motorway keeps its letter (D35). OpenStreetMap may list several numbers; the first one counts.
 */
export function roadRef(ref: string | null | undefined): string | null {
  const r = ref?.split(/[;,]/)[0].trim();
  if (!r) return null;
  if (/^D\d/.test(r)) return `dálnice ${r}`;
  if (!/^\d+$/.test(r)) return `silnice ${r}`;
  const cls = r.length <= 2 ? "I" : r.length === 3 ? "II" : "III";
  return `silnice ${cls}/${r}`;
}

/** What to call a segment OpenStreetMap leaves unnamed: what it is, rather than "street without a name". */
export function unnamed(highway: string): string {
  const h = highway.replace(/_link$/, "");
  if (h === "cycleway") return "Cyklostezka bez názvu";
  if (h === "pedestrian" || h === "footway") return "Pěší cesta bez názvu";
  if (h === "living_street") return "Obytná zóna bez názvu";
  if (h === "motorway") return "Dálnice";
  return "Ulice bez názvu";
}

/** "635;646" -> ["635", "646"]: each road number gets its own shield, as on the signs. */
export function roadNumbers(ref: string | null | undefined): string[] {
  return (ref ?? "").split(/[;,]/).map((x) => x.trim()).filter(Boolean);
}

/** "28 uzavírek, 8 omezení": closed roads and mere restrictions (parking, a sidewalk) counted apart. */
export function closureCount(cs: { typ: string | null }[]): string {
  const r = cs.filter((c) => c.typ === "dopravni-omezeni").length;
  const u = cs.length - r;
  const parts = [`${u} ${plural(u, "uzavírka", "uzavírky", "uzavírek")}`];
  if (r) parts.push(`${r} omezení`);
  return parts.join(", ");
}

const MONTH_GEN = ["ledna", "února", "března", "dubna", "května", "června", "července", "srpna", "září", "října", "listopadu", "prosince"];
const MONTH_LOC = ["lednu", "únoru", "březnu", "dubnu", "květnu", "červnu", "červenci", "srpnu", "září", "říjnu", "listopadu", "prosinci"];

/** "z října 2026" / "v říjnu 2026" from an ISO day; null when there is none. */
export function monthOf(iso: string | null | undefined, form: "z" | "v"): string | null {
  const m = iso ? /^(\d{4})-(\d{2})/.exec(iso) : null;
  if (!m) return null;
  const i = Number(m[2]) - 1;
  return `${form} ${(form === "z" ? MONTH_GEN : MONTH_LOC)[i]} ${m[1]}`;
}

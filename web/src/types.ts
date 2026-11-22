export type ThemeName = "light" | "dark";
export type ChatView = "off" | "panel" | "okno";
export type LonLat = [number, number];

/** Perception layers shown on the map, in the order of RoadProps.c */
export const LAYERS = [
  { key: "celkove", label: "Celkově", score: "pohoda" },
  { key: "noc", label: "V noci", score: "bezpeci_noc" },
  { key: "horko", label: "Horko", score: "teplo" },
  { key: "hluk", label: "Hluk", score: "klid" },
] as const;

export type ScoreKey = "pohoda" | "bezpeci_den" | "bezpeci_noc" | "teplo" | "klid";

export const SCORES: { key: ScoreKey; label: string; acc: string }[] = [
  { key: "pohoda", label: "pohoda", acc: "pohodu" },
  { key: "bezpeci_den", label: "bezpečí den", acc: "bezpečí ve dne" },
  { key: "bezpeci_noc", label: "bezpečí noc", acc: "bezpečí v noci" },
  // the score is high where the heat is bearable, so its label names the good end (as "klid" does for noise)
  { key: "teplo", label: "chládek", acc: "chládek" },
  { key: "klid", label: "klid", acc: "klid od dopravy" },
];

export interface RoadProps {
  id: number;
  n: string | null; // street name
  d?: 1; // the name is a description ("Holická, nájezd", "Silnice II/635"), not a street to search for
  s?: number; // street stretch: the street only goes on where it goes straight on (pipeline features/stretches.py)
  o?: 1 | -1; // one-way: along the drawn line (1) or against it (-1)
  h: string; // OSM highway class
  m: boolean; // main road
  a: number; // vehicles per weekday (model)
  c: number[]; // perception class per layer, 0 pleasant … 4 unpleasant
}

export interface Road {
  p: RoadProps;
  path: LonLat[];
}

export interface Closure {
  misto: string;
  typ: string | null;
  od: string | null;
  do: string | null;
  mhd: boolean;
  popis: string;
  paths: LonLat[][];
  /** road edges the closure covers (pipeline export/web_layers.py) */
  edges?: number[];
}

export interface Factor {
  feature: string;
  label: string;
  unit: string;
  value: number | null;
  points: number | null;
}

export interface ProfilePoint {
  text: string;
  scores: ScoreKey[];
  /** each figure in the text to the source it comes from (pipeline features/descriptions.py) */
  nums?: Record<string, string>;
}

export interface EdgeFacts {
  id: number;
  name: string | null;
  ref: string | null;
  highway: string;
  administrator: string | null;
  lanes: number | null;
  maxspeed: number | null;
  length_m: number | null;
  traffic: {
    aadt_model: number | null;
    aadt_section?: number | null;
    dual?: boolean;
    census_aadt: number | null;
    census_heavy: number | null;
    census_section: string | null;
    heavy_share: number | null;
    /** day noise 25 m from this carriageway, dB (RLS-90): what "klid od dopravy" is built on */
    noise_db?: number | null;
  };
  scores: Partial<Record<ScoreKey, number>>;
  /** What people wrote near the street in the perception surveys, by reason (sorted by a language model):
   * marks within 100 m and the most named reasons, in four scopes; a few neutral paraphrases for the AI. */
  reasons?: Partial<Record<"all" | "day" | "night" | "heat", { n: number; top: [string, number][] }>> & { gists?: string[] };
  /** What the street stretch is like, written by a language model from a checked fact sheet
   * (pipeline features/descriptions.py): a summary and strengths and weaknesses, each tagged with the scores it explains. */
  profile?: {
    summary: string;
    strengths: ProfilePoint[];
    weaknesses: ProfilePoint[];
    /** the summary's figures to their sources */
    nums?: Record<string, string>;
  };
  evidence: {
    pleasant: number;
    unpleasant: number;
    unsafe: number;
    fear_night: number;
    fear_day: number;
    heat_unpleasant: number;
    traffic_nuisance: number;
  };
  context: {
    lamps_per_100m: number | null;
    green_share_50m: number | null;
    accidents_25m: number;
    pt_departures_150m: number;
    residents_150m: number;
    trees_per_100m: number | null;
  };
  factors: Partial<Record<ScoreKey, Factor[]>>;
}

export interface CityFacts {
  lamps_per_100m: number;
  green_share_50m: number;
  model_mae?: Partial<Record<ScoreKey, number>>;
  /** median error of the traffic model against the national count, out of fold (%) */
  traffic_err_pct?: number;
}

export interface FactsResponse {
  city: CityFacts;
  edge: EdgeFacts;
}

/** A piece of AI text: plain words, or a number checked against the fact packet. */
export type Seg = string | { num: string; src?: number };

export interface Draft {
  kind?: "uzavirka" | "pruh";
  name: string;
  ref: string | null;
  ids: number[];
  from: string;
  to: string;
}

export interface ScenarioItem {
  id: string;
  kind: "uzavirka" | "pruh";
  name: string;
  ids: number[];
  from?: string;
  to?: string;
}

export type ChatMsg =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "ai"; segs: Seg[]; sources: string[]; note?: string; draft?: Draft; engine?: "rules" | "ai" | "none" }
  | { id: number; role: "system"; text: string };

export type ServiceAction =
  | { type: "overview"; edge_id: number; score: ScoreKey }
  | { type: "select"; edge_id: number }
  | { type: "whatif"; edge_id: number; edits: { lamps?: number; green?: number } };

export interface ServiceAnswer {
  engine: "rules" | "ai" | "none";
  intent: string;
  segs: Seg[];
  sources: string[];
  highlight: number[];
  /** labels for the streets a ranking names: a point on the street and its line of text */
  marks?: { edge_id: number; label: string; kind?: string }[];
  draft: Draft | null;
  action: ServiceAction | null;
  note: string | null;
}

export interface ImpactStreet {
  name: string;
  edge_id: number;
  base: number;
  new: number;
  delta: number;
  edges: number[];
  /** the largest change the other way on another stretch of the same street, when it matters */
  elsewhere?: number | null;
}

export interface ScenarioResult {
  totals: {
    vehicle_km_base: number;
    vehicle_km_new: number;
    vehicle_hours_base: number;
    vehicle_hours_new: number;
    trips_shifted: number;
    trips_unserved: number;
    trips_slower: number;
    avg_delay_min: number;
    seconds: number;
  };
  edges: { id: number; base: number; new: number; closed: boolean }[];
  more: ImpactStreet[];
  less: ImpactStreet[];
  perception: { name: string; klid: number; pohoda: number; edges: number[] }[];
  wear: { administrator: string; truck_km_delta: number; truck_km_base: number; pct: number | null }[];
  summary: ServiceAnswer;
}

export type MapView = "vnimani" | "dopad";

export interface SensorSite {
  id: string;
  name: string;
  src: "loop" | "citiq" | "telraam";
  lon: number;
  lat: number;
  edge: number | null;
}

export interface SensorData {
  days: string[];
  weekend: boolean[];
  sites: SensorSite[];
  v: Record<string, (number | null)[][]>;
  typ: Record<string, { wd: (number | null)[]; we: (number | null)[] }>;
  /** share of a weekday's traffic in each hour on streets of each kind ("we": a weekend day, smaller) */
  profiles: Record<"major" | "tertiary" | "local", { wd: number[]; we: number[] }>;
}

export interface SensorNow {
  site: SensorSite;
  v: number | null;
  typ: number | null;
  ratio: number | null;
}

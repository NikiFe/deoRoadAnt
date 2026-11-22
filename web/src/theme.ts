import type { ThemeName } from "./types";


export interface MapTokens {
  bg: string;
  water: string;
  waterLine: string;
  park: string;
  wood: string;
  built: string;
  building: string;
  rail: string;
  label: string;
  labelHalo: string;
  waterLabel: string;
  parkLabel: string;
  district: string;
  tram: string;
  stopFill: string;
  outline: string;
  sel: string;
  selSoft: string;
  /** selection under the scenario impact, where orange already means "more cars" */
  selInk: string;
  selInkSoft: string;
  closed: string;
  ai: string;
  aiSoft: string;
  scale: string[];
  neutral: string;
  more: string;
  less: string;
  usual: string;
  /** the replay's traffic per street, from a quiet hour to the busiest (50, 250, 600, 1 100, 2 000 an hour) */
  flow: string[];
  /** the moving cars: a light dot in a dark ring, as [r, g, b, a] 0..1 */
  car: number[];
  carRing: number[];
}

function rgba(hex: string, a = 1): string {
  if (a >= 1) return hex;
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}

// Same values as the P2 design board (style.css holds the UI tokens).
export const MAP: Record<ThemeName, MapTokens> = {
  light: {
    bg: "#F4F5F2",
    water: "#D6E3EA",
    waterLine: "#AFC6D3",
    park: "#E2EADC",
    wood: "#E6ECE1",
    built: "#EEEEEA",
    building: "#E3E3DE",
    rail: "#C2C4BF",
    label: "#23272C",
    labelHalo: "#F4F5F2",
    waterLabel: "#2F5E7A",
    parkLabel: "#3F5C3F",
    district: "#5A5D61",
    tram: "#3D4A57",
    stopFill: "#FFFFFF",
    outline: rgba("#1E1E1C"),
    sel: rgba("#FF5B14"),
    selSoft: rgba("#FF5B14", 0.32),
    selInk: rgba("#1E1E1C"),
    selInkSoft: rgba("#1E1E1C", 0.18),
    closed: rgba("#C8102E"),
    ai: rgba("#5B3FD9"),
    aiSoft: rgba("#5B3FD9", 0.3),
    scale: ["#1D5FA6", "#5E9ED3", "#A3A097", "#E7834F", "#B2182B"].map((h) => rgba(h)),
    neutral: "#C4C6C0",
    more: "#D9480F",
    less: "#1971C2",
    // mid grey: the landmark dots are near black and the cars small light dots, a sensor reads apart from both
    usual: "#7A8591",
    flow: ["#CFC5E6", "#B09BDD", "#8D6BCF", "#5F33AE", "#370E73"],
    car: [1, 1, 1, 1],
    carRing: [0.12, 0.12, 0.11, 0.9],
  },
  dark: {
    bg: "#1F2328",
    water: "#1F3442",
    waterLine: "#2E4A5C",
    park: "#24302A",
    wood: "#222C26",
    built: "#22272D",
    building: "#2A3036",
    rail: "#434A52",
    label: "#E3E6E9",
    labelHalo: "#1F2328",
    waterLabel: "#A6CCE4",
    parkLabel: "#A5CBAE",
    district: "#B4BCC5",
    tram: "#B3C2D0",
    stopFill: "#1F2328",
    outline: rgba("#E3E6E8"),
    sel: rgba("#FF7A3D"),
    selSoft: rgba("#FF7A3D", 0.32),
    selInk: rgba("#F4F5F7"),
    selInkSoft: rgba("#F4F5F7", 0.22),
    closed: rgba("#FF5A5A"),
    ai: rgba("#8B7BFF"),
    aiSoft: rgba("#8B7BFF", 0.34),
    scale: ["#4C9BE8", "#9CCBEA", "#7D858F", "#F2A07B", "#F0544C"].map((h) => rgba(h)),
    neutral: "#495058",
    more: "#FF8A4C",
    less: "#5AA9F0",
    usual: "#8B97A3",
    flow: ["#3A3550", "#5B4C8F", "#8A72D4", "#B6A1FF", "#E4DAFF"],
    // on the dark map the busiest streets are the brightest: a dark dot in a light ring shows on them
    car: [0.09, 0.1, 0.12, 1],
    carRing: [1, 1, 1, 0.95],
  },
};

import { useEffect, useMemo, useRef, useState } from "react";
import {
  AttributionControl,
  Map as MapLibre,
  NavigationControl,
  setWorkerCount,
  type ExpressionSpecification,
  type FilterSpecification,
  type GeoJSONSource,
  type LngLatBoundsLike,
  type MapMouseEvent,
} from "maplibre-gl";
import { distKm, fitPadding, labelAnchor, labelBox, midpoint, pathLength, placeLabels, type Anchor } from "./geo";
import { bySpot, isUnusual } from "./sensors";
import { AntsLayer } from "./ants";
import { groupOf } from "./flow";
import { MAP, type MapTokens } from "./theme";
import type { Closure, MapView as View, Road, ScenarioResult, SensorNow, ThemeName } from "./types";
import { fmt0, fmtEstimate, unnamed } from "./format";

export interface FitRequest {
  bounds: LngLatBoundsLike;
  nonce: number;
}

interface Props {
  theme: ThemeName;
  layer: number;
  roads: Road[];
  closures: Closure[];
  scenario: { closed: number[]; narrowed: number[] };
  draft: number[];
  selected: Set<number>;
  drawn: Set<number>;
  highlight: number[];
  view: View;
  impact: ScenarioResult | null;
  sensors: SensorNow[] | null;
  /** the replay's vehicles an hour on each street, aligned to roads */
  flows: Float32Array | null;
  fit: FitRequest | null;
  padding: { top: number; bottom: number; left: number; right: number };
  /** pixels of the map's right side under an overlay (the chat drawer) */
  coveredRight: number;
  /** labelled points a message refers to */
  marks: { lon: number; lat: number; label: string; kind?: string }[];
  onPick: (id: number | null) => void;
}

/** Below this much free map width the attribution folds into its "i" button, clear of the legend. */
const ATTRIB_ROOM = 1200;

const BASEMAP = "https://tiles.openfreemap.org/styles/positron";
/** The basemap's credit in Czech: the same three links and licence notices as the tile service gives. */
const CREDIT =
  '<a href="https://openfreemap.org" target="_blank">OpenFreeMap</a> <a href="https://www.openmaptiles.org/" target="_blank">© OpenMapTiles</a>, ' +
  'data <a href="https://www.openstreetmap.org/copyright" target="_blank">© přispěvatelé OpenStreetMap</a>';
/** MapLibre's own button labels, which it would otherwise give in English. */
const LOCALE = {
  "NavigationControl.ZoomIn": "Přiblížit",
  "NavigationControl.ZoomOut": "Oddálit",
  "NavigationControl.ResetBearing": "Natočit na sever",
  "AttributionControl.ToggleAttribution": "Zdroje mapy",
  "AttributionControl.MapFeedback": "Nahlásit chybu v mapě",
  "LogoControl.Title": "Logo MapLibre",
};
// two map workers are plenty for one city and keep the laptop quiet
setWorkerCount(2);
/** Used when the basemap cannot be reached: our own layers still draw on a plain background. */
const FALLBACK_STYLE = {
  version: 8 as const,
  glyphs: "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
  sources: {},
  layers: [{ id: "background", type: "background" as const, paint: { "background-color": "#F4F5F2" } },
    // placeholder so our layers can be inserted below "labels" as with the real basemap
    { id: "waterway_line_label", type: "background" as const, layout: { visibility: "none" as const } }],
};

/** Map style calls throw while a style is (re)loading; a failed call must never take the page down. */
function guard(fn: () => void) {
  try {
    fn();
  } catch (err) {
    console.warn("map update skipped", err);
  }
}
const FIRST_LABEL = "waterway_line_label";
const PICKABLE = ["r-main-fill", "r-main-casing", "r-minor", "r-flow"];

// Basemap layers we replace with our own drawing (roads) or our own labels (places).
const HIDE = [
  "tunnel_motorway_casing", "tunnel_motorway_inner", "road_area_pier", "road_pier", "highway_path",
  "highway_minor", "highway_major_casing", "highway_major_inner", "highway_major_subtle",
  "highway_motorway_casing", "highway_motorway_inner", "highway_motorway_subtle",
  "highway_motorway_bridge_casing", "highway_motorway_bridge_inner", "aeroway-taxiway",
  "aeroway-runway-casing", "aeroway-area", "aeroway-runway", "boundary_3", "boundary_2", "boundary_disputed",
  "highway-name-path", "highway-shield-non-us", "highway-shield-us-interstate", "road_shield_us", "airport",
  "label_other", "label_village", "label_town", "label_state", "label_city", "label_city_capital",
  "label_country_3", "label_country_2", "label_country_1", "landcover_ice_shelf", "landcover_glacier",
];

/** Line width (px around zoom 14) by vehicles per weekday; minor streets are hairlines. */
const TRAFFIC_W: ExpressionSpecification = ["step", ["get", "a"], 2.2, 6000, 3.2, 12000, 4.4, 20000, 5.8];
const byZoom = (add = 0): ExpressionSpecification => [
  "interpolate", ["linear"], ["zoom"],
  11, ["+", ["*", TRAFFIC_W, 0.55], add],
  14, ["+", ["*", TRAFFIC_W, 1.15], add],
  17, ["+", ["*", TRAFFIC_W, 2.2], add],
];
const MINOR_W: ExpressionSpecification = ["interpolate", ["linear"], ["zoom"], 11, 0.8, 14, 1.6, 17, 3.4];

const scaleColor = (t: MapTokens, layer: number): ExpressionSpecification =>
  ["match", ["get", `c${layer}`], 0, t.scale[0], 1, t.scale[1], 3, t.scale[3], 4, t.scale[4], t.scale[2]];

const idFilter = (ids: Iterable<number>): ExpressionSpecification => ["in", ["get", "id"], ["literal", [...ids]]];

function setPaint(map: MapLibre, id: string, prop: string, value: unknown) {
  if (map.getLayer(id)) map.setPaintProperty(id, prop as never, value as never);
}

const stillMotion = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Lines that just changed come in over a quarter of a second instead of snapping: they drop to a
 *  trace and MapLibre's own paint transition brings them back. Colours driven by the data cannot
 *  transition, so a layer switch shows this way too. Nothing moves for people who asked for less. */
function fadeIn(map: MapLibre, ids: string[], ms = 260) {
  if (stillMotion) return;
  const live = ids.filter((id) => map.getLayer(id));
  for (const id of live) {
    map.setPaintProperty(id, "line-opacity-transition" as never, { duration: 0, delay: 0 } as never);
    map.setPaintProperty(id, "line-opacity", 0.12 as never);
  }
  window.setTimeout(
    () =>
      guard(() => {
        for (const id of live) {
          if (!map.getLayer(id)) continue;
          map.setPaintProperty(id, "line-opacity-transition" as never, { duration: ms, delay: 0 } as never);
          map.setPaintProperty(id, "line-opacity", 1 as never);
        }
      }),
    30,
  );
}

/** The replay's streets: thicker the more cars an hour, at each zoom. */
const flowW = (k: number): ExpressionSpecification => [
  "interpolate", ["linear"], ["get", "f"],
  0, 0.8 * k, 50, 1.3 * k, 250, 2.2 * k, 600, 3.2 * k, 1100, 4.4 * k, 2000, 5.8 * k,
];
const FLOW_W: ExpressionSpecification = ["interpolate", ["linear"], ["zoom"], 11, flowW(0.7), 14, flowW(1.15), 17, flowW(2)];
/** Where the replay's street colours change (theme.ts flow): a side street's hour to a busy arterial's. */
export const FLOW_STOPS = [50, 250, 600, 1100, 2000];

const IMPACT_W: ExpressionSpecification = [
  "interpolate", ["linear"], ["abs", ["coalesce", ["feature-state", "d"], 0]],
  0, 0, 149, 0, 150, 1.6, 1000, 2.6, 3000, 4.4, 8000, 7.5,
];

function applyTheme(map: MapLibre, t: MapTokens, layer: number, view: View = "vnimani", scenario = false) {
  for (const id of HIDE) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "none");
  setPaint(map, "background", "background-color", t.bg);
  setPaint(map, "water", "fill-color", t.water);
  setPaint(map, "park", "fill-color", t.park);
  setPaint(map, "park", "fill-opacity", 1);
  setPaint(map, "landcover_wood", "fill-color", t.wood);
  setPaint(map, "landuse_residential", "fill-color", t.built);
  setPaint(map, "building", "fill-color", t.building);
  setPaint(map, "building", "fill-outline-color", t.building);
  setPaint(map, "waterway", "line-color", t.waterLine);
  for (const id of ["railway", "railway_service", "railway_transit"]) setPaint(map, id, "line-color", t.rail);
  for (const id of ["railway_dashline", "railway_service_dashline", "railway_transit_dashline"])
    setPaint(map, id, "line-color", t.bg);
  for (const id of ["highway-name-minor", "highway-name-major"]) {
    setPaint(map, id, "text-color", t.label);
    setPaint(map, id, "text-halo-color", t.labelHalo);
    setPaint(map, id, "text-halo-width", 2);
  }
  for (const id of ["waterway_line_label", "water_name_point_label", "water_name_line_label"]) {
    setPaint(map, id, "text-color", t.waterLabel);
    setPaint(map, id, "text-halo-color", t.labelHalo);
  }
  // our layers: perception colours, or a quiet grey under the scenario impact
  const roadColor = view === "dopad" ? t.neutral : scaleColor(t, layer);
  setPaint(map, "r-minor", "line-color", roadColor);
  setPaint(map, "r-main-fill", "line-color", roadColor);
  setPaint(map, "r-sel-fill", "line-color", roadColor);
  setPaint(map, "r-main-casing", "line-opacity", view === "dopad" ? 0.35 : 1);
  setPaint(map, "r-impact", "line-color", ["case", [">", ["coalesce", ["feature-state", "d"], 0], 0], t.more, t.less]);
  setPaint(map, "r-impact-casing", "line-color", t.labelHalo);
  setPaint(map, "r-flow", "line-color", [
    "interpolate", ["linear"], ["get", "f"],
    ...FLOW_STOPS.flatMap((v, i) => [v, t.flow[i]]),
  ]);
  setPaint(map, "r-main-casing", "line-color", t.outline);
  for (const id of ["r-closures", "r-scenario", "r-scenario-lane", "r-restrictions"]) setPaint(map, id, "line-color", t.closed);
  setPaint(map, "r-closures-edge", "line-color", t.outline);
  guard(() => map.updateImage("closure-ring", ringImage(t.closed)));
  setPaint(map, "r-sel", "line-color", t.selInk);
  setPaint(map, "r-draft", "line-color", t.ai);
  setPaint(map, "r-hl", "line-color", t.ai);
  setPaint(map, "ctx-tram", "line-color", t.tram);
  setPaint(map, "ctx-stop", "circle-color", t.stopFill);
  setPaint(map, "ctx-stop", "circle-stroke-color", t.tram);
  for (const [id, color] of [
    ["ctx-stop-label", t.tram],
    ["ctx-district-1", t.district],
    ["ctx-district-2", t.district],
    ["ctx-park", t.parkLabel],
    ["ctx-landmark", t.label],
  ] as const) {
    setPaint(map, id, "text-color", color);
    setPaint(map, id, "text-halo-color", t.labelHalo);
  }
  setPaint(map, "sensors", "circle-color", ["case", ["==", ["get", "r"], -1], t.labelHalo,
    ["<", ["get", "r"], 0.85], t.less, [">", ["get", "r"], 1.15], t.more, t.usual]);
  setPaint(map, "sensors", "circle-stroke-color", ["case", ["==", ["get", "r"], -1], t.label, t.labelHalo]);
  setPaint(map, "sensors-label", "text-color", t.label);
  setPaint(map, "sensors-label", "text-halo-color", t.labelHalo);
  setPaint(map, "marks-dot", "circle-color", t.labelHalo);
  // a closure note gets the closure red, also under a scenario (the legend then shows its ring beside
  // today's faded closures); measured places and ranked streets the ink ring
  setPaint(map, "marks-dot", "circle-stroke-color", ["case", ["==", ["get", "kind"], "closed"], t.closed, t.label]);
  // today's closures under a scenario: faded, and without the ink edge that would read as a grey stub
  const fade = t === MAP.dark ? { edge: 0, case: 0.25, dash: 0.65 } : { edge: 0, case: 0.5, dash: 0.4 };
  setPaint(map, "r-closures-edge", "line-opacity", scenario ? fade.edge : 1);
  setPaint(map, "r-closures-case", "line-opacity", scenario ? fade.case : 1);
  setPaint(map, "r-closures", "line-opacity", scenario ? fade.dash : 1);
  setPaint(map, "r-restrictions", "line-opacity", scenario ? fade.dash * 0.75 : 0.75);
  setPaint(map, "marks-label", "text-color", t.label);
  setPaint(map, "marks-label", "text-halo-color", t.labelHalo);
  guard(() => map.updateImage("lm-dot", dotImage(t.label, t.labelHalo)));
}

const EMPTY = { type: "FeatureCollection" as const, features: [] };

/** Every layer addLayers draws, for the development check that none went missing. */
const OUR_LAYERS = [
  "r-minor", "r-main-casing", "r-main-fill", "r-sel-fill", "r-flow", "r-ants", "r-impact-casing", "r-impact", "r-closures-edge",
  "r-closures-case", "r-closures", "r-restrictions", "r-scenario-case", "r-scenario", "r-scenario-lane-case", "r-scenario-lane",
  "r-sel", "r-hl", "r-draft", "ctx-tram", "ctx-stop", "sensors", "ctx-stop-label", "ctx-district-1",
  "ctx-district-2", "ctx-park", "closure-pts", "closure-pts-short", "ctx-landmark", "sensors-label", "marks-dot", "marks-label",
];

/** A closure's marker at city zoom: a white dot in a closure-red ring (3.6 px and 2 px), at twice the size. */
function ringImage(ring: string) {
  const size = 24;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const g = c.getContext("2d")!;
  g.fillStyle = ring;
  g.beginPath();
  g.arc(size / 2, size / 2, 11.2, 0, Math.PI * 2);
  g.fill();
  g.fillStyle = "#ffffff";
  g.beginPath();
  g.arc(size / 2, size / 2, 7.2, 0, Math.PI * 2);
  g.fill();
  return { width: size, height: size, data: new Uint8Array(g.getImageData(0, 0, size, size).data.buffer) };
}

/** A landmark's dot (3.5 px with a 1.5 px ring, as the circles elsewhere), drawn at twice the size for sharp screens. */
function dotImage(fill: string, ring: string) {
  const size = 22;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const g = c.getContext("2d")!;
  g.fillStyle = ring;
  g.beginPath();
  g.arc(size / 2, size / 2, 10, 0, Math.PI * 2);
  g.fill();
  g.fillStyle = fill;
  g.beginPath();
  g.arc(size / 2, size / 2, 7, 0, Math.PI * 2);
  g.fill();
  return { width: size, height: size, data: new Uint8Array(g.getImageData(0, 0, size, size).data.buffer) };
}

function addLayers(map: MapLibre) {
  if (map.getSource("roads")) return;
  map.addSource("roads", { type: "geojson", data: EMPTY, promoteId: "id" });
  // the replay's streets with their traffic in the hour: a source of its own, so an hour's new numbers
  // go to the map worker as a small diff instead of thousands of feature states on the page's thread
  map.addSource("flows", { type: "geojson", data: EMPTY, promoteId: "id" });
  map.addSource("closures", { type: "geojson", data: EMPTY });
  map.addSource("closure-pts", { type: "geojson", data: EMPTY });
  map.addSource("ctx", { type: "geojson", data: "/data/context.geojson" });
  map.addSource("sensors", { type: "geojson", data: EMPTY });
  map.addSource("marks", { type: "geojson", data: EMPTY });
  const B = FIRST_LABEL;
  const round = { "line-cap": "round", "line-join": "round" } as const;
  const none: ExpressionSpecification = ["in", ["get", "id"], ["literal", []]];

  map.addLayer(
    { id: "r-minor", type: "line", source: "roads", filter: ["!", ["get", "m"]], layout: round, paint: { "line-width": MINOR_W } },
    B,
  );
  map.addLayer(
    {
      id: "r-main-casing", type: "line", source: "roads", filter: ["get", "m"],
      layout: { ...round, "line-sort-key": ["get", "a"] }, paint: { "line-width": byZoom(1.8) },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-main-fill", type: "line", source: "roads", filter: ["get", "m"],
      layout: { ...round, "line-sort-key": ["get", "a"] }, paint: { "line-width": byZoom() },
    },
    B,
  );
  map.addLayer(
    {
      // the inside of the selection outline, in the street's own colour, so even a thin side
      // branch reads as a street and not as an empty frame
      id: "r-sel-fill", type: "line", source: "roads", filter: none, layout: round,
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 5, 15, 9, 17, 13] },
    },
    B,
  );
  // the replay: each street in the colour and width of its traffic that hour; the moving cars
  // (AntsLayer) go on top of it
  map.addLayer(
    {
      id: "r-flow", type: "line", source: "flows",
      layout: { ...round, visibility: "none", "line-sort-key": ["get", "a"] }, paint: { "line-width": FLOW_W },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-impact-casing", type: "line", source: "roads", layout: { ...round, visibility: "none" },
      paint: { "line-width": ["case", [">", ["abs", ["coalesce", ["feature-state", "d"], 0]], 149], ["+", IMPACT_W, 2], 0] },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-impact", type: "line", source: "roads", layout: { ...round, visibility: "none" },
      paint: { "line-width": IMPACT_W },
    },
    B,
  );
  // a restriction (parking, a closed sidewalk) is not a closed road: a thin muted dashed line, its own key
  map.addLayer(
    {
      id: "r-restrictions", type: "line", source: "closures", filter: ["==", ["get", "r"], 1],
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 1.4, 15, 2.6], "line-dasharray": [2, 1.6], "line-opacity": 0.75 },
    },
    B,
  );
  map.addLayer(
    {
      // a thin ink edge round the barrier keeps it apart from red streets even at city zoom
      id: "r-closures-edge", type: "line", source: "closures", filter: ["==", ["get", "r"], 0],
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 6.6, 15, 11.5] },
    },
    B,
  );
  map.addLayer(
    {
      // closures read as a road barrier: red dashes on a white band, apart from any red street
      id: "r-closures-case", type: "line", source: "closures", filter: ["==", ["get", "r"], 0],
      // wider than the busiest street, so the barrier reads even on a red one
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 5, 15, 9.5], "line-color": "#ffffff" },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-closures", type: "line", source: "closures", filter: ["==", ["get", "r"], 0],
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 2.8, 15, 5.5], "line-dasharray": [1.3, 1] },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-scenario-case", type: "line", source: "roads", filter: none,
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 6, 15, 11], "line-color": "#ffffff" },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-scenario", type: "line", source: "roads", filter: none,
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 3.6, 15, 6.5], "line-dasharray": [1.3, 1] },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-scenario-lane-case", type: "line", source: "roads", filter: none,
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 4, 15, 6.4], "line-color": "#ffffff" },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-scenario-lane", type: "line", source: "roads", filter: none, layout: { "line-cap": "round" },
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 2.4, 15, 4], "line-dasharray": [0.1, 1.6] },
    },
    B,
  );
  // The selected street and the streets an answer talks about get an outline: two solid lines either
  // side of the street, so its own colour (perception or impact) stays readable inside, and no
  // translucent glow piles up where segments meet.
  // flat ends: round caps on an outline draw a small ring wherever two segments meet
  const flat = { "line-cap": "butt" as const, "line-join": "round" as const };
  const ring: ExpressionSpecification = ["interpolate", ["linear"], ["zoom"], 11, 5, 15, 9, 17, 13];
  map.addLayer(
    {
      id: "r-sel", type: "line", source: "roads", filter: none, layout: flat,
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 1.8, 15, 2.6, 17, 3.2], "line-gap-width": ring },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-hl", type: "line", source: "roads", filter: none, layout: flat,
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 1.8, 15, 2.6, 17, 3.2], "line-gap-width": ring },
    },
    B,
  );
  map.addLayer(
    {
      id: "r-draft", type: "line", source: "roads", filter: none,
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 3.2, 15, 5], "line-dasharray": [1.5, 1] },
    },
    B,
  );

  const k = (v: string): ExpressionSpecification => ["==", ["get", "k"], v];
  map.addLayer(
    {
      id: "ctx-tram", type: "line", source: "ctx", filter: k("tram"),
      paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 11, 0.7, 15, 1.4, 18, 2.2], "line-opacity": 0.9 },
    },
    B,
  );
  map.addLayer(
    {
      id: "ctx-stop", type: "circle", source: "ctx", filter: k("stop"), minzoom: 12.5,
      paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 12.5, 2, 16, 4.5], "circle-stroke-width": 1.3 },
    },
    B,
  );
  map.addLayer(
    {
      id: "sensors", type: "circle", source: "sensors",
      layout: { "circle-sort-key": ["get", "u"] },
      paint: {
        // the further off its usual hour, the larger the dot (the streets' colours already say how many
        // cars): a sensor counting as usual stays small, the three named ones are largest
        "circle-radius": ["interpolate", ["linear"], ["zoom"],
          11, ["+", 2.4, ["*", 3, ["min", ["get", "off"], 1]], ["*", 1.5, ["get", "u"]]],
          15, ["+", 3.6, ["*", 6, ["min", ["get", "off"], 1]], ["*", 2.5, ["get", "u"]]]],
        "circle-stroke-width": ["+", 2, ["get", "u"]],
        "circle-opacity": 0.95,
      },
    },
    B,
  );
  // labels go above the basemap labels, so landmarks win collisions with street names
  map.addLayer({
    id: "ctx-stop-label", type: "symbol", source: "ctx", filter: k("stop"), minzoom: 14.6,
    layout: {
      "text-field": ["get", "name"], "text-font": ["Noto Sans Italic"], "text-size": 11.5,
      "text-variable-anchor": ["top", "bottom", "left", "right"], "text-radial-offset": 0.7,
    },
    paint: { "text-halo-width": 1.5 },
  });
  const district = (id: string, rank: number, minzoom: number, size: ExpressionSpecification) =>
    map.addLayer({
      id, type: "symbol", source: "ctx", minzoom,
      filter: ["all", k("district"), ["==", ["get", "rank"], rank]],
      layout: {
        "text-field": ["upcase", ["get", "name"]], "text-font": ["Noto Sans Regular"], "text-size": size,
        "text-letter-spacing": 0.12, "text-max-width": 8,
      },
      paint: { "text-halo-width": 2 },
    });
  district("ctx-district-1", 1, 10.5, ["interpolate", ["linear"], ["zoom"], 11, 11.5, 15, 14.5]);
  district("ctx-district-2", 2, 13.4, ["interpolate", ["linear"], ["zoom"], 13.4, 11, 16, 13]);
  map.addLayer({
    id: "ctx-park", type: "symbol", source: "ctx", filter: k("park"), minzoom: 13,
    layout: { "text-field": ["get", "name"], "text-font": ["Noto Sans Italic"], "text-size": 12 },
    paint: { "text-halo-width": 1.5 },
  });
  // the dot is the label's own icon: a name that loses a collision takes its dot with it, so the map
  // never shows a dot without a name
  if (!map.hasImage("lm-dot")) map.addImage("lm-dot", dotImage(MAP.light.label, MAP.light.labelHalo), { pixelRatio: 2 });
  map.addLayer({
    id: "ctx-landmark", type: "symbol", source: "ctx", filter: k("landmark"), minzoom: 11.5,
    layout: {
      "icon-image": "lm-dot",
      "text-field": ["get", "name"], "text-font": ["Noto Sans Bold"],
      "text-size": ["interpolate", ["linear"], ["zoom"], 11.5, 11.5, 16, 14],
      "text-variable-anchor": ["left", "right", "top", "bottom"], "text-radial-offset": 0.65, "text-max-width": 9,
    },
    // a wide halo: a landmark often sits on a busy junction, and its name must read over the lines
    paint: { "text-halo-width": 2.6 },
  });
  // At city zoom a closure is a few pixels of dashes and gets lost among red streets: a white dot in
  // a red ring marks each one until the dashes are large enough to read. The rings give way to the
  // landmark names (a ring that would peek out from under one is left out) but not to each other,
  // and they never push a district or street name away.
  if (!map.hasImage("closure-ring")) map.addImage("closure-ring", ringImage(MAP.light.closed), { pixelRatio: 2 });
  map.addLayer(
    {
      id: "closure-pts", type: "symbol", source: "closure-pts", maxzoom: 13.6,
      layout: {
        "icon-image": "closure-ring",
        "icon-size": ["interpolate", ["linear"], ["zoom"], 10.5, 0.64, 13, 1],
        "icon-overlap": "cooperative",
        "icon-ignore-placement": true,
        "icon-padding": 0,
      },
    },
    "ctx-landmark",
  );
  // a closure of a few dozen metres stays a few pixels of dashes even up close, often under the street's
  // name: it keeps its ring at every zoom
  map.addLayer(
    {
      id: "closure-pts-short", type: "symbol", source: "closure-pts", minzoom: 13.6, filter: ["==", ["get", "short"], 1],
      // up close there are few of them: a street name moves along its street rather than run through one
      layout: { "icon-image": "closure-ring", "icon-overlap": "cooperative", "icon-ignore-placement": false, "icon-padding": 2 },
    },
    "ctx-landmark",
  );
  // during the replay an unusual sensor carries its name and how far off usual it is, as the bar
  // below the map lists it
  map.addLayer({
    id: "sensors-label", type: "symbol", source: "sensors", filter: ["==", ["get", "u"], 1],
    layout: {
      "text-field": ["get", "lab"], "text-font": ["Noto Sans Bold"], "text-size": 12.5, "text-line-height": 1.2,
      "text-max-width": 10, "text-justify": "auto",
      // whichever side is free, the furthest off usual placed first. At most three, drawn above the
      // basemap's names, so they win over street names and never cover each other
      "text-variable-anchor": ["left", "right", "top", "bottom"], "text-radial-offset": 1.1,
      "symbol-sort-key": ["-", 0, ["get", "off"]],
      "text-padding": 4,
    },
    paint: { "text-halo-width": 2 },
  });
  // places a message talks about (the detector junctions of the closure check): a ringed dot and
  // a two-line label, drawn above everything else
  map.addLayer({
    id: "marks-dot", type: "circle", source: "marks",
    paint: { "circle-radius": 6, "circle-stroke-width": 3.5 },
  });
  map.addLayer({
    id: "marks-label", type: "symbol", source: "marks",
    layout: {
      "text-field": ["get", "label"], "text-font": ["Noto Sans Bold"], "text-size": 13, "text-line-height": 1.25,
      "text-max-width": 22, "text-justify": "auto",
      // the side is chosen per note (labelAnchor): away from other notes and off the selected street
      "text-anchor": ["get", "anc"],
      "text-offset": ["match", ["get", "anc"], "right", ["literal", [-1.1, 0]], "top", ["literal", [0, 1.1]],
        "bottom", ["literal", [0, -1.1]], ["literal", [1.1, 0]]],
      "text-allow-overlap": true,
    },
    paint: { "text-halo-width": 2.2 },
  });
}

/** Vehicles an hour to two significant digits (to the nearest 5 below 100): what the colours can show. */
export function roundFlow(f: number): number {
  if (f < 100) return Math.round(f / 5) * 5;
  const step = 10 ** (Math.floor(Math.log10(f)) - 1);
  return Math.round(f / step) * step;
}

/** Changes when the road data is replaced, so feature states are re-applied after setData. */
function roadsFcVersion(r: Road[]): number {
  return r.length;
}

interface Tip {
  x: number;
  y: number;
  text: string;
}

export default function MapView(p: Props) {
  const box = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibre | null>(null);
  const [ready, setReady] = useState(false);
  const [tip, setTip] = useState<Tip | null>(null);
  const onPick = useRef(p.onPick);
  onPick.current = p.onPick;
  const ants = useRef(new AntsLayer());
  // where the map notes' labels and rings stand on screen: a landmark's name under one steps aside
  const noteBoxes = useRef<{ l: number; t: number; r: number; b: number }[]>([]);
  // the basemap's own street-name filters, kept so a note's street can be left out and put back
  const nameFilters = useRef<Map<string, FilterSpecification | undefined> | null>(null);
  // Where the free map is narrow (small screen, or the chat drawer over it) the attribution folds into
  // its "i" button so it never covers the legend; one click shows the full credit. It opens again
  // when the room comes back, unless the reader folded it themselves.
  const folded = useRef(false);
  // once the reader opens or closes the credit themselves, it stays as they left it
  const userToggled = useRef(false);
  const fitAttribution = useRef(() => {});
  fitAttribution.current = () => {
    const el = box.current?.querySelector(".maplibregl-ctrl-attrib");
    if (!el || !box.current || userToggled.current) return;
    const room = box.current.clientWidth - p.coveredRight;
    if (room < ATTRIB_ROOM && el.hasAttribute("open")) {
      el.classList.remove("maplibregl-compact-show");
      el.removeAttribute("open"); // MapLibre draws it as <details>
      folded.current = true;
    } else if (room >= ATTRIB_ROOM && folded.current) {
      el.setAttribute("open", "");
      folded.current = false;
    }
  };
  useEffect(() => {
    fitAttribution.current();
  }, [p.coveredRight]);
  const init = useRef({ theme: p.theme, layer: p.layer, view: p.view });
  init.current = { theme: p.theme, layer: p.layer, view: p.view };

  useEffect(() => {
    const map = new MapLibre({
      container: box.current!,
      style: BASEMAP,
      center: [17.255, 49.594],
      zoom: 12,
      // the city and a margin around the modelled network (17.17-17.39 E, 49.54-49.65 N): nobody
      // gets lost zoomed out over the whole region
      minZoom: 10.5,
      maxBounds: [
        [17.02, 49.47],
        [17.54, 49.72],
      ],
      // added below, after the listener that puts the credit in Czech
      attributionControl: false,
      locale: LOCALE,
      dragRotate: false,
      pitchWithRotate: false,
    });
    map.touchZoomRotate.disableRotation();
    // the tile service sends its credit in English with the tile metadata: swap in the Czech one
    // before the credit control (added next, so it listens after this) reads it
    map.on("sourcedata", (e) => {
      if (e.sourceId !== "openmaptiles" || e.sourceDataType !== "metadata") return;
      const src = map.getSource("openmaptiles") as { attribution?: string } | undefined;
      if (src && src.attribution !== CREDIT) src.attribution = CREDIT;
    });
    // the credit first: MapLibre stacks later bottom controls above earlier ones
    map.addControl(new AttributionControl({ compact: true }), "bottom-right");
    map.addControl(new NavigationControl({ showCompass: false }), "bottom-right");
    setReady(false);
    let loaded = false;
    map.on("style.load", () => {
      loaded = true;
      guard(() => {
        addLayers(map);
        // the moving cars of the replay, above the streets' traffic colours and under everything else
        if (!map.getLayer(ants.current.id)) map.addLayer(ants.current, "r-impact-casing");
        applyTheme(map, MAP[init.current.theme], init.current.layer, init.current.view);
      });
      // a layer MapLibre rejects, or one lost in an edit, disappears without a sound: say so in development
      if (import.meta.env.DEV) {
        const missing = OUR_LAYERS.filter((id) => !map.getLayer(id));
        if (missing.length) console.error("map layers missing:", missing.join(", "));
      }
      setReady(true);
    });
    const fallback = setTimeout(() => {
      if (!loaded) map.setStyle(FALLBACK_STYLE);
    }, 12000);
    const hit = (e: MapMouseEvent) => {
      if (!map.getLayer("r-minor")) return undefined;
      const { x, y } = e.point;
      const f = map.queryRenderedFeatures(
        [
          [x - 4, y - 4],
          [x + 4, y + 4],
        ],
        { layers: map.getLayer("sensors") ? ["sensors", ...PICKABLE] : PICKABLE },
      );
      const sensor = f.find((x) => x.layer.id === "sensors");
      if (sensor) return sensor;
      // in the replay the street drawn with its traffic is the one under the pointer
      const flow = f.find((x) => x.layer.id === "r-flow");
      if (flow) return flow;
      // a click on a junction picks the main road
      return f.sort((a, b) => Number(b.properties.m) - Number(a.properties.m))[0];
    };
    map.on("mousemove", (e) => {
      const f = hit(e);
      map.getCanvas().style.cursor = f ? "pointer" : "";
      if (!f) return setTip(null);
      if (f.layer.id === "sensors") {
        setTip({ x: e.point.x, y: e.point.y, text: String(f.properties.tip) });
        return;
      }
      const n = (f.properties.n as string) || unnamed(String(f.properties.h));
      const a = Number(f.properties.a);
      // in the replay: the street's traffic in the hour shown
      const fl = replayRef.current ? Number(f.properties.f ?? 0) : null;
      const text =
        fl != null
          ? f.properties.car ? `${n}\nv tuto hodinu kolem ${fmtEstimate(fl)} aut` : n
          : a > 0 ? `${n}\n${fmtEstimate(a)} aut za pracovní den` : n;
      setTip({ x: e.point.x, y: e.point.y, text });
    });
    map.on("mouseout", () => setTip(null));
    map.on("click", (e) => {
      const f = hit(e);
      if (f?.layer.id === "sensors") {
        const edge = Number(f.properties.edge);
        onPick.current(edge > 0 ? edge : null);
        return;
      }
      onPick.current(f ? Number(f.properties.id) : null);
    });
    // MapLibre opens its compact credit by itself (before and after load, as data arrives); fold it
    // back each time on a narrow map, unless the reader clicked it open
    const attrib = box.current?.querySelector(".maplibregl-ctrl-attrib");
    if (attrib) {
      attrib.addEventListener("click", () => (userToggled.current = true));
      new MutationObserver(() => fitAttribution.current()).observe(attrib, { attributes: true, attributeFilter: ["open"] });
    }
    map.once("load", () => fitAttribution.current());
    map.on("resize", () => window.setTimeout(() => fitAttribution.current(), 0));
    const ro = new ResizeObserver(() => map.resize());
    ro.observe(box.current!);

    mapRef.current = map;
    if (import.meta.env.DEV) Object.assign(window, { __map: map, __ants: ants.current });
    return () => {
      clearTimeout(fallback);
      ro.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, []);

  const roadsFc = useMemo(
    () => ({
      type: "FeatureCollection" as const,
      features: p.roads.map((r) => ({
        type: "Feature" as const,
        geometry: { type: "LineString" as const, coordinates: r.path },
        properties: {
          id: r.p.id, n: r.p.n ?? "", m: r.p.m, a: r.p.a, c0: r.p.c[0], c1: r.p.c[1], c2: r.p.c[2], c3: r.p.c[3],
          h: r.p.h,
        },
      })),
    }),
    [p.roads],
  );
  // the middle of each closure, where its ring stands
  const closureDots = useMemo(
    () => p.closures.map((c) => midpoint(c.paths)).filter((x): x is [number, number] => x != null),
    [p.closures],
  );
  const closuresFc = useMemo(
    () => ({
      type: "FeatureCollection" as const,
      features: p.closures.map((c) => ({
        type: "Feature" as const,
        geometry: { type: "MultiLineString" as const, coordinates: c.paths },
        properties: { misto: c.misto, r: c.typ === "dopravni-omezeni" ? 1 : 0 },
      })),
    }),
    [p.closures],
  );

  useEffect(() => {
    if (ready) guard(() => (mapRef.current?.getSource("roads") as GeoJSONSource | undefined)?.setData(roadsFc));
  }, [ready, roadsFc]);
  useEffect(() => {
    if (!ready) return;
    guard(() => (mapRef.current?.getSource("closures") as GeoJSONSource | undefined)?.setData(closuresFc));
    // one marker per closure, at the middle of its longest stretch
    guard(() =>
      (mapRef.current?.getSource("closure-pts") as GeoJSONSource | undefined)?.setData({
        type: "FeatureCollection",
        // two records of one closure (the city lists some twice) would draw two overlapping rings
        features: p.closures.filter((c) => c.typ !== "dopravni-omezeni").reduce<{ type: "Feature"; geometry: { type: "Point"; coordinates: [number, number] }; properties: object }[]>((acc, c) => {
          const mid = midpoint(c.paths);
          // a ring right beside a note's ring would blur the two meanings (the note says what it is)
          if (mid && p.marks.some((m) => distKm(mid, [m.lon, m.lat]) < 0.15)) return acc;
          if (mid && !acc.some((f) => Math.abs(f.geometry.coordinates[0] - mid[0]) < 0.0012 && Math.abs(f.geometry.coordinates[1] - mid[1]) < 0.0008))
            acc.push({
              type: "Feature",
              geometry: { type: "Point", coordinates: [mid[0], mid[1]] },
              properties: { short: c.paths.reduce((m, x) => m + pathLength(x), 0) < 120 ? 1 : 0 },
            });
          return acc;
        }, []),
      }),
    );
  }, [ready, closuresFc, p.closures, p.marks]);
  // During the sensor replay the roads go quiet grey: the sensors carry the colour, and their
  // "less / more than usual" must not be read against the perception colours
  const replaying = p.sensors != null;
  const replayRef = useRef(replaying);
  replayRef.current = replaying;
  const shownLayer = useRef(p.layer);
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    guard(() => {
      // the replay's closures are the day's own, at full strength (a scenario fades only today's)
      applyTheme(map, MAP[p.theme], p.layer, replaying ? "dopad" : p.view, p.impact != null && !replaying);
      if (shownLayer.current !== p.layer) {
        shownLayer.current = p.layer;
        fadeIn(map, ["r-minor", "r-main-fill", "r-sel-fill"]);
      }
      ants.current.setColors(MAP[p.theme].car, MAP[p.theme].carRing);
      const vis = (on: boolean) => (on ? "visible" : "none");
      // stop dots look like sensor dots: off while the sensors are on
      for (const id of ["ctx-stop", "ctx-stop-label"]) map.setLayoutProperty(id, "visibility", vis(!replaying));
      // In the replay the streets show that hour's traffic (App hands over the closures of the day
      // replayed, not today's); the grey daily-traffic band would only blur the hour's widths
      map.setLayoutProperty("r-flow", "visibility", vis(replaying));
      // the tram lines would read as a second, grey traffic line along the streets they share
      for (const id of ["r-main-fill", "r-main-casing", "r-restrictions", "ctx-tram",
        "r-scenario-case", "r-scenario", "r-scenario-lane-case", "r-scenario-lane"])
        map.setLayoutProperty(id, "visibility", vis(!replaying));
      // a scenario's impact is another view: it comes back when the replay closes
      const impactVis = vis(!replaying && p.view === "dopad" && p.impact != null);
      map.setLayoutProperty("r-impact", "visibility", impactVis);
      map.setLayoutProperty("r-impact-casing", "visibility", impactVis);
      for (const id of ["closure-pts", "closure-pts-short"]) map.setLayoutProperty(id, "visibility", vis(!replaying && !p.impact));
    });
  }, [ready, p.theme, p.layer, p.view, replaying, p.impact != null]);

  useEffect(() => {
    if (ready) guard(() => ants.current.setRoads(p.roads));
  }, [ready, p.roads]);

  // The hour's traffic per street, as the replay's street colours and widths read it. Rounded to two
  // digits, so an hour that barely moves a street sends nothing for it.
  const flowsFc = useMemo(
    () => ({
      type: "FeatureCollection" as const,
      features: p.roads
        .filter((r) => groupOf(r.p.h))
        .map((r) => ({
          type: "Feature" as const,
          geometry: { type: "LineString" as const, coordinates: r.path },
          properties: { id: r.p.id, n: r.p.n ?? "", h: r.p.h, m: r.p.m, a: r.p.a, car: 1, f: 0 },
        })),
    }),
    [p.roads],
  );
  const flowSent = useRef<Map<number, number>>(new Map());
  useEffect(() => {
    if (!ready) return;
    guard(() => (mapRef.current?.getSource("flows") as GeoJSONSource | undefined)?.setData(flowsFc));
    flowSent.current = new Map();
  }, [ready, flowsFc]);
  useEffect(() => {
    const src = mapRef.current?.getSource("flows") as GeoJSONSource | undefined;
    if (!ready || !src) return;
    const ok = p.flows != null && p.flows.length === p.roads.length;
    if (ok) {
      const update: { id: number; addOrUpdateProperties: { key: string; value: number }[] }[] = [];
      p.roads.forEach((r, i) => {
        if (!groupOf(r.p.h)) return;
        const f = roundFlow(p.flows![i]);
        if (flowSent.current.get(r.p.id) === f) return;
        flowSent.current.set(r.p.id, f);
        update.push({ id: r.p.id, addOrUpdateProperties: [{ key: "f", value: f }] });
      });
      if (update.length) guard(() => void src.updateData({ update }).catch(() => {}));
    }
    guard(() => ants.current.setFlows(ok ? p.flows : null));
  }, [ready, p.flows, p.roads, flowsFc]);

  useEffect(() => {
    const map = mapRef.current;
    const src = map?.getSource("marks") as GeoJSONSource | undefined;
    if (!ready || !map || !src) return;
    // On a narrow map long junction names wrap (9 em), so a label fits beside its dot on either side; a
    // shared ring's lines ("Zeyerova +2,2 bodu") get 12 em, as MapLibre would break them after the plus
    const narrow = (box.current?.clientWidth ?? 1000) < 600;
    const widthOf = (shared: boolean) => (narrow ? (shared ? 12 : 9) : 22);
    guard(() => map.setLayoutProperty("marks-label", "text-max-width", ["get", "mw"]));
    const streets = p.roads.filter((r) => p.selected.has(r.p.id)).map((r) => r.path);
    // rough size of a label: 13 px bold, wrapped at its text-max-width
    const sizeOf = (label: string, shared: boolean) => {
      const maxW = widthOf(shared) * 13;
      let lines = 0;
      let w = 0;
      for (const line of label.split("\n")) {
        const lw = line.length * 7.9; // 13 px bold Czech runs wide: a generous guess keeps labels apart
        lines += Math.max(1, Math.ceil(lw / maxW));
        w = Math.max(w, Math.min(lw, maxW));
      }
      return { w, h: lines * 16.25 };
    };
    // Notes of one kind that fall within 30 px of each other on screen (two streets that meet, seen
    // from afar) share one ring with a line each; zoomed in they part again.
    type Group = { at: [number, number]; label: string; kind: string; shared: boolean; size: { w: number; h: number } };
    let groups: Group[] = [];
    let lastSides: Anchor[] = [];
    const place = () =>
      guard(() => {
        const mb = map.getContainer().getBoundingClientRect();
        const scr = p.marks.map((m) => map.project([m.lon, m.lat]));
        const members: number[][] = [];
        p.marks.forEach((m, i) => {
          const g = members.find((g) => (p.marks[g[0]].kind ?? "") === (m.kind ?? "") && Math.hypot(scr[g[0]].x - scr[i].x, scr[g[0]].y - scr[i].y) < 30);
          if (g) g.push(i);
          else members.push([i]);
        });
        // a name keeps its number and the number its unit on one line ("Zeyerova +2,2 bodu" never breaks
        // after the plus); only long names themselves may wrap
        const keep = (t: string) => t.replace(/ (?=[+\u2212-]?\d)/g, "\u00a0").replace(/(\d) (?=[\p{L}%])/gu, "$1\u00a0");
        groups = members.map((g) => {
          const label = keep(g.length === 1 ? p.marks[g[0]].label : g.map((i) => p.marks[i].label.replace(/\n/g, " ")).join("\n"));
          // shared here, or already by the service (its first line then carries a number: "Dolní náměstí +2,4 bodu")
          const shared = g.length > 1 || /\d/.test(label.split("\n")[0]);
          return { at: [p.marks[g[0]].lon, p.marks[g[0]].lat], label, kind: p.marks[g[0]].kind ?? "", shared, size: sizeOf(label, shared) };
        });
        // the side each note prefers: away from its neighbours, off the selected street
        const pts = groups.map((g) => g.at);
        const pref = pts.map((pt, i) => labelAnchor(pt, pts.filter((_, j) => j !== i), streets));
        const blocked = [...document.querySelectorAll<HTMLElement>(".card")]
          .filter((el) => !el.closest(".modal-back") && el.offsetParent !== null)
          .map((el) => el.getBoundingClientRect())
          .map((r) => ({ x: r.left - mb.left, y: r.top - mb.top, w: r.width, h: r.height }));
        // a landmark's name sits on either side of its dot: a note laid over it would hide both
        if (map.getLayer("ctx-landmark"))
          for (const f of map.queryRenderedFeatures({ layers: ["ctx-landmark"] })) {
            if (f.geometry.type !== "Point") continue;
            const q = map.project(f.geometry.coordinates as [number, number]);
            const w = Math.min(String(f.properties?.name ?? "").length * 8, 140);
            blocked.push({ x: q.x - w - 16, y: q.y - 13, w: 2 * w + 32, h: 26 });
          }
        const sides = placeLabels(
          groups.map((g, i) => {
            const q = map.project(g.at);
            return { x: q.x, y: q.y, w: g.size.w, h: g.size.h, pref: pref[i] };
          }),
          { w: mb.width, h: mb.height },
          blocked,
        );
        lastSides = sides;
        noteBoxes.current = groups.flatMap((g, i) => {
          const q = map.project(g.at);
          const b = labelBox(q.x, q.y, g.size.w, g.size.h, sides[i]);
          return [{ l: b.x, t: b.y, r: b.x + b.w, b: b.y + b.h }, { l: q.x - 12, t: q.y - 12, r: q.x + 12, b: q.y + 12 }];
        });
        // a note naming a street: the basemap's label of that street beside it would say it twice
        const named = [...new Set(groups.map((g) => g.label.split("\n")[0].replace(/[\s\u00a0][+\u2212-]?\d.*$/, "").trim()))];
        const layers = ["highway-name-minor", "highway-name-major", "highway-name-path"].filter((id) => map.getLayer(id));
        if (!nameFilters.current) nameFilters.current = new Map(layers.map((id) => [id, map.getFilter(id) as FilterSpecification | undefined]));
        for (const id of layers) {
          const base = nameFilters.current.get(id);
          const out: ExpressionSpecification = ["!", ["in", ["get", "name"], ["literal", named]]];
          map.setFilter(id, (named.length ? (base ? ["all", base, out] : out) : base ?? null) as FilterSpecification | null);
        }
        src.setData({
          type: "FeatureCollection",
          features: groups.map((g, i) => ({
            type: "Feature" as const,
            geometry: { type: "Point" as const, coordinates: g.at },
            properties: { label: g.label, kind: g.kind, anc: sides[i], mw: widthOf(g.shared) },
          })),
        });
      });
    place();
    map.on("moveend", place);
    map.on("resize", place);
    // A note right at the map's edge has no side to put its label on: once the map has settled on
    // the new notes, it moves just enough (100 px at most) for every label to show whole.
    const nudge = () =>
      guard(() => {
        if (!groups.length) return;
        const mb = map.getContainer().getBoundingClientRect();
        const m = 6;
        let left = 0, right = 0, top = 0, bottom = 0;
        groups.forEach((g, i) => {
          const q = map.project(g.at);
          const b = labelBox(q.x, q.y, g.size.w, g.size.h, lastSides[i] ?? "left");
          left = Math.max(left, m - b.x);
          right = Math.max(right, b.x + b.w - (mb.width - m));
          top = Math.max(top, m - b.y);
          bottom = Math.max(bottom, b.y + b.h - (mb.height - m));
        });
        // out on one side: move by as much; out on both: split the difference
        const shift = (lo: number, hi: number) => (lo > 0 && hi <= 0 ? -lo : hi > 0 && lo <= 0 ? hi : lo > 0 && hi > 0 ? (hi - lo) / 2 : 0);
        const dx = shift(left, right);
        const dy = shift(top, bottom);
        if ((dx || dy) && Math.abs(dx) <= 100 && Math.abs(dy) <= 100) map.panBy([dx, dy], { duration: 300 });
      });
    map.once("idle", nudge);
    return () => {
      map.off("moveend", place);
      map.off("resize", place);
      map.off("idle", nudge);
    };
  }, [ready, p.marks, p.selected, p.roads]);

  // Our own place names never show half cut under a card (the street panel, the chat, the legend):
  // a name the cards would cut is left out, and comes back once its label fits clear of them.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const KIND: Record<string, string> = {
      "ctx-landmark": "landmark", "ctx-park": "park",
      "ctx-district-1": "district", "ctx-district-2": "district", "ctx-stop-label": "stop",
    };
    const LABELS = ["ctx-landmark", "ctx-park", "ctx-district-1", "ctx-district-2", "ctx-stop-label"];
    const base = new Map(Object.keys(KIND).filter((id) => map.getLayer(id)).map((id) => [id, map.getFilter(id)] as const));
    // "kind|name": the Šibeník stop and the Šibeník district come and go apart
    let hidden = new Set<string>();
    // names that came back and landed under a card again: they wait for the map or the cards to move
    const stuck = new Set<string>();
    let freed = new Set<string>();
    let sig = "";
    const apply = () =>
      guard(() => {
        for (const [id, f] of base) {
          const names = [...hidden].filter((h) => h.startsWith(KIND[id] + "|")).map((h) => h.slice(KIND[id].length + 1));
          const out: ExpressionSpecification = ["!", ["in", ["get", "name"], ["literal", names]]];
          map.setFilter(id, (names.length ? (f ? ["all", f, out] : out) : f) as FilterSpecification | null);
        }
      });
    // the map's own notes and the replay's named sensors hide a landmark's name as a card does (a small
    // unnamed dot lets the name stay: hiding every landmark near any counter emptied the centre)
    const obstacles = () => {
      const out = noteBoxes.current.map((b) => ({ l: b.l - 6, t: b.t - 4, r: b.r + 6, b: b.b + 4 }));
      if (map.getLayer("sensors"))
        for (const f of map.queryRenderedFeatures({ layers: ["sensors"], filter: ["==", ["get", "u"], 1] })) {
          if (f.geometry.type !== "Point") continue;
          const q = map.project(f.geometry.coordinates as [number, number]);
          out.push({ l: q.x - 9, t: q.y - 9, r: q.x + 9, b: q.y + 9 });
        }
      return out;
    };
    const cards = () => {
      const mb = map.getContainer().getBoundingClientRect();
      return [...document.querySelectorAll<HTMLElement>(".card")]
        .filter((el) => !el.closest(".modal-back") && el.offsetParent !== null)
        .map((el) => el.getBoundingClientRect())
        .filter((r) => r.width > 0 && r.height > 0 && r.right > mb.left && r.left < mb.right && r.bottom > mb.top && r.top < mb.bottom)
        .map((r) => ({ l: r.left - mb.left, t: r.top - mb.top, r: r.right - mb.left, b: r.bottom - mb.top }))
        // the map's own edges cut a name just as a card does: a strip just outside each one
        .concat([
          { l: -40, t: -40, r: 0, b: mb.height + 40 },
          { l: mb.width, t: -40, r: mb.width + 40, b: mb.height + 40 },
          { l: -40, t: -40, r: mb.width + 40, b: 0 },
          { l: -40, t: mb.height, r: mb.width + 40, b: mb.height + 40 },
        ])
        .concat(obstacles());
    };
    // roughly how far a label reaches from its point, a little generous: a landmark's name may sit on
    // either side of its dot, district and park names are centred on theirs
    const reach = (kind: string, name: string) => {
      const n = name.length;
      if (kind === "district") return { x: Math.min(n * 11, 125) / 2 + 8, y: 24 };
      if (kind === "park") return { x: Math.min(n * 7.5, 130) / 2 + 8, y: 24 };
      if (kind === "stop") return { x: Math.min(n * 7, 125) + 14, y: 30 };
      return { x: Math.min(n * 8.5, 130) + 16, y: 40 };
    };
    const check = () =>
      guard(() => {
        if (!map.getLayer("ctx-landmark")) return;
        const rects = cards();
        const s = JSON.stringify(rects.map((r) => [r.l, r.t, r.r, r.b].map(Math.round)));
        if (s !== sig) {
          sig = s;
          stuck.clear();
        }
        const covered = new Set<string>();
        const layers = LABELS.filter((id) => map.getLayer(id));
        for (const r of rects)
          for (const f of map.queryRenderedFeatures([[r.l - 2, r.t - 2], [r.r + 2, r.b + 2]], { layers })) {
            const n = f.properties?.name as string | undefined;
            if (n) covered.add(`${KIND[f.layer.id]}|${n}`);
          }
        for (const k of covered) if (freed.has(k)) stuck.add(k);
        freed = new Set();
        const next = new Set([...hidden, ...covered]);
        if (hidden.size) {
          const at = new Map<string, [number, number]>();
          for (const f of map.querySourceFeatures("ctx")) {
            const k = `${f.properties?.k}|${f.properties?.name}`;
            if (hidden.has(k) && f.geometry.type === "Point") at.set(k, f.geometry.coordinates as [number, number]);
          }
          for (const k of hidden) {
            if (covered.has(k) || stuck.has(k)) continue;
            const c = at.get(k);
            let clear = !c;
            if (c) {
              const { x, y } = map.project(c);
              const d = reach(k.slice(0, k.indexOf("|")), k.slice(k.indexOf("|") + 1));
              clear = rects.every((r) => x + d.x < r.l || x - d.x > r.r || y + d.y < r.t || y - d.y > r.b);
            }
            if (clear) {
              next.delete(k);
              freed.add(k);
            }
          }
        }
        if (next.size !== hidden.size || [...next].some((k) => !hidden.has(k))) {
          hidden = next;
          apply();
        }
      });
    const moved = () => stuck.clear();
    map.on("idle", check);
    map.on("movestart", moved);
    // cards open and close without the map moving: look again shortly after the page changes
    let t: ReturnType<typeof setTimeout> | undefined;
    const mo = new MutationObserver(() => {
      clearTimeout(t);
      t = setTimeout(check, 250);
    });
    mo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
    // a card that slides or fades in has moved when its animation ends, with no page change to notice
    const settled = () => {
      clearTimeout(t);
      t = setTimeout(check, 60);
    };
    document.addEventListener("transitionend", settled);
    document.addEventListener("animationend", settled);
    return () => {
      document.removeEventListener("transitionend", settled);
      document.removeEventListener("animationend", settled);
      map.off("idle", check);
      map.off("movestart", moved);
      mo.disconnect();
      clearTimeout(t);
      hidden = new Set();
      apply();
    };
  }, [ready]);

  useEffect(() => {
    const src = mapRef.current?.getSource("sensors") as GeoJSONSource | undefined;
    if (!ready || !src) return;
    // the three junctions furthest off their usual hour, one per name, as the bar lists them: they get
    // their name and number on the map; the other sensors are a coloured dot
    const spots = bySpot(p.sensors ?? []);
    const top = new Set(
      spots
        .filter(isUnusual)
        .sort((a, b) => Math.abs(b.ratio! - 1) - Math.abs(a.ratio! - 1))
        .filter((s, i, arr) => arr.findIndex((x) => x.site.name === s.site.name) === i)
        .slice(0, 3)
        .map((s) => s.site.id),
    );
    guard(() => src.setData({
      type: "FeatureCollection",
      // a sensor that did not measure that hour has nothing to say: only the ones that did are drawn
      features: spots
        .filter((s) => s.v != null)
        .map((s) => {
        const pct = s.ratio != null ? Math.round((s.ratio - 1) * 100) : null;
        const tip =
          s.v == null
            ? `${s.site.name}\nčidlo v tuto hodinu neměřilo`
            : `${s.site.name}\n${fmtEstimate(s.v)} vozidel za hodinu` +
              (s.typ != null ? `, obvykle ${fmtEstimate(s.typ)}${pct != null && pct !== 0 ? ` (${pct > 0 ? "+" : "−"}${Math.abs(pct)} %)` : ""}` : "");
        return {
          type: "Feature" as const,
          geometry: { type: "Point" as const, coordinates: [s.site.lon, s.site.lat] },
          properties: {
            v: s.v ?? 0, r: s.v == null ? -1 : (s.ratio ?? 1), u: top.has(s.site.id) ? 1 : 0, tip, edge: s.site.edge ?? 0,
            off: s.ratio != null ? Math.abs(s.ratio - 1) : 0,
            lab: `${s.site.name.replace(/ \(křižovatka [^)]+\)$/, "")}\n${s.ratio != null ? `${s.ratio > 1 ? "+" : "−"}${fmt0(Math.abs((s.ratio - 1) * 100))} %` : ""}`,
          },
        };
      }),
    }));
  }, [ready, p.sensors]);

  // scenario impact: change per segment as feature state, shown in the "dopad" view
  const shown = useRef<number[]>([]);
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    guard(() => {
    for (const id of shown.current) map.removeFeatureState({ source: "roads", id }, "d");
      shown.current = [];
      if (p.impact) {
        for (const e of p.impact.edges) {
          if (e.closed) continue;
          map.setFeatureState({ source: "roads", id: e.id }, { d: e.new - e.base });
          shown.current.push(e.id);
        }
      }
      const vis = p.view === "dopad" && p.impact && !replayRef.current ? "visible" : "none";
      map.setLayoutProperty("r-impact", "visibility", vis);
      map.setLayoutProperty("r-impact-casing", "visibility", vis);
      // the simulation leaves out today's real closures: while a scenario is on the map (either of
      // its views) they fade (applyTheme), so the scenario's own closure is the one that reads as closed
      for (const id of ["closure-pts", "closure-pts-short"]) map.setLayoutProperty(id, "visibility", p.impact || replayRef.current ? "none" : "visible");
    });
  }, [ready, p.impact, p.view, roadsFcVersion(p.roads)]);
  const shownMarks = useRef({ highlight: p.highlight, scenario: p.scenario, draft: p.draft });
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    guard(() => {
      // what newly appears comes in softly: an answer's streets, a scenario's closures, a draft
      const was = shownMarks.current;
      shownMarks.current = { highlight: p.highlight, scenario: p.scenario, draft: p.draft };
      if (p.highlight.length && p.highlight !== was.highlight) fadeIn(map, ["r-hl"]);
      if ((p.scenario.closed.length || p.scenario.narrowed.length) && p.scenario !== was.scenario)
        fadeIn(map, ["r-scenario-case", "r-scenario", "r-scenario-lane-case", "r-scenario-lane"]);
      if (p.draft.length && p.draft !== was.draft) fadeIn(map, ["r-draft"]);
      map.setFilter("r-sel", idFilter(p.selected));
      map.setFilter("r-sel-fill", idFilter(p.selected));
      map.setFilter("r-scenario-case", idFilter(p.scenario.closed));
      map.setFilter("r-scenario", idFilter(p.scenario.closed));
      map.setFilter("r-scenario-lane-case", idFilter(p.scenario.narrowed));
      map.setFilter("r-scenario-lane", idFilter(p.scenario.narrowed));
      const d = [...p.draft, ...p.drawn];
      map.setFilter("r-draft", idFilter(d));
      // a street that is already selected keeps its selection outline, not a second one
      map.setFilter("r-hl", idFilter(p.highlight.filter((i) => !p.selected.has(i))));
    });
  }, [ready, p.selected, p.scenario, p.draft, p.drawn, p.highlight]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !p.fit) return;
    const fit = p.fit;
    // a failed move must never take the page down
    guard(() => map.fitBounds(fit.bounds, { padding: fitPadding(p.padding, map.getContainer()), duration: 700, maxZoom: 16.5 }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p.fit?.nonce]);

  return (
    <div className="map" role="region" aria-label="Mapa Olomouce">
      <div ref={box} className="map-canvas" />
      {tip ? (
        <div className="map-tip" style={{ left: tip.x + 14, top: tip.y + 14 }}>
          {tip.text}
        </div>
      ) : null}
    </div>
  );
}

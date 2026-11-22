import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import MapView, { type FitRequest } from "./MapView";
import Header from "./components/Header";
import Legend from "./components/Legend";
import RightColumn from "./components/RightColumn";
import StreetPanel, { StreetChip, type Edits } from "./components/StreetPanel";
import Chat from "./components/Chat";
import ImpactCard, { perceptionRows } from "./components/ImpactCard";
import AboutDialog from "./components/AboutDialog";
import Demos from "./components/Demos";
import ReplayBar from "./components/ReplayBar";
import { cityRatio, closureFactors, dayCurve, hourFlows, nearSensors, type ScenarioEdge } from "./flow";
import { buildOverview } from "./overview";
import { boundsOf, distKm, linesOf, midpoint, mostChanged, pathLength, representative, streetPieces, type Geo } from "./geo";
import { bySpot, isUnusual, junctionKey } from "./sensors";
import { CLOSURE_TYPE, dateShort, dayLabel, draftKey, fmt1, fold, isoDay, monthOf, pts, signed } from "./format";
import {
  LAYERS,
  SCORES,
  type ChatMsg,
  type ChatView,
  type Closure,
  type Draft,
  type FactsResponse,
  type LonLat,
  type Road,
  type RoadProps,
  type ImpactStreet,
  type MapView as MapViewMode,
  type ScenarioItem,
  type ScenarioResult,
  type Seg,
  type SensorData,
  type SensorNow,
  type ServiceAction,
  type ServiceAnswer,
  type ThemeName,
} from "./types";

function initialTheme(): ThemeName {
  try {
    const t = localStorage.getItem("theme");
    if (t === "light" || t === "dark") return t;
  } catch {
    /* storage blocked */
  }
  return "light";
}

// from the clock: a module reloaded in development starts its count afresh, and the chat keeps its messages
let msgId = Date.now();

/**
 * How the chat opens: on a portrait tablet (601 to 900 px) below the map, which then keeps its whole
 * width, so nothing the answer talks about hides under a drawer; elsewhere as the drawer (on a phone
 * the drawer fills the screen and "Ukázat mapu" puts the map above it).
 */
const chatOpenMode = (): "panel" | "okno" => (window.innerWidth > 600 && window.innerWidth <= 900 ? "okno" : "panel");

export default function App() {
  const [theme, setTheme] = useState<ThemeName>(initialTheme);
  const [layer, setLayer] = useState(0);
  const [roads, setRoads] = useState<Road[]>([]);
  const [allClosures, setAllClosures] = useState<Closure[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [selId, setSelId] = useState<number | null>(null);
  const [facts, setFacts] = useState<FactsResponse | null>(null);
  const [factsLoading, setFactsLoading] = useState(false);
  const [panelOpen, setPanelOpen] = useState(false);
  const [chat, setChat] = useState<ChatView>("off");
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [seededFor, setSeededFor] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [scenario, setScenario] = useState<ScenarioItem[]>([]);
  const [drawing, setDrawing] = useState(false);
  const [drawn, setDrawn] = useState<Set<number>>(new Set());
  const [edits, setEdits] = useState<Edits>({ lamps: null, green: null });
  const [rescored, setRescored] = useState<Record<string, number> | null>(null);
  const [rescoreNote, setRescoreNote] = useState<string | null>(null);
  const [fit, setFit] = useState<FitRequest | null>(null);
  const [highlight, setHighlight] = useState<number[]>([]);
  const [simResult, setSimResult] = useState<ScenarioResult | null>(null);
  const [simBusy, setSimBusy] = useState(false);
  const [simWaiting, setSimWaiting] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);
  const [simRetry, setSimRetry] = useState(0);
  const [view, setView] = useState<MapViewMode>("vnimani");
  const [replayOn, setReplayOn] = useState(false);
  const replayOnRef = useRef(false);
  replayOnRef.current = replayOn;
  const [sensorData, setSensorData] = useState<SensorData | null>(null);
  const [rDay, setRDay] = useState(0);
  const [rHour, setRHour] = useState(8);
  const [playing, setPlaying] = useState(false);
  const [about, setAbout] = useState(false);
  const [demosOpen, setDemosOpen] = useState(false);
  const [confirmed, setConfirmed] = useState<Set<string>>(new Set());
  const [pendingReplay, setPendingReplay] = useState<{ day: string; hour: number; focus: string } | null>(null);
  // the street a demo opened the replay for: its closure stays on the map
  const [replayFocus, setReplayFocus] = useState<string | null>(null);
  const validationAfterSim = useRef(false);
  /** the streets a scenario changed most: the map frames them again when the chat makes room */
  const lastAround = useRef<FitRequest["bounds"] | null>(null);
  const [marks, setMarks] = useState<{ lon: number; lat: number; label: string; kind?: string; edge?: number }[]>([]);
  // labels for the streets the latest answer names; they go with the answer's highlight
  const [answerMarks, setAnswerMarks] = useState<{ lon: number; lat: number; label: string; kind?: string; edge?: number }[]>([]);
  // a note about the street that is selected only repeats its panel and sits on its outline: left out
  const allMarks = useMemo(
    () => [...marks, ...answerMarks].filter((m) => m.edge == null || !selected.has(m.edge)),
    [marks, answerMarks, selected],
  );
  const scenarioRef = useRef(scenario);
  scenarioRef.current = scenario;

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("theme", theme);
    } catch {
      /* storage blocked */
    }
  }, [theme]);

  // data
  useEffect(() => {
    void (async () => {
      const [r, c] = await Promise.all([
        fetch("/data/roads.geojson", { cache: "no-cache" }).then((x) => x.json()),
        fetch("/data/closures.geojson", { cache: "no-cache" }).then((x) => x.json()),
      ]);
      const rs: Road[] = (r.features as { geometry: Geo; properties: RoadProps }[]).map((f) => ({
        p: f.properties,
        path: f.geometry.coordinates as LonLat[],
      }));
      setRoads(rs);
      setAllClosures(
        (c.features as { geometry: Geo; properties: Omit<Closure, "paths"> }[]).map((f) => ({
          ...f.properties,
          paths: linesOf(f.geometry),
        })),
      );
      // the whole network on a wide screen; on a phone the city core, on a tablet the city with its
      // edges: the whole network would leave the city a small patch in the middle of a portrait screen
      const b =
        window.innerWidth <= 600
          ? ([17.225, 49.568, 17.3, 49.618] as [number, number, number, number])
          : window.innerWidth <= 900
            ? ([17.2, 49.565, 17.31, 49.625] as [number, number, number, number])
            : boundsOf(rs.filter((x) => x.p.m).map((x) => x.path));
      if (b) setFit({ bounds: b, nonce: Date.now() });
    })();
  }, []);

  const byId = useMemo(() => new Map(roads.map((r) => [r.p.id, r])), [roads]);
  const streetNames = useMemo(
    () => [...new Set(roads.filter((r) => !r.p.d).map((r) => r.p.n).filter((n): n is string => !!n))].sort((a, b) => a.localeCompare(b, "cs")),
    [roads],
  );
  const today = isoDay(new Date());
  const closures = useMemo(
    () =>
      allClosures
        .filter((c) => (!c.od || c.od <= today) && (!c.do || c.do >= today))
        .sort((a, b) => (a.do ?? "9999").localeCompare(b.do ?? "9999")),
    [allClosures, today],
  );

  const pathsOf = useCallback((ids: number[]) => ids.map((i) => byId.get(i)?.path).filter((x): x is LonLat[] => !!x), [byId]);

  /** The street a segment belongs to: its stretch (a named street up to where it turns off at a
   * junction), else the same name within 1.5 km, or just the segment. */
  const streetOf = useCallback(
    (r: Road): number[] => {
      if (r.p.s != null) return streetPieces(roads.filter((x) => x.p.s === r.p.s).map((x) => ({ id: x.p.id, path: x.path })), r.p.id);
      if (!r.p.n) return [r.p.id];
      const a = r.path[0];
      return roads.filter((x) => x.p.n === r.p.n && distKm(x.path[0], a) < 1.5).map((x) => x.p.id);
    },
    [roads],
  );

  const select = useCallback(
    (r: Road, zoom: boolean) => {
      const ids = streetOf(r);
      setSelected(new Set(ids));
      setSelId(r.p.id);
      setPanelOpen(true);
      setEdits({ lamps: null, green: null });
      setRescored(null);
      if (zoom) {
        const b = boundsOf(pathsOf(ids));
        if (b) setFit({ bounds: b, nonce: Date.now() });
      }
    },
    [streetOf, pathsOf],
  );

  useEffect(() => {
    if (selId == null) return;
    let stale = false;
    setFactsLoading(true);
    fetch(`/api/facts/edge/${selId}`)
      .then((x) => (x.ok ? x.json() : null))
      .then((j) => {
        if (!stale) setFacts(j);
      })
      .catch(() => !stale && setFacts(null))
      .finally(() => !stale && setFactsLoading(false));
    return () => {
      stale = true;
    };
  }, [selId]);

  const scoreKey = LAYERS[layer].score;
  const overview = useMemo(() => (facts ? buildOverview(facts.edge, facts.city, scoreKey) : null), [facts, scoreKey]);

  // re-score the street when the planner moves a slider
  useEffect(() => {
    if (!facts || (edits.lamps == null && edits.green == null)) {
      setRescored(null);
      setRescoreNote(null);
      return;
    }
    const ctl = new AbortController();
    const t = setTimeout(() => {
      fetch("/svc/perception/score", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          edge_id: facts.edge.id,
          set: {
            ...(edits.lamps != null ? { lamps_per_100m: edits.lamps } : {}),
            ...(edits.green != null ? { green_share_50m: edits.green / 100 } : {}),
          },
        }),
        signal: ctl.signal,
      })
        .then((x) => (x.ok ? x.json() : Promise.reject(new Error(String(x.status)))))
        .then((j: { scores: Record<string, number>; before: Record<string, number> }) => {
          // how far the edit moves each score: the panel adds it to the score it shows
          setRescored(Object.fromEntries(Object.entries(j.scores).map(([k, v]) => [k, v - (j.before?.[k] ?? v)])));
          setRescoreNote("Skóre přepočítal model vnímání.");
        })
        .catch((err: Error) => {
          if (err.name === "AbortError") return;
          setRescored(null);
          setRescoreNote("Modelová služba neběží, skóre se zatím nepřepočítalo.");
        });
    }, 250);
    return () => {
      clearTimeout(t);
      ctl.abort();
    };
  }, [facts, edits]);

  // map clicks
  const highlightRef = useRef<number[]>([]);
  highlightRef.current = highlight;
  const onPick = useCallback(
    (id: number | null) => {
      const r = id == null ? undefined : byId.get(id);
      if (!r) return;
      if (drawing) {
        setDrawn((prev) => {
          const next = new Set(prev);
          for (const id of streetOf(r).filter((id) => distKm(byId.get(id)!.path[0], r.path[0]) < 0.25)) {
            if (next.has(id)) next.delete(id);
            else next.add(id);
          }
          return next;
        });
        return;
      }
      // a street the last answer is not about: its notes on the map belong to that answer, not here
      if (!highlightRef.current.includes(r.p.id)) {
        setMarks([]);
        setAnswerMarks([]);
        setHighlight([]);
      }
      select(r, false);
    },
    [drawing, select, streetOf, byId],
  );

  const onSearch = useCallback(
    (q: string): boolean => {
      const f = fold(q.trim());
      if (!f) return false;
      const name = streetNames.find((n) => fold(n) === f) ?? streetNames.find((n) => fold(n).startsWith(f));
      if (!name) return false;
      const best = representative(roads.filter((r) => r.p.n === name));
      // a street looked up by name starts afresh: the last answer's notes and outlines go
      setMarks([]);
      setAnswerMarks([]);
      setHighlight([]);
      if (best) select(best, true);
      return true;
    },
    [streetNames, roads, select],
  );

  // chat
  const push = (m: ChatMsg) => setMessages((prev) => [...prev, m]);
  const pendingNote = useRef<{ id: number; line: string } | null>(null);
  const settleNote = (suffix = "") => {
    const n = pendingNote.current;
    if (!n) return;
    pendingNote.current = null;
    setMessages((prev) => prev.map((m) => (m.id === n.id && m.role === "system" ? { ...m, text: n.line + suffix } : m)));
  };
  const streetName = facts?.edge.name ?? null;

  const openChat = useCallback(() => setChat((c) => (c === "off" ? chatOpenMode() : c)), []);

  const askMore = useCallback(() => {
    if (facts && overview && seededFor !== facts.edge.id) {
      setMessages((prev) => [
        ...prev,
        { id: msgId++, role: "user", text: `${facts.edge.name ?? "Tahle ulice"}: ${overview.question.charAt(0).toLowerCase()}${overview.question.slice(1)}` },
        { id: msgId++, role: "ai", segs: overview.segs, sources: overview.sources, engine: "rules" },
      ]);
      setSeededFor(facts.edge.id);
    }
    setChat(chatOpenMode());
  }, [facts, overview, seededFor]);

  /** Find a street named in free text, tolerant of Czech endings (Pražskou → Pražská). */
  const findStreet = useCallback(
    (text: string): string | null => {
      const t = fold(text);
      let best: string | null = null;
      for (const n of streetNames) {
        const f = fold(n);
        const stem = f.length > 5 ? f.slice(0, -2) : f;
        const hit = t.includes(f) || new RegExp(`(^|\\s)${stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`).test(t);
        if (hit && (!best || n.length > best.length)) best = n;
      }
      return best;
    },
    [streetNames],
  );

  const localAnswer = useCallback(
    async (text: string) => {
      const t = fold(text);
      if (/(^|\s)(zavri|uzavri|zavrit|uzavrit)/.test(t)) {
        const name = findStreet(t.replace(/^.*?(zavri|uzavri|zavrit|uzavrit)\w*\s+/, "").replace(/\bulici\b/, ""));
        if (!name) {
          push({ id: msgId++, role: "ai", segs: ["Tu ulici jsem na mapě nenašel. Napište prosím celý název."], sources: [], engine: "rules" });
          return;
        }
        const ids = roads.filter((r) => r.p.n === name).map((r) => r.p.id);
        const m = t.match(/na\s+(\d+)\s*(dn|den|tyd)/);
        const days = m ? Number(m[1]) * (m[2] === "tyd" ? 7 : 1) : /na\s+tyden/.test(t) ? 7 : 30;
        const from = new Date();
        from.setDate(from.getDate() + 1);
        const to = new Date(from);
        to.setDate(to.getDate() + days);
        const busiest = roads.filter((r) => r.p.n === name).sort((a, b) => b.p.a - a.p.a)[0];
        let ref: string | null = null;
        try {
          const j = (await fetch(`/api/facts/edge/${busiest.p.id}`).then((x) => x.json())) as FactsResponse;
          ref = j.edge.ref;
        } catch {
          /* no ref */
        }
        const d: Draft = { name, ref, ids, from: isoDay(from), to: isoDay(to) };
        setDraft(d);
        const b = boundsOf(pathsOf(ids));
        if (b) setFit({ bounds: b, nonce: Date.now() });
        push({ id: msgId++, role: "ai", segs: [], sources: [], draft: d, engine: "rules" });
        return;
      }
      if (facts && overview && /(proc|co\s+ji|vysvetli)/.test(t)) {
        push({ id: msgId++, role: "ai", segs: overview.segs, sources: overview.sources, engine: "rules" });
        return;
      }
      push({
        id: msgId++,
        role: "system",
        text: "Služba, která počítá odpovědi, teď neodpovídá, zkuste to prosím za chvíli. Mezitím umím ukázat přehled vybrané ulice a náhled uzavírky, třeba: Zavři Pražskou.",
      });
    },
    [findStreet, roads, pathsOf, facts, overview],
  );

  const segText = (segs: Seg[]) => segs.map((x) => (typeof x === "string" ? x : x.num)).join("");

  const runAction = useCallback(
    async (a: ServiceAction) => {
      const r = byId.get(a.edge_id);
      if (a.type === "overview") {
        try {
          const f = (await fetch(`/api/facts/edge/${a.edge_id}`).then((x) => x.json())) as FactsResponse;
          const o = buildOverview(f.edge, f.city, a.score);
          if (o) {
            push({ id: msgId++, role: "ai", segs: [`${f.edge.name ?? "Tahle ulice"}: `, ...o.segs], sources: o.sources, engine: "rules" });
          }
        } catch {
          push({ id: msgId++, role: "system", text: "Údaje o ulici se nepodařilo načíst." });
        }
      }
      if (r) select(r, true);
      if (a.type === "whatif") setEdits({ lamps: a.edits.lamps ?? null, green: a.edits.green ?? null });
    },
    [byId, select],
  );

  const send = useCallback(
    async (text: string, opts?: { selected?: number | null }): Promise<ServiceAnswer | null> => {
      push({ id: msgId++, role: "user", text });
      setBusy(true);
      const history = messages
        .filter((m) => m.role !== "system")
        .slice(-6)
        .map((m) => ({ role: m.role, text: m.role === "user" ? m.text : m.role === "ai" ? segText(m.segs) : "" }));
      try {
        const r = await fetch("/svc/ai/chat", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ text, edge_id: opts && "selected" in opts ? opts.selected : selId, score: scoreKey, history }),
        });
        if (!r.ok) throw new Error(String(r.status));
        const j = (await r.json()) as ServiceAnswer;
        if (j.segs.length || j.draft) {
          push({ id: msgId++, role: "ai", segs: j.segs, sources: j.sources, draft: j.draft ?? undefined, note: j.note ?? undefined, engine: j.engine });
        }
        if (j.draft) setDraft(j.draft);
        setHighlight(j.highlight ?? []);
        // an answer that points at the map ("na mapě jsem je zvýraznil"): on a phone the map shows above the chat
        const toSplit = window.innerWidth <= 600 && !!(j.highlight?.length || j.draft);
        if (toSplit) setChat("okno");
        // the map shrinks above the chat first: fit once it has its new size
        const fitNow = (f: FitRequest) => (toSplit ? window.setTimeout(() => setFit(f), 450) : setFit(f));
        // a ranking names its streets on the map too, so the list and the lines can be matched
        if (j.highlight?.length) {
          setAnswerMarks(
            (j.marks ?? []).flatMap((m) => {
              const path = byId.get(m.edge_id)?.path;
              const mid = path?.[Math.floor(path.length / 2)];
              return mid ? [{ lon: mid[0], lat: mid[1], label: m.label, kind: m.kind, edge: m.edge_id }] : [];
            }),
          );
        }
        if (j.action) await runAction(j.action);
        if (j.draft) {
          const b = boundsOf(pathsOf(j.draft.ids));
          if (b) fitNow({ bounds: b, nonce: Date.now() });
        } else if (j.highlight?.length && !j.action) {
          const b = boundsOf(pathsOf(j.highlight)) as [number, number, number, number] | null;
          if (b) {
            // labels sit beside their dots: leave them room, more on a narrow screen
            const k = j.marks?.length ? (window.innerWidth < 900 ? 0.3 : 0.18) : 0;
            const dx = (b[2] - b[0]) * k, dy = (b[3] - b[1]) * k;
            fitNow({ bounds: [b[0] - dx, b[1] - dy, b[2] + dx, b[3] + dy], nonce: Date.now() });
          }
        }
        return j;
      } catch {
        await localAnswer(text);
        return null;
      } finally {
        setBusy(false);
      }
    },
    [messages, selId, scoreKey, localAnswer, runAction, pathsOf, byId],
  );

  const confirmDraft = useCallback((d: Draft) => {
    setConfirmed((c) => new Set(c).add(draftKey(d)));
    setScenario((s) => [...s, { id: `s${Date.now()}`, kind: d.kind ?? "uzavirka", name: d.name, ids: d.ids, from: d.from, to: d.to }]);
    setDraft(null);
    // the name stays in the nominative, Czech street names do not decline safely by rule
    const line = `Ve scénáři: ${d.name}, ${d.kind === "pruh" ? "jeden pruh" : "uzavřeno"}.`;
    const id = msgId++;
    push({ id, role: "system", text: `${line} Počítám objížďky.` });
    // the progress words go once the result is in
    pendingNote.current = { id, line };
  }, []);

  /** How the simulation did on the real closure replayed in the check (Wolkerova), worded from the validation report. */
  const pushValidation = useCallback(async () => {
    try {
      const a = (await fetch("/svc/about").then((r) => r.json())) as {
        simulation: {
          replay_period?: string | null;
          replay_sign_agreement?: number | null;
          replay_clear_junctions?: number | null;
          replay_sites: { name: string; observed_pct: number; simulated_pct: number; far_share?: number | null }[];
        };
      };
      const sites = a.simulation.replay_sites.filter((x) => Math.abs(x.observed_pct) >= 5).slice(0, 2);
      if (!sites.length) return;
      // show where the detectors stand: the junctions are in the sensor list under a fuller name
      try {
        const sd = sensorData ?? ((await fetch("/data/sensors.json").then((r) => r.json())) as SensorData);
        const found = sites.flatMap((x) => {
          const site = sd.sites.find((s) => junctionKey(s.name) === junctionKey(x.name));
          return site
            ? [{ lon: site.lon, lat: site.lat, label: `${x.name}\nměřeno ${signed(x.observed_pct, fmt1)} %\nsimulace ${signed(Math.abs(x.simulated_pct) < 0.05 ? 0 : x.simulated_pct, fmt1)} %` }]
            : [];
        });
        setMarks(found);
        // on a narrow screen the chat covers the map: put the map above it so the junctions show
        if (found.length && window.innerWidth < 900) setChat("okno");
        const pts: LonLat[] = [...found.map((m): LonLat => [m.lon, m.lat]), ...pathsOf(scenarioRef.current.flatMap((x) => x.ids)).flat()];
        const b = boundsOf([pts]) as [number, number, number, number] | null;
        if (b) {
          // labels sit beside their dots and run ~150 px: a narrow screen needs a wider margin
          const k = window.innerWidth < 600 ? 0.45 : 0.2;
          const dx = (b[2] - b[0]) * k + 0.003, dy = (b[3] - b[1]) * 0.15 + 0.001;
          const fit = () => setFit({ bounds: [b[0] - dx, b[1] - dy, b[2] + dx, b[3] + dy], nonce: Date.now() });
          // on a narrow screen the map has just shrunk above the chat: fit once it has its new size
          if (window.innerWidth < 900) window.setTimeout(fit, 450);
          else fit();
        }
      } catch {
        /* the markers are a bonus */
      }
      const src = "čidla na křižovatkách (Invipo) a simulace provozu";
      const when = monthOf(a.simulation.replay_period, "v");
      const segs: Seg[] = [`Tuhle uzavírku jsme ${when ? `${when} ` : ""}viděli doopravdy. `];
      const isFlat = (x: { simulated_pct: number }) => Math.abs(x.simulated_pct) < 0.5;
      const flat = sites.filter(isFlat).length;
      const word = (x: { observed_pct: number }) => (x.observed_pct < 0 ? "ubylo" : "přibylo");
      if (sites.length === 2 && flat === 2 && word(sites[0]) === word(sites[1])) {
        // two junctions, one finding: said once
        segs.push(`Na křižovatkách ${sites[0].name} a ${sites[1].name} ${word(sites[0])} `, { num: `${fmt1(Math.abs(sites[0].observed_pct))} %`, src: 1 }, " a ", { num: `${fmt1(Math.abs(sites[1].observed_pct))} %`, src: 1 }, " aut, simulace tam skoro žádnou změnu nevidí.");
      } else {
        sites.forEach((x, i) => {
          segs.push(`${i ? " Na křižovatce " : "Na křižovatce "}${x.name} ${word(x)} `, { num: `${fmt1(Math.abs(x.observed_pct))} %`, src: 1 }, " aut");
          if (isFlat(x)) segs.push(", simulace tam skoro žádnou změnu nevidí.");
          else segs.push(`, simulace ukázala ${x.simulated_pct < 0 ? "úbytek" : "přírůstek"} `, { num: `${fmt1(Math.abs(x.simulated_pct))} %`, src: 1 }, ".");
        });
      }
      const n = a.simulation.replay_clear_junctions, agree = a.simulation.replay_sign_agreement;
      if (n && n >= 2 && agree != null) {
        segs.push(" Na ", { num: String(n), src: 1 }, " křižovatkách se provoz jasně změnil a simulace u ", { num: String(Math.round(agree * n)), src: 1 }, " z nich odhadla správný směr.");
      }
      push({ id: msgId++, role: "ai", segs, sources: [src], engine: "rules" });
    } catch {
      /* the about data is optional */
    }
  }, [sensorData, pathsOf]);

  const runDemo = useCallback(
    async (key: string) => {
      // every demo starts from a clean map
      setDemosOpen(false);
      setReplayOn(false);
      setPlaying(false);
      setDraft(null);
      setEdits({ lamps: null, green: null });
      setHighlight([]);
      setMarks([]);
      setAnswerMarks([]);
      setLayer(0);
      setPanelOpen(false);
      setSelected(new Set());
      setSelId(null);
      setFacts(null);
      const scenarioDemo = async (text: string) => {
        setScenario([]);
        setChat(chatOpenMode());
        const j = await send(text, { selected: null });
        if (j?.draft) confirmDraft(j.draft);
      };
      switch (key) {
        case "prazska":
          return scenarioDemo("Zavři Pražskou");
        case "masarykova":
          return scenarioDemo("Zúž Masarykovu na jeden pruh");
        case "wolkerova": {
          // the real closure, exactly the road pieces the replay check took out
          validationAfterSim.current = true;
          const c = allClosures.find((x) => x.misto.startsWith("Wolkerova") && x.od === "2026-10-22");
          if (!c?.edges?.length) return scenarioDemo("Zavři Wolkerovu");
          setChat(chatOpenMode());
          const line = "Ve scénáři: Wolkerova, uzavřená jako ve dnech 22. až 27. 10. 2026.";
          const id = msgId++;
          push({ id, role: "system", text: `${line} Počítám objížďky.` });
          pendingNote.current = { id, line };
          setScenario([{ id: `s${Date.now()}`, kind: "uzavirka", name: "Wolkerova", ids: c.edges }]);
          return;
        }
        case "zelen":
          setScenario([]);
          setChat("off");
          await send("Co by udělalo víc zeleně na Dobrovského?", { selected: null });
          return;
        case "kde-zelen":
          setScenario([]);
          setLayer(2);
          setChat(chatOpenMode());
          await send("Kde by nejvíc pomohla zeleň?", { selected: null });
          return;
        case "krapkova":
          setScenario([]);
          setChat("off");
          setPanelOpen(false);
          setPendingReplay({ day: "2026-11-19", hour: 16, focus: "Krapkova" });
          setReplayOn(true);
          return;
      }
    },
    [send, confirmDraft, allClosures],
  );

  // run the traffic simulation whenever the scenario changes
  useEffect(() => {
    if (scenario.length === 0) {
      setMarks([]);
      setSimResult(null);
      setSimBusy(false);
      setSimWaiting(false);
      setSimError(null);
      setView("vnimani");
      return;
    }
    const ctl = new AbortController();
    let retry: ReturnType<typeof setTimeout> | undefined;
    const t = setTimeout(async () => {
      setSimBusy(true);
      setSimError(null);
      try {
        const r = await fetch("/svc/scenario", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ items: scenario.map(({ kind, name, ids }) => ({ kind, name, ids })) }),
          signal: ctl.signal,
        });
        if (r.status === 503) {
          setSimWaiting(true);
          retry = setTimeout(() => setSimRetry((n) => n + 1), 5000);
          return;
        }
        if (!r.ok) throw new Error(String(r.status));
        const j = (await r.json()) as ScenarioResult;
        setSimWaiting(false);
        setSimResult(j);
        setView("dopad");
        setSimBusy(false);
        // show where the traffic goes: the changed streets and the scenario itself
        const around = [...scenario.flatMap((x) => x.ids), ...j.more.slice(0, 5).flatMap((m) => m.edges), ...j.less.slice(0, 3).flatMap((m) => m.edges)];
        const b = boundsOf(pathsOf(around));
        lastAround.current = b;
        // narrow screens have no room for the results card; the chat carries the same summary.
        // It opens first and the map fits after, into the part the chat leaves free.
        if (window.innerWidth < 900) {
          // the chat says "výsledek je na mapě": on a phone the map shows above it
          setChat((c) => (window.innerWidth <= 600 ? "okno" : c === "off" ? chatOpenMode() : c));
          if (b) window.setTimeout(() => setFit({ bounds: b, nonce: Date.now() }), 450);
        } else if (b) setFit({ bounds: b, nonce: Date.now() });
        settleNote();
        push({ id: msgId++, role: "ai", segs: j.summary.segs, sources: j.summary.sources, note: j.summary.note ?? undefined, engine: "rules" });
        // a street the summary warns about (closed today, yet a detour in the model) is named on the map too
        setAnswerMarks(
          (j.summary.marks ?? []).flatMap((m) => {
            const path = byId.get(m.edge_id)?.path;
            const mid = path?.[Math.floor(path.length / 2)];
            return mid ? [{ lon: mid[0], lat: mid[1], label: m.label, kind: m.kind, edge: m.edge_id }] : [];
          }),
        );
        if (validationAfterSim.current) {
          validationAfterSim.current = false;
          void pushValidation();
        }
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setSimBusy(false);
        settleNote(" Simulaci se nepodařilo spustit.");
        setSimError("Simulaci se nepodařilo spustit. Běží backend a modelová služba?");
      }
    }, 300);
    return () => {
      clearTimeout(t);
      if (retry) clearTimeout(retry);
      ctl.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scenario, simRetry]);

  // replay of the city's sensors, hour by hour
  useEffect(() => {
    if (!replayOn || sensorData) return;
    fetch("/data/sensors.json", { cache: "no-cache" })
      .then((r) => r.json())
      .then((d: SensorData) => {
        setSensorData(d);
        setRDay(d.days.length - 1);
        // open at the current hour, or at the morning peak when it is night
        const h = new Date().getHours();
        setRHour(h >= 6 && h <= 21 ? h : 8);
      })
      .catch(() => setReplayOn(false));
  }, [replayOn, sensorData]);

  // Opening the replay frames the junctions that count: the city centre, not the whole network, whose
  // outer villages would leave the centre a small patch. A demo that opens it at one place frames that.
  const framedReplay = useRef(false);
  useEffect(() => {
    if (!replayOn) {
      framedReplay.current = false;
      return;
    }
    if (pendingReplay) framedReplay.current = true;
    if (!sensorData || framedReplay.current) return;
    framedReplay.current = true;
    const q = (xs: number[], f: number) => xs.slice().sort((a, b) => a - b)[Math.floor(f * (xs.length - 1))];
    const lons = sensorData.sites.map((x) => x.lon);
    const lats = sensorData.sites.map((x) => x.lat);
    setFit({ bounds: [q(lons, 0.04), q(lats, 0.04), q(lons, 0.96), q(lats, 0.96)], nonce: Date.now() });
  }, [replayOn, sensorData, pendingReplay]);

  useEffect(() => {
    if (!pendingReplay || !sensorData) return;
    const d = sensorData.days.indexOf(pendingReplay.day);
    if (d >= 0) setRDay(d);
    setRHour(pendingReplay.hour);
    const s = sensorData.sites.find((x) => x.name.includes(pendingReplay.focus));
    if (s) {
      const k = 0.006;
      setFit({ bounds: [s.lon - k, s.lat - k * 0.65, s.lon + k, s.lat + k * 0.65], nonce: Date.now() });
    }
    setReplayFocus(pendingReplay.focus);
    setPendingReplay(null);
  }, [pendingReplay, sensorData]);

  const sensorsNow = useMemo<SensorNow[] | null>(() => {
    if (!replayOn || !sensorData) return null;
    const we = sensorData.weekend[rDay];
    return sensorData.sites.map((site) => {
      const v = sensorData.v[site.id]?.[rDay]?.[rHour] ?? null;
      const typ = sensorData.typ[site.id]?.[we ? "we" : "wd"]?.[rHour] ?? null;
      const ratio = v != null && typ != null && typ >= 20 ? v / typ : null;
      return { site, v, typ, ratio };
    });
  }, [replayOn, sensorData, rDay, rHour]);

  // the replay's traffic on every street that hour (flow.ts): the hour's share of each street's day,
  // moved by what the sensors near it measured against their usual
  const near = useMemo(() => (replayOn && sensorData && roads.length ? nearSensors(roads, sensorData.sites) : null), [replayOn, sensorData, roads]);
  const roadIndex = useMemo(() => new Map(roads.map((r, i) => [r.p.id, i])), [roads]);
  // The day's closures in the simulation (full ones closed, partial ones one lane less): a closed street
  // gets no cars in the replay and the detours move the streets no sensor watches.
  const [closureFactor, setClosureFactor] = useState<Float32Array | null>(null);
  const replayDayKey = replayOn && sensorData ? sensorData.days[rDay] : null;
  useEffect(() => {
    setClosureFactor(null);
    if (!replayDayKey || !roads.length) return;
    const on = allClosures.filter((c) => c.typ !== "dopravni-omezeni" && !(c.od && c.od > replayDayKey) && !(c.do && c.do < replayDayKey));
    const closed = [...new Set(on.filter((c) => c.typ === "uplna").flatMap((c) => c.edges ?? []))];
    const narrowed = [...new Set(on.filter((c) => c.typ !== "uplna").flatMap((c) => c.edges ?? []))].filter((id) => !closed.includes(id));
    if (!closed.length && !narrowed.length) return;
    const ctl = new AbortController();
    void (async () => {
      try {
        const r = await fetch("/api/scenario", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ closed, narrowed }),
          signal: ctl.signal,
        });
        if (!r.ok) return;
        const j = (await r.json()) as { edges: ScenarioEdge[] };
        const f = closureFactors(j.edges, roadIndex, roads.length);
        setClosureFactor(f);
      } catch {
        // no simulation: the replay shows the measured day only
      }
    })();
    return () => ctl.abort();
  }, [replayDayKey, allClosures, roads, roadIndex]);
  const flows = useMemo(
    () =>
      near && sensorData && sensorsNow
        ? hourFlows(roads, near, sensorData.profiles, sensorsNow, sensorData.weekend[rDay], rHour, closureFactor)
        : null,
    [near, sensorData, sensorsNow, roads, rDay, rHour, closureFactor],
  );

  const dayLine = useMemo(() => (sensorData ? dayCurve(sensorData, rDay) : null), [sensorData, rDay]);

  // the selected street in the replay's hour: its working-day figure times that hour's share on its
  // busiest selected segment (the panel's figure is that segment's too)
  const hourNow = useMemo(() => {
    const i = selId != null ? roadIndex.get(selId) : undefined;
    if (!flows || i == null || !(roads[i].p.a > 0)) return null;
    // the clicked segment, as the panel's daily figure above it
    return { hour: rHour, cars: flows[i] };
  }, [flows, selId, roadIndex, roads, rHour]);

  const unusual = useMemo(
    () =>
      bySpot(sensorsNow ?? [])
        .filter(isUnusual)
        .sort((a, b) => Math.abs(b.ratio! - 1) - Math.abs(a.ratio! - 1))
        .filter((s, i, arr) => arr.findIndex((x) => x.site.name === s.site.name) === i)
        .slice(0, 4),
    [sensorsNow],
  );

  // The closures that held on the day replayed (of those the city still lists), only where they can
  // explain what the map shows: a full closure, one beside a junction named as unusual, or the one a
  // demo opened the replay for. Every partial closure in town would only dot the map red.
  const replayDay = replayOn && sensorData ? sensorData.days[rDay] : null;
  useEffect(() => {
    if (!replayOn) setReplayFocus(null);
  }, [replayOn]);
  const dayClosures = useMemo(() => {
    if (!replayDay) return null;
    const focus = replayFocus ? fold(replayFocus) : null;
    return allClosures.filter((c) => {
      if (c.typ === "dopravni-omezeni" || (c.od && c.od > replayDay) || (c.do && c.do < replayDay)) return false;
      if (c.typ === "uplna" || (focus && fold(c.misto).includes(focus))) return true;
      const mid = midpoint(c.paths);
      return !!mid && unusual.some((u) => distKm(mid, [u.site.lon, u.site.lat]) < 0.4);
    });
  }, [allClosures, replayDay, replayFocus, unusual]);

  const focusSensor = useCallback(
    (s: SensorNow) => {
      const d = 0.004;
      setFit({ bounds: [s.site.lon - d, s.site.lat - d * 0.65, s.site.lon + d, s.site.lat + d * 0.65], nonce: Date.now() });
    },
    [],
  );

  // the legend wraps to two lines on narrower screens: the street panel above it keeps clear (style.css)
  const legendObs = useRef<ResizeObserver | null>(null);
  const legendRef = useCallback((el: HTMLDivElement | null) => {
    legendObs.current?.disconnect();
    const root = document.documentElement.style;
    if (!el) {
      root.removeProperty("--legend-h");
      return;
    }
    const set = () => root.setProperty("--legend-h", `${Math.round(el.getBoundingClientRect().height)}px`);
    legendObs.current = new ResizeObserver(set);
    legendObs.current.observe(el);
    set();
  }, []);
  const closeAbout = useCallback(() => setAbout(false), []);
  const closeDemos = useCallback(() => setDemosOpen(false), []);

  const focusImpactStreet = useCallback(
    (s: ImpactStreet) => {
      const r = byId.get(s.edge_id);
      if (r) select(r, false);
      const b = boundsOf(pathsOf(s.edges));
      if (b) setFit({ bounds: b, nonce: Date.now() });
    },
    [byId, select, pathsOf],
  );

  // The panel speaks for the whole street, like the impact card does: the same numbers
  // when the street is on the card's list, otherwise its most changed stretch.
  // a real closure on the selected street today, so its panel says so too
  const closureSel = useMemo(() => {
    if (!streetName) return null;
    const k = fold(streetName);
    return closures.find((x) => fold(x.misto) === k) ?? null;
  }, [streetName, closures]);
  const closureNow = closureSel ? `${CLOSURE_TYPE[closureSel.typ ?? ""] ?? "uzavírka"}${closureSel.do ? ` do\u00a0${dateShort(closureSel.do)}` : ""}` : null;
  // A closure is often a short stretch, a few pixels under the selection outline: a ringed,
  // labelled marker shows where on the street it is (unless the map already marks other places)
  const closureMark = useMemo(() => {
    const mid = closureSel ? midpoint(closureSel.paths) : null;
    if (!mid || !closureSel) return [];
    // two short lines, like the other closure notes on the map
    const label = `${CLOSURE_TYPE[closureSel.typ ?? ""] ?? "uzavírka"}${closureSel.do ? `\ndo\u00a0${dateShort(closureSel.do)}` : ""}`;
    return [{ lon: mid[0], lat: mid[1], label, kind: "closed" }];
  }, [closureSel]);

  // how the scenario moves the selected street's perception, for its score row
  const selPerception = useMemo(() => {
    if (!simResult || !selected.size) return null;
    const hit = simResult.perception.find((x) => x.edges.some((i) => selected.has(i)));
    return hit ? { klid: hit.klid, pohoda: hit.pohoda } : null;
  }, [simResult, selected]);

  const selImpact = useMemo(() => {
    if (!simResult || selId == null) return null;
    const ids = selected.size ? selected : new Set([selId]);
    const narrowed = scenario.some((s) => s.kind === "pruh" && s.ids.some((i) => ids.has(i)));
    const listed = [...simResult.more, ...simResult.less].find((s) => s.edges.some((i) => ids.has(i)));
    if (listed) return { base: listed.base, new: listed.new, closed: false, narrowed, elsewhere: listed.elsewhere ?? null };
    const own = simResult.edges.filter((e) => ids.has(e.id));
    if (own.some((e) => e.closed)) return { base: 0, new: 0, closed: true, narrowed };
    const top = mostChanged(own, (e) => {
      const r = byId.get(e.id);
      return r ? pathLength(r.path) : 0;
    });
    if (top && Math.abs(top.new - top.base) >= 100) return { base: top.base, new: top.new, closed: false, narrowed };
    return { base: 0, new: 0, closed: false, narrowed, unchanged: true };
  }, [simResult, selId, selected, scenario, byId]);

  // keyboard: "/" opens the chat, Escape closes it
  const chatRef = useRef(chat);
  chatRef.current = chat;
  // Escape closes only the topmost layer: a dialog or menu first, the chat after that
  const overlayRef = useRef(false);
  overlayRef.current = about || demosOpen;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement;
      if (e.key === "/" && !typing) {
        e.preventDefault();
        openChat();
      } else if (e.key === "Escape" && !overlayRef.current && chatRef.current !== "off") {
        setChat("off");
        setHighlight([]);
        setAnswerMarks([]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openChat]);

  // on a phone or tablet, shutting the chat gives the map back its full size: frame the scenario again
  const prevChat = useRef(chat);
  useEffect(() => {
    const was = prevChat.current;
    prevChat.current = chat;
    if (was === "off" || chat !== "off" || !simResult || !lastAround.current || window.innerWidth > 900) return;
    const b = lastAround.current;
    // the replay frames its own view: a scenario's area would pull the map away from it
    const t = window.setTimeout(() => !replayOnRef.current && setFit({ bounds: b, nonce: Date.now() }), 450);
    return () => window.clearTimeout(t);
  }, [chat, simResult]);

  const showPanel = panelOpen && selId != null;
  const chatOpen = chat !== "off";
  const wide = typeof window === "undefined" || window.innerWidth >= 900;
  // on a phone the street panel is a bottom sheet up to 62 % of the screen: fit the street above it
  const phoneSheet = typeof window !== "undefined" && window.innerWidth <= 600 && showPanel;
  const padding = {
    top: 30,
    // on a phone with the chat below, the key sits at the foot of a short map: labels stay above it
    bottom: phoneSheet
      ? Math.round(window.innerHeight * 0.62) + 16
      : replayOn
        ? 175
        : chat === "okno" && typeof window !== "undefined" && window.innerWidth <= 600
          ? // a scenario's key takes three rows at the foot of the short map: its lines keep clear of it
            simResult ? 130 : 100
          : 70,
    // the street panel floats on the left from tablet width up (below it is a bottom sheet)
    left: typeof window !== "undefined" && window.innerWidth > 600 && showPanel && !chatOpen ? 420 : 30,
    // the chat drawer floats over the map's right side from tablet width up
    // (on a tablet of 768 px and more the impact and closure cards take the right side when the chat is shut)
    right: !wide
      ? chat === "panel" && typeof window !== "undefined" && window.innerWidth > 600
        ? 390
        : !chatOpen && !showPanel && typeof window !== "undefined" && window.innerWidth >= 768
          ? 350
          : 30
      : chat === "panel"
        ? 460
        : chat === "okno"
          ? 30
          : 360,
  };
  const scenarioIds = useMemo(
    () => ({
      closed: scenario.filter((s) => s.kind !== "pruh").flatMap((s) => s.ids),
      narrowed: scenario.filter((s) => s.kind === "pruh").flatMap((s) => s.ids),
    }),
    [scenario],
  );
  const draftIds = useMemo(() => draft?.ids ?? [], [draft]);
  const topics = [streetName, draft?.name].filter((x, i, a): x is string => !!x && a.indexOf(x) === i);
  // Next questions follow the conversation: after a result, compare the changed street with where its
  // traffic went; never offer to close a street that is already in the scenario.
  const inScenario = new Set(scenario.map((s) => s.name));
  const asked = new Set(messages.filter((m) => m.role === "user").map((m) => m.text));
  const lastNamed = [...scenario].reverse().find((s) => s.name !== "nakreslený úsek");
  const suggestions = [
    facts && overview && seededFor !== facts.edge.id ? `Proč má ${facts.edge.name ?? "tahle ulice"} ${SCORES.find((s) => s.key === scoreKey)!.acc} ${facts.edge.scores[scoreKey]}?` : null,
    simResult && lastNamed && simResult.more[0] ? `Porovnej ulice ${lastNamed.name} a ${simResult.more[0].name}` : null,
    streetName && !inScenario.has(streetName) ? `Zavři ulici ${streetName}` : null,
    inScenario.has("Pražská") ? null : "Zavři Pražskou",
    // also the way to today's closures on a phone, where the closures card has no room
    "Které uzavírky platí dnes?",
    "Kde by nejvíc pomohla zeleň?",
  ]
    .filter((x, i, a): x is string => !!x && a.indexOf(x) === i && !asked.has(x))
    .slice(0, 2);

  return (
    <div
      className={[
        "app",
        chat === "okno" ? "app--split" : "",
        chat === "panel" ? "app--chat" : "",
        replayOn ? "app--replay" : "",
        showPanel && !chatOpen ? "app--panel" : "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <Header
        theme={theme}
        setTheme={setTheme}
        layer={layer}
        // picking a perception layer while the map shows a scenario or the replay goes back to perception
        setLayer={(i) => {
          setLayer(i);
          setView("vnimani");
          if (replayOn) {
            setReplayOn(false);
            setPlaying(false);
          }
        }}
        layerIdle={replayOn || view === "dopad"}
        streetNames={streetNames}
        onSearch={onSearch}
        replayOn={replayOn}
        replayLabel={replayOn && sensorData ? `${dayLabel(sensorData.days[rDay])}, ${rHour}:00` : null}
        onReplay={() => {
          // the replay is a view of its own: notes and outlines from an earlier answer would only clutter it
          if (!replayOn) {
            setMarks([]);
            setAnswerMarks([]);
            setHighlight([]);
          }
          setReplayOn((v) => !v);
          setPlaying(false);
        }}
        onAbout={() => setAbout(true)}
        demosOpen={demosOpen}
        onDemos={() => setDemosOpen((v) => !v)}
        demos={demosOpen ? <Demos busy={busy || simBusy} onRun={(k) => void runDemo(k)} onClose={closeDemos} /> : null}
      />
      {about ? <AboutDialog onClose={closeAbout} /> : null}
      <main className="stage">
        <section className="map-wrap">
          <MapView
            theme={theme}
            layer={layer}
            roads={roads}
            closures={dayClosures ?? closures}
            scenario={scenarioIds}
            draft={draftIds}
            selected={selected}
            drawn={drawn}
            highlight={highlight}
            view={view}
            impact={simResult}
            sensors={sensorsNow}
            flows={flows}
            fit={fit}
            padding={padding}
            coveredRight={chat === "panel" ? (wide ? 448 : typeof window !== "undefined" && window.innerWidth > 600 ? 378 : 0) : 0}
            marks={allMarks.length ? allMarks : closureMark}
            onPick={onPick}
          />
          {showPanel ? (
            <div className="ov ov-left">
              {chatOpen && facts ? (
                <StreetChip facts={facts} scoreKey={scoreKey} onOpen={() => setChat("off")} />
              ) : (
                <StreetPanel
                  scoreKey={scoreKey}
                  facts={facts}
                  loading={factsLoading}
                  overview={overview}
                  edits={edits}
                  setEdits={setEdits}
                  rescored={rescored}
                  rescoreNote={rescoreNote}
                  // the replay shows a real hour, not the scenario: its line in the panel waits until the replay closes
                  impact={replayOn ? null : selImpact}
                  closureNow={closureNow}
                  hourNow={hourNow}
                  scenarioScores={replayOn ? null : selPerception}
                  onAsk={askMore}
                  onCloseStreet={() =>
                    setScenario((s) => [...s, { id: `s${Date.now()}`, kind: "uzavirka", name: streetName ?? "úsek", ids: [...selected] }])
                  }
                  onNarrow={() =>
                    setScenario((s) => [...s, { id: `s${Date.now()}`, kind: "pruh", name: streetName ?? "úsek", ids: [...selected] }])
                  }
                  onDismiss={() => {
                    setPanelOpen(false);
                    setSelected(new Set());
                    setSelId(null);
                    setFacts(null);
                  }}
                />
              )}
            </div>
          ) : null}
          {!chatOpen ? (
            <div className="ov ov-right">
              {scenario.length > 0 ? (
                <ImpactCard
                  result={simResult}
                  busy={simBusy}
                  waiting={simWaiting}
                  error={simError}
                  view={view}
                  setView={(v) => {
                    setView(v);
                    if (v === "vnimani" && simResult) {
                      // the card lists calm from traffic: show the Hluk layer and name those streets
                      setLayer(3);
                      const { worse, better } = perceptionRows(simResult);
                      // frame the streets the card names, with room for their labels beside the dots
                      const pb = boundsOf(pathsOf([...worse, ...better].flatMap((x) => x.edges))) as [number, number, number, number] | null;
                      if (pb) {
                        const k = window.innerWidth < 900 ? 0.35 : 0.2;
                        const dx = (pb[2] - pb[0]) * k + 0.004, dy = (pb[3] - pb[1]) * k + 0.002;
                        setFit({ bounds: [pb[0] - dx, pb[1] - dy, pb[2] + dx, pb[3] + dy], nonce: Date.now() });
                      }
                      setAnswerMarks(
                        [...worse, ...better].flatMap((x) => {
                          const edge = x.edges[Math.floor(x.edges.length / 2)];
                          const path = byId.get(edge)?.path;
                          const mid = path ? midpoint([path]) : null;
                          return mid ? [{ lon: mid[0], lat: mid[1], label: `${x.name}\nklid ${signed(x.klid, pts)}`, edge }] : [];
                        }),
                      );
                    } else setAnswerMarks([]);
                  }}
                  onStreet={focusImpactStreet}
                />
              ) : null}
              <RightColumn
                closures={closures}
                compact={scenario.length > 0}
                // during the replay a past day is on the map: a question about traffic, not about today
                example={replayOn ? "Kde jezdí nejvíc aut?" : (suggestions.find((x) => !x.startsWith("Proč")) ?? "Zavři Pražskou")}
                scenario={scenario}
                drawing={drawing}
                drawnCount={drawn.size}
                onFocusClosure={(c) => {
                  const b = boundsOf(c.paths);
                  if (b) setFit({ bounds: b, nonce: Date.now() });
                }}
                onRemoveScenario={(id) => setScenario((s) => s.filter((x) => x.id !== id))}
                onToggleDraw={() => {
                  setDrawing((d) => !d);
                  setDrawn(new Set());
                }}
                onFinishDraw={() => {
                  setScenario((s) => [...s, { id: `s${Date.now()}`, kind: "uzavirka", name: "nakreslený úsek", ids: [...drawn] }]);
                  setDrawn(new Set());
                  setDrawing(false);
                }}
                onAsk={openChat}
                onAskText={(text) => {
                  openChat();
                  void send(text);
                }}
                onAskClosures={() => {
                  openChat();
                  void send("Které uzavírky platí dnes?");
                }}
              />
            </div>
          ) : null}
          {chat === "panel" ? (
            <div className="ov ov-drawer">
              <Chat
                view="panel"
                messages={messages}
                confirmed={confirmed}
                topics={topics}
                suggestions={suggestions}
                busy={busy}
                onSend={send}
                onConfirm={confirmDraft}
                onEditDraft={() => setDraft(null)}
                onExpand={() => setChat("okno")}
                onShrink={() => setChat("panel")}
                onClose={() => {
              setChat("off");
              setHighlight([]);
              setAnswerMarks([]);
            }}
              />
            </div>
          ) : null}
          {/* beside or above the chat window the map keeps its key; the replay bar needs the full map */}
          {chat !== "okno" || !replayOn ? (
            <div className="ov ov-legend" ref={legendRef}>
              {replayOn && sensorData ? (
                <ReplayBar
                  days={sensorData.days}
                  day={rDay}
                  hour={rHour}
                  playing={playing}
                  unusual={unusual}
                  curve={dayLine!}
                  city={sensorsNow ? cityRatio(sensorsNow) : null}
                  weekends={sensorData.weekend}
                  closed={(dayClosures?.length ?? 0) > 0}
                  setDay={setRDay}
                  setHour={setRHour}
                  setPlaying={setPlaying}
                  onSensor={focusSensor}
                  onClose={() => {
                    setReplayOn(false);
                    setPlaying(false);
                  }}
                />
              ) : (
                <Legend layer={layer} view={simResult ? view : "vnimani"} scenario={!!simResult} closed={scenarioIds.closed.length > 0} narrowed={scenarioIds.narrowed.length > 0} closedNote={allMarks.some((m) => m.kind === "closed")} restrictions={closures.some((c) => c.typ === "dopravni-omezeni")} selected={selected.size > 0} draft={draftIds.length > 0} highlight={highlight.some((i) => !selected.has(i))} />
              )}
            </div>
          ) : null}
        </section>
        {chat === "okno" ? (
          <Chat
            view="okno"
            messages={messages}
            confirmed={confirmed}
            topics={topics}
            suggestions={suggestions}
            busy={busy}
            onSend={send}
            onConfirm={confirmDraft}
            onEditDraft={() => setDraft(null)}
            onExpand={() => setChat("okno")}
            onShrink={() => setChat("panel")}
            onClose={() => {
              setChat("off");
              setHighlight([]);
              setAnswerMarks([]);
            }}
          />
        ) : null}
      </main>
    </div>
  );
}

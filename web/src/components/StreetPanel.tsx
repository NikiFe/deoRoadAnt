import { useState } from "react";
import { cz, estimateNum, fmt0, fmt1, fmtEstimate, highwayCs, plural, roadNumbers, signed, unnamed } from "../format";
import type { Overview } from "../overview";
import { SCORES, type EdgeFacts, type FactsResponse, type ProfilePoint, type ScoreKey, type Seg } from "../types";
import { useScrollMore } from "../useScrollMore";
import { AiMark, AiText, Sources } from "./Ai";
import MoreBelow from "./MoreBelow";

export interface Edits {
  lamps: number | null;
  green: number | null;
}

/** "Proč má klid od dopravy jen 52?" -> "Proč má klid od dopravy bez scénáře jen 52?" */
export function askedOf(question: string, without: string | null): string {
  return without ? question.replace(/( jen)? (\d+)\?$/, ` ${without}$1 $2?`) : question;
}

const movedByScenario = (s: { klid: number; pohoda: number } | null) => !!s && (Math.abs(s.klid) >= 0.5 || Math.abs(s.pohoda) >= 0.5);

interface Props {
  facts: FactsResponse | null;
  loading: boolean;
  overview: Overview | null;
  edits: Edits;
  setEdits: (e: Edits) => void;
  /** how far a what-if moves each score, in model points */
  rescored: Partial<Record<string, number>> | null;
  rescoreNote: string | null;
  impact: { base: number; new: number; closed: boolean; narrowed?: boolean; unchanged?: boolean; elsewhere?: number | null } | null;
  /** a real closure on this street today, worded for the panel ("částečná uzavírka do 22. 11.") */
  closureNow: string | null;
  /** in the replay: the street's traffic in the hour shown (the moving cars) */
  hourNow: { hour: number; cars: number } | null;
  /** how the scenario moves this street's perception (points), when it does */
  scenarioScores: { klid: number; pohoda: number } | null;
  /** the active layer's score: the profile's points about it come first */
  scoreKey: ScoreKey;
  onAsk: () => void;
  onCloseStreet: () => void;
  onNarrow: () => void;
  onDismiss: () => void;
}

/**
 * "na nejvíc dotčeném úseku z 1 600 na 0 aut za pracovní den (−100 %), jinde na ulici o 770 víc".
 * The change only, and said of one stretch: the percentage is of that stretch, which can be far
 * quieter than the street's peak above. A street can lose its turning traffic at one junction and
 * gain further on, so the opposite change is named when the service reports one.
 */
function changeText(base: number, next: number, elsewhere?: number | null): string {
  const d = next - base;
  const raw = base > 0 ? (100 * Math.abs(d)) / base : null;
  // two significant digits, like every other model estimate (+122 % reads as +120 %)
  const pct = raw == null ? null : raw >= 100 ? Math.round(raw / 10) * 10 : Math.round(raw);
  const sign = d >= 0 ? "+" : "−";
  const also = elsewhere != null ? `, jinde na ulici o ${fmtEstimate(Math.abs(elsewhere))} ${elsewhere > 0 ? "víc" : "méně"}` : "";
  // the end is the rounded start plus the rounded change, so the three numbers on screen add up
  // and the change matches the impact card ("+7 900")
  const from = estimateNum(base);
  const to = Math.max(0, from + Math.sign(d) * estimateNum(Math.abs(d)));
  return `na nejvíc dotčeném úseku z ${fmt0(from)} na ${fmt0(to)} aut za pracovní den${pct ? ` (${sign}${pct} %)` : ""}${also}`;
}

/** Why the model and the count differ, when they differ by more than a fifth. */
function gapNote(model: number | null | undefined, census: number | null | undefined, errPct = 30): string | null {
  if (model == null || census == null || census <= 0 || Math.abs(model / census - 1) <= 0.2) return null;
  return cz(`Model počítá pracovní den, sčítání je průměr celého roku i s víkendy, a model se od sčítání běžně liší asi o ${errPct} %.`);
}

export function RoadShield({ text }: { text: string }) {
  return <span className="shield">{text}</span>;
}

export default function StreetPanel(p: Props) {
  const [sourcesOpen, setSourcesOpen] = useState(false);
  // on a phone the panel is a bottom sheet; its handle lets it take most of the screen
  const [tall, setTall] = useState(false);
  // the panel scrolls inside itself (a bottom sheet on a phone); its foot says when more is below
  const { ref: box, more, down } = useScrollMore<HTMLElement>([p.facts, p.overview, p.impact, sourcesOpen]);
  if (!p.facts) {
    return (
      <article className="card panel" aria-busy={p.loading}>
        <p className="muted">{p.loading ? "Načítám údaje o ulici…" : "Pro tento úsek nemáme údaje."}</p>
      </article>
    );
  }
  const { edge: e, city } = p.facts;
  const hasProfile = !!e.profile && !!(e.profile.summary || e.profile.strengths.length || e.profile.weaknesses.length);
  const t = e.traffic;
  // the clicked segment's figure, as the census beside it, the scores below and the scenario line are its
  // too (the profile says "na nejrušnějším úseku" when it quotes the street's busiest part)
  const cars = t.aadt_section ?? t.aadt_model;
  const lamps = e.context.lamps_per_100m ?? 0;
  const green = e.context.green_share_50m ?? 0;
  const sub = [highwayCs(e.highway, e.ref), e.administrator ? `spravuje ${e.administrator}` : null].filter(Boolean).join(", ");

  return (
    <article ref={box} className={tall ? "card panel panel--tall" : "card panel"} aria-label={e.name ?? unnamed(e.highway)}>
      <button type="button" className="sheet-handle" aria-label={tall ? "Sbalit panel" : "Rozbalit panel"} aria-expanded={tall} onClick={() => setTall(!tall)}>
        <span aria-hidden="true" />
      </button>
      <div className="panel-head">
        <div className="panel-title">
          {roadNumbers(e.ref).map((r) => (
            <RoadShield key={r} text={r} />
          ))}
          <h2>{e.name ?? unnamed(e.highway)}</h2>
        </div>
        <button type="button" className="icon-btn" aria-label="Zavřít panel" onClick={p.onDismiss}>
          ✕
        </button>
      </div>
      <p className="panel-sub">{sub}</p>
      {p.closureNow ? (
        <p className="panel-now">
          <span className="lg-dash lg-dash--closed" aria-hidden="true" />
          {cz(`Dnes tu platí ${p.closureNow}`)}
        </p>
      ) : null}
      {p.hourNow ? (
        <p className="panel-now">
          <span className="flow-ramp flow-ramp--sm" aria-hidden="true" />
          {cz(`Mezi ${p.hourNow.hour}:00 a ${p.hourNow.hour + 1}:00 tu projede kolem ${fmtEstimate(p.hourNow.cars)} aut.`)}
        </p>
      ) : null}

      <div className="stats stats--3">
        <div>
          <p className="big">{cars != null ? fmtEstimate(cars) : <span className="none">není</span>}</p>
          {/* on a phone the column is narrow: "model" goes, the census beside it says where its own number is from */}
          <p className="cap">
            {t.dual ? "aut za pracovní den, oba směry" : "aut za pracovní den"}
            <span className="cap-wide">, model</span>
          </p>
        </div>
        <div>
          <p className="big">{t.census_aadt != null ? fmt0(t.census_aadt) : <span className="none">není</span>}</p>
          {/* the census is a year-round daily average, the model a working day: weekends pull the census down */}
          <p className="cap">{t.census_aadt != null ? "sčítání ŘSD 2025, průměr všech dní" : "sčítání ŘSD 2025"}</p>
        </div>
        <div>
          <p className="big">{t.heavy_share != null ? `${fmt1(t.heavy_share)} %` : <span className="none">není</span>}</p>
          <p className="cap">nákladní</p>
        </div>
      </div>

      {gapNote(cars, t.census_aadt, city.traffic_err_pct) ? (
        <p className="muted tiny gap-note">{gapNote(cars, t.census_aadt, city.traffic_err_pct)}</p>
      ) : null}

      {p.impact ? (
        <p className="scn-line">
          <span className="scn-tag">Scénář</span>
          {p.impact.closed
            ? "úsek je uzavřený"
            : (p.impact.narrowed ? "zúžená na jeden pruh, " : "") +
              cz(p.impact.unchanged ? "provoz se tu skoro nezmění" : changeText(p.impact.base, p.impact.new, p.impact.elsewhere))}
        </p>
      ) : null}

      <div className="stats stats--5">
        {SCORES.map((s) => {
          const v = e.scores[s.key];
          const sd = p.scenarioScores?.[s.key as "klid" | "pohoda"];
          // after a what-if (or under a scenario) the big number is the new score and the small one how
          // far it moved: the move rounded, so the two always add up and match the chat's "o 4,3 bodu"
          const change = p.rescored?.[s.key] ?? (sd != null && Math.abs(sd) >= 0.5 ? sd : undefined);
          // halves away from zero, as the service rounds (−1,5 is −2, not −1)
          const d = v != null && change != null ? Math.sign(change) * Math.round(Math.abs(change)) || 0 : 0;
          const shown = v != null ? Math.round(v) + d : v;
          return (
            <div key={s.key}>
              <p className="mid">
                {shown ?? <span className="none">není</span>}
                {d !== 0 ? <span className={d > 0 ? "delta up" : "delta down"}>{signed(d)}</span> : null}
              </p>
              <p className="cap">{s.label}</p>
            </div>
          );
        })}
      </div>

      {/* what a planner does with the street comes first; the AI box below only helps */}
      <div className="btn-row btn-row--top">
        <button type="button" className="btn btn--danger" onClick={p.onCloseStreet}>
          Uzavřít úsek
        </button>
        <button type="button" className="btn" onClick={p.onNarrow}>
          Zúžit na 1 pruh
        </button>
      </div>

      {p.overview ? (
        <section className="ai-box" aria-label="Rychlý přehled od AI">
          <div className="ai-q">
            <AiMark />
            {/* the explanation is of the street as it is: once the numbers above have moved, the question
                says which number it explains ("bez scénáře jen 52" beside a big 35 and its −17) */}
            <span>{askedOf(p.overview.question, p.rescored ? "bez úprav" : movedByScenario(p.scenarioScores) ? "bez scénáře" : null)}</span>
          </div>
          {hasProfile && e.profile ? (
            <Profile key={e.id} profile={e.profile} scoreKey={p.scoreKey} score={e.scores[p.scoreKey]} showRefs={sourcesOpen} />
          ) : (
            <AiText segs={p.overview.segs} showRefs={sourcesOpen} />
          )}
          {sourcesOpen && !hasProfile ? <Sources items={p.overview.sources} /> : null}
          <div className="ai-actions">
            <button type="button" className="link" aria-expanded={sourcesOpen} onClick={() => setSourcesOpen(!sourcesOpen)}>
              {sourcesOpen ? "Skrýt podklady" : "Podklady"}
            </button>
            <button type="button" className="link link--strong" onClick={p.onAsk}>
              Zeptat se dál →
            </button>
          </div>
        </section>
      ) : null}

      <div className="sliders">
        <label className="slider-label" htmlFor="sl-lamps">
          <span>Osvětlení úseku</span>
          <span className={p.edits.lamps != null ? "changed" : undefined}>
            {p.edits.lamps != null ? `${fmt1(lamps)} → ${fmt1(p.edits.lamps)}` : fmt1(lamps)}{" "}
            {plural(p.edits.lamps ?? lamps, "lampa", "lampy", "lamp")} na 100 m
          </span>
        </label>
        <input
          id="sl-lamps"
          type="range"
          min={0}
          max={20}
          step={0.1}
          value={p.edits.lamps ?? lamps}
          onChange={(ev) => p.setEdits({ ...p.edits, lamps: Number(ev.target.value) })}
        />
        <label className="slider-label" htmlFor="sl-green">
          <span>Zeleň do 50 m od úseku</span>
          <span className={p.edits.green != null ? "changed" : undefined}>
            {p.edits.green != null ? `${fmt0(green)} → ${fmt0(p.edits.green)}` : fmt0(green)} %
          </span>
        </label>
        <input
          id="sl-green"
          type="range"
          min={0}
          max={100}
          step={1}
          value={p.edits.green ?? green}
          onChange={(ev) => p.setEdits({ ...p.edits, green: Number(ev.target.value) })}
        />
        {p.edits.lamps != null || p.edits.green != null ? (
          <p className="slider-note">
            {p.rescoreNote ?? ""}{" "}
            <button type="button" className="link" onClick={() => p.setEdits({ lamps: null, green: null })}>
              Vrátit
            </button>
          </p>
        ) : (
          <p className="slider-note muted">Průměr města: {fmt1(city.lamps_per_100m)} lampy na 100 m, zeleň {fmt0(city.green_share_50m)} %.</p>
        )}
      </div>

      {more ? <MoreBelow onClick={down} /> : null}
    </article>
  );
}

/** The street's profile: a summary, then strengths and weaknesses, the points about the active layer
 * first; a street that scores well leads with what makes it good, one that scores poorly with its problems. */
/** Where a profile's numbers come from, in the words of the panel's sources list. */
export const PROFILE_SOURCE: Record<string, string> = {
  traffic: "Provoz na nejrušnějším úseku ulice: model dopravy (sčítání ŘSD, smyčky na křižovatkách, čidla CITIQ)",
  noise: "Hluk silnice ve dne 25 m od ní: výpočet podle metodiky RLS-90",
  accidents: "Nehody do 25 m od ulice: Policie ČR, od roku 2023",
  canopy: "Koruny stromů vyšší než 3 m do 15 m od ulice: mapa výšky stromů (Meta a WRI)",
  shade: "Stín 15. července odpoledne do 15 m od ulice: výpočet z výšky budov a korun stromů",
  lamps: "Lampy na 100 m ulice: veřejné osvětlení města",
  green: "Zeleň do 50 m od ulice: OpenStreetMap",
  people: "Co lidé píšou do 100 m od ulice: pocitové mapy Olomouce, důvody roztřídil jazykový model",
  places: "Místa do 200 m od ulice: OpenStreetMap",
  closures: "Dnešní uzavírky: dopravní uzavírky města",
  scores: "Skóre ulice: model vnímání",
  road: "Ulice a povolená rychlost: OpenStreetMap",
};

const NUM_WITH_UNIT = /(\d+(?:[ \u00a0]\d{3})*(?:,\d+)?)((?:[ \u00a0]?(?:%|krát))|(?:[ \u00a0](?:dB|km\/h|aut|auty|lamp|lampy|nehod|nehody|bodu|bodů|bod)(?![\p{L}])))?/gu;

/** A reach or a year, not a figure: "na 100 m", "v okolí 50 m", "od roku 2023" (as the pipeline's is_reach). */
function isReach(text: string, at: number, num: string, unit: string | undefined): boolean {
  if (!unit && /(?:\bdo|\bod|\bna|okolí)[ \u00a0]$/i.test(text.slice(Math.max(0, at - 6), at)) && /^[ \u00a0]m(?![\p{L}])/u.test(text.slice(at + num.length)))
    return true;
  return /^20[0-3]\d$/.test(num) && !unit;
}

type Line = { text: string; nums?: Record<string, string> };

/** The sources of the lines' figures, in the order they first appear. */
export function profileSources(lines: Line[]): string[] {
  const out: string[] = [];
  for (const l of lines)
    for (const m of l.text.matchAll(NUM_WITH_UNIT)) {
      if (isReach(l.text, m.index!, m[1], m[2])) continue;
      const k = l.nums?.[m[1].replace(/\u00a0/g, " ")];
      if (k && !out.includes(k)) out.push(k);
    }
  return out;
}

/** A profile sentence as text and checked figures, each numbered by its source. */
export function profileSegs(l: Line, order: string[]): Seg[] {
  const segs: Seg[] = [];
  let at = 0;
  for (const m of l.text.matchAll(NUM_WITH_UNIT)) {
    if (isReach(l.text, m.index!, m[1], m[2])) continue;
    const k = l.nums?.[m[1].replace(/\u00a0/g, " ")];
    if (!k) continue;
    if (m.index! > at) segs.push(l.text.slice(at, m.index));
    segs.push({ num: m[0].replace(/ /g, "\u00a0"), src: order.indexOf(k) + 1 });
    at = m.index! + m[0].length;
  }
  if (at < l.text.length) segs.push(l.text.slice(at));
  return segs;
}

export const PROFILE_NOTE = "Text napsal jazykový model z těchto údajů. Každé číslo v něm sedí s daty.";

const SHORT = 2; // points per side before "Další body"

function Profile({ profile, scoreKey, score, showRefs }: { profile: NonNullable<EdgeFacts["profile"]>; scoreKey: ScoreKey; score?: number; showRefs: boolean }) {
  const [all, setAll] = useState(false);
  const order = (pts: ProfilePoint[]) => [...pts].sort((a, b) => Number(b.scores.includes(scoreKey)) - Number(a.scores.includes(scoreKey)));
  const lists = [
    { title: "Silné stránky", items: order(profile.strengths), cls: "pro" },
    { title: "Slabé stránky", items: order(profile.weaknesses), cls: "con" },
  ]
    .filter((l) => l.items.length)
    .map((l) => ({ ...l, shown: all ? l.items : l.items.slice(0, SHORT) }));
  if ((score ?? 50) < 50) lists.reverse();
  const summary: Line = { text: profile.summary, nums: profile.nums };
  // numbered by what is on screen, so the superscripts run 1, 2, 3 without gaps
  const src = profileSources([summary, ...lists.flatMap((l) => l.shown)]);
  const extra = lists.reduce((n, l) => n + Math.max(0, l.items.length - SHORT), 0);
  const line = (l: Line) =>
    profileSegs(l, src).map((sg, i) =>
      typeof sg === "string" ? (
        <span key={i}>{cz(sg)}</span>
      ) : (
        <span key={i} className="pill" title="Číslo sedí s daty">
          {sg.num}&nbsp;✓{showRefs && sg.src ? <sup>{sg.src}</sup> : null}
        </span>
      ),
    );
  return (
    <div className="profile">
      {profile.summary ? <p className="profile-sum">{line(summary)}</p> : null}
      {lists.map((l) => (
        <div key={l.cls} className={`profile-list profile-list--${l.cls}`}>
          <p className="profile-h">{l.title}</p>
          <ul>
            {l.shown.map((x) => (
              <li key={x.text}>{line(x)}</li>
            ))}
          </ul>
        </div>
      ))}
      {extra > 0 ? (
        <button type="button" className="link profile-more" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? "Méně bodů" : `Další body (${extra})`}
        </button>
      ) : null}
      {showRefs ? <Sources items={[...src.map((k) => PROFILE_SOURCE[k] ?? k), PROFILE_NOTE]} /> : null}
    </div>
  );
}

export function StreetChip({ facts, scoreKey, onOpen }: { facts: FactsResponse; scoreKey: keyof FactsResponse["edge"]["scores"]; onOpen: () => void }) {
  const e = facts.edge;
  const label = SCORES.find((s) => s.key === scoreKey)?.label ?? "";
  return (
    <button type="button" className="card chip" onClick={onOpen}>
      {roadNumbers(e.ref).map((r) => (
        <RoadShield key={r} text={r} />
      ))}
      <strong>{e.name ?? unnamed(e.highway)}</strong>
      <span className="muted">
        {label} {e.scores[scoreKey] ?? "není"}
      </span>
      <span className="chip-open">ukázat panel</span>
    </button>
  );
}

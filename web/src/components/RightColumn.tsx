import { useState } from "react";
import { CLOSURE_TYPE, closureCount, dateShort } from "../format";
import type { Closure, ScenarioItem } from "../types";
import { AiMark } from "./Ai";

interface Props {
  closures: Closure[];
  /** the scenario results share the column: list today's closures only on request */
  compact: boolean;
  /** a question that fits what is on the map now */
  example: string;
  scenario: ScenarioItem[];
  drawing: boolean;
  drawnCount: number;
  onFocusClosure: (c: Closure) => void;
  onRemoveScenario: (id: string) => void;
  onToggleDraw: () => void;
  onFinishDraw: () => void;
  /** opens the chat (the AI mark, or the send arrow on an empty field) */
  onAsk: () => void;
  /** a question typed into the field here: the chat opens with it already asked */
  onAskText: (text: string) => void;
  /** where the closures card has no room (a phone), today's list comes as a chat answer */
  onAskClosures: () => void;
}

export default function RightColumn(p: Props) {
  const [all, setAll] = useState(false);
  const [q, setQ] = useState("");
  const list = all ? p.closures : p.compact ? [] : p.closures.slice(0, 3);
  return (
    <aside className="right">
      <section className="card closures" aria-label="Uzavírky a scénáře">
        <div className="card-head">
          <strong>Uzavírky a scénáře</strong>
          {/* beside scenario results the card stays short: today's list opens from its head */}
          {p.compact && !p.drawing ? (
            <button type="button" className="link small" aria-expanded={all} onClick={() => setAll(!all)}>
              {all ? "Skrýt" : "Dnešní seznam"}
            </button>
          ) : (
            <span className="muted small">{closureCount(p.closures)}</span>
          )}
        </div>
        {p.scenario.length > 0 ? (
          <ul className="cl-list">
            {p.scenario.map((s) => (
              <li key={s.id} className="cl-item cl-item--scn">
                <span className="lg-dash lg-dash--closed" aria-hidden="true" />
                <span className="cl-text">
                  <strong>{s.name}</strong>, {s.kind === "uzavirka" ? "váš scénář: uzavřeno" : "váš scénář: jeden pruh"}
                </span>
                <button type="button" className="icon-btn icon-btn--sm" aria-label={`Zrušit scénář ${s.name}`} onClick={() => p.onRemoveScenario(s.id)}>
                  ✕
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        {list.length > 0 ? (
          <ul className={all ? "cl-list cl-list--scroll" : "cl-list"}>
            {list.map((c, i) => (
              <li key={`${c.misto}-${c.od}-${i}`}>
                <button type="button" className="cl-item" onClick={() => p.onFocusClosure(c)}>
                  {/* a restriction (parking, a sidewalk) has its own lighter key, as on the map */}
                  <span className={c.typ === "dopravni-omezeni" ? "lg-dash lg-dash--restricted" : "lg-dash lg-dash--closed"} aria-hidden="true" />
                  <span className="cl-text">
                    <strong>{c.misto}</strong>, {CLOSURE_TYPE[c.typ ?? ""] ?? "uzavírka"}
                    {c.do ? ` do\u00a0${dateShort(c.do)}` : ""}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        {p.drawing ? (
          <div className="draw-hint">
            <span>Klikejte na úseky, které chcete uzavřít ({p.drawnCount}).</span>
            <div className="btn-row">
              <button type="button" className="btn btn--sm btn--primary" disabled={p.drawnCount === 0} onClick={p.onFinishDraw}>
                Uzavřít vybrané
              </button>
              <button type="button" className="btn btn--sm" onClick={p.onToggleDraw}>
                Zrušit
              </button>
            </div>
          </div>
        ) : p.compact ? null : (
          <div className="btn-row">
            <button type="button" className="btn btn--sm" onClick={() => setAll(!all)}>
              {all ? "Méně" : "Celý seznam"}
            </button>
            <button type="button" className="btn btn--sm" onClick={p.onToggleDraw}>
              Nakreslit uzavírku
            </button>
          </div>
        )}
      </section>
      <button type="button" className="card closures-pill" onClick={p.onAskClosures}>
        <span className="lg-dash lg-dash--closed" aria-hidden="true" />
        Dnes {closureCount(p.closures)}
      </button>
      {/* a real field: the question is typed here and the chat opens with it asked */}
      <form
        className="card ask"
        onSubmit={(ev) => {
          ev.preventDefault();
          const t = q.trim();
          if (!t) return p.onAsk();
          p.onAskText(t);
          setQ("");
        }}
      >
        <button type="button" className="ask-mark" aria-label="Otevřít rozhovor s AI" onClick={p.onAsk}>
          <AiMark />
        </button>
        <input
          className="ask-input"
          type="text"
          value={q}
          onChange={(ev) => setQ(ev.target.value)}
          placeholder={`Zeptejte se, třeba: ${p.example}`}
          aria-label="Otázka pro AI"
          enterKeyHint="send"
          autoComplete="off"
        />
        <button type="submit" className="ask-send" aria-label={q.trim() ? "Odeslat otázku" : "Otevřít rozhovor s AI"}>
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      </form>
    </aside>
  );
}

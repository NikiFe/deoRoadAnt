import { useEffect, useRef, useState } from "react";
import { cz, draftKey, roadRef } from "../format";
import type { ChatMsg, ChatView, Draft } from "../types";
import { AiMark, AiText, Sources } from "./Ai";

interface Props {
  view: Exclude<ChatView, "off">;
  confirmed: Set<string>;
  messages: ChatMsg[];
  topics: string[];
  suggestions: string[];
  busy: boolean;
  onSend: (text: string) => void;
  onConfirm: (d: Draft) => void;
  onEditDraft: (d: Draft) => void;
  onExpand: () => void;
  onShrink: () => void;
  onClose: () => void;
}

function AiMessage({
  m,
  confirmed,
  onConfirm,
  onEditDraft,
}: { m: Extract<ChatMsg, { role: "ai" }> } & Pick<Props, "confirmed" | "onConfirm" | "onEditDraft">) {
  const [open, setOpen] = useState(false);
  const checked = m.segs.some((s) => typeof s !== "string");
  return (
    <div className="msg msg--ai">
      <AiMark small />
      <div className="msg-body">
        {m.segs.length ? <AiText segs={m.segs} showRefs={open} /> : null}
        {m.draft ? (
          <div className="draft">
            <strong>Návrh scénáře</strong>
            <span>
              {m.draft.name}
              {roadRef(m.draft.ref) ? `, ${roadRef(m.draft.ref)},` : ""} {m.draft.kind === "pruh" ? "zúžená na jeden pruh" : "úplně uzavřená"} v běžný
              pracovní den.
              {confirmed.has(draftKey(m.draft)) ? "" : " Na mapě je zatím jen náhled, objížďky spočítám po potvrzení."}
            </span>
            {confirmed.has(draftKey(m.draft)) ? (
              <p className="draft-done">✓ Přidáno do scénáře. Výsledek simulace je níže a na mapě.</p>
            ) : (
              <div className="btn-row">
                <button type="button" className="btn btn--ai" onClick={() => onConfirm(m.draft!)}>
                  Potvrdit a spočítat
                </button>
                <button type="button" className="btn" onClick={() => onEditDraft(m.draft!)}>
                  Upravit
                </button>
              </div>
            )}
          </div>
        ) : null}
        {m.note ? <p className="msg-note">{cz(m.note)}</p> : null}
        {m.engine ? (
          <p className="msg-engine">{m.engine === "ai" ? "Formuloval jazykový model, čísla ověřena proti\u00a0datům" : "Spočítaly modely strojového učení z dat, bez jazykového\u00a0modelu"}</p>
        ) : null}
        {checked && m.sources.length ? (
          <>
            <button type="button" className="link msg-check" aria-expanded={open} onClick={() => setOpen(!open)}>
              ✓ všechna čísla sedí s daty, {open ? "skrýt podklady" : "ukázat podklady"}
            </button>
            {open ? <Sources items={m.sources} /> : null}
          </>
        ) : null}
      </div>
    </div>
  );
}

export default function Chat(p: Props) {
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  // an edge fades only while there is more to scroll that way, so a line cut by the edge fades out
  // instead of showing as a sliced strip, and nothing is dimmed at rest
  const edges = () => {
    const b = body.current;
    if (!b) return;
    b.dataset.top = b.scrollTop > 2 ? "1" : "";
    b.dataset.bottom = b.scrollTop + b.clientHeight < b.scrollHeight - 2 ? "1" : "";
  };
  useEffect(() => {
    input.current?.focus();
  }, [p.view]);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
    edges();
  }, [p.messages.length]);
  const send = (t: string) => {
    if (!t.trim() || p.busy) return;
    p.onSend(t.trim());
    setText("");
  };
  return (
    <aside className={p.view === "okno" ? "chat chat--window" : "card chat chat--drawer"} aria-label="Rozhovor s AI">
      <div className="chat-head">
        <AiMark />
        <strong>Rozhovor</strong>
        <span className="chat-topics">
          {p.topics.map((t) => (
            <span key={t} className="topic">
              {t}
            </span>
          ))}
        </span>
        {p.view === "panel" ? (
          <button type="button" className="btn btn--sm head-btn" onClick={p.onExpand}>
            <span className="lbl-wide">Rozšířit</span>
            <span className="lbl-narrow">Ukázat mapu</span>
          </button>
        ) : (
          <button type="button" className="btn btn--sm head-btn" onClick={p.onShrink}>
            <span className="lbl-wide">Zmenšit</span>
            <span className="lbl-narrow">Skrýt mapu</span>
          </button>
        )}
        <button type="button" className="icon-btn" aria-label="Zavřít rozhovor" onClick={p.onClose}>
          ✕
        </button>
      </div>
      <div ref={body} className="chat-body" onScroll={edges}>
        {p.messages.length === 0 ? (
          <p className="muted chat-empty">
            Ptejte se na ulice, uzavírky nebo na to, co by změnila úprava ulice. Odpovědi stojí na číslech z modelů
            a každé číslo ukážu i s podkladem.
          </p>
        ) : null}
        {p.messages.map((m) =>
          m.role === "user" ? (
            <p key={m.id} className="msg msg--user">
              {m.text}
            </p>
          ) : m.role === "system" ? (
            <p key={m.id} className="msg msg--system">
              {cz(m.text)}
            </p>
          ) : (
            <AiMessage key={m.id} m={m} confirmed={p.confirmed} onConfirm={p.onConfirm} onEditDraft={(d) => { p.onEditDraft(d); setText(`${d.kind === "pruh" ? "Zúž" : "Zavři"} ${d.name} `); input.current?.focus(); }} />
          ),
        )}
        {p.busy ? <p className="msg msg--system">Počítám…</p> : null}
        <div ref={end} />
      </div>
      <div className="chat-foot">
        {p.suggestions.length ? (
          <div className="suggest">
            {p.suggestions.map((s) => (
              <button key={s} type="button" className="suggest-btn" onClick={() => send(s)}>
                {s}
              </button>
            ))}
          </div>
        ) : null}
        <form
          className="chat-input"
          onSubmit={(e) => {
            e.preventDefault();
            send(text);
          }}
        >
          <label htmlFor="chat-q" className="sr-only">
            Otázka pro AI
          </label>
          <input
            id="chat-q"
            ref={input}
            type="text"
            placeholder="Napište otázku"
            value={text}
            onChange={(e) => setText(e.target.value)}
            autoComplete="off"
          />
          <button type="submit" className="send-btn" aria-label="Odeslat otázku" disabled={!text.trim()}>
            <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
              <path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </form>
      </div>
    </aside>
  );
}

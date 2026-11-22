import { cz } from "../format";
import type { Seg } from "../types";

/** The slanted violet mark: the only branding the assistant gets. */
export function AiMark({ small }: { small?: boolean }) {
  return (
    <span className={small ? "ai-mark ai-mark--small" : "ai-mark"} aria-label="AI">
      AI
    </span>
  );
}

/** AI text where every number is a checked pill; footnote numbers appear once sources are open. */
export function AiText({ segs, showRefs }: { segs: Seg[]; showRefs?: boolean }) {
  return (
    <p className="ai-text">
      {segs.map((s, i) =>
        typeof s === "string" ? (
          <span key={i}>{cz(s)}</span>
        ) : (
          <span key={i} className="pill" title="Číslo sedí s daty">
            {s.num}&nbsp;✓{showRefs && s.src ? <sup>{s.src}</sup> : null}
          </span>
        ),
      )}
    </p>
  );
}

export function Sources({ items }: { items: string[] }) {
  return (
    <ol className="sources">
      {items.map((t, i) => (
        <li key={i}>
          {cz(t)} <span className="ok">✓</span>
        </li>
      ))}
    </ol>
  );
}

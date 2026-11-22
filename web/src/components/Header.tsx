import { memo, useEffect, useState, type ReactNode } from "react";
import { clock } from "../format";
import { LAYERS, type ThemeName } from "../types";

export function Logo({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="-10 -10 130 132" role="img" aria-label="NIL">
      <g transform="translate(24 0) skewX(-12)">
        <path
          d="M0,100 V58 A18,18 0 0 1 36,58 V100 A12,12 0 0 0 60,100 V46 V100 A12,12 0 0 0 84,100 V0"
          fill="none"
          stroke="currentColor"
          strokeWidth="12"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="60" cy="24" r="9" className="logo-dot" />
      </g>
    </svg>
  );
}

interface Props {
  theme: ThemeName;
  setTheme: (t: ThemeName) => void;
  layer: number;
  setLayer: (i: number) => void;
  /** the map shows the scenario or the replay, not a perception layer: no layer looks active */
  layerIdle: boolean;
  streetNames: string[];
  onSearch: (name: string) => boolean;
  replayOn: boolean;
  replayLabel: string | null;
  onReplay: () => void;
  onAbout: () => void;
  demosOpen: boolean;
  onDemos: () => void;
  demos: ReactNode;
}

/** The search's suggestions: some 1 300 street names, drawn once and not again with every replay hour. */
const StreetList = memo(function StreetList({ names }: { names: string[] }) {
  return (
    <datalist id="street-names">
      {names.map((n) => (
        <option key={n} value={n} />
      ))}
    </datalist>
  );
});

export default function Header(p: Props) {
  const [q, setQ] = useState("");
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 30_000);
    return () => clearInterval(t);
  }, []);
  return (
    <header className="topbar">
      <div className="brand">
        <Logo />
        <span className="brand-name">deoRoadAnt</span>
      </div>
      <form
        className="search"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          if (p.onSearch(q)) {
            setQ("");
            (document.activeElement as HTMLElement | null)?.blur();
          }
        }}
      >
        <label htmlFor="q" className="sr-only">
          Hledat ulici
        </label>
        <input
          id="q"
          type="search"
          list="street-names"
          placeholder="Hledat ulici"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            // picking from the suggestion list fills the whole name: jump straight there
            if (p.streetNames.includes(e.target.value) && p.onSearch(e.target.value)) {
              setQ("");
              e.target.blur();
            }
          }}
        />
        <StreetList names={p.streetNames} />
      </form>
      <div className={p.layerIdle ? "seg seg--idle" : "seg"} role="group" aria-label="Vrstva vnímání">
        {LAYERS.map((l, i) => (
          <button
            key={l.key}
            type="button"
            aria-pressed={!p.layerIdle && p.layer === i}
            title={p.layerIdle ? "Zpět na mapu vnímání" : undefined}
            onClick={() => p.setLayer(i)}
          >
            {l.label}
          </button>
        ))}
      </div>
      <span className="demos-anchor">
        <button type="button" className="replay-toggle" aria-expanded={p.demosOpen} aria-haspopup="menu" onClick={p.onDemos} aria-label="Ukázky" title="Ukázky na jedno kliknutí">
          {/* four tiles: a menu of examples (a play triangle would read as the replay) */}
          <svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true">
            <rect x="2" y="2" width="5" height="5" rx="1.2" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <rect x="9" y="2" width="5" height="5" rx="1.2" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <rect x="2" y="9" width="5" height="5" rx="1.2" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <rect x="9" y="9" width="5" height="5" rx="1.2" fill="none" stroke="currentColor" strokeWidth="1.5" />
          </svg>
          <span className="replay-label">Ukázky</span>
        </button>
        {p.demos}
      </span>
      <button type="button" className="replay-toggle" aria-pressed={p.replayOn} onClick={p.onReplay} aria-label="Provoz v čase" title="Provoz v čase podle čidel">
        <svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="8" cy="8" r="6.3" fill="none" stroke="currentColor" strokeWidth="1.6" />
          <path d="M8 4.6V8l2.4 1.6" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
        <span className="replay-label">Provoz v čase</span>
      </button>
      <button
        type="button"
        className="icon-btn icon-btn--info theme-icon"
        aria-label={p.theme === "light" ? "Přepnout na tmavý vzhled" : "Přepnout na světlý vzhled"}
        title={p.theme === "light" ? "Tmavý vzhled" : "Světlý vzhled"}
        onClick={() => p.setTheme(p.theme === "light" ? "dark" : "light")}
      >
        {p.theme === "light" ? (
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M13.2 10.2A5.6 5.6 0 0 1 5.8 2.8a5.6 5.6 0 1 0 7.4 7.4Z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
          </svg>
        ) : (
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
        )}
      </button>
      <div className="seg seg--end" role="group" aria-label="Vzhled">
        <button type="button" aria-pressed={p.theme === "light"} onClick={() => p.setTheme("light")}>
          Světlý
        </button>
        <button type="button" aria-pressed={p.theme === "dark"} onClick={() => p.setTheme("dark")}>
          Tmavý
        </button>
      </div>
      {p.replayLabel ? (
        <span className="clock clock--replay">záznam: {p.replayLabel}</span>
      ) : (
        <time className="clock" dateTime={now.toISOString()}>
          {clock(now)}
        </time>
      )}
      <button type="button" className="icon-btn icon-btn--info" aria-label="O nástroji a přesnosti modelů" title="O nástroji" onClick={p.onAbout}>
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="8" cy="8" r="6.6" fill="none" stroke="currentColor" strokeWidth="1.5" />
          <path d="M8 7.2v4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          <circle cx="8" cy="4.9" r="1" fill="currentColor" />
        </svg>
      </button>
    </header>
  );
}

import { useEffect } from "react";
import { dayLabel, fmt0 } from "../format";
import type { SensorNow } from "../types";

interface Props {
  days: string[];
  day: number;
  hour: number;
  playing: boolean;
  unusual: SensorNow[];
  /** the day's traffic against the usual one, hour by hour (flow.ts dayCurve) */
  curve: { usual: number[]; day: (number | null)[] };
  /** all measuring sensors together against their usual hour */
  city: number | null;
  /** each day is a weekend day or a holiday: its usual is the weekend's */
  weekends: boolean[];
  /** a closure held on the day replayed (drawn on the map) */
  closed: boolean;
  setDay: (d: number) => void;
  setHour: (h: number) => void;
  setPlaying: (p: boolean) => void;
  onSensor: (s: SensorNow) => void;
  onClose: () => void;
}

const W = 230;
const H = 30;

/** The day's traffic drawn along the hour slider: that day solid, a usual day dashed, the hour marked. */
function DayLine({ curve, hour }: { curve: Props["curve"]; hour: number }) {
  const max = Math.max(1, ...curve.usual, ...curve.day.map((v) => v ?? 0)) * 1.08;
  const x = (h: number) => (h / 23) * W;
  const y = (v: number) => H - (v / max) * (H - 2);
  const usual = curve.usual.map((v, h) => `${h ? "L" : "M"}${x(h).toFixed(1)},${y(v).toFixed(1)}`).join("");
  // the measured day, in runs: an hour nobody measured breaks the line
  const runs: string[] = [];
  let cur = "";
  curve.day.forEach((v, h) => {
    if (v == null) {
      if (cur) runs.push(cur);
      cur = "";
      return;
    }
    cur += `${cur ? "L" : "M"}${x(h).toFixed(1)},${y(v).toFixed(1)}`;
  });
  if (cur) runs.push(cur);
  const area = runs.map((r) => {
    const pts = r.slice(1).split(/[ML]/).map((p) => p.split(",").map(Number));
    return `${r}L${pts[pts.length - 1][0]},${H}L${pts[0][0]},${H}Z`;
  });
  return (
    <svg className="day-line" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
      {area.map((d, i) => (
        <path key={`a${i}`} d={d} className="day-area" />
      ))}
      {runs.map((d, i) => (
        <path key={`l${i}`} d={d} className="day-day" vectorEffect="non-scaling-stroke" />
      ))}
      {/* the usual day on top: on an ordinary day the two lines coincide and the dashes must still show */}
      <path d={usual} className="day-usual" vectorEffect="non-scaling-stroke" />
      <line x1={x(hour)} x2={x(hour)} y1={0} y2={H} className="day-now" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/** All sensors together against the usual hour of that kind of day (a holiday counts as a weekend day). */
function cityLine(city: number | null, weekend: boolean) {
  if (city == null) return <span className="muted">V tuto hodinu čidla neměřila.</span>;
  const pct = Math.round((city - 1) * 100);
  const usual = weekend ? "o víkendu a svátcích" : "ve všední den";
  if (Math.abs(pct) < 5) return <span>Ve městě jezdí tolik aut, kolik obvykle {usual}.</span>;
  return (
    <span>
      Ve městě jezdí{" "}
      <strong className={pct > 0 ? "up-txt" : "down-txt"}>
        o {fmt0(Math.abs(pct))}{"\u00a0%"} {pct > 0 ? "víc" : "méně"}
      </strong>{" "}
      aut než obvykle {usual}.
    </span>
  );
}

export default function ReplayBar(p: Props) {
  // play: one hour per second and a quarter, continuing into the next day
  useEffect(() => {
    if (!p.playing) return;
    const t = setInterval(() => {
      if (p.hour < 23) p.setHour(p.hour + 1);
      else if (p.day < p.days.length - 1) {
        p.setDay(p.day + 1);
        p.setHour(0);
      } else p.setPlaying(false);
    }, 1250);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p.playing, p.hour, p.day, p.days.length]);

  return (
    <section className="card replay" aria-label="Provoz v čase">
      <div className="replay-row">
        <button type="button" className="btn btn--sm play" aria-label={p.playing ? "Pozastavit" : "Přehrát"} onClick={() => p.setPlaying(!p.playing)}>
          {p.playing ? (
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <rect x="2.5" y="2" width="3" height="10" rx="1" fill="currentColor" />
              <rect x="8.5" y="2" width="3" height="10" rx="1" fill="currentColor" />
            </svg>
          ) : (
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <path d="M3.5 2.2v9.6a.6.6 0 0 0 .9.5l7.6-4.8a.6.6 0 0 0 0-1L4.4 1.7a.6.6 0 0 0-.9.5Z" fill="currentColor" />
            </svg>
          )}
        </button>
        <label className="sr-only" htmlFor="replay-day">
          Den
        </label>
        <select id="replay-day" value={p.day} onChange={(e) => p.setDay(Number(e.target.value))}>
          {p.days.map((d, i) => (
            <option key={d} value={i}>
              {dayLabel(d)}
              {/* a weekday the city counts as a weekend: a public holiday */}
              {p.weekends[i] && ![0, 6].includes(new Date(`${d}T12:00:00`).getDay()) ? ", svátek" : ""}
            </option>
          ))}
        </select>
        <span className="replay-time">
          {p.hour}:00<span className="replay-to"> až {p.hour + 1}:00</span>
        </span>
        <div className="replay-slider">
          <div className="day-line-box">
            <DayLine curve={p.curve} hour={p.hour} />
          </div>
          <label className="sr-only" htmlFor="replay-hour">
            Hodina
          </label>
          <input id="replay-hour" type="range" min={0} max={23} step={1} value={p.hour} onChange={(e) => p.setHour(Number(e.target.value))} />
          <div className="replay-ticks" aria-hidden="true">
            {/* every six hours, each under its own spot on the track (the thumb is 16 px wide) */}
            {[0, 6, 12, 18].map((h) => (
              <span key={h} style={{ left: `calc(${(h / 23) * 100}% - ${(h / 23) * 16}px + 8px)` }}>
                {h}:00
              </span>
            ))}
          </div>
        </div>
        <button type="button" className="icon-btn" aria-label="Zavřít přehrávání" onClick={p.onClose}>
          ✕
        </button>
      </div>
      <div className="replay-foot">
        <span className="lg-item flow-key">
          <span className="flow-ramp" aria-hidden="true" />
          <span>{"50 až 2\u00a0000 aut za hodinu"}</span>
        </span>
        <span className="lg-item">
          <span className="car-dot" aria-hidden="true" />
          jedoucí auta
        </span>
        <span className="lg-item">
          <span className="day-key" aria-hidden="true" />
          ten den
          <span className="day-key day-key--usual" aria-hidden="true" />
          obvyklý den
        </span>
        {p.closed ? (
          <span className="lg-item">
            <span className="lg-dash lg-dash--closed" aria-hidden="true" />
            uzavřeno
          </span>
        ) : null}
        <span className="lg-item">
          <span className="dot dot--less" aria-hidden="true" />
          <span className="dot dot--usual" aria-hidden="true" />
          <span className="dot dot--more" aria-hidden="true" />
          čidla: méně, obvykle, víc
        </span>
        <span className="replay-sep" aria-hidden="true" />
        {cityLine(p.city, p.weekends[p.day])}
        {p.unusual.length ? (
          <>
            <span className="muted unusual-lead">Nejvíc jinak:</span>
            {p.unusual.slice(0, 3).map((s) => (
              <button key={s.site.id} type="button" className="unusual" onClick={() => p.onSensor(s)} title={s.site.name}>
                {s.site.name.replace(/ \(křižovatka [^)]+\)$/, "")}{" "}
                <strong className={s.ratio! > 1 ? "up-txt" : "down-txt"}>
                  {s.ratio! > 1 ? "+" : "−"}
                  {fmt0(Math.abs((s.ratio! - 1) * 100))}{"\u00a0%"}
                </strong>
              </button>
            ))}
          </>
        ) : null}
      </div>
    </section>
  );
}

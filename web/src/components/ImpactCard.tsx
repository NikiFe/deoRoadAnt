import { useScrollMore } from "../useScrollMore";
import MoreBelow from "./MoreBelow";
import { fmt1, fmtEstimate, points, signed } from "../format";
import type { ImpactStreet, MapView, ScenarioResult } from "../types";

interface Props {
  result: ScenarioResult | null;
  busy: boolean;
  waiting: boolean;
  error: string | null;
  view: MapView;
  setView: (v: MapView) => void;
  onStreet: (s: ImpactStreet) => void;
}

function Row({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="kv">
      <span className="kv-label">{label}</span>
      <span className="kv-value">
        {value}
        {sub ? <span className="kv-sub"> {sub}</span> : null}
      </span>
    </div>
  );
}

const signedEst = (n: number) => signed(n, fmtEstimate);

/** One street: its biggest change, and the opposite change elsewhere on it when that matters. */
function StreetRow({ s, onClick }: { s: ImpactStreet; onClick: () => void }) {
  const also = s.elsewhere != null ? `Jinde na téže ulici ${s.elsewhere > 0 ? "přibude" : "ubude"} ${fmtEstimate(Math.abs(s.elsewhere))} aut za den.` : undefined;
  return (
    <button type="button" className="impact-row" onClick={onClick} title={also}>
      <span className={s.delta > 0 ? "sw sw--more" : "sw sw--less"} aria-hidden="true" />
      <span className="impact-name">{s.name}</span>
      {s.elsewhere != null ? (
        <span className="impact-also">
          <span className="sr-only">{also}</span>
          <span aria-hidden="true">jinde {signedEst(s.elsewhere)}</span>
        </span>
      ) : null}
      <span className="impact-num">{signedEst(s.delta)}</span>
    </button>
  );
}

/** The streets the card lists on its perception side, at most four each way: the map names the same ones. */
export function perceptionRows(r: ScenarioResult) {
  return {
    worse: r.perception.filter((x) => x.klid <= -0.3).slice(0, 4),
    better: r.perception.filter((x) => x.klid >= 0.3).reverse().slice(0, 4),
  };
}

/** Streets whose calm from traffic moves, worst or best first; a click shows the street. */
function PerceptionList({ title, rows, onStreet }: { title: string; rows: ScenarioResult["perception"]; onStreet: (s: ImpactStreet) => void }) {
  if (!rows.length) return null;
  return (
    <div className="impact-list">
      <p className="impact-h">{title}</p>
      {rows.map((x) => (
        <button
          key={x.name}
          type="button"
          className="impact-row"
          onClick={() => onStreet({ name: x.name, edge_id: x.edges[0], base: 0, new: 0, delta: 0, edges: x.edges })}
        >
          {/* the same ring as the street's label on the map */}
          <span className="ring" aria-hidden="true" />
          <span className="impact-name">{x.name}</span>
          <span className="impact-num">{x.klid > 0 ? "+" : "\u2212"}{points(x.klid)}</span>
        </button>
      ))}
    </div>
  );
}

export default function ImpactCard(p: Props) {
  const r = p.result;
  const t = r?.totals;
  const vkm = t ? ((t.vehicle_km_new - t.vehicle_km_base) / t.vehicle_km_base) * 100 : 0;
  // on short screens the card scrolls inside itself; its foot says so and scrolls on a click
  const { ref: box, more, down } = useScrollMore<HTMLElement>([r, p.view]);
  return (
    <section ref={box} className="card impact" aria-label="Dopad scénáře" aria-busy={p.busy}>
      <div className="card-head">
        <strong>Dopad scénáře</strong>
        {r ? (
          <div className="seg seg--small" role="group" aria-label="Co ukazuje mapa">
            <button type="button" aria-pressed={p.view === "dopad"} onClick={() => p.setView("dopad")}>
              Doprava
            </button>
            <button type="button" aria-pressed={p.view === "vnimani"} onClick={() => p.setView("vnimani")}>
              Vnímání
            </button>
          </div>
        ) : null}
      </div>

      {p.busy ? (
        <div className="impact-busy">
          <span className="bar" aria-hidden="true" />
          <span className="muted small">
            {p.waiting ? "Simulace si připravuje výchozí stav, chvíli to potrvá…" : "Počítám, kudy pojedou auta jinudy…"}
          </span>
        </div>
      ) : null}
      {p.error ? <p className="small impact-error">{p.error}</p> : null}

      {r && t && !p.busy ? (
        <>
          {p.view === "dopad" ? (
            <div className="kv-list">
              <Row label="Jízdy autem se prodlouží" value={`${fmtEstimate(t.trips_slower)}`} sub={`o ${fmt1(t.avg_delay_min)} min`} />
              <Row label="Přejde na MHD, kolo, pěšky" value={`${fmtEstimate(t.trips_shifted)} jízd`} />
              <Row label="Najeté km autem ve městě" value={signed(vkm, fmt1) + "\u00a0%"} />
            </div>
          ) : null}
          {p.view === "dopad" && vkm < 0 && t.trips_slower > 0 ? (
            // fewer km in all although trips get longer: the trips that leave the car weigh more
            <p className="muted tiny">Část lidí nechá auto doma, proto celkem méně km.</p>
          ) : null}

          {p.view === "dopad" ? (
            <>
              {r.more.length ? (
                <div className="impact-list">
                  <p className="impact-h">Nejvíc aut navíc za pracovní den</p>
                  {r.more.slice(0, 3).map((s) => (
                    <StreetRow key={s.name} s={s} onClick={() => p.onStreet(s)} />
                  ))}
                </div>
              ) : null}
              {r.less.length ? (
                <div className="impact-list">
                  <p className="impact-h">Méně aut</p>
                  {r.less.slice(0, 3).map((s) => (
                    <StreetRow key={s.name} s={s} onClick={() => p.onStreet(s)} />
                  ))}
                </div>
              ) : null}
              {r.wear.length ? (
                <div className="impact-list">
                  <p className="impact-h">Nákladní auta podle správce silnice, km za den</p>
                  {[...r.wear].sort((a, b) => Math.abs(b.truck_km_delta) - Math.abs(a.truck_km_delta)).map((w) => (
                    <div key={w.administrator} className="impact-row impact-row--static">
                      <span className="impact-name">{w.administrator}</span>
                      <span className="impact-num">
                        {signedEst(w.truck_km_delta)} km
                        {w.pct != null && Math.abs(w.pct) >= 0.1 ? <span className="kv-sub"> ({signed(w.pct, fmt1)} %)</span> : null}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
            </>
          ) : (
            // the perception side of the same scenario: where calm from traffic moves most
            <>
              <PerceptionList title="Klid od dopravy se zhorší" rows={perceptionRows(r).worse} onStreet={p.onStreet} />
              <PerceptionList title="Klid od dopravy se zlepší" rows={perceptionRows(r).better} onStreet={p.onStreet} />
              {!r.perception.some((x) => Math.abs(x.klid) >= 0.3) ? (
                <p className="small muted">Vnímání ulic se tu podle modelu znatelně nezmění.</p>
              ) : null}
              <p className="muted tiny">Body na stupnici od 0 do 100 podle modelu vnímání. Klid od dopravy ukazuje na mapě vrstva Hluk.</p>
            </>
          )}
        </>
      ) : null}
      {more ? <MoreBelow onClick={down} /> : null}
    </section>
  );
}

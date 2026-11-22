import { LAYERS, type MapView } from "../types";

const LOW = ["příjemná", "bezpečná", "chladná", "klidná"];
const HIGH = ["nepříjemná", "nebezpečná", "rozpálená", "hlučná"];

/** The map's key: "vybraná", "návrh AI" and "zvýraznila AI" show only while the map has them. */
export default function Legend(p: {
  layer: number;
  view: MapView;
  /** a scenario result is on the map; and what it holds: a closed street, a narrowed one */
  scenario: boolean;
  closed: boolean;
  narrowed: boolean;
  /** a note on the map points at one of today's closures (a red ring) */
  closedNote: boolean;
  /** today's list has restrictions (parking, a closed sidewalk), drawn as a thin line */
  restrictions: boolean;
  selected: boolean;
  draft: boolean;
  highlight: boolean;
}) {
  const { layer, view, scenario, selected, draft, highlight } = p;
  // today's real closures are not part of the simulation: with a scenario on the map they are drawn faded
  const today = (
    <span className="lg-item" title="Simulace s dnešními uzavírkami nepočítá.">
      {p.closedNote ? <span className="lg-ring" aria-hidden="true" /> : null}
      <span className="lg-dash lg-dash--closed lg-dash--faded" aria-hidden="true" />
      {/* the restrictions fade with them: one key for both (a phone keeps it short) */}
      {/* one piece of text: a flex gap must not open between "uzavírky" and "a omezení" */}
      <span>
        dnešní uzavírky{p.restrictions ? <span className="lg-opt"> a omezení</span> : null}
      </span>
      <span className="sr-only">, simulace s nimi nepočítá</span>
    </span>
  );
  const sel = selected ? (
    <span className="lg-item">
      <span className="lg-sel" aria-hidden="true" />
      vybraná
    </span>
  ) : null;
  if (view === "dopad") {
    return (
      <div className="legend card" aria-label="Legenda">
        <span className="lg-item">
          <span className="lg-title">Dopad scénáře:</span>
          <span className="lg-line lg-line--more" aria-hidden="true" />
          víc aut
        </span>
        <span className="lg-item">
          <span className="lg-line lg-line--less" aria-hidden="true" />
          méně aut
        </span>
        {/* on a phone the key keeps to the colours: line widths explain themselves */}
        <span className="lg-item lg-opt">
          <span className="lg-widths lg-widths--more" aria-hidden="true">
            <span style={{ height: 2 }} />
            <span style={{ height: 4 }} />
            <span style={{ height: 7 }} />
          </span>
          velikost změny
        </span>
        {/* only what the scenario holds, so the key stays short */}
        {p.closed ? (
          <span className="lg-item">
            <span className="lg-dash lg-dash--closed" aria-hidden="true" />
            uzavřená
          </span>
        ) : null}
        {p.narrowed ? (
          <span className="lg-item">
            <span className="lg-dots" aria-hidden="true" />
            zúžená
          </span>
        ) : null}
        {today}
        {sel}
        {highlight ? (
          <span className="lg-item">
            <span className="lg-sel lg-sel--ai" aria-hidden="true" />
            zvýraznila AI
          </span>
        ) : null}
      </div>
    );
  }
  return (
    <div className="legend card" aria-label="Legenda">
      <span className="lg-item">
        <span className="lg-title">{LAYERS[layer].label}:</span> {LOW[layer]}
        <span className="lg-scale" aria-hidden="true">
          {[0, 1, 2, 3, 4].map((i) => (
            <span key={i} style={{ background: `var(--s${i})` }} />
          ))}
        </span>
        {HIGH[layer]}
      </span>
      <span className="lg-item">
        <span className="lg-widths" aria-hidden="true">
          <span style={{ height: 2 }} />
          <span style={{ height: 4 }} />
          <span style={{ height: 6 }} />
          <span style={{ height: 8 }} />
        </span>
        aut za pracovní den
      </span>
      {sel}
      {/* the rings mark today's closures at city zoom; with a scenario they give way to it */}
      {/* closed and restricted wrap together: "omezení" alone on a second row reads as an orphan */}
      <span className="lg-group">
        {!scenario || p.closed ? (
          <span className="lg-item">
            {scenario ? null : <span className="lg-ring" aria-hidden="true" />}
            <span className="lg-dash lg-dash--closed" aria-hidden="true" />
            uzavřená
          </span>
        ) : null}
        {!scenario && p.restrictions ? (
          <span className="lg-item" title="Omezené stání, uzavřený chodník a podobně: silnice zůstává průjezdná.">
            <span className="lg-dash lg-dash--restricted" aria-hidden="true" />
            omezení
          </span>
        ) : null}
      </span>
      {scenario && p.narrowed ? (
        <span className="lg-item">
          <span className="lg-dots" aria-hidden="true" />
          zúžená
        </span>
      ) : null}
      {scenario ? today : null}
      {draft ? (
        <span className="lg-item">
          <span className="lg-dash lg-dash--ai" aria-hidden="true" />
          návrh AI
        </span>
      ) : null}
      {highlight ? (
        <span className="lg-item">
          <span className="lg-sel lg-sel--ai" aria-hidden="true" />
          zvýraznila AI
        </span>
      ) : null}
    </div>
  );
}

import { useEffect, useRef, useState } from "react";
import { cz, fmt0, fmt1, monthOf, plural } from "../format";

/** "13 bodů": model errors to whole points, like every other estimate. */
const pointsWhole = (v: number) => `${fmt0(v)} ${plural(Math.round(v), "bod", "body", "bodů")}`;
import { useScrollMore } from "../useScrollMore";
import { Logo } from "./Header";
import MoreBelow from "./MoreBelow";

interface About {
  traffic: { median_err_pct: number; loop_junctions: number | null; loop_within_1_5: number };
  perception: Record<string, { r2: number; mae_points: number }>;
  simulation: {
    median_err_pct: number | null;
    replay_event: string | null;
    replay_sign_agreement: number | null;
    replay_clear_junctions: number | null;
    replay_period?: string | null;
    replay_sites: { name: string; observed_pct: number; simulated_pct: number; far_share?: number | null }[];
  };
  ai: { usd: number; calls: number; cache_hits?: number };
  reasons?: { usd: number; texts: number };
  profiles?: { usd: number; streets: number; calls?: number };
}

const SOURCES = [
  "čidla na křižovatkách (Invipo)",
  "čidla CITIQ a Telraam",
  "celostátní sčítání dopravy ŘSD 2025",
  "pocitové mapy Olomouce 2015 až 2025",
  "vrstvy města: obyvatelé, budovy, lampy, chodníky",
  "mikrozóny města",
  "dopravní uzavírky města a události NDIC",
  "nehody Policie ČR",
  "jízdní řády DPMO",
  "mapa výšky korun stromů (Meta a WRI)",
  // the trees from the aerial photo (gpu/trees) never reached the model: their GPU run was lost
  "OpenStreetMap",
];

const usd = (v: number) => `${v.toLocaleString("cs-CZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}\u00a0USD`;

type ReplaySite = { name: string; observed_pct: number; simulated_pct: number; far_share?: number | null };

/** The replayed closure in words, from the validation report (models/validate_closure.py). */
function replayText(sim: About["simulation"], site: ReplaySite | undefined): string {
  const street = (sim.replay_event ?? "").split(",")[0];
  let t = `Přehráli jsme skutečnou uzavírku ulice ${street} ${monthOf(sim.replay_period, "z") ?? "z roku 2026"}`;
  if (site) {
    t += `. Na nejbližší křižovatce ${site.name} ${site.observed_pct < 0 ? "ubylo" : "přibylo"} ${fmt1(Math.abs(site.observed_pct))}\u00a0% aut`;
    t += Math.abs(site.simulated_pct) < 0.5
      ? ", simulace tam skoro žádnou změnu nevidí"
      : `, simulace ukázala ${site.simulated_pct < 0 ? "úbytek" : "přírůstek"} ${fmt1(Math.abs(site.simulated_pct))}\u00a0%`;
  }
  const n = sim.replay_clear_junctions, agree = sim.replay_sign_agreement;
  if (n && n >= 2 && agree != null) {
    t += `. Na ${n} křižovatkách se provoz jasně změnil a simulace u ${Math.round(agree * n)} z nich odhadla správný směr`;
  }
  return `${t}. Řidiče, kteří se oblasti vyhnou už z dálky nebo cestu vynechají, simulace nepočítá.`;
}

export default function AboutDialog({ onClose }: { onClose: () => void }) {
  const [a, setA] = useState<About | null>(null);
  const close = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    close.current?.focus();
    fetch("/svc/about")
      .then((r) => (r.ok ? r.json() : null))
      .then(setA)
      .catch(() => setA(null));
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const p = a?.perception;
  const site = a?.simulation.replay_sites?.[0];
  const { ref: box, more, down } = useScrollMore<HTMLDivElement>([a]);
  return (
    <div className="modal-back" onClick={onClose}>
      <div ref={box} className="card modal" role="dialog" aria-modal="true" aria-labelledby="about-title" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <Logo size={34} />
          <div>
            <h2 id="about-title">deoRoadAnt</h2>
            <p className="muted small">Tým NIL, Hackathon Olomouckého kraje 2026</p>
          </div>
          <button ref={close} type="button" className="icon-btn" aria-label="Zavřít" onClick={onClose}>
            ✕
          </button>
        </div>

        <section>
          <h3>Co mapa ukazuje</h3>
          <p>
            Šířka čáry je počet aut za pracovní den podle modelu dopravy. Barva říká, jak lidé ulici vnímají: model se
            učil z pocitových map Olomouce a z toho, co je kolem ulice, takže skóre má každá ulice, i ta, kam nikdo
            značku nedal.
          </p>
        </section>

        <section>
          <h3>Jak přesné to je</h3>
          <dl className="about-grid">
            {/* whole sentences: on a phone each one stands under its heading, so it starts with a capital */}
            <dt>Model dopravy</dt>
            <dd>
              {cz(
                `Od sčítání se liší typicky o ${a ? a.traffic.median_err_pct : "…"}\u00a0%` +
                  (a?.traffic.loop_junctions
                    ? `, na ${a.traffic.loop_junctions} křižovatkách s čidly, které model neviděl, je ${a.traffic.loop_within_1_5}\u00a0% odhadů v rozmezí 0,67× až 1,5×`
                    : "") +
                  ".",
              )}
            </dd>
            <dt>Model vnímání</dt>
            <dd>
              {cz(
                `Pohoda se plete průměrně o ${p?.overall_neg ? pointsWhole(p.overall_neg.mae_points) : "…"} ze 100, bezpečí v noci o ` +
                  `${p?.fear_night ? pointsWhole(p.fear_night.mae_points) : "…"}; ověřeno na čtvrtích, které při učení neviděl.`,
              )}
            </dd>
            <dt>Klid od dopravy</dt>
            <dd>
              {cz(
                "Počítá se z hluku silnice podle metodiky RLS-90 (provoz, podíl nákladních aut a povolená rychlost): 45 dB a méně je plný klid, 75 dB a více žádný. Pocitová mapa z roku 2015 má na naučení skóre příliš málo značek, mění ho proto nejvýš o 10 bodů.",
              )}
            </dd>
            <dt>Stromy a stín</dt>
            <dd>
              {cz(
                "Stromy přebíráme z otevřené mapy výšky stromů (Meta a WRI, po metrech): počítá se koruna vyšší než 3 m. OpenStreetMap zná jen málo olomouckých stromů. Stín jsme spočítali na každém metru ulic pro 15. července, hodinu po hodině. Vrhají ho budovy, jejichž výšku dává počet podlaží v registru budov, a koruny stromů.",
              )}
            </dd>
            <dt>Simulace provozu</dt>
            <dd>
              {a?.simulation.replay_event
                ? cz(replayText(a.simulation, site))
                : "…"}
            </dd>
            <dt>Provoz v čase</dt>
            <dd>
              {cz(
                "Barva a šířka ulice je odhad aut za hodinu. Vychází z denního provozu ulice podle modelu a z toho, jaký podíl dne připadá na tu hodinu na ulicích stejného druhu podle městských čidel. Kolik čidla do 1,2 km naměřila víc nebo méně než obvykle, o tolik se odhad posune. Tečky ukazují pohyb aut: čím víc aut ulice v té hodině nese, tím jsou hustší.",
              )}
            </dd>
          </dl>
        </section>

        <section>
          <h3>Kde pomáhá jazykový model</h3>
          <p>
            Běžné otázky, uzavírky, úpravy ulic, pořadí i vysvětlení počítají pevné postupy přímo z dat. Jazykový model
            Claude dostane jen otázku, kterou postupy nepoznají, spolu s čísly, která smí použít, a každé číslo v jeho
            odpovědi se ověří. Zatím odpověděl {a ? a.ai.calls : "…"}×, celkem za{" "}
            {a ? `${a.ai.usd.toLocaleString("cs-CZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}\u00a0USD` : "…"}.
          </p>
          {a?.reasons?.texts ? (
            <p>
              {cz(
                `Jednorázově také přečetl ${a.reasons.texts.toLocaleString("cs-CZ")} poznámek z pocitových map (proč se lidé na místě bojí, co jim vadí, co by pomohlo) a roztřídil je do důvodů, které schválil člověk. Model vnímání z nich čerpá. Stálo to ${usd(a.reasons.usd)}.`,
              )}
            </p>
          ) : null}
          {a?.profiles?.streets ? (
            <p>
              {cz(
                `Potom napsal profil ${a.profiles.streets.toLocaleString("cs-CZ")} ulic: krátké shrnutí a jejich silné a slabé stránky, jen z listu čísel o ulici (skóre, provoz, okolí, nehody, uzavírky, poznámky lidí). Bod, ve kterém je číslo, jež v listu není, vypadl. ${(a.profiles.calls ?? 0) > a.profiles.streets ? `Stálo to dohromady ${usd(a.profiles.usd)}, i s profily přepsanými po úpravách modelu dopravy.` : `Stálo to ${usd(a.profiles.usd)}.`}`,
              )}
            </p>
          ) : null}
        </section>

        <section>
          <h3>Data</h3>
          {/* each source stays on one line; the line breaks only between them */}
          <p className="about-sources">{SOURCES.map((x) => x.replace(/ /g, "\u00a0")).join(", ")}</p>
          <p className="muted small">Všechna data jsou veřejná. Zdroje i jejich licence uvádí dokumentace projektu.</p>
        </section>
        {more ? <MoreBelow onClick={down} /> : null}
      </div>
    </div>
  );
}

# deoRoadAnt

A map tool for Olomouc city planners: how much traffic each street carries, how the street feels to people, and what happens when a street is closed or redesigned. Team NIL, Hackathon Olomouckého kraje 2026.

## What it does

- **Street map.** Every street drawn with line width by cars per weekday and colour by how people perceive it (overall, at night, in summer heat, noise). Four perception layers, light and dark theme. The noise layer is the street's own traffic noise (RLS-90 from traffic, truck share and speed limit), nudged by the 2015 survey.
- **Trees, shade and sky.** Tree crowns along every street come from an open canopy height map (OpenStreetMap knows few of the city's trees). Shade is computed on every square metre of the streets, hour by hour on a July day, from building heights (floors in the building register) and tree crowns, together with the sky view factor. A job that would add the trees seen in the national aerial photo (DeepForest, in `gpu/trees`) is written but its results were lost with the GPU PC, so the app does not use it.
- **Street panel.** Traffic from the model and the 2025 national count, truck share, administrator, five perception scores, and a profile of the street: a short summary with its strengths and weaknesses, the ones about the active layer first. Claude wrote the 1,111 profiles in batch runs, each from a sheet of the street's own numbers (scores, traffic, surroundings, places nearby, accidents, today's closures, what people wrote in the perception maps); a point with a number not on the sheet was dropped. Sliders for lighting and greenery re-score the street live.
- **Scenarios.** Close a street or cut it to one lane from the panel, by drawing on the map, or by asking in plain Czech. The traffic simulation shows where cars go, how many trips get slower or switch to other modes, how calm from traffic changes, and extra truck kilometres per road administrator (ŘSD, Olomoucký kraj, city).
- **Traffic over time.** The city hour by hour over the last month: every street coloured and sized by its traffic in that hour, dots moving along the streets as the cars, and the junction loops, CITIQ and Telraam counters sized by how far they are off their usual hour. The hour slider doubles as the day's traffic curve against a usual day, and the three junctions furthest off usual are named on the map. A street's hour is its daily traffic times the hour's share on streets of its kind, moved by what the sensors within 1.2 km counted against their usual (`web/src/flow.ts`).
- **Questions.** Fixed workflows answer closures, lane cuts, what-if edits, recommendations, explanations, traffic numbers, rankings, comparisons and administrators without any language model. Only a question none of them recognises goes to Claude, with the numbers prepared beforehand; every number in its answer is checked against the data.
- **Demos.** The "Ukázky" menu runs each prototype with one click: closing Pražská, Masarykova in one lane, more greenery on Dobrovského, where greenery helps most, the sensor replay of the Krapkova detour, and the real Wolkerova closure of October 2026 checked against the junction detectors.
- **About.** The "O nástroji" dialog shows each model's accuracy, read live from the reports, and how much the language model was used.

## Running it

Three processes; the processed data must exist in `data/processed` (see Pipeline).

```bash
cargo run --release -- --port 8787
```

```bash
uv run --directory pipeline uvicorn deoroadant.service.app:app --port 8788
```

```bash
pnpm --dir web dev
```

Open http://localhost:5173. The backend computes the simulation baseline once (cached in `data/processed/sim_baseline.bin`). For the language model fallback put `ANTHROPIC_API_KEY` into `.env`; without it everything else works.

The map draws on animation frames. Where a browser stops delivering them (some embedded browsers after a reload, some screen-capture windows), the app switches to a timer so the map still draws (`web/src/frames.ts`).

## Pipeline

Python 3.13 with uv, in `pipeline/`. Run modules with `uv run python -I -m deoroadant.<module>`.

| Step | Module |
|---|---|
| Download sources | `ingest.*` (one module per source, see `docs/data-sources.md`) |
| Road graph | `features.graph`, `export.network` |
| Count sites | `features.count_sites` |
| Segment features | `features.segment_features`, `features.perception_target` |
| Street names and stretches | `features.names`, `features.stretches` |
| Tree crowns along streets (canopy height map, Meta and WRI) | `features.canopy` |
| July shade and sky view on a 1 m grid | `export.gpu_heights`, then `gpu/sun/sun.py`, then `features.sun` |
| Trees from the aerial photo (GPU; its results were lost) | `export.gpu_tiles`, then `gpu/trees/trees.py`, then `features.trees_aerial` |
| People's reasons (Claude, batch) | `features.reasons` (propose, submit, collect), `features.reasons_edges` |
| Today's closures, cleaned | `features.closures_clean` (called by `export.web_layers`) |
| Traffic model | `models.volume` |
| Perception model | `models.perception` (`--search N` tries N settings per score), noise score `models.noise` |
| Heavy jobs for a GPU PC in one zip | `export.gpu_bundle` (see `gpu/README.md`) |
| Street profiles (Claude, batch) | `features.descriptions` (sheets, submit, collect, verify) |
| Simulation demand | `features.demand` |
| Web layers | `export.web_layers`, `export.sensors` |
| Closure replay check | `models.validate_closure` (needs the backend running) |

## Traffic simulation

Daily car and truck trips run between 330 cells of 400 m and 23 gateways on the city edge (gravity model). Each trip takes the shortest path on slightly noisy, congestion-dependent travel times, and the flows are averaged until they settle. Local streets are driven at 45 % of the speed limit: against the counted road sections, 0.4 to 0.5 fit equally well and 0.65 clearly worse.

A closure moves only the trips whose route used the closed road. They keep their destination and take the cheapest way on the changed network, and the congestion their detours cause is fed back once. A road cut to one lane loses that lane's capacity; where only one lane is left for both directions, drivers wait about 30 s for the green once per stretch. The simulation alone matches the 1,775 counted road pieces weakly (median error 31 %, r² of logs 0.24), so the volumes on the map come from the traffic model and the simulation supplies only the change. Where the simulation carries fewer cars on the closed road than the model, each of its trips there counts for several (the lowest ratio along its route, cars and trucks apart), so no road loses more than the model puts on it.

The traffic model learns from the national count (ŘSD 2025), the city's road sensors and Telraam. A census section is laid only onto the street pieces that run along the counted road, so a side street that merely crosses it does not inherit its count. A road number OSM got wrong is ignored: Velkomoravská is tagged 635;646 but is the I/35, and its sections (about 37,000 vehicles a day on both carriageways) now reach the model, which had read it at less than half of that.

Checks and known limits:

- Real closures checked against the junction loops (`models.validate_closure`): Wolkerova, closed for four weekdays in October 2026 for a railway and tram crossing repair, is the busiest road fully closed in the city's closure records, which we have from September 2026. At the nearest junction, Albertova × Štítného, traffic rose 15.4 % and the simulation expected 21.4 %; of the 11 junctions with a clear change it got the direction right at 7 (mean error 4.2 points over 24 junctions). It misses some, such as Kosmonautů × Wittgensteinova (+13.8 % measured, +2.6 % simulated). Two small residential closures, Šubova and Jižní, show next to no change in the simulation, which fits: the 6.5 % drop measured near Šubova is matched by 12 % of junctions more than 3 km away. Drivers who avoid the whole area or skip the trip are not modelled at all.
- A closure line the city drew beside its street is laid onto the road pieces that run along it and carry its name. Where a main road and a side street share the name, the one running along more of the line wins. For Jižní the loops agree: read as a closure of the main road, the simulation would expect +5.7 % at Brněnská × Hraniční, and the loops measured −2.6 %.
- The detours carry only the trips the simulation can trace through the closed road; it never invents the rest. That is 97 % of the model's traffic for Wolkerova, 74 % for Pražská and 43 % for tř. Kosmonautů, and the scenario summary says so when it is under 80 %. On Wolkerova, the one busy closure with loop data, the simulation already overstates the change at the junctions it gets right (+21.4 % against +15.4 % measured), so raising the rest would not make it more accurate.
- A partial closure is modelled as one lane less; on a road with one lane each way that leaves one alternating lane. Where a parallel street is right beside it, the simulation sends nearly all through traffic there: the partial closure on Selské náměstí puts about 4,000 cars a day on the residential side of the square, which overstates a closure that keeps traffic moving both ways.

## Architecture

- `src/` Rust backend (axum): road graph, routing, the traffic simulation (`assign.rs`), street facts, `/api/*`.
- `pipeline/src/deoroadant/service/` Python service (FastAPI): perception re-scoring, scenario impacts, chat workflows (`router.py`), language model fallback (`llm.py`), `/svc/*`.
- `web/` React and MapLibre app (Vite).

## Tests

```bash
cargo test --release
```

```bash
uv run --directory pipeline pytest -q
```

```bash
pnpm --dir web test
```

## Results

| | |
|---|---|
| Traffic model | median error 18 % against the national count, 28 % over all count sources (out of fold), loops at 30 unseen junctions: median ratio 1.13, 70 % within ×1.5 |
| Perception model | weighted R² 0.49 (overall) with people's reasons as inputs, up from 0.46; at night 0.29, up from 0.24 |
| Simulation | Wolkerova closure, October 2026: direction right at 7 of the 11 junctions that clearly changed; nearest junction +15.4 % measured, +21.4 % simulated |
| Language model use | rules answer the common questions; about $0.02 per fallback answer, cached. One-off batch jobs: sorting 10,445 survey notes into reasons ($6.67) and writing 1,111 street profiles ($48.51 in all, over several runs as the prompt and then the traffic model improved; the last rewrote the 589 profiles whose numbers the model update changed) |

## Presentation

The talk is in `presentation/nahrat/`. Open `index.html` in a browser and press F for full screen; the arrow keys step through it. It is one self-contained file that only needs the two videos in `media/` beside it, and it runs offline. `zaloha/deoRoadAnt-NIL.pdf` is the same talk as a PDF, one page per step, in case HTML cannot be shown.

# deoRoadAnt: data and architecture plan

## Context

deoRoadAnt (spec: `docs/spec.md`, which misspells it "deRoadAnt") correlates Olomouc traffic with perception ("pocitové") maps and road attributes, and simulates how travellers react when the road structure or scenery changes. The repo is empty apart from the spec and `docs/datasets.json` (35 organiser datasets). This plan judges every supplied dataset, adds open data found on the organisers' own servers and elsewhere, and fixes the architecture. Nothing is committed or downloaded yet.

**Hard constraints (hackathon rules, read from the rules PDF):**
- Upload project + presentation by **Sun 22 Nov 2026, 12:00**. Demo is a recorded video.
- Must use the Olomouc sensor-network data; any other *publicly available* data is allowed; data only the team can access is banned.
- Presentation must list the data used and describe AI use. Judged on innovation, execution, usability, sustainability, presentation.

**Decisions taken in the Q&A:**
- Scope: Olomouc city, hourly resolution, Czech UI, audience = city planners + jury.
- Modes simulated: car, truck (own class), public transport, bike, walk. Reactions: route change, mode shift, parking/destination change.
- ML targets: volume per segment, rerouting after closure, perception score, parking occupancy; plus pavement-wear index with scenario delta.
- Perception is both a route-choice cost and a predicted output. Layers: fear/safety, overall feelings, thermal comfort.
- Interventions: close/open segment, change road design, change scenery, change parking/transit.
- Road administrator (ŘSD / SSOK / city) is a model feature, a closure-data source and a reporting dimension.
- Forecast + what-if; "live" = replay of historical data through the live pipeline.
- **Must work in the video whatever happens: the perception link** (traffic + scenery → how a street feels, and how edits shift it).
- Closure events: full and lane closures (lane closure = capacity cut); accidents excluded.
- Validation: held-out counters + replay of a real closure picked from the archive. Explanations: top factors per street.
- Street-photo analysis: script prepared, not run during the core build.
- Data policy: public data only (free keys fine); Vodafone optional, low priority; unlisted-but-public city layers are used.
- **AI assistant (Claude API, `claude-opus-5-5`)**: explain buttons + chat with session memory; explains street usage, closure effects, perception, and what is unusual right now; builds scenarios from plain Czech with confirmation; simulation-backed recommendations; per-administrator scenario report. Grounded in the tool's own numbers, general expertise marked as such; AI label + evidence panel; technical/plain wording toggle. Budget $100. Not used for parsing data.
- Stack: Rust at repo root (`src/`), Python in `pipeline/`, TypeScript web map in `web/`, Parquet + DuckDB. Repo private.
- Compute: one laptop + a desktop with an AMD RX 9070 XT.

## Headline judgement

**Count sites are the bottleneck.** The catalogue's "~30 traffic profiles" are mostly gates on access streets around parking zones (Šmeralova IN/OUT, Kafkova, Parkoviště Flora…), and the 16 calibrated road sensors (8 sites) only have data since late Oct 2026. Main-road ground truth therefore comes from two sources the catalogue barely mentions: **699 loop detectors at 39 signalised intersections** (city Invipo portal, 10-min, since 1 Apr 2026) and the **ŘSD national census 2025**, which ŘSD serves already joined to road lines with a full truck breakdown. Priority order: (1) anything that adds counted sites or closure events, (2) features a planner can change in a scenario, (3) everything else.

## A. Supplied datasets: verdict on all 35

Verdict: **Core** means ingest first, **Use** means ingest, **Low** is a cheap extra, **Skip** is left out.

| # | Dataset | Verdict | Used for | Note |
|---|---|---|---|---|
| 1 | EnCLOD portal (Grafana) | Skip | none | Dashboard only; same data via #8 API |
| 2 | Heat islands + parking (CITIQ) | Use | thermal comfort, parking | `meteorological-data-olomouc` (20 devices, pavement temps). Parking-area CSV view is empty without login |
| 3 | Micro-zones v2 (ArcGIS) | **Core** | demand zones, parking supply | 61 polygons, 91 fields: day/night population, age, firms, services, parking by type, sidewalks, lamps, heat, sensor links. No licence stated |
| 4 | Weather sensor data | Use | weather features | 614k rows, 15 min, Jun 2025 → May 2026 via #26; **no precipitation** → add ČHMÚ |
| 5 | Parking occupancy (8 car parks) | **Core** | parking model | Build from gate entries/exits (`olomouc-traffic-gates`, hourly since Sep 2024) + Invipo parking (11 sites) |
| 6 | Traffic-profile counts | **Core** | local-street volumes, parking zones | 18 profiles, 15 min, vehicle class + speed bands; Oct 2025 → May 2026 (CC0) then CITIQ API to today |
| 7 | Basic micro-zone indicators | Skip | none | Subset of #3 |
| 8 | CITIQ portal docs | Use | access path | `…/portal/api/v2/view/<slug>/?format=csv&start=&stop=`; loop 1-day windows |
| 9 | Traffic sensors 15-min ZIP | **Core** | volumes, trucks, speeds | First download. Vehicle classes reliable only for the 16 calibrated devices |
| 10 | Weather stations ZIP | Use | weather, thermal | Cleaned 10 stations, Jun 2025 → Nov 2026 |
| 11 | Digital twin map | Low | calibrated-sensor list | Its backend flags 184/192 profiles non-public → use only the public ones; lanes come from OSM |
| 12 | OpenStreetMap | **Core** | the road graph | Take the **current** extract, not 2023 |
| 13 | Foreign students | Skip | none | Irrelevant |
| 14 | Open Transport Map | Skip | none | Download site is dead; superseded by OSM + own model |
| 15 | Cycle routes (Drive) | Low | bike network | 1.9 MB ZIP, S-JTSK |
| 16 | UP student counts | Low | trip attractors | Weights for #17 |
| 17 | UP workplaces | Use | trip attractors | University trips follow the semester calendar |
| 18 | UP energy use | Skip | none | Irrelevant |
| 19 | UP sustainability report | Skip | none | City mobility survey (C5) is better |
| 20 | Cycle paths | Use | bike routing, perception | CC BY 4.0 |
| 21 | Bike racks | Low | bike mode | Destination supply |
| 22 | Brownfields | Use | perception, scenery edits | Distance-to-brownfield; "cleaned up" scenario |
| 23 | Land-price map | Low | attractiveness proxy | 2026 layer only |
| 24 | City sensor portal (Invipo) | **Core** | main-road volumes, closures, parking | No login, ODbL. Loops at intersections; NDIC incidents since Dec 2022; parking; weather history |
| 25 | Regional portal (dataok) | Use | PT stops/lines, POIs, SSOK roads | Schools, health, winter-maintenance plan, SSOK tenders, bridges |
| 26 | Regional ENCLOD layers | **Core** | bulk path for #4, #6 | CC0, clear licence; `gisint.kr-olomoucky.cz/.../OpenData/<name>/FeatureServer/0` |
| 27 | Infrastructure accessibility | Low | POIs | Drive link is wrong (holds the #28 ZIP); use the regional `dostupnost_*` and facility services |
| 28 | ČSÚ demography | Skip | none | Municipality level only |
| 29 | FN Olomouc vehicle movements | Use | parking model, hospital attractor | xlsx + docx from the 2024 hackathon |
| 30 | Perception mapping (Drive) | **Core** | perception target | Prefer the city REST services (#31) over the Oct 2025 Drive exports |
| 31 | Perception portal | **Core** | perception target | ~40k vector marks 2015-2025 with age/gender; CC BY 4.0 |
| 32 | Telraam API | Use | pedestrians, cyclists, v85 | 3 segments; free key; CC BY-NC |
| 33 | Telraam dashboard | Use | same | Key-free: `olomouc.digital/wp-json/mobilita/v1/bundle?date=` |
| 34 | Kam dojíždíme | Low | external commuting | Municipality-to-municipality only; restrictive licence; census commuting (C10) is the open alternative |
| 35 | Vodafone mobility | Optional | intra-city OD prior | Only if time; 2020/2022, SIM counts |

## B. Public data on the organisers' servers that the catalogue file does not list

| Source | What | Used for |
|---|---|---|
| Invipo `traffic-control/reports/aggregated-detector-data` (+ `traffic-control/items` with `includeMeta`) | 699 reporting detectors, 39 of 52 controllers, 10-min, since 2026-04-01; per-lane vehicle loops plus pedestrian, cyclist and tram detectors | Main-road volumes per approach, closure detection, pedestrian activity proxy |
| Invipo `traffic-events/incidents` (body `{"from","to","limit"}`) | 15,709 NDIC events since Dec 2022. Checked live: ~1,000 unique city closures since Apr 2026, 128 lasting ≥3 days off the motorways. Text gives street / road number, full vs lane closure, and the issuing authority ("Vydal: …") | Closure events with administrator; replay candidate: I/35 Pražská lane closure 17 May to 30 Nov 2026, beside the Pražská × Erenburgova controller (34 detectors) |
| Invipo `traffic-counters/history-total`, `parking/items` | Hourly class counts (from Oct 2026); 11 car parks | Trucks, parking |
| Regional `parkovací_zóny_v_Olomouci`, `zastávky_/linky_hromadné_dopravy`, `plán_zimní_údržby_silnic`, `veřejné_zakázky_Správy_silnic` | Zone capacities; PT; SSOK road list; SSOK tenders | Parking, PT, administrator, repair dates |
| City ArcGIS (`services3…/W4pu2xsRj3cVEctz`) parking layers `vrstvy/7-10` | Spaces per street, paid, price, street width, one-way (surveyed 2014-16) | Parking supply |
| City `Verejne_osvetleni_stitky`, `pasport_chodniky`, `Data_UZ_ZXA/1`, `Zimní_údržba_komunikací_view` | 12,666 lamps; sidewalk condition; road hierarchy from the land-use plan; city-maintained roads | Perception, importance, administrator |
| City `budova`, `obyv_2024_10_01`, `POI_merged` | Buildings; population per address; POIs | Demand, scenery |
| City `projekt_bezepecna_cesta_2026_view` | 345 marks: reckless drivers, crossings, unclear sections | Fresh safety labels |
| City paid-parking zones, resident areas, ReKola 2017/18 trips | Parking rules; bike-share OD | Parking, bike mode |

## C. External open data, ranked

| # | Source | Verdict | Used for | Note |
|---|---|---|---|---|
| C1 | ŘSD national traffic census 2025, already joined to road lines: `geoportal.rsd.cz/arcgis/rest/services/ScitaniDopravy/MapServer/3` (CC BY-SA) | **Core** | AADT on D/I/II/III roads; truck labels for wear | 203 sections in okres Olomouc (checked), 81 touch the city. Per section: cars `O`, vans `DOD`, trucks `LN/SN/SNP/TN/TNP/NSN`, buses `A`, `TV`, `SV`, cyclists, seasonal factors. `where=PADMINJ='CZ0712'`, `outSR=4326`. `TNV` field is undefined (TNV/TV median 1.23, range 0.34-1.93, checked at ingest) → build truck totals from the categories. Section ↔ road network: `POC_USNASU`/`KON_USNASU` = network `CIS_USEKU` (strip spaces) |
| C1b | ŘSD road network with administrator codes: `…/WMS_ULS/MapServer/{3,7,9,11}` | **Core** | administrator per road, section IDs, chainage | `SPRAVCE1`: 1 = ŘSD, 110 = Olomouc Region (SSOK). City roads = everything else public, confirmed by the city winter-maintenance layer (B) |
| C2a | City closures JSON: `api-cmsol1.olomouc.eu/mapa/dopravni-uzavirky?zdroj=gis` (also `rucni`) | **Core** | closure events with line geometry | Full/partial, dates, transit-affected flag, detour text. Only from Feb 2026; dedupe the two sources |
| C2b | Official notice boards: region `odt.olkraj.cz/KUOL_UDE.json` (since 2015), city `edeska.olomouc.eu/eDeska/opendata` | Low | closure decisions per administrator | Title + dates only, details in PDFs → use to cross-check, not as main source |
| C2c | ŘSD safety events as linked open data (`lod.tamtamresearch.com/srti/snapshot/`), DPMO RSS (`dpmo.cz/rss`) | Low | current closures; transit diversions | Snapshots only, no history |
| C2d | Repair history: ŘSD `apdos.roadmedia.cz/data/linestring-oprava.json` (2018-2026), SSOK tenders (B, 2021-24), SSOK plan page | Use | years since resurfacing → wear | Road number + chainage in text; dates as Czech text |
| C3 | DPMO GTFS (`dpmo.cz/doc/dpmo-olomouc-cz.zip`) | **Core** | transit mode | 41 routes; licence unstated |
| C4 | Current OSM tags: `lanes`, `maxspeed`, `surface`, `smoothness`, `lit`, `maxweight`, `hgv`, `ref` | **Core** | road standard, truck routing | Truck limits in the city: `maxweight` on 169 ways, `hgv` on 42. Known over-12 t bans (Foerstrova/Albertova/Pražská, Hamerská, Holice area, centre over 6 t) have no dataset → verify they are tagged, patch by hand if not |
| C4b | Regional bridges layer (`silniční_mosty`, 1,527 points) | Low | truck load limits, condition grade | Only open condition data found |
| C5 | City mobility plan 2026 household survey + traffic-model PDFs | **Core** | mode-split calibration (walk 37 / PT 31 / car 27 / bike 4) | Numbers only, PDFs |
| C6 | Police accident data with GPS (yearly RAR) | Use | safety feature, accident-prone links | Check coordinate system |
| C7 | ČHMÚ Olomouc-Holice 10-min/hourly (CC BY) | Use | precipitation, wind | Fills the gap in #4 |
| C8 | Calendar CSV: holidays, school breaks, UP semester, Flora, home matches, Christmas markets | Use | forecasting, parking | ~1 h by hand from public pages |
| C9 | HERE probe speeds for Olomouc (Mendeley, CC BY 4.0) | Use | speed/congestion calibration | Time span unstated |
| C10 | Census 2021 commuting flows (ČSÚ, open) | Use | external demand | Preferred over #34 on licence grounds |
| C11 | Copernicus Urban Atlas 2021 Street Tree Layer + building height | Low | scenery features | Needs free login |
| C12 | Strategic noise maps 2022 | Low | validate own noise proxy | Modelled from traffic → not a training feature |
| C13 | Mapillary images + pretrained perception/segmentation models | Prepare only | green view, perceived safety | Write `pipeline/imagery/` script for the GPU desktop; run later. Coverage unverified |
| C14 | ČSÚ business register | Low | workplaces | Micro-zone firm counts may suffice |

**On closure RSS:** no RSS exists at ŘSD, SSOK, the region or TSMO (checked); the city RSS is general news. The structured closure sources are therefore the Invipo incidents (history since 2022, section B) and C2a (line geometry, 2026 only).

**Deliberately not used:** TomTom/HERE live APIs (storage terms, and self-collected data is banned); NDIC DATEX II (registration, not public); crime map (download unverifiable; the fear-of-crime layers stand in); elevation (Olomouc is flat); air-quality (one station); anything requiring a request to organisers.

## D. What feeds which model

| Model | Labels | Main features |
|---|---|---|
| **M1 Volume per segment × hour** (cars, trucks) | Loops (B), #9, #6, C1, #32 | Simulated flow, centrality, class/lanes/speed (C4), land-use hierarchy, population/jobs nearby (#3, B), PT frequency (C3), weather, calendar |
| **M2 Simulation** (car, truck, PT, bike, walk) | Calibrated on M1 counts, C5 mode split, closure events | Graph (C4), OD from #3 + C10 (+#35), GTFS (C3), parking supply (B), perception cost (M3) |
| **M3 Perception per segment** (fear, overall, thermal) | #31 layers + safe-route 2026 (B) | M1 volume/trucks/speed, lamps, sidewalks, greenery, brownfields (#22), buildings, land price, accidents (C6), heat (#2, #10) |
| **M4 Parking occupancy** | #5 gates, Invipo parking, #29 | Hour/day, calendar (C8), weather (C7), lags, nearby traffic |
| **M5 Pavement wear** | none (physical index) | Truck volumes by category (C1, #9, M2), administrator (C1b), years since repair (C2d), `surface`/`smoothness`, bridge limits (C4b) |
| **M6 Short-term forecast** | Same series as M1/M4 | Lags, weather, calendar, active incidents |
| **M7 Closure events** | Invipo incidents + C2a + anomalies detected in loop data; C2b/C2c as cross-checks | Source reliability, administrator, full vs lane closure |

## E. Approach and architecture

**Perception model (the must-have).** Source: city REST services under `services3.arcgis.com/W4pu2xsRj3cVEctz` (names contain an en dash, URL-encode them), checked live:
- `pocitová_mapa_Olomouce_–_body`: 22,709 marks by 2,228 respondents (~10 each). `typ_ident`: a pleasant (8,177), b unpleasant (5,778), c feels unsafe (4,915), d improve transit, e improve for pedestrians, f area to develop. **Correction (found at ingest):** the ratings `zelen`, `hluk`, `bezpecnost`… are constant per respondent: they describe what the person values in general, not the marked place, so they are respondent covariates at most, not place labels.
- `strach_v_Olomouci` (5,264) and `pocit_nebezpečí_v_Olomouci` (2,203): `doba` noc / den / obojí ("obojí" counts for both), `intenzita` (20-41% "neuvedeno"); no shared respondents, so they pool. `strach_z_kriminality` polygons: use type b (unsafe now) only.
- Thermal: summer a = unpleasant in heat / b = pleasant; winter 1 = cold-unpleasant / 2 = pleasant.
- **Direct traffic-nuisance labels:** `životní_prostředí_*` (2015) types h = car traffic, c/d = day/night noise, b = air, each with a 6-level `mira` (how bothersome). `znecisteni_*` duplicates its litter type, so don't add both.
- Fresh validation labels: `města_na_dvou_kolech` (2024, route `kvalita`), `projekt_bezepecna_cesta_2026` (345: reckless drivers 125, harassment 82, crossings 46, unclear sections 40…).
- Target per segment: overall = a vs b, fear = c + fear surveys (separate day and night), thermal, traffic nuisance; marks within ~50 m, shrunk toward the city mean where marks are few. Cross-validate in spatial blocks and group by `user_id` (respondents cluster). Model: LightGBM + SHAP.
- UI: streets coloured by score; selecting a street opens sliders (greenery, lighting, sidewalk quality, traffic calming) that re-score it live.
- Weight of perception in car route choice is fitted from measured closure reactions, not set by hand (walk/bike weights stay strong by design).

**Simulation (recommended): ant-style stochastic assignment.** Each "ant" is a packet of trips choosing a route on randomly perturbed perceived costs; flow is the pheromone, averaged over iterations until it settles. This is a standard stochastic equilibrium method, so it is fast, deterministic enough to validate, and matches the project name. A learned surrogate is rejected: too few closure examples.
- Demand: hourly OD between the 61 micro-zones plus external gateways (gravity model on day/night population, firms, schools, university, hospital; external trips from C10; scaled to counts).
- Mode choice: logit over car / PT / bike / walk on generalised cost, constants tuned to the C5 survey shares. Trucks: separate demand (industrial zones, through traffic from C1) routed with weight limits and bans.
- Edge cost: congested time (capacity from lanes and class) + signal delay + perception penalty (strong for walk/bike, weak for cars) + parking search cost at the destination.
- Volume model on top: LightGBM with simulated flow as a feature; scenarios use pivoting (baseline prediction × simulated ratio).
- Closures: one event table from all sources with a reliability score; unreported closures detected as collapses in loop counts; behaviour parameters fitted on some events, one held out for the replay.
- Wear: heavy vehicles per day per lane → Czech pavement load class (TP 170 classes S, I-VI; thresholds roughly >7500 / 3501-7500 / 1501-3500 / 501-1500 / 101-500 / 15-100 / <15, recalled from memory; **confirm against the standard before putting them on a slide**). Flag streets whose truck load exceeds what their class is built for; weight by years since repair. Scenario output: extra trucks and class jumps per street, summed per administrator (ŘSD / SSOK / city).
- Explanations: SHAP top factors per segment, precomputed for the baseline.

**AI assistant.** A small Python service (`pipeline/assistant/`, FastAPI + official `anthropic` SDK) that the Rust backend proxies under `/api/ai/*`; Rust has no official SDK. Before coding, read the bundled `claude-api` skill files `python/claude-api/README.md`, `tool-use.md`, `streaming.md` and `shared/prompt-caching.md`, and do not write SDK calls from memory.
- **Principle:** the models and simulation produce the numbers; the LLM only words them. Rust builds a JSON fact packet per request (segment attributes, predicted vs counted volume and its rank among same-class streets, SHAP top factors, best alternative route and its time, restrictions, parking, transit lines, active closures, administrator; for scenarios the largest flow changes, mode shift, perception and truck/wear deltas per administrator, plus validation error).
- **Explain cards** (street usage, closure effect, perception, "unusual now" = forecast vs replayed actual with weather, events, closures): one call, structured output via `output_config.format` → `{headline, reasons[≤3]{text, kind: data|expertise, evidence_keys, edge_ids}, caveat}`. `kind` marks general expertise; `edge_ids` light up streets on the map; `evidence_keys` fill the "Podklady" panel. Effort `low` for speed.
- **Chat:** SDK tool runner with streaming and in-memory session history. Tools are thin calls into the Rust backend: `find_street`, `get_street`, `compare_routes`, `scenario_changes`, `perception_factors`, `anomalies_now`, `rank_measures`, `propose_scenario`, and `query_readonly` (DuckDB, SELECT only, row and time limits). All tools `strict: true`; `tool_choice` stays `auto` (forcing a tool is rejected on this model).
- **Scenario from plain language:** `propose_scenario` returns a draft (closures, lane cuts, slider changes, parking/transit edits) shown on the map; nothing runs until the planner confirms.
- **Recommendations:** `rank_measures` runs candidates through the perception model or the assignment and returns them ranked with deltas; the LLM explains the top few, so every suggestion has a simulated number behind it.
- **Administrator report:** one structured call producing a short text each for ŘSD, SSOK and the city from the scenario delta table.
- **Request settings:** `claude-opus-5-5`, adaptive thinking (cannot be disabled), `fallbacks: "default"` with beta `server-side-fallback-2026-07-01`, check `stop_reason` before reading content. Stable system prompt + tool list first with `cache_control`; wording register and fact packet go in the user turn so the cache prefix never changes.
- **Trust and cost:** every number in generated text is checked against the fact packet (mismatch → regenerate once, then flag as unverified). Answers cached on disk by hash of prompt version + packet, so filming re-uses them. Spend tallied from `response.usage` with a hard stop at $100; expected cost is a few cents per card, roughly ten per chat turn.
- **Prerequisite:** an API key in `.env` as `ANTHROPIC_API_KEY` (git-ignored, never sent to the browser). None is configured on this laptop yet. Without the service the tool still works: the card falls back to the plain factor table.

**Layout (all new):**
- `pipeline/` (Python, uv): `ingest/` one module per source → `data/raw/`; `features/` → `data/processed/*.parquet`; `models/`; `export/` (ONNX + feature spec); `assistant/` (AI service). DuckDB for joins. Working CRS EPSG:32633.
- `src/` (Rust): axum server; in-memory graph; assignment engine with rayon; ONNX inference via `ort`; replay clock streaming over WebSocket; REST `/api/baseline`, `/api/scenario`, `/api/facts/*` (fact packets and tool backends), `/api/ai/*` (proxy to the assistant).
- `web/` (Vite + TypeScript, MapLibre + deck.gl): flow widths, animated ants, perception colouring, scenario editor, per-administrator report, "Vysvětli" cards with evidence panel, chat drawer. Czech labels.
- `data/` git-ignored; `docs/data-sources.md` holds source, URL, licence, access date (needed for the slides).
- Canonical keys: `edge_id` (OSM-derived), `zone_id` (micro-zone), `hour_of_week`.

## F. Order of work (≈37 h to deadline)

The perception link is built first and end to end, so it is demo-ready before anything else is started.

1. **Fri night:** skeleton; pull Core sources in parallel (#31 + safe-route 2026, OSM, #9, #26, #3, Invipo loops + incidents, C1 + C1b, C2a, city lamps/sidewalks/buildings, #22); build graph and count-site table.
2. **Sat morning, perception slice:** segment features (scenery from B layers, C4); M1 baseline volume; **M3 perception with explanations**; Rust server + map showing volume and perception; scenery/traffic edit → new score; first AI card ("why does this street feel like this") on top of the factor table. This is the guaranteed demo.
3. **Sat afternoon:** OD, mode choice, assignment engine, truck class; closure table (M7); closure scenario feeding M3; AI cards for street usage and closure effect.
4. **Sat evening:** closure calibration + held-out replay; wear (M5) + administrator report; parking (M4); forecast + replay (M6); AI chat, plain-language scenario builder, recommendations, anomaly card.
5. **Sun to 10:00:** metrics for slides, record video, presentation. Freeze at 10:00.

**Cut order if late:** C13 imagery (script only) → #35 → #34 → AI read-only query tool → AI administrator report → forecasting (and the anomaly card) → parking model → AI recommendations → full PT assignment (fall back to affected-lines + frequency cost) → AI chat and scenario builder → truck class as a fixed share. Never cut: M3, its edit loop and its explain card.

## G. Caveats to state openly

- Main perception map dates from 2016-17; marks follow where people go. Use shares with shrinkage and validate on the 2024-2026 layers.
- Per-street parking survey is from 2014-16.
- Loop detectors are georeferenced only by controller. Checked on May 2026 data: in `DVA21` the first digit is the position along the lane and the second digit is the lane (75 of 76 agreeing detector pairs share the second digit). Count one detector per lane, preferring position 2 or higher (position 1 at the stop line deviates more). `DP*` pedestrian, `DC*` cyclist, `DT*`/`DAT*` tram, `DAV*` bus priority. First version uses intersection totals as node-level counts; per-approach mapping only if time allows.
- Replay closure: the planned candidate (Pražská × Erenburgova) has no loop data, because the I/35 lane closure is the reconstruction of that intersection. Replay will use neighbouring controllers (135 Pražská × tř. Míru and 116 Neředínská × tř. Míru from April, C109 Erenburgova × Na Trati from August) or another archive closure picked by loop coverage.
- CITIQ's public API blocks anonymous clients after about 50 requests a day (lock of about 22 h). The gate history download resumes on its own; a free CITIQ portal key would lift the limit.
- Closure records are noisy and incomplete; results on them are indicative.
- No open pavement-condition data exists; wear is an estimate from truck load and repair dates.
- Licences: ODbL (OSM, Invipo), CC BY-NC (Telraam), restrictive (#34), several unstated. Raw data is never committed.
- AI explanations are only as right as the models beneath them; cards always show the validation error and the evidence used. The rules require describing AI use in the presentation; this layer and the AI-assisted build both belong there.
- The chosen scope is large for the time; the cut order above is part of the plan.

## Verification

- Ingest: row counts and date ranges per source match the figures above (e.g. 318,342 rows for #6; 61 zones; 699 detectors).
- M1: leave-one-site-out error and GEH statistic vs a class-average baseline.
- M2: flow conservation, zero flow on closed edges, convergence gap (Rust unit tests); baseline mode shares within a few points of C5.
- Closure replay: simulated vs measured change at loops around the held-out closure.
- M3: spatial block cross-validation by micro-zone. M4/M6: MAE vs same-hour-last-week.
- AI: automated check that every number in a card exists in its fact packet; a fixed set of ~10 Czech questions answered correctly against known data; `propose_scenario` never runs a simulation without confirmation; cache hits visible in `usage.cache_read_input_tokens`; spend log under the cap.
- End to end: `cargo run` + assistant service + `web` dev server, close a street in the browser, check deltas, wear report and AI explanation; record the video from that run.

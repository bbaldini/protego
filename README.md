# Protego

**Remote diagnostics for railway signalling assets**: from the current
clamp on a point machine to a remaining-useful-life estimate on the
maintenance console. The repository holds the product's engineering
artefacts as well as the code: requirements with automated traceability,
architecture, cybersecurity concept, V&V plan, configuration
management, design-to-cost and risk register.

> Portfolio project. **Real:** every train running in Switzerland (official
> timetable plus live delays), live rail disruptions, the track geometry and
> the aerial imagery. **Estimated:** train positions, interpolated along the
> track from timetable and delay, because no open feed publishes them.
> **Simulated:** the asset sensors and the interlocking on the monitored
> section (SBB Seetal line, S9 Lenzburg – Luzern, Baldegg to Eschenbach LU),
> because that data is never public. Everything from the datalogger onwards
> is the real data chain. Prices and failure rates are illustrative. Not
> affiliated with or endorsed by SBB.

![Live line on aerial imagery](docs/img/live-line.gif)

## Try it

```bash
pip install -r requirements.txt
python tools/build_rail.py      # once a day: Swiss rail timetable from the national GTFS (~1 min)
python tools/build_paths.py     # once: track geometry between stops from OpenStreetMap (~5 min)
python -m protego.demo          # builds 30 days of history, starts the line, opens the console
```

To see the technical-assistance desk on the same map, clone
[Reparo](https://github.com/bbaldini/reparo) next to this repo
(`git clone https://github.com/bbaldini/reparo ../reparo`): the demo starts it
for you.

Live delays and disruptions need two free API keys from
[opentransportdata.swiss](https://api-manager.opentransportdata.swiss)
(APIs *GTFS-RT* and *GTFS-SA*), saved one per file as
`~/.config/protego/gtfs-rt.key` and `~/.config/protego/gtfs-sa.key`
(or `PROTEGO_GTFS_RT_KEY` / `PROTEGO_GTFS_SA_KEY`). Without them the
network layer runs on the scheduled timetable; without the built
timetable the console shows the monitored section only.

The console opens at http://127.0.0.1:8820. It shows:

- **Swiss network**: every running train in Switzerland, coloured by its
  live delay, moving along the real track (estimated position, marked as
  such), and the live rail disruptions. Zoom out to the whole country,
  hover a train for its line, destination and delay, click to follow it.
- **Service at risk**: for each monitored asset, the real trains that pass
  over it today and the next ones with their live delay, and what a failure
  now would cost: trains and delay-minutes within the time to restore. This
  turns *health* into a maintenance priority.
- **Guide**: the red *Guide* button walks through the console in six steps (it opens by itself on the first visit).
- **Digital twin**: *what if we intervene?* For the selected asset the
  twin takes the real state of the line (timetable plus live delays) and
  plays it forward with the track over the asset closed, for planned work
  or for a failure. Trains that would cross the asset wait at the last
  station, pass one at a time when the track reopens, recover part of the
  delay on the way, and a late vehicle delays the trip it works next. It
  compares *work now*, *the best slot in the next 24 h* (cost of the work
  there plus the risk that the asset fails first, from its condition) and
  *failure now*, then replays the chosen scenario on the map with a time
  slider. **Right-click any track in Switzerland** to ask the same question
  there: the point snaps to the nearest OSM track and the twin counts the
  parallel tracks (closing one of two slows the trains, closing a single
  track cuts the line).
- **Field service**: the stations looked after by the technical-assistance
  desk of [Reparo](https://github.com/bbaldini/reparo) appear as diamonds,
  coloured by open tickets and predicted controller resets, with the twin
  on each. `python -m protego.demo` starts Reparo too when its checkout
  sits next to this one (`../reparo`, or `--reparo PATH`); an instance
  already running at `REPARO_URL` is used as is.
- **Monitored section**: the real line on swisstopo aerial imagery (pan and
  zoom down to single tracks), fed by the interlocking diagnostic gateway.
  It shows occupied sections, set routes, point blades, signals and
  level-crossing barriers. The two trains are drawn as Stadler GTW double
  units and take the number, destination and delay of the next real S9
  departures, crossing at Hochdorf as the timetable does (track 1 to
  Luzern, track 2 to Lenzburg). A departure board, quick views and
  *follow train* buttons sit on the map.
- **Assets**: eleven point machines, track circuits and level crossings
  placed on real switches and crossings (Baldegg, Hochdorf, Hochdorf
  Schönau, Eschenbach LU), each with status and health.
- **Asset panel**: health gauge, remaining useful life, the diagnosis in
  plain words, a *live scope* of the motor current against the
  commissioning signature, and 30-day trends against alert and fault
  limits. From here you can open a work order.
- **Event log, work orders, data links & security**, with toasts for
  anything that needs a person.

What happens when you open it:

- **PM-201 starts obstructed.** Its throws time out, and the train that
  needs it is held at a red signal. Click *Dispatch maintenance*: a
  simulated team fixes it, the work order closes, the asset goes to WATCH
  until new throws confirm the repair, and the train leaves.
- **PM-101 is losing lubrication.** Its current curve sits above the
  signature and the trend gives about 2–3 days to the fault limit.
- **Scenarios menu.** You can obstruct another point, cut Site B's uplink
  for 30 s (the datalogger buffers and then catches up with nothing lost),
  or launch a cyber attack (forged, replayed and masqueraded messages are
  rejected and logged).

![Maintenance console](docs/img/console.png)

## Data sources

| What | Source | Licence |
|---|---|---|
| Aerial imagery | swisstopo SWISSIMAGE (WMTS, loaded by the browser) | © swisstopo, free geodata (OGD) |
| Track geometry, switches, level crossings | OpenStreetMap, extracted by `tools/build_geo.py` into `protego/data/seetal.json` | © OpenStreetMap contributors, ODbL |
| Rail timetable, all of Switzerland | Official GTFS, [opentransportdata.swiss](https://opentransportdata.swiss), extracted by `tools/build_rail.py` | opentransportdata.swiss terms |
| Live delays and cancellations | GTFS-RT trip updates, opentransportdata.swiss (free key), every 30 s | opentransportdata.swiss terms |
| Live disruptions | GTFS Service Alerts, opentransportdata.swiss (free key), every 2 min | opentransportdata.swiss terms |
| Track between stops | OpenStreetMap rail network, shortest path per stop pair, `tools/build_paths.py` | © OpenStreetMap contributors, ODbL |
| S9 departures and delays at Hochdorf | [transport.opendata.ch](https://transport.opendata.ch) (no key) | opentransportdata.swiss terms |

How a position is estimated: scheduled time at each stop plus the live
delay (carried forward to later stops), then the train runs along the OSM
track between the two stops with an accelerate-cruise-brake profile. About
98 % of stop pairs have a track path; the rest are drawn station to
station. The feed decoder is written by hand (`protego/gtfsrt.py`): the
reference bindings reject about a quarter of the Swiss alerts as corrupt,
this one keeps every readable field.

How the twin decides (`protego/twin.py`): the cost of a slot is the
extra train delay of the work at that slot plus *P(failure before the
slot) × the delay of a failure*. The probability comes from the asset's
remaining useful life (a constant hazard of 1/RUL per day), or from its
status when there is no trend. Work durations (45 min for a point
machine), time to restore after a failure (90 min), 3 min between trains
after reopening, 5 % recovery of running time and 5 min turnaround are
planning assumptions, stated in the code and in the console. GTFS
carries no vehicle blocks, so "the next trip of the same line from the
same terminus" stands in for the vehicle rotation.

Without network access the console still works, on a dark background and
with the regular half-hourly timetable (`PROTEGO_OFFLINE=1` forces it on
the server).

## What it does

```
point machines ─┐  clamp / isolated taps    ┌──────────────────────┐   signed records    ┌──────────────────────┐
track circuits ─┼──(listen-only, SIL0)────▶ │ site datalogger      │ ──────────────────▶ │ maintenance server   │
level crossings ┘                           │ features at the edge │  seq · MAC · fresh  │ health · trend · RUL │
                                            │ store & forward 72 h │ ◀── ack: raw_for ── │ live stream (SSE)    │
interlocking ──── event recorder, one-way ──▶ diagnostic gateway   │                     │ console · work orders│
                                            └──────────────────────┘                     └──────────────────────┘
```

- **Edge**: extracts throw time, peak/running current and energy from each
  point operation, samples track circuits and level crossings, and buffers
  through outages. Uplink volume is 8–10× smaller than the digitised data.
  Raw curves are sent for failed or anomalous operations and, *on demand*,
  for an asset that a maintainer is watching live.
- **Secure channel**: per-node HMAC, sequence numbers, a freshness window,
  idempotent retransmission and heartbeats. Covers the EN 50159 threat list;
  replay state survives server restarts.
- **Condition monitoring**: a commissioning baseline for each asset, a 0–100
  health index, a Theil–Sen trend on daily values, days to fault limit, and
  OK / WATCH / ALERT / FAULT with a reason a person can read. Closing a work
  order resets the assessment until new data verifies the repair.

Each piece can also run on its own:

```bash
python -m protego.server                # console + API on :8820 (PROTEGO_DB=protego.db)
python -m protego.sim --days 30 --live  # history, then live trains, against that server
```

To restart from scratch, delete `protego.db`. The server remembers each
node's sequence number, so a freshly started simulator is rejected as a
replay. That is the intended behaviour (SYS-026).

## Verify it

```bash
python tools/trace.py   # runs the tests, writes the traceability matrix, fails on gaps
python tools/dtc.py     # design-to-cost trade study and MTBF prediction
```

Each requirement in [`requirements/requirements.yaml`](requirements/requirements.yaml)
has a parent stakeholder need and a verification method. Tests declare the
requirements they verify (`@pytest.mark.req("SYS-021")`), and the code marks
where each one is implemented (`# implements: SYS-021`). CI fails if a
requirement in the current baseline is not covered:
[traceability matrix](docs/generated/traceability.md).

## Engineering documents

| | Document | Content |
|---|---|---|
| 01 | [Product brief](docs/01-product-brief.md) | problem, stakeholders, concept of operations, KPIs |
| 02 | [Architecture](docs/02-architecture.md) | zones, non-intrusive acquisition, key decisions, interfaces |
| 03 | [Roadmap & baselines](docs/03-roadmap-and-baselines.md) | BL1.0 → BL3.0, hardware and qualification path |
| 04 | [Cybersecurity](docs/04-cybersecurity.md) | IEC 62443 / CLC/TS 50701 zones & conduits, threat analysis, SL-T 2 gaps |
| 05 | [V&V plan](docs/05-vv-plan.md) | levels, methods, detection performance, field validation |
| 06 | [Configuration management](docs/06-configuration-management.md) | CIs, baselines, change board, ECR flow |
| 07 | [Design-to-cost](docs/07-design-to-cost.md) | three architectures, TCO, buffer sizing, reliability |
| 08 | [Risk register](docs/08-risk-register.md) | technical risks, owners, mitigations |
| 09 | [Design reviews](docs/09-design-reviews.md) | SRR/PDR/CDR gates, PDR self-assessment |
| — | [ECR-001](docs/change-requests/ECR-001.md), [ECR-002](docs/change-requests/ECR-002.md) | change requests with impact analysis |

## Layout

```
protego/        datalogger.py (edge) · protocol.py (secure envelope) · store.py · analytics.py (health, trend, RUL)
               server.py (API + live stream) · demo.py (one-command demo)
               sbb.py (live S9 timetable) · geo.py + data/seetal.json (real line geometry)
               test bench: assets.py (asset models) · world.py + layout.py (trains, toy interlocking) · sim.py
dashboard/     maintenance console (single HTML file, vanilla JS + Leaflet + SVG + canvas, no build step)
requirements/  system requirements (YAML)
hardware/      BOM and cost / reliability model
tools/         trace.py (traceability gate) · dtc.py (design-to-cost) · build_geo.py (line geometry from OSM)
tests/         unit + integration tests, each tagged with the requirements it verifies
docs/          engineering documents, generated matrix and DtC study
```

© 2026 Benedetta Baldini. All rights reserved.

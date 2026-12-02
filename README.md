# Protego

**Remote diagnostics for railway signalling assets**: from the current
clamp on a point machine to a remaining-useful-life estimate on the
maintenance console. The repository holds the product's engineering
artefacts as well as the code: requirements with automated traceability,
architecture, cybersecurity concept, V&V plan, configuration
management, design-to-cost and risk register.

> Portfolio project. The demo runs on a **real line**: the SBB Seetal line
> (S9 Lenzburg – Luzern) between Baldegg and Eschenbach LU, drawn on
> swisstopo aerial imagery with track geometry from OpenStreetMap. The
> **timetable is live** (next S9 departures and delays at Hochdorf).
> The sensors, the train movements and the interlocking are **simulated**
> on a test bench; everything from the datalogger onwards is the real data
> chain. Prices and failure rates are illustrative. Not affiliated with or
> endorsed by SBB.

![Live line on aerial imagery](docs/img/live-line.gif)

## Try it

```bash
pip install -r requirements.txt
python -m protego.demo          # builds 30 days of history, starts the line, opens the console
```

The console opens at http://127.0.0.1:8820. It shows:

- **Line overview**: the real line on swisstopo aerial imagery (pan and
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
| S9 departures and delays at Hochdorf | [transport.opendata.ch](https://transport.opendata.ch) (Swiss public transport API, no key) | opentransportdata.swiss terms |

Train positions are not published as open data: they are simulated from
the timetable. Without network access the console still works, on a dark
background and with the regular half-hourly timetable
(`PROTEGO_OFFLINE=1` forces it on the server).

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

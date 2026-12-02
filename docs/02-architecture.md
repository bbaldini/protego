# 02 — System architecture

## Context

```mermaid
flowchart LR
  subgraph Z1["Zone 1 — Vital signalling (SIL 4), unchanged"]
    IXL[Interlocking]
    PM[Point machines]
    TC[Track circuits]
    LC[Level crossings]
  end
  subgraph Z2["Zone 2 — Trackside diagnostics (non-vital)"]
    S[Clamp / isolated taps<br/>galvanic isolation]
    DL[Site datalogger<br/>feature extraction<br/>store & forward<br/>secure element]
  end
  subgraph Z3["Zone 3 — Maintenance centre"]
    SRV[Ingestion + verification]
    CM[Condition monitoring<br/>health · trend · RUL]
    UI[Maintenance console]
    CMMS[(CMMS / work orders)]
  end
  PM -. current, voltage .-> S
  TC -. relay-end voltage .-> S
  LC -. current, position, battery .-> S
  S --> DL
  DL == "C1: signed records over IP<br/>(LTE or maintenance network)" ==> SRV
  SRV --> CM --> UI
  CM -. work-order proposal .-> CMMS
```

Dotted arrows are **listen-only**. There is no arrow from Zone 2 into
Zone 1.

From BL1.3 a second Zone 2 source feeds the live console: the
**interlocking diagnostic gateway** (`ixl-gw`). It reads the interlocking's
event-recorder output through a one-way link (data diode) and sends
occupancy, routes, point positions, signal aspects, level-crossing states
and train positions, with the same signed envelope as the dataloggers.

## Key architectural decisions

| # | Decision | Rationale | Requirement |
|---|---|---|---|
| AD-1 | Non-intrusive acquisition: current clamps, isolated voltage transducers, opto-isolated contacts. No connection to interlocking logic or buses. | The signalling safety case (EN 50126 / EN 50129) stays unchanged; adding a diagnostic system must not create a new hazard. Galvanic isolation keeps a fault in the logger from disturbing a vital circuit. | SYS-001 |
| AD-2 | Diagnostics are non-safety-related (basic integrity). Every output is advisory, a human decides. | Keeps the software outside EN 50716 SIL activities, which would multiply cost and lead time. The hazard log records "wrong or missing diagnosis" as a maintenance-efficiency risk, not a safety one. | SYS-002 |
| AD-3 | Feature extraction at the edge; raw curves only for failures and rate-limited anomalies. | Cuts uplink volume (≥ 5×) and data cost, keeps the waveform the maintainer needs. | SYS-010, SYS-011 |
| AD-4 | One concentrator per equipment room instead of one node per asset. | Design-to-cost: 3× lower TCO and 10× fewer field failures per site ([07](07-design-to-cost.md)). | SYS-053 |
| AD-5 | Message protection against EN 50159 threats, even though the data is non-vital. | Untrustworthy diagnostics are worse than none: forged "healthy" values would hide a degradation. | SYS-020…024 |
| AD-7 | Raw curves streamed **on demand**: the server's acknowledgement lists the assets a maintainer is looking at, and only those send full curves. | Waveforms when someone needs them, no bandwidth when nobody looks. The downlink only carries this list; it cannot reach Zone 1. | SYS-014 |
| AD-8 | Push to consoles with server-sent events, not polling. | Sub-second updates with one HTTP connection per console. | SYS-041 |
| AD-6 | Explainable analytics (baseline, limits, robust trend) before machine learning. | Maintainers have to trust and act on an alarm; limits are configuration items that can be reviewed and changed under control. ML is in the roadmap once labelled failures exist. | SYS-030…035 |

## Software components (this repository)

| Component | File | Runs on |
|---|---|---|
| Asset models (simulated sensors) | `protego/assets.py` | test bench |
| Simulated line: trains, toy interlocking | `protego/world.py`, `protego/layout.py` | test bench |
| Real line geometry (SBB Seetal, OSM) and live S9 timetable | `protego/geo.py`, `tools/build_geo.py`, `protego/sbb.py` | test bench / console |
| Swiss rail network: timetable, live delays, disruptions, estimated positions, service impact per asset | `protego/network.py`, `protego/gtfsrt.py`, `tools/build_rail.py`, `tools/build_paths.py` |
| Digital twin: closure scenarios on the real service, best maintenance slot vs. failure risk, playback | `protego/twin.py` |
| Parallel tracks at a point (OSM), field-service layer from Reparo | `protego/tracks.py`, `/api/v1/fieldservice` in `protego/server.py` | central server |
| One-command demo | `protego/demo.py` | test bench |
| Feature extraction, store & forward, signing | `protego/datalogger.py` | site datalogger |
| Message envelope and verification | `protego/protocol.py` | both ends |
| Storage | `protego/store.py` | server |
| Condition monitoring | `protego/analytics.py` | server |
| REST API + console | `protego/server.py`, `dashboard/` | server |

## Interfaces

| ID | From → To | Content | Protection |
|---|---|---|---|
| I-1 | Asset → sensor | analog current / voltage, contacts | galvanic isolation, listen-only |
| I-2 | Datalogger → server (conduit C1) | JSON envelope: node, key id, sequence, send time, records, firmware version, HMAC-SHA256 | see [04-cybersecurity](04-cybersecurity.md) |
| I-3 | Server → console | REST `/api/v1/fleet`, `/assets/{id}`, `/links`, `/workorders`; SSE `/api/v1/stream` | TLS + SSO (BL2.0) |
| I-5 | Interlocking → gateway | event-recorder output, one-way | data diode |
| I-4 | Server → CMMS | work-order proposal | planned BL2.1 |

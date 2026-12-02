# Priori

**Remote diagnostics for railway signalling assets**: from the current
clamp on a point machine to a remaining-useful-life estimate on the
maintenance console. The repository holds the product's engineering
artefacts as well as the code: requirements with automated traceability,
architecture, cybersecurity concept, V&V plan, configuration
management, design-to-cost and risk register.

> Portfolio project. The sensors and assets are **simulated** with
> behavioural models, and prices and failure rates are illustrative. The
> point is the end-to-end product method: what to build, why, how it is
> verified, and what it costs.

![Maintenance console](docs/img/console.png)

## What it does

```
point machines ─┐  clamp / isolated taps    ┌──────────────────────┐   signed records    ┌──────────────────────┐
track circuits ─┼──(listen-only, SIL0)────▶ │ site datalogger      │ ──────────────────▶ │ maintenance server   │
level crossings ┘                           │ features at the edge │  seq · MAC · fresh  │ health · trend · RUL │
                                            │ store & forward 72 h │                     │ console · audit log  │
                                            └──────────────────────┘                     └──────────────────────┘
```

- **Edge**: extracts throw time, peak/running current and energy from each
  point operation, samples track circuits and level crossings, keeps the raw
  curve of failed or anomalous operations, and buffers through outages.
  Uplink volume is 8–10× smaller than the digitised data.
- **Secure channel**: per-node HMAC, sequence numbers, freshness window,
  idempotent retransmission. Covers the EN 50159 threat list; replay state
  survives server restarts.
- **Condition monitoring**: per-asset commissioning baseline, 0–100 health
  index, Theil–Sen trend on daily values, days to fault limit, OK / WATCH /
  ALERT / FAULT, and a reason a maintainer can read.
- **Console**: fleet status, trends against limits, raw curves, link health
  and security events.

The 30-day demo covers three sites and eleven assets: a point machine
losing lubrication, a ballast stone in a switch, a corroding rail bond, a
worn barrier gearbox with a mains failure, a 2.5-day uplink outage and
three attacks on the channel. The healthy assets stay healthy through
cold mornings and rain.

## Run it

```bash
pip install -r requirements.txt
python -m priori.server                # console on http://127.0.0.1:8820
python -m priori.sim --days 30         # backfill 30 days, then attacks (add --live to keep streaming)
```

To replay the demo, stop the server and delete `priori.db`. The server
remembers each node's sequence number, so a freshly started simulator is
rejected as a replay. That is the intended behaviour (SYS-026).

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
priori/        assets.py (simulated sensors) · datalogger.py (edge) · protocol.py (secure envelope)
               store.py · analytics.py (health, trend, RUL) · server.py (API) · sim.py (fleet demo)
dashboard/     maintenance console (single HTML file, no external dependencies)
requirements/  system requirements (YAML)
hardware/      BOM and cost / reliability model
tools/         trace.py (traceability gate) · dtc.py (design-to-cost)
tests/         unit + integration tests, each tagged with the requirements it verifies
docs/          engineering documents, generated matrix and DtC study
```

© 2026 Benedetta Baldini. All rights reserved.

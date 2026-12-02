# 01 — Product brief

## Problem

Point machines, track circuits and level crossings fail in ways that are
visible days or weeks in advance: a dry slide chair raises the motor
current, a corroding rail bond eats the voltage margin of a track circuit,
a worn gearbox slows a barrier. Today most of these failures are found
when they happen, as a train held at a red signal. Corrective maintenance
is the most expensive kind: night call-out, possession of the line,
delay minutes and penalties.

## Product

**TrackWatch** is a remote diagnostic system for trackside signalling assets:

- a **site datalogger** in the equipment room, wired to non-intrusive
  sensors (current clamps, isolated voltage taps, dry contacts);
- a **secure uplink** to a central maintenance server, tolerant of
  outages;
- a **condition-monitoring service** that turns operations into health,
  trends and remaining useful life, with reasons a maintainer can check;
- a **maintenance console** for the control centre and the field teams.

It is a diagnostic overlay: it never commands the signalling system and
sits outside its safety case (see [02-architecture](02-architecture.md)).

## Stakeholders and what they need

| Stakeholder | Need | Measured by |
|---|---|---|
| Infrastructure manager (customer) | fewer service-affecting failures, lower maintenance cost | delay minutes, corrective / preventive ratio |
| Maintenance teams | know *which* asset, *why*, *how urgent* | alarm precision, reasons shown, RUL |
| Safety authority / assessor | diagnostics do not compromise the safety case | architecture, hazard log |
| Cybersecurity | no new attack path into signalling | IEC 62443 / CLC/TS 50701 assessment |
| Bid & project teams | cost per monitored asset that wins tenders | design-to-cost, TCO |
| Operations & industrialisation | product buildable, installable, maintainable at scale | install hours, MTBF, spare policy |

## Concept of operations

1. The datalogger records every point operation (current curve) and samples
   track circuits and level crossings continuously.
2. It extracts features locally and sends compact, signed records every
   hour; failed operations are sent with the full curve.
3. If the link is down, data is buffered (≥ 72 h) and delivered later,
   in order, with nothing silently lost.
4. The server compares each asset with its own commissioning baseline,
   follows the trend and raises WATCH / ALERT / FAULT with reasons.
5. Maintenance plans the intervention on ALERT, before the asset fails.

## Success criteria (product KPIs)

| KPI | Target at BL2.0 |
|---|---|
| Degradations detected ≥ 7 days before fault limit | ≥ 80 % (point machines) |
| False ALERT rate on healthy assets | < 1 per 100 assets per month |
| Data completeness at server | ≥ 99.5 % (excluding declared losses) |
| Hardware cost per monitored asset | ≤ €400 at 300 sites (SYS-053) |
| Installation per site | ≤ 1 working day (one possession) |

## Scope of this repository

Baseline BL1.2: working software chain (simulated sensors → edge →
secure uplink → server → console), requirements with automated
traceability, and the engineering plans listed in the
[README](../README.md). Hardware qualification is allocated to BL2.0.

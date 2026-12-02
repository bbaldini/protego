# 03 — Roadmap and product baselines

A **baseline** is an agreed, frozen set of requirements, design,
software and documentation, identified by a version, that changes only
through an approved change request ([06](06-configuration-management.md)).

## Roadmap

```mermaid
gantt
  dateFormat YYYY-MM
  axisFormat %Y-%m
  section Software
  BL1.0-1.5 data chain, live console, real service, twin (this repo) :done, b12, 2026-11, 2026-12
  BL2.0 industrial baseline       :         b20, 2027-01, 2027-06
  BL2.1 CMMS + fleet analytics    :         b21, 2027-06, 2027-10
  BL3.0 learned models, new assets :        b30, 2027-10, 2028-03
  section Hardware
  Prototype on COTS + bench       :         h1, 2027-01, 2027-03
  Industrial design, PDR/CDR      :         h2, 2027-02, 2027-05
  Qualification EN 50125-3 / 50121-4 :     h3, 2027-05, 2027-07
  Pilot on 3 sites                :         h4, 2027-07, 2027-12
```

Dates after BL1.2 are a plan, shown to illustrate how hardware,
qualification and pilot depend on each other; no hardware exists yet.

## Baselines

| Baseline | Content | Gate | Status |
|---|---|---|---|
| **BL1.0** | Edge feature extraction, store & forward, signed envelope, baseline/health, FAULT on failed operation, console | internal demo | released |
| **BL1.1** | Robust trend + RUL, rate-limited raw curves, idempotent retransmission ([ECR-002](change-requests/ECR-002.md)), no-false-alarm test on healthy assets | internal demo | released |
| **BL1.3** | Live maintenance console: line diagram from the interlocking diagnostic gateway, server-sent event stream, on-demand raw curves (SYS-014), heartbeats and link-lost detection (SYS-015), work orders with post-repair verification (SYS-036), scenario injection for demos | internal demo | released |
| BL1.4 | Real Swiss rail service: every train with live delay and estimated position, live disruptions, real trains and failure impact per asset (SYS-037, SYS-043) | internal demo | released |
| **BL1.5** | Digital twin: closure scenarios played forward on the real service (SYS-044), best intervention slot weighed against the failure risk (SYS-045), scenario replay on the map (SYS-046) | internal demo | **current** |
| BL1.2 | Persistent replay protection (SYS-026, found while testing a server restart), requirements traceability as CI gate, design-to-cost study, B2 uplink decision ([ECR-001](change-requests/ECR-001.md)) | PDR entry | released |
| **BL2.0** | Industrial hardware, mTLS + secure boot + signed OTA, key provisioning, time-series DB, SSO, SL-T 2 evidence, environmental & EMC qualification | CDR, then qualification review | next |
| BL2.1 | CMMS work-order interface, fleet-level KPIs, compact binary encoding (CBOR) | pilot readiness | planned |
| BL3.0 | Models trained on pilot failures (curve classification), switch heaters and axle counters as new asset types | product line review | planned |

## How priorities are set

Each candidate feature is scored on value to the customer KPI it moves
([01](01-product-brief.md)), cost (development + recurring), technical
risk and dependency on other functions (safety, cyber, procurement).
Items that change the safety or security argument go first in a
baseline, so that assessments run once per baseline instead of once per
feature.

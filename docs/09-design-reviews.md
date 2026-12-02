# 09 — Design reviews and governance

| Review | When | Purpose | Entry criteria | Exit criteria |
|---|---|---|---|---|
| SRR — system requirements | start of baseline | requirements are right, complete, verifiable | stakeholder needs, ConOps | every requirement has a parent need and a verification method |
| **PDR — preliminary design** | end of BL1.2 | architecture and interfaces can meet the requirements at target cost | architecture, traceability, DtC study, risk register, cyber concept | open actions agreed; hardware design authorised |
| CDR — critical design | BL2.0 mid | detailed design ready for build and qualification | schematics, BOM with quotes, reliability prediction, security requirements allocated | design frozen for qualification units |
| TRR — test readiness | before qualification | test plans and bench ready | procedures, calibrated equipment | go for qualification |
| Release / pilot readiness | end of BL2.0 / 2.1 | product ready for customer sites | green gate, qualification reports, install & maintenance manuals | go for pilot |

## PDR checklist (BL1.2) — self-assessment

| # | Item | Evidence | Result |
|---|---|---|---|
| 1 | Every stakeholder need is covered by at least one requirement | traceability matrix | ✅ |
| 2 | Every requirement in scope is verified or has evidence | `tools/trace.py` gate green | ✅ |
| 3 | No write path from diagnostics to the vital system | architecture AD-1, zone C0 | ✅ |
| 4 | Threats on the open channel identified and controlled | cyber concept T-01…T-06 | ✅ |
| 5 | Cost target met with margin | DtC: €106 vs €400 per asset | ✅ |
| 6 | Reliability target met with margin | 224 000 h vs 100 000 h | ✅ |
| 7 | Key provisioning process defined with manufacturing | SEC-07 | ⚠ open, R-07 |
| 8 | Maintenance network availability confirmed per line | ECR-001 | ⚠ open, R-04 |
| 9 | Hardware qualification plan | V&V plan, BL2.0 | ⚠ draft |

Outcome: **pass with actions** — items 7–9 tracked to CDR.

## Engineering governance

- Weekly product team stand-up (engineering, V&V, cyber); monthly change
  board; review gates as above.
- One source of truth: requirements, code, tests and plans in the same
  repository; the traceability matrix is generated, never maintained by
  hand.
- Decisions recorded where they apply: architecture decisions in
  [02](02-architecture.md), changes as ECRs, risks in [08](08-risk-register.md).

# 08 — Technical risk register

Scale: probability and impact 1 (low) – 5 (high); score = P × I.

| ID | Risk | P | I | Score | Mitigation | Owner | Trend |
|---|---|---|---|---|---|---|---|
| R-01 | Safety assessor considers the logger an intrusion into the vital system, adding SIL activities | 2 | 5 | 10 | Listen-only isolated sensors (AD-1), early briefing with ISA, hazard log entry at PDR | PDM + safety | ↓ |
| R-02 | False alarms erode maintainer trust, alarms get ignored | 3 | 4 | 12 | Explainable limits, reasons on every alarm, no-false-alarm test, pilot measures precision before scale-up | PDM + maintenance | → |
| R-03 | Too few real failures to validate RUL | 4 | 3 | 12 | Bench test with programmable friction; pilot on assets with known history; RUL shown as a range | V&V | → |
| R-04 | Maintenance IP network not available or not allowed on some lines (ECR-001) | 3 | 3 | 9 | Keep LTE router as a pin-compatible option in the BOM | PDM + procurement | new |
| R-05 | Component obsolescence of the SoM within 10 years | 3 | 3 | 9 | SoM with 15-year longevity programme; second source qualified at CDR; last-time-buy plan | procurement | → |
| R-06 | EMC failure in qualification (clamps near traction return currents) | 2 | 4 | 8 | Pre-compliance scan at prototype stage; shielded sensor leads | HW eng. | → |
| R-07 | Key provisioning not ready for industrialisation (SEC-07) | 3 | 4 | 12 | Choose secure element with supplier pre-provisioning service; define process with manufacturing at PDR | cyber + operations | → |
| R-08 | Sensor calibration drift creates artificial trends | 2 | 3 | 6 | Baseline per asset (relative limits), drift check on healthy population, recalibration at baseline reset | system eng. | → |
| R-09 | Data ownership / GDPR concerns from customer | 2 | 2 | 4 | No personal data collected; contract clause on data ownership | PDM | → |

Review: monthly, and at every design review. Risks above 10 enter the
design review agenda.

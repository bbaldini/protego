# 05 — Verification & validation plan

**Verification**: did we build the product right (requirements met)?
**Validation**: did we build the right product (maintenance gets value)?

## Verification levels

| Level | What | How | Where |
|---|---|---|---|
| Unit | protocol checks, feature extraction, buffer, trend/RUL | pytest | `tests/test_protocol.py`, `test_datalogger.py`, `test_analytics.py` |
| Integration | full chain through the real HTTP API with a 30-day, 11-asset, 3-site simulation including an outage and attacks | pytest session fixture | `tests/conftest.py` |
| System (lab) | real datalogger on a point-machine test bench with a programmable load (friction, obstruction) | bench procedures | BL2.0 |
| Qualification | climatic (−25…+70 °C), vibration, EMC EN 50121-4, insulation | accredited lab | BL2.0 (SYS-050/051) |
| Field | pilot on 3 sites, 6 months, parallel with existing maintenance | pilot plan | BL2.1 |

## Verification methods and gate

Every requirement in `requirements/requirements.yaml` has one method:
**T**est, **A**nalysis, **I**nspection, **D**emonstration.
`tools/trace.py` runs the tests, links them to requirements through
`@pytest.mark.req(...)` and fails CI if a requirement in scope for the
current baseline has no passing test or no evidence document.
Current matrix: [generated/traceability.md](generated/traceability.md).

## Demonstration (SYS-040, SYS-041, SYS-042, SYS-043)

Live console (BL1.3): `python -m protego.demo`.

1. The line diagram updates several times per second: occupied sections in
   red, set routes in green, point blades, signals, barriers and trains.
   PM-201 is obstructed at start: its throws time out, the train needing
   it is held at a red signal, the event log and a toast report it.
2. Select PM-201 → *Dispatch maintenance*: a work order opens; the
   simulated team repairs the point, the work order closes, the asset
   shows WATCH "awaiting first operations" and returns to OK after the
   next throws (SYS-036). The held train departs.
3. *Scenarios → Cut Site B uplink*: Site B turns offline within 6 s
   (SYS-015), the edge buffers; after 30 s it delivers the backlog and the
   log reports "nothing lost".
4. *Scenarios → Cyber attack*: three rejected messages appear in the
   Security filter and the Data links tab.
5. With an asset panel open, every throw of that point machine arrives
   with its raw current curve (SYS-014) and is drawn on the scope against
   the commissioning signature.

Real service (BL1.4, SYS-043, SYS-037), with the timetable built and the
two API keys in place:

1. *Switzerland* view: every running train is drawn, coloured by its live
   delay; the count matches the "Trains running in CH" KPI. Hover a train:
   line, destination, next stop, delay and the note "position estimated".
2. Zoom on Zürich HB to 14: trains follow the tracks into the station.
3. *Rail disruptions* tab lists the live alerts; clicking one frames its
   stations, marked with a warning sign on the map.
4. Select PM-101: *Real service over this asset* lists the next real S9
   trains with their live delay, the trains per day and the delay-minutes
   a failure now would cause. *Service at risk* sums it over the assets in
   ALERT or FAULT.

Digital twin (BL1.5, SYS-046), same set-up:

1. Select PM-101: *Digital twin* compares planned work now, the best slot
   in the next 24 h (with the probability that the asset fails first) and
   a failure now; the bar chart shows the cost of starting the work at
   each time of day.
2. Choose *Failure*, start now, *Play it on the map*: the map switches to
   the twin, the asset is marked as failed, held trains pulse red at the
   station where they wait, released trains carry their extra delay. The
   panel lists every affected train with its wait and delay at
   destination.
3. *Back to live* returns to the live network.
4. With Reparo running (SYS-048): *Field service* view shows its stations
   as diamonds; Göschenen is red with an open S1 ticket; its panel lists
   the ticket and runs the twin for a station-wide stop.
5. Right-click a track (SYS-047): the panel says how many trains pass in
   24 h and how many parallel tracks there are, then compares the slots.

Historical view (BL1.0):

1. `python -m protego.server` and `python -m protego.sim --days 30`.
2. Console shows 11 assets on 3 sites; expected classification:
   PM-201 FAULT (failed throw, curve shown in red), PM-101 ALERT
   (running current and throw time), LC-301 ALERT (gearbox, battery on
   mains failure), TC-201 and PM-202 WATCH with RUL, the rest OK.
3. Links panel: node-02 outage recovered with 0 lost messages; three
   rejected messages on node-01 (replay, bad MAC, key/node mismatch) in
   the audit log.

## Detection performance (validation in simulation)

| Scenario | Expected | Test |
|---|---|---|
| Linear friction growth 1 %/day | ALERT ≥ 7 days before fault limit | `test_alert_at_least_7_days_before_fault` |
| RUL estimate | within ±35 % of truth after 20 days | `test_rul_estimate_close_to_truth` |
| Healthy assets with cold mornings and rain | never ALERT/FAULT | `test_no_false_alarms_on_healthy_assets` |
| Obstruction | FAULT at next flush | `test_failed_operation_sets_fault` |

Field validation replaces simulated truth with work-order records: every
ALERT is matched to what the team found (true / false / early), every
corrective intervention to whether an ALERT preceded it. These two
numbers are the KPIs in [01](01-product-brief.md).

## Regression policy

Every change request lists the tests it adds or changes. A baseline is
released only with a green traceability gate and the matrix archived
with the release.

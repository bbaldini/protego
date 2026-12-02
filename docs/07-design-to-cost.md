# 07 — Design-to-cost and reliability

Numbers: [generated/design-to-cost.md](generated/design-to-cost.md),
produced by `tools/dtc.py` from `hardware/bom.yaml`. **Prices and failure
rates are illustrative placeholders**; in a programme they come from
procurement quotes and supplier data.

## Target

Hardware cost ≤ €400 per monitored asset at 300 sites (SYS-053), and a
10-year cost of ownership that makes the business case positive with
one avoided corrective intervention per site per year.

## Trade study

| Variant | Idea | Outcome |
|---|---|---|
| A | one smart IIoT node + LTE modem per asset | simplest install logic, but 16 modems/SIMs per site, ~€990 TCO per asset and ~0.4 hardware failures per site per year |
| B | one datalogger per equipment room, shared 8-channel AFEs, one LTE router | ~3× cheaper TCO; one box to maintain |
| **B2** | B after DtC actions below | **selected**: ~€106 HW / asset, ~€296 TCO / asset, ~0.04 failures / site / year |

Variant A has the most reliable *unit*, yet it produces ten times more
field failures per site because it puts sixteen units there. The
customer pays for visits, not for FIT.

## Design-to-cost actions (A → B → B2)

| # | Action | Effect | Owner(s) |
|---|---|---|---|
| DTC-1 | Concentrate acquisition per room, share AFE channels | −59 % HW, −83 % OPEX | system eng. |
| DTC-2 | Size flash by analysis instead of "largest available": 16 → 8 GB | −€5/site, BOM simpler | system eng., procurement |
| DTC-3 | Uplink through the existing maintenance IP network instead of LTE ([ECR-001](change-requests/ECR-001.md)) | −€160 HW and −€48/year per site; removes the least reliable part (2 500 FIT) | system eng., cybersecurity, customer |
| DTC-4 | Edge feature extraction (≥ 5× less data) | enables DTC-3 bandwidth-wise; lower cloud cost | software |
| DTC-5 | Clamp-on sensors, no rewiring | install time 1.5 h/asset; site done in one possession | operations |

## Buffer sizing (SYS-013)

From the 30-day simulation (`python -m trackwatch.sim` prints the figures),
one asset produces about 0.11 MB/day of digitised data and about
0.011 MB/day of uplink records. Buffering 72 h for a 16-asset site needs

16 × 3 × 0.011 MB ≈ **0.5 MB** of records, or ≈ **6 MB** even if the
digitised data were kept too,

against several GB left after the two A/B firmware images (2 × 0.5 GB)
on 8 GB eMMC: margin > 1000×. This is what justifies DTC-2.

## Reliability prediction (SYS-052)

Parts-count method (IEC 61709 style), 40 °C ambient, illustrative FIT:
SoM 600, carrier + PSU 1 500, AFE 400 each (5 for the 36 channels of the reference site),
eMMC 300, enclosure 50, secure element 10 → **≈ 4 460 FIT,
MTBF ≈ 224 000 h** for B2 (requirement ≥ 100 000 h). The PSU dominates;
the CDR should check derating of its bulk capacitors at +70 °C.

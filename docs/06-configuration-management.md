# 06 — Configuration management plan

## Configuration items (CIs)

| CI | Identified by | Lives in |
|---|---|---|
| System requirements | `SYS-xxx`, baseline tag | `requirements/requirements.yaml` |
| Software (edge, server) | semantic version, git tag `vX.Y.Z` | `trackwatch/` |
| Edge firmware build | `FIRMWARE_VERSION`, sent in every message (`fw`) | `trackwatch/datalogger.py` |
| Alarm limits per asset type | `LIMITS` table, versioned with software | `trackwatch/analytics.py` |
| Hardware BOM | BOM revision | `hardware/bom.yaml` |
| Engineering documents | file + baseline | `docs/` |
| Verification evidence | generated matrix, archived per release | `docs/generated/` |

The server knows the firmware version of every node because it travels
in the signed envelope, so the installed base can be audited remotely.

## Baselines

Functional (requirements) → allocated (architecture, interfaces) →
product (released software + hardware + documents). See
[03-roadmap-and-baselines](03-roadmap-and-baselines.md). Each release
tag freezes all CIs above together.

## Change control

```mermaid
flowchart LR
  A[Change request<br/>ECR-xxx] --> B[Impact analysis<br/>req · design · safety · cyber<br/>cost · schedule · installed base]
  B --> C{Change board<br/>PDM chairs}
  C -- rejected --> X[Closed]
  C -- approved --> D[Implementation<br/>branch + tests]
  D --> E[Verification<br/>traceability gate green]
  E --> F[New baseline<br/>release notes]
```

Board members by impact: engineering lead (always), safety (if hazard
log touched), cybersecurity (if a zone/conduit or SL control changes),
quality, procurement (if BOM changes), operations/industrialisation (if
install or manufacturing changes), customer interface (if a contractual
requirement changes).

Classes:
- **Class 1** — changes form, fit, function, a contractual requirement,
  the safety or security argument → full board, customer informed.
- **Class 2** — everything else → engineering lead approval.

Examples: [ECR-001](change-requests/ECR-001.md) (class 1, uplink
architecture), [ECR-002](change-requests/ECR-002.md) (class 2,
retransmission behaviour).

## Configuration status accounting

- `git log` on `requirements/` = requirement history.
- Release notes list ECRs included, requirement IDs touched, tests added.
- Installed base: node → firmware version, from `/api/v1/links` (BL2.0
  adds hardware revision).

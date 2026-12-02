# 04 — Cybersecurity concept

Frameworks: **IEC 62443** (3-2 risk assessment, 3-3 system requirements,
4-1 secure development, 4-2 component requirements), **CLC/TS 50701**
(railway application of 62443), **EN 50159** (threats to communication
over open transmission systems). Target: **SL-T 2** for Zones 2 and 3
(SYS-025, BL2.0).

## Zones and conduits

| Zone | Assets | Trust | Note |
|---|---|---|---|
| Z1 Vital signalling | interlocking, field elements | highest | out of scope, **not connected** — acquisition is listen-only and galvanically isolated (SYS-001) |
| Z2 Trackside diagnostics | sensors, site datalogger | medium | physically in the equipment room, logically exposed through the uplink |
| Z3 Maintenance centre | ingestion, analytics, console | medium | IT-hosted, separated from enterprise IT |

| Conduit | Between | Direction | Controls |
|---|---|---|---|
| C0 | Z1 → Z2 | one-way (physics) | isolation transducers: no electrical path back |
| C1 | Z2 → Z3 | data up, firmware/config down | message MAC + sequence + freshness (BL1), mTLS (BL2.0), firewall on the maintenance network (ECR-001) |
| C2 | Z3 → users | HTTPS | SSO, role-based access (BL2.0) |

## Threat analysis (extract)

STRIDE on conduit C1 and the datalogger, mapped to EN 50159 threats.

| ID | Threat | EN 50159 | Impact | Control | Where | Status |
|---|---|---|---|---|---|---|
| T-01 | Attacker forges "healthy" records to hide a degradation | insertion, masquerade | asset fails without warning | per-node HMAC, key bound to node id | `protocol.py` · SYS-020 | BL1.0 ✅ |
| T-02 | Records modified in transit | corruption | wrong diagnosis | HMAC over canonical JSON | `protocol.py` · SYS-020 | BL1.0 ✅ |
| T-03 | Old batch replayed to mask a new fault | repetition | stale view | strict per-node sequence, persisted across server restarts | `protocol.py`, `store.py` · SYS-021, SYS-026 | BL1.2 ✅ |
| T-04 | Messages dropped to hide an event | deletion | missing data | gap detection, audit log, completeness KPI | SYS-022, SYS-024 | BL1.0 ✅ |
| T-05 | Messages held back and released later | delay | late alarm | send-time freshness window | SYS-023 | BL1.0 ✅ |
| T-06 | One compromised node speaks for others | masquerade | fleet-wide false data | key ↔ node binding | SYS-020 | BL1.0 ✅ |
| T-07 | Key extracted from a stolen logger | — | T-01 on one site | keys in secure element, per-node keys, revocation list | SEC-07 | BL2.0 |
| T-08 | Malicious firmware on the logger | — | pivot towards Z1 attempted | secure boot, signed OTA, A/B images; C0 has no return path | SEC-08 | BL2.0 |
| T-09 | Eavesdropping on C1 | — | asset inventory disclosed | mTLS (confidentiality) | SEC-09 | BL2.0 |
| T-10 | Denial of service on the server | — | loss of visibility, no safety impact | store & forward (72 h), rate limits | SYS-012/013 | BL1.0 ✅ partial |

The demo (`python -m trackwatch.sim`) runs T-01, T-03 and T-06 against the
server; all three are rejected and visible in the console audit log.
Tests: `tests/test_protocol.py`.

## Security requirements still open for SL-T 2 (BL2.0)

| ID | IEC 62443-3-3 SR | Requirement |
|---|---|---|
| SEC-07 | SR 1.5, SR 1.9 | Per-node keys generated in a secure element at manufacturing; rotation and revocation over the air |
| SEC-08 | SR 3.4 | Secure boot chain; firmware images signed; A/B update with rollback |
| SEC-09 | SR 4.1 | mTLS 1.3 on C1 with device certificates |
| SEC-10 | SR 1.1, SR 2.1 | SSO and role-based access on the console (viewer / maintainer / admin) |
| SEC-11 | SR 6.1 | Security event export to the operator's SOC (syslog / CEF) |
| SEC-12 | 4-1 SM, SVV | Secure development lifecycle: SBOM, dependency scanning, static analysis in CI |

## Why HMAC now and mTLS later

The MAC and sequence number protect the **record itself**, end to end,
including the hours it may wait in the store-and-forward buffer. TLS
protects the **link** only. BL2.0 adds TLS for confidentiality; it does
not replace the record-level protection.

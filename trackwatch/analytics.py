"""Condition monitoring and predictive maintenance on the central server.

Approach, deliberately simple and explainable (a maintainer has to trust
and act on it):

1. baseline   per asset & feature = median of the commissioning window
2. health     0..100, 100 = baseline, 0 = fault limit reached
3. trend      Theil-Sen slope on daily medians (robust to rain days,
              cold mornings and outliers)
4. RUL        days until the trend crosses the fault limit
5. status     OK / WATCH / ALERT / FAULT with human-readable reasons

Limits come from the asset specification (LIMITS below). In a product
they would be configuration items under change control, see
docs/06-configuration-management.md.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

DAY = 86400.0
STATUS_ORDER = ["OK", "WATCH", "ALERT", "FAULT"]


@dataclass(frozen=True)
class Limit:
    feature: str
    direction: int        # +1: degrades upwards, -1: degrades downwards
    mode: str             # "rel" (fraction of baseline) or "abs"
    alert: float
    fault: float
    label: str
    unit: str


LIMITS: dict[str, list[Limit]] = {
    "point_machine": [
        Limit("i_run", +1, "rel", 0.20, 0.40, "running current", "A"),
        Limit("throw_s", +1, "rel", 0.12, 0.30, "throw time", "s"),
    ],
    "track_circuit": [
        Limit("v_relay", -1, "abs", 0.70, 0.60, "relay-end voltage", "V"),
    ],
    "level_crossing": [
        Limit("lower_s", +1, "rel", 0.12, 0.25, "barrier lowering time", "s"),
        Limit("battery_v", -1, "abs", 24.0, 23.0, "backup battery", "V"),
    ],
}

RUL_ALERT_DAYS = 14
RUL_WATCH_DAYS = 60
N_BASELINE = 40


def theil_sen(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Median of pairwise slopes; intercept by median residual. O(n^2), n = days."""
    i, j = np.triu_indices(len(x), k=1)
    dx = x[j] - x[i]
    ok = dx != 0
    slope = float(np.median((y[j] - y[i])[ok] / dx[ok])) if ok.any() else 0.0
    intercept = float(np.median(y - slope * x))
    return slope, intercept


def _limits_abs(lim: Limit, base: float) -> tuple[float, float]:
    if lim.mode == "rel":
        return base * (1 + lim.direction * lim.alert), base * (1 + lim.direction * lim.fault)
    return lim.alert, lim.fault


def _worse(status: str, other: str) -> str:
    return max(status, other, key=STATUS_ORDER.index)


def assess(kind: str, ts: np.ndarray, feats: dict[str, np.ndarray],
           now: float | None = None, failed_ops: list[float] | None = None,
           reset_ts: float | None = None) -> dict:
    """Assess one asset. `ts` sorted epoch seconds, `feats[name]` aligned with ts.

    `reset_ts` = time of the last completed maintenance: the baseline stays the
    commissioning one, but recent level and trend only use data after it, and
    failed operations before it are no longer counted.

    # implements: SYS-030, SYS-031, SYS-032, SYS-033, SYS-034, SYS-035
    """
    now = float(ts[-1]) if now is None and len(ts) else (now or 0.0)
    out = {"status": "OK", "health": 100.0, "rul_days": None, "reasons": [], "features": {}}
    if len(ts) < N_BASELINE:
        out["status"] = "WATCH"
        out["reasons"].append(f"commissioning: {len(ts)}/{N_BASELINE} samples for baseline")
        return out

    if reset_ts is not None:
        failed_ops = [w for w in failed_ops or [] if w > reset_ts]
        post = ts > reset_ts
        if not post.any():
            out["status"] = "WATCH"
            out["health"] = None
            out["reasons"].append("maintenance done, awaiting first operations to verify")
            for lim in LIMITS[kind]:
                base = float(np.median(feats[lim.feature][:N_BASELINE]))
                alert, fault = _limits_abs(lim, base)
                out["features"][lim.feature] = {
                    "label": lim.label, "unit": lim.unit, "baseline": round(base, 3), "recent": None,
                    "alert": round(alert, 3), "fault": round(fault, 3), "slope_per_day": 0.0, "rul_days": None}
            return out

    for when in failed_ops or []:
        if now - when < DAY:
            out["status"] = "FAULT"
            out["health"] = 0.0
            out["reasons"].append("operation not completed (timeout) in the last 24 h")
            break

    for lim in LIMITS[kind]:
        y_all = feats[lim.feature]
        base = float(np.median(y_all[:N_BASELINE]))
        alert, fault = _limits_abs(lim, base)
        sel = ts > reset_ts if reset_ts is not None else np.ones(len(ts), bool)
        y, ts_l = y_all[sel], ts[sel]
        recent = float(np.median(y[-5:]))
        span = fault - base
        dev = (recent - base) / span if span else 0.0
        health = 100.0 * (1 - float(np.clip(dev, 0, 1)))

        # daily medians over the last 21 days -> robust trend
        day = np.floor((ts_l - ts_l[0]) / DAY)
        days = np.unique(day)[-21:]
        dm = np.array([np.median(y[day == d]) for d in days])
        rul = None
        slope = 0.0
        if len(days) >= 5:
            slope, icpt = theil_sen(days, dm)
            meaningful = abs(slope) * 14 > 0.10 * abs(span)
            if meaningful and np.sign(slope) == np.sign(span):
                t_now = (now - ts_l[0]) / DAY
                level_now = icpt + slope * t_now
                rul = max(0.0, (fault - level_now) / slope)

        st = "OK"
        beyond = lambda v, lvl: (v - lvl) * lim.direction >= 0  # noqa: E731
        if beyond(recent, fault):
            st = "FAULT"
            out["reasons"].append(f"{lim.label} {recent:.2f} {lim.unit} beyond fault limit {fault:.2f}")
        elif beyond(recent, alert):
            st = "ALERT"
            out["reasons"].append(f"{lim.label} {recent:.2f} {lim.unit} beyond alert limit {alert:.2f}")
        elif rul is not None and rul < RUL_ALERT_DAYS:
            st = "ALERT"
            out["reasons"].append(f"{lim.label} trending to fault limit in {rul:.0f} days")
        elif rul is not None and rul < RUL_WATCH_DAYS:
            st = "WATCH"
            out["reasons"].append(f"{lim.label} drifting, fault limit in ~{rul:.0f} days")
        elif beyond(float(y[-1]), alert):
            st = "WATCH"
            out["reasons"].append(f"{lim.label} single sample beyond alert limit")

        out["status"] = _worse(out["status"], st)
        out["health"] = min(out["health"], round(health, 1))
        if rul is not None:
            out["rul_days"] = rul if out["rul_days"] is None else min(out["rul_days"], rul)
        out["features"][lim.feature] = {
            "label": lim.label, "unit": lim.unit, "baseline": round(base, 3),
            "recent": round(recent, 3), "alert": round(alert, 3), "fault": round(fault, 3),
            "slope_per_day": round(slope, 5), "rul_days": None if rul is None else round(rul, 1),
        }
    if out["rul_days"] is not None:
        out["rul_days"] = round(out["rul_days"], 1)
    return out

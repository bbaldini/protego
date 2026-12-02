"""Physical models of the monitored signalling assets.

These are behavioural models, good enough to exercise the data chain and
the analytics: each asset produces the raw signal a non-intrusive sensor
would see (current clamp, voltage tap), and can carry a degradation
scenario. All randomness comes from a seeded generator, so a run is
reproducible.

Asset types
-----------
point_machine  : switch motor; one current curve per throw
track_circuit  : receiver (relay-end) voltage, sampled periodically
level_crossing : barrier operation time + backup battery voltage
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

DAY = 86400.0


@dataclass
class Weather:
    """Shared by all assets of a site. Cold raises friction, rain lowers ballast resistance."""
    seed: int = 0
    rain_episodes: list[tuple[float, float]] = field(default_factory=list)  # (start, end) epoch s

    def temperature(self, ts: float) -> float:
        day_phase = 2 * math.pi * ((ts % DAY) / DAY - 0.6)
        return 9.0 + 6.0 * math.cos(day_phase) + 2.0 * math.sin(ts / (5 * DAY) + self.seed)

    def wetness(self, ts: float) -> float:
        w = 0.0
        for a, b in self.rain_episodes:
            if a <= ts <= b:
                w = max(w, 1.0)
            elif ts > b:
                w = max(w, math.exp(-(ts - b) / (6 * 3600)))  # drying
        return w


# --------------------------------------------------------------------------- point machine
@dataclass
class PointMachine:
    asset_id: str
    weather: Weather
    rng: np.random.Generator
    i_run: float = 2.1          # A, running current, healthy
    i_peak: float = 6.5         # A, inrush
    throw_s: float = 3.6        # s, nominal throw time
    timeout_s: float = 8.0      # s, detection timeout -> failed throw
    fs: float = 50.0            # Hz, sensor sampling
    wear_per_day: float = 0.0   # friction growth (lubrication loss / slide chair wear)
    t0: float = 0.0             # scenario start
    obstruction_at: float | None = None  # epoch s from which throws obstruct
    kind: str = "point_machine"

    def friction(self, ts: float) -> float:
        days = max(0.0, (ts - self.t0) / DAY)
        cold = max(0.0, 8.0 - self.weather.temperature(ts)) * 0.012
        return 1.0 + self.wear_per_day * days + cold

    def throw(self, ts: float) -> dict:
        """One operation: returns the raw current curve the clamp sensor records."""
        f = self.friction(ts)
        obstructed = self.obstruction_at is not None and ts >= self.obstruction_at
        dur = self.throw_s * (1 + 0.55 * (f - 1)) * self.rng.normal(1, 0.015)
        if obstructed:
            dur = self.timeout_s
        n = int(dur * self.fs)
        t = np.arange(n) / self.fs
        run = self.i_run * f
        i = run + (self.i_peak - run) * np.exp(-t / 0.08)
        if obstructed:  # blade hits obstacle at ~60 %, clutch slips at stall current
            hit = int(0.6 * self.throw_s * self.fs)
            i[hit:] = 4.8 + self.rng.normal(0, 0.1, n - hit)
        else:           # locking: short bump at the end of the stroke
            lock = int(n * 0.88)
            i[lock:] += 0.6 * np.sin(np.linspace(0, math.pi, n - lock))
        i = i + self.rng.normal(0, 0.04, n)
        return {"asset_id": self.asset_id, "kind": self.kind, "ts": ts,
                "fs": self.fs, "current": np.round(i, 3).tolist(),
                "completed": not obstructed}


# --------------------------------------------------------------------------- track circuit
@dataclass
class TrackCircuit:
    asset_id: str
    weather: Weather
    rng: np.random.Generator
    v_nominal: float = 1.00     # V at relay end, dry ballast, clear track
    v_dropout: float = 0.55     # relay drops below this -> (false) occupancy
    bond_decay_per_day: float = 0.0  # rail bond corrosion / IRJ degradation
    t0: float = 0.0
    kind: str = "track_circuit"

    def sample(self, ts: float, occupied: bool = False) -> dict:
        days = max(0.0, (ts - self.t0) / DAY)
        ballast = 1.0 - 0.22 * self.weather.wetness(ts)
        bond = 1.0 - self.bond_decay_per_day * days
        v = 0.03 if occupied else self.v_nominal * ballast * bond
        v += self.rng.normal(0, 0.006)
        return {"asset_id": self.asset_id, "kind": self.kind, "ts": ts,
                "v_relay": round(float(v), 4), "occupied": occupied}


# --------------------------------------------------------------------------- level crossing
@dataclass
class LevelCrossing:
    asset_id: str
    weather: Weather
    rng: np.random.Generator
    lower_s: float = 9.0        # s, barrier lowering time
    battery_v: float = 26.4     # V, float charge
    gearbox_wear_per_day: float = 0.0
    mains_failure: tuple[float, float] | None = None  # battery discharging window
    t0: float = 0.0
    kind: str = "level_crossing"

    def operate(self, ts: float) -> dict:
        days = max(0.0, (ts - self.t0) / DAY)
        cold = max(0.0, 5.0 - self.weather.temperature(ts)) * 0.02
        t_low = self.lower_s * (1 + self.gearbox_wear_per_day * days + cold) * self.rng.normal(1, 0.01)
        vb = self.battery_v
        if self.mains_failure and self.mains_failure[0] <= ts <= self.mains_failure[1]:
            hours = (ts - self.mains_failure[0]) / 3600
            vb = 25.2 - 0.35 * hours
        vb += self.rng.normal(0, 0.03)
        return {"asset_id": self.asset_id, "kind": self.kind, "ts": ts,
                "lower_s": round(float(t_low), 3), "battery_v": round(float(vb), 3)}

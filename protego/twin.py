"""Digital twin of the service over a monitored asset: what happens if we intervene?

The twin starts from the real state of the network (official timetable + live
delays, see network.py) and plays it forward under a scenario:

    closure   the track over the asset is unavailable from `start` for `duration`
              minutes, either for planned maintenance or because the asset failed.

How the scenario is propagated (deterministic, explainable, every constant below
is a planning assumption that a product would calibrate on the operator's data):

1. hold      a train that would pass the asset while the track is closed waits at
             the last station before it, until the track reopens;
2. headway   after reopening, held trains pass one at a time, HEADWAY_S apart, in
             the order they arrived (one track: both directions share it). Where
             the line has more tracks (tracks.py) closing one does not cut it: the
             trains share the tracks left open, SHARED_HEADWAY_S apart;
3. recovery  downstream, the extra delay shrinks by RECOVERY of the scheduled
             running time of each section (timetable supplement) and by the
             scheduled dwell beyond MIN_DWELL_S at each stop;
4. rotation  the vehicle that ends a delayed trip is assumed to work the next trip
             of the same line leaving the same station (GTFS carries no vehicle
             blocks): that trip inherits the delay not absorbed by the layover
             beyond MIN_TURN_S. At most ROTATION_DEPTH links are followed.

The comparison baseline is the same twin with no closure, so the result is the
*extra* delay caused by the intervention, on top of today's real delays.

The slot search runs the scenario for every start time in the next hours and
adds the expected cost of waiting: the probability that the asset fails before
the slot (from its condition, analytics.py) times the cost of a failure.
"""
from __future__ import annotations

import bisect
import heapq
import math
import time
from dataclasses import dataclass, field

from .network import MTTR_MIN, Network, Trip, ease_inv, station_of

HEADWAY_S = 180.0
SHARED_HEADWAY_S = 240.0        # one track left for both directions: crossovers, slower running
RECOVERY = 0.05
MIN_DWELL_S = 30.0
MIN_TURN_S = 300.0
ROTATION_DEPTH = 3
ROTATION_WINDOW_S = 90 * 60

# Planned work duration per asset type, minutes (planning assumption).
WORK_MIN = {"point_machine": 45, "track_circuit": 30, "level_crossing": 40}

# Failure hazard per day when the condition model gives no RUL (assumption):
# OK ~ one failure in two years, WATCH and ALERT faster, FAULT fails now.
HAZARD_PER_DAY = {"OK": 1 / 730, "WATCH": 1 / 90, "ALERT": 1 / 14, "FAULT": math.inf}


@dataclass
class Run:
    """One train in a scenario: baseline and scenario times (epoch s) per stop."""
    trip: Trip
    arr0: list[float]
    dep0: list[float]
    arr: list[float]
    dep: list[float]
    cause: str = ""                 # "held" | "rotation"
    held_at: int | None = None      # stop index where it waited
    held_s: float = 0.0

    @property
    def extra_end(self) -> float:
        return self.arr[-1] - self.arr0[-1]

    @property
    def extra_max(self) -> float:
        return max(b - a for a, b in zip(self.dep0 + self.arr0, self.dep + self.arr))


@dataclass
class Result:
    start: float
    end: float
    kind: str
    runs: list[Run] = field(default_factory=list)

    @property
    def held(self) -> list[Run]:
        return [r for r in self.runs if r.cause == "held"]

    @property
    def delay_min(self) -> float:
        """Train-minutes of extra delay at the terminus, all affected trains."""
        return sum(max(0.0, r.extra_end) for r in self.runs) / 60

    @property
    def held_min(self) -> float:
        return sum(r.held_s for r in self.held) / 60

    def summary(self, label_time=None) -> dict:
        return {"start": self.start, "end": self.end, "kind": self.kind,
                "trains_held": len(self.held), "trains_knock_on": len(self.runs) - len(self.held),
                "wait_min": round(self.held_min), "delay_min": round(self.delay_min),
                "max_delay_min": round(max((r.extra_max for r in self.runs), default=0) / 60)}


class Twin:
    def __init__(self, net: Network):
        self.net = net
        self._corr: dict = {}
        self._rot: dict = {}

    def corridor(self, links: dict) -> list[tuple[Trip, int, float]]:
        """Trips whose route crosses the asset: (trip, section index, fraction of the section)."""
        key = (id(self.net.trips), frozenset(links.items()))
        c = self._corr.get(key)
        if c is None:
            c = []
            for t in self.net.trips:
                for i, (a, b) in enumerate(zip(t.stops, t.stops[1:])):
                    f = links.get((a, b))
                    if f is not None:
                        c.append((t, i, f))
                        break
            self._corr = {key: c}
        return c

    # ------------------------------------------------------------------ scenario
    def _passages(self, links: dict, t0: float, t1: float):
        """(trip, section index, time at asset, arr, dep) for every train passing the asset in [t0, t1]."""
        out = []
        for t, i, f in self.corridor(links):
            if t.arr[-1] + 3 * 3600 < t0 or t.dep[0] - 3 * 3600 > t1:
                continue
            arr, dep, _, canceled = self.net.effective(t)
            if canceled:
                continue
            when = dep[i] + ease_inv(f) * (arr[i + 1] - dep[i])
            if t0 <= when <= t1:
                out.append((t, i, f, when, list(arr), list(dep)))
        out.sort(key=lambda r: r[3])
        return out

    @staticmethod
    def _propagate(t: Trip, arr: list[float], dep: list[float], arr0, dep0, i: int):
        """Extra delay present at departure from stop i -> later stops, with recovery."""
        extra = dep[i] - dep0[i]
        for j in range(i + 1, len(arr)):
            run = max(0.0, t.arr[j] - t.dep[j - 1])
            extra = max(0.0, extra - RECOVERY * run)
            arr[j] = max(arr0[j], arr0[j] + extra)
            if j < len(dep):
                slack = max(0.0, (t.dep[j] - t.arr[j]) - MIN_DWELL_S)
                extra = max(0.0, extra - slack)
                dep[j] = max(dep0[j], arr[j] + min(MIN_DWELL_S, t.dep[j] - t.arr[j]), dep0[j] + extra)
                extra = dep[j] - dep0[j]

    def _next_rotation(self, t: Trip, arr_end0: float) -> Trip | None:
        """Next trip of the same line leaving the terminus of t (assumed same vehicle)."""
        k = (t.key, id(self.net.trips))
        if k in self._rot:
            return self._rot[k]
        u = self._find_rotation(t)
        if len(self._rot) > 50000:
            self._rot.clear()
        self._rot[k] = u
        return u

    def _find_rotation(self, t: Trip) -> Trip | None:
        st = station_of(self.net.stops[t.stops[-1]][0])
        net = self.net
        lo = bisect.bisect_left(net._starts, t.arr[-1] + 60)
        hi = bisect.bisect_right(net._starts, t.arr[-1] + ROTATION_WINDOW_S)
        for u in net.trips[lo:hi]:
            if u.line == t.line and u.key != t.key and station_of(net.stops[u.stops[0]][0]) == st:
                return u
        return None

    def simulate(self, links: dict, start: float, minutes: float, kind: str = "planned", tracks: int = 1) -> Result:
        """Close one track over the asset for `minutes` from `start` and play the service forward.

        `tracks` = parallel tracks at that point. With one track the line is cut: trains wait
        for the reopening. With more, the trains share the tracks left open, one every
        SHARED_HEADWAY_S / open tracks, and queue only if they come faster than that."""
        end = start + minutes * 60
        res = Result(start, end, kind)
        if not links:
            return res
        runs: dict[str, Run] = {}
        base: dict[str, tuple] = {}

        def baseline(t: Trip):
            b = base.get(t.key)
            if b is None:
                arr, dep, _, _ = self.net.effective(t)
                b = base[t.key] = (list(arr), list(dep))
            return b

        def rotate(prev: Run, depth: int = 0):
            """The vehicle of a late trip works the next one: pass on what the layover cannot absorb."""
            while depth < ROTATION_DEPTH and prev.extra_end > 0:
                u = self._next_rotation(prev.trip, prev.arr0[-1])
                if u is None or self.net.effective(u)[3]:
                    return
                cur = runs.get(u.key)
                if cur is not None and cur.cause == "held":
                    return
                a0, d0 = baseline(u)
                ready = prev.arr[-1] + MIN_TURN_S
                if ready <= (cur.dep[0] if cur else d0[0]):
                    return
                a1, d1 = list(a0), list(d0)
                d1[0] = ready
                self._propagate(u, a1, d1, a0, d0, 0)
                prev = runs[u.key] = Run(u, a0, d0, a1, d1, "rotation")
                depth += 1

        # passages over the asset, in the order they reach it (rotation delays can reorder them)
        heap = [(when, n, t, i, f) for n, (t, i, f, when, _, _) in
                enumerate(self._passages(links, start, end + 6 * 3600))]
        heapq.heapify(heap)
        n = len(heap)
        open_ = max(0, tracks - 1)
        normal_h = HEADWAY_S / max(1, tracks)
        closed_h = SHARED_HEADWAY_S / open_ if open_ else None
        free_at = end if not open_ else start      # time the line is next available
        while heap:
            when, _, t, i, f = heapq.heappop(heap)
            a0, d0 = baseline(t)
            r = runs.get(t.key)
            arr_in, dep_in = (r.arr, r.dep) if r else (a0, d0)
            now_when = dep_in[i] + ease_inv(f) * (arr_in[i + 1] - dep_in[i])
            if now_when > when + 1:          # delayed by a rotation since queued: requeue at its real time
                n += 1
                heapq.heappush(heap, (now_when, n, t, i, f))
                continue
            gap = closed_h if (closed_h and when < end) else normal_h
            if when >= free_at:              # line free: runs as planned, occupies it for one headway
                if when > end + 2 * HEADWAY_S and not runs:
                    break
                free_at = when + gap
                continue
            to_asset = when - dep_in[i]
            go = max(dep_in[i], free_at - to_asset)      # leave so as to reach the asset when it is free
            free_at = go + to_asset + (closed_h if (closed_h and go + to_asset < end) else normal_h)
            arr, dep = list(arr_in), list(dep_in)
            dep[i] = go
            self._propagate(t, arr, dep, a0, d0, i)
            r = runs[t.key] = Run(t, a0, d0, arr, dep, "held", i, go - dep_in[i])
            rotate(r)
        res.runs = sorted(runs.values(), key=lambda r: (r.cause != "held", r.dep0[0]))
        return res

    # ------------------------------------------------------------------ decision support
    @staticmethod
    def hazard_per_day(status: str, rul_days: float | None) -> float:
        if status == "FAULT":
            return math.inf
        h = HAZARD_PER_DAY.get(status, HAZARD_PER_DAY["OK"])
        if rul_days is not None:
            h = max(h, 1.0 / max(rul_days, 0.25))
        return h

    def plan(self, links: dict, kind: str, status: str, rul_days: float | None,
             now: float | None = None, minutes: float | None = None,
             horizon_h: float = 24, step_min: float = 10, tracks: int = 1) -> dict:
        """Compare intervening now with the best slot in the next `horizon_h` hours.

        cost(slot) = delay of the planned work at that slot
                     + P(failure before the slot) x mean delay of a failure meanwhile.
        """
        now = now or time.time()
        minutes = minutes or WORK_MIN.get(kind, 45)
        mttr = MTTR_MIN.get(kind, 90)
        lam = self.hazard_per_day(status, rul_days)
        # cost of an unplanned failure, sampled every 30 min over the horizon
        fail = [(t, self.simulate(links, t, mttr, "failure", tracks).delay_min)
                for t in _frange(now, now + horizon_h * 3600, 1800)]
        fcost = [c for _, c in fail]
        slots = []
        for s in _frange(now, now + horizon_h * 3600, step_min * 60):
            r = self.simulate(links, s, minutes, "planned", tracks)
            wait_d = (s - now) / 86400
            p = 1.0 if math.isinf(lam) and s > now else (0.0 if s <= now else 1 - math.exp(-lam * wait_d))
            k = bisect.bisect_right([t for t, _ in fail], s)
            exp_fail = (sum(fcost[:max(1, k)]) / max(1, k)) if fcost else 0.0
            slots.append({"start": s, "delay_min": r.delay_min, "trains_held": len(r.held),
                          "p_fail_before": p, "risk_min": p * exp_fail,
                          "cost_min": r.delay_min + p * exp_fail})
        best = min(slots, key=lambda x: (round(x["cost_min"], 1), x["start"])) if slots else None
        r_now = self.simulate(links, now, minutes, "planned", tracks)
        r_fail = self.simulate(links, now, mttr, "failure", tracks)
        return {"minutes": minutes, "mttr_min": mttr, "tracks": tracks,
                "hazard_per_day": None if math.isinf(lam) else lam,
                "now": r_now.summary(), "failure_now": r_fail.summary(),
                "best": _round(best),
                "slots": [_round(s) for s in slots]}

    # ------------------------------------------------------------------ playback
    def positions(self, res: Result, t: float, bbox: tuple | None = None) -> list[dict]:
        """Every train at time t, with the scenario times for the affected ones."""
        over = {r.trip.key: r for r in res.runs}
        net, out = self.net, []
        with net._lock:
            saved = {}
            for tid, r in over.items():
                saved[tid] = net._eff.get(tid)
                net._eff[tid] = (r.arr, r.dep, True, False)
            try:
                lo = bisect.bisect_left(net._starts, t - net._max_dur - 4 * 3600)
                hi = bisect.bisect_right(net._starts, t + 600)
                for tr in net.trips[lo:hi]:
                    a = net.locate(tr, t)
                    if a is None:
                        continue
                    if bbox and not (bbox[0] <= a["lat"] <= bbox[2] and bbox[1] <= a["lon"] <= bbox[3]):
                        continue
                    r = over.get(tr.key)
                    extra = 0
                    if r is not None:
                        k = a["next"]
                        extra = round((r.dep[k] - r.dep0[k]) if a["at_stop"] else (r.arr[k] - r.arr0[k]))
                    held = r is not None and r.held_at is not None and a["at_stop"] and \
                        a["next"] == r.held_at and r.dep0[r.held_at] <= t < r.dep[r.held_at]
                    out.append({"id": tr.key, "label": tr.label, "line": tr.line, "to": tr.to,
                                "delay": a["delay"], "extra": max(0, extra), "held": held,
                                "cause": r.cause if r else "", "next": net.stops[tr.stops[a["next"]]][1],
                                "p": [round(a["lat"], 6), round(a["lon"], 6), round(a["hd"])]})
            finally:
                for tid, e in saved.items():
                    if e is None:
                        net._eff.pop(tid, None)
                    else:
                        net._eff[tid] = e
        return out


def _frange(a: float, b: float, step: float):
    x = a
    while x < b:
        yield x
        x += step


def _round(d):
    if d is None:
        return None
    return {k: (round(v, 3) if isinstance(v, float) and k.startswith("p_") else
                round(v, 1) if isinstance(v, float) and k != "start" else v) for k, v in d.items()}

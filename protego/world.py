"""A small railway world for the live demo: trains, a toy interlocking, real asset models.

This is test-bench code, not product code. It plays the role of the
physical line so that the product (edge -> server -> console) can be seen
working in real time:

* two trains shuttle Lenzburg <-> Luzern / Eschenbach on the single-track
  Seetal line and cross at Hochdorf;
* a toy interlocking reserves stretches, sets points and holds trains at
  signals when a route cannot be set (e.g. an obstructed point machine);
* level crossings close ahead of trains;
* every point throw, barrier operation and track-circuit sample comes from
  the asset models in assets.py, so degradations show up in the data.

The interlocking state (occupancy, routes, points, signals, train
positions) reaches the server through the one-way diagnostic gateway
`ixl-gw`, like an event recorder read through a data diode.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np

from .layout import LEGS_EAST, LEVEL_CROSSINGS, PIECES, POINTS, TERMINALS, TRACK_CIRCUITS

TRAIN_LEN = 0.9                       # ~100 m: two coupled GTW units
VMAX, ACC, DEC = 1.4, 0.16, 0.28      # schematic units / s, / s^2
STRIKE_IN = 30.0                      # LC closes when a train is this far away
SPEED_FACTOR = 6                      # train motion is accelerated for the demo


def _seg_len(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


class Path:
    def __init__(self, pieces: list[str], direction: int):
        self.pieces, self.direction = pieces, direction
        pts, self.ranges = [], []
        s = 0.0
        for pid in pieces:
            p = list(PIECES[pid]["pts"])
            if direction < 0:
                p.reverse()
            length = sum(_seg_len(p[i], p[i + 1]) for i in range(len(p) - 1))
            self.ranges.append((pid, s, s + length))
            s += length
            pts += p if not pts else p[1:]
        self.pts, self.length = pts, s
        self.cum = [0.0]
        for i in range(len(pts) - 1):
            self.cum.append(self.cum[-1] + _seg_len(pts[i], pts[i + 1]))

    def xy(self, s: float):
        s = min(max(s, 0.0), self.length)
        for i in range(len(self.pts) - 1):
            if s <= self.cum[i + 1] or i == len(self.pts) - 2:
                a, b = self.pts[i], self.pts[i + 1]
                seg = self.cum[i + 1] - self.cum[i]
                f = 0.0 if seg == 0 else (s - self.cum[i]) / seg
                return a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])
        return self.pts[-1]

    def s_of(self, x: float, y: float) -> float | None:
        for i in range(len(self.pts) - 1):
            (ax, ay), (bx, by) = self.pts[i], self.pts[i + 1]
            dx, dy = bx - ax, by - ay
            L2 = dx * dx + dy * dy
            f = ((x - ax) * dx + (y - ay) * dy) / L2 if L2 else 0.0
            if -1e-9 <= f <= 1 + 1e-9:
                px, py = ax + f * dx, ay + f * dy
                if math.hypot(px - x, py - y) < 1e-6:
                    return self.cum[i] + f * math.sqrt(L2)
        return None

    def piece_range(self, pid):
        for p, a, b in self.ranges:
            if p == pid:
                return a, b
        return None


@dataclass
class Leg:
    lock: str
    pieces: list[str]
    dwell: float = 0.0
    s0: float = 0.0
    s1: float = 0.0
    points: dict = field(default_factory=dict)   # pm -> "N"/"R"
    granted: bool = False
    dwelled: bool = False


@dataclass
class Train:
    tid: str
    service: str
    direction: int
    legs: list[Leg]
    path: Path
    s: float
    v: float = 0.0
    leg: int = 0
    dwell_until: float = 0.0
    held: str = ""
    retry_at: float = 0.0
    origin: str = ""
    dest: str = ""
    departed: bool = False
    timetable: dict = field(default_factory=dict)


TERMINAL_NAMES = TERMINALS


class World:
    def __init__(self, assets: dict, rng: np.random.Generator, now: float | None = None, board=None):
        """`assets` maps asset id -> asset model object (from sim.build_fleet).

        `board` (optional, protego.sbb.Board) names each trip after the next real
        S9 departure from Hochdorf in its direction.
        """
        self.assets, self.rng, self.board = assets, rng, board
        self.trains: list = []
        self.t = time.time() if now is None else now
        self.points = {pm: {"pos": "N", "moving": False, "target": None, "until": 0.0,
                            "failed": False, "raw": None} for pm in POINTS}
        self.lcs = {lc: {"state": "up", "t0": 0.0, "dur": 0.0, "raw": None} for lc in LEVEL_CROSSINGS}
        self.locks: dict[str, str] = {}
        self.out: list[dict] = []            # raw records for the dataloggers
        self.events: list[dict] = []          # human-readable world events
        self.completed_work: list[str] = []
        self.pending_repairs: list[tuple[float, str]] = []
        self.trains = [
            self._new_trip("T1", "S9", +1, "M1", head_from_start=TRAIN_LEN + 0.6),
            self._new_trip("T2", "S9", -1, "ME", head_from_start=TRAIN_LEN + 0.6),
        ]
        self.trains[0].dwell_until = self.t + 2
        self.trains[1].dwell_until = self.t + 6
        for tr in self.trains:
            self.locks[tr.legs[0].lock] = tr.tid
        self.next_tc = self.t

    # ------------------------------------------------------------------ trips
    def _plan(self, direction: int, start_piece: str) -> list[Leg]:
        legs = LEGS_EAST if direction > 0 else list(reversed(LEGS_EAST))
        out = []
        for i, lg in enumerate(legs):
            alts = lg["pieces"] if direction > 0 else list(reversed(lg["pieces"]))
            chosen = []
            for j, opts in enumerate(alts):
                if i == 0 and j == 0:
                    chosen.append(start_piece)
                elif lg["lock"] == "B":
                    chosen.append(opts[0] if direction > 0 else opts[1])   # preferred platform
                elif set(opts) == {"M3", "SA"}:
                    chosen.append("SA" if self.rng.random() < 0.35 else "M3")
                else:
                    chosen.append(opts[int(self.rng.integers(len(opts)))])
            dwell = lg.get("dwell", 0.0) if direction > 0 else (5.0 if lg["lock"] == "B" else 9.0 if i == 2 else 0.0)
            out.append(Leg(lock=lg["lock"], pieces=chosen, dwell=dwell))
        return out

    def _finalise(self, legs: list[Leg], direction: int) -> Path:
        path = Path([p for lg in legs for p in lg.pieces], direction)
        k = 0
        for lg in legs:
            lg.s0 = path.ranges[k][1]
            lg.s1 = path.ranges[k + len(lg.pieces) - 1][2]
            k += len(lg.pieces)
            if lg.lock.startswith("B"):
                lg.lock = "B:" + lg.pieces[0]
        for lg in legs:
            lg.points = {}
        for pm, p in POINTS.items():
            sp = path.s_of(p["x"], p["y"])
            if sp is None:
                continue
            need = "N" if p["normal"] in path.pieces else "R" if p["reverse"] in path.pieces else None
            if need is None:
                continue
            for lg in legs:
                if lg.s0 - 1e-6 <= sp < lg.s1 - 1e-6:
                    lg.points[pm] = need
                    break
        return path

    def _new_trip(self, tid, service, direction, start_piece, head_from_start):
        legs = self._plan(direction, start_piece)
        path = self._finalise(legs, direction)
        end_piece = legs[-1].pieces[-1]
        timetable = {}
        if self.board is not None:
            taken = {t.service for t in self.trains if t.tid != tid}
            timetable = self.board.next_service(direction, taken)
            service = timetable["train"]
        tr = Train(tid, service, direction, legs, path, s=head_from_start,
                   origin=TERMINAL_NAMES[start_piece], dest=TERMINAL_NAMES[end_piece], timetable=timetable)
        tr.legs[0].granted = False
        return tr

    # ------------------------------------------------------------------ helpers
    def log(self, level, source, text):
        self.events.append({"t": self.t, "level": level, "source": source, "text": text})

    def _body_covers(self, tr: Train, s_point: float, margin=0.6):
        return tr.s - TRAIN_LEN - margin <= s_point <= tr.s + margin

    def _point_free(self, pm: str, me: Train) -> bool:
        p = POINTS[pm]
        for tr in self.trains:
            sp = tr.path.s_of(p["x"], p["y"])
            if sp is None:
                continue
            if self._body_covers(tr, sp):
                return False
            if tr is not me and sp > tr.s:   # route-locked for a train that still has to pass it
                if any(lg.granted and pm in lg.points for lg in tr.legs):
                    return False
        return True

    def _throw(self, pm: str, target: str):
        st = self.points[pm]
        raw = self.assets[pm].throw(self.t)
        cur = np.asarray(raw["current"])
        dur = len(cur) / raw["fs"]
        st.update(moving=True, target=target, until=self.t + dur, raw=raw, failed=False)

    # ------------------------------------------------------------------ interlocking
    def _request(self, tr: Train, k: int):
        lg = tr.legs[k]
        if lg.granted or self.t < tr.retry_at:
            return
        if lg.lock.startswith("B:") and not lg.granted and self.locks.get(lg.lock) not in (None, tr.tid):
            # preferred platform busy: try the other one
            other = "BL" if lg.pieces[0] == "BP" else "BP"
            if self.locks.get("B:" + other) is None:
                lg.pieces = [other]
                tr.path = self._finalise(tr.legs, tr.direction)
                lg = tr.legs[k]
        owner = self.locks.get(lg.lock)
        if owner not in (None, tr.tid):
            self._hold(tr, f"waiting for {lg.lock.replace('B:', 'platform ')} to clear")
            return
        self.locks[lg.lock] = tr.tid
        ready = True
        for pm, need in lg.points.items():
            st = self.points[pm]
            if st["moving"]:
                ready = False
                continue
            if st["pos"] != need:
                ready = False
                if self._point_free(pm, tr):
                    self._throw(pm, need)
        if ready:
            lg.granted = True
            tr.held = ""

    def _hold(self, tr: Train, reason: str):
        if tr.held != reason:
            tr.held = reason
            self.log("warn", tr.tid, f"{tr.service}: signal at danger, {reason}")

    def _eoa(self, tr: Train) -> float:
        """End of authority for the head of the train."""
        k = tr.leg
        while k < len(tr.legs) and tr.legs[k].granted:
            lg = tr.legs[k]
            if lg.dwell and not lg.dwelled:
                return lg.s1 - (0.3 if k == len(tr.legs) - 1 else 0.6)
            k += 1
        if k == len(tr.legs):
            return tr.path.length - 0.3
        return tr.legs[k].s0 - 0.6 if k > 0 else 0.0

    def _lc_stop(self, tr: Train, eoa: float) -> float:
        for lc, cfg in LEVEL_CROSSINGS.items():
            sl = tr.path.s_of(cfg["x"], 0)
            if sl is None or sl <= tr.s:
                continue
            if self.lcs[lc]["state"] != "down":
                eoa = min(eoa, sl - 1.4)
        return eoa

    # ------------------------------------------------------------------ step
    def step(self, dt: float):
        self.t += dt
        mdt = dt   # VMAX already includes SPEED_FACTOR
        # point machines
        for pm, st in self.points.items():
            if st["moving"] and self.t >= st["until"]:
                raw = st["raw"]
                st["moving"] = False
                if raw["completed"]:
                    st["pos"] = st["target"]
                else:
                    st["failed"] = True
                    for tr in self.trains:
                        for k, lg in enumerate(tr.legs):
                            if pm in lg.points and not lg.granted and k >= tr.leg \
                                    and self.locks.get(lg.lock) == tr.tid:
                                if k > tr.leg:        # route cancelled, stretch released for others
                                    self.locks.pop(lg.lock, None)
                                tr.retry_at = self.t + 20
                                self._hold(tr, f"route not available, {pm} failed to move")
                self.out.append(raw)
        # level crossings
        for lc, cfg in LEVEL_CROSSINGS.items():
            st = self.lcs[lc]
            demand = False
            for tr in self.trains:
                sl = tr.path.s_of(cfg["x"], 0)
                if sl is None:
                    continue
                if (0 < sl - tr.s < STRIKE_IN and tr.legs[-1].s1 > sl and
                        any(lg.granted for lg in tr.legs if lg.s0 <= sl < lg.s1)) or \
                        self._body_covers(tr, sl, 0.8):
                    demand = True
            if demand and st["state"] in ("up", "raising"):
                raw = self.assets[lc].operate(self.t)
                st.update(state="lowering", t0=self.t, dur=raw["lower_s"], raw=raw)
                self.out.append(raw)
            elif st["state"] == "lowering" and self.t - st["t0"] >= st["dur"]:
                st["state"] = "down"
            elif st["state"] == "down" and not demand:
                st.update(state="raising", t0=self.t, dur=6.0)
            elif st["state"] == "raising" and self.t - st["t0"] >= st["dur"]:
                st["state"] = "up"
        # trains
        for tr in self.trains:
            if self.t < tr.dwell_until:
                continue
            # request the leg we are in and the next one when close
            if not tr.legs[tr.leg].granted:
                self._request(tr, tr.leg)
            nxt = tr.leg + 1
            if nxt < len(tr.legs) and tr.legs[tr.leg].granted and tr.legs[nxt - 1].s1 - tr.s < 14 \
                    and (not tr.legs[tr.leg].dwell or tr.legs[tr.leg].dwelled):
                self._request(tr, nxt)
            eoa = self._lc_stop(tr, self._eoa(tr))
            dist = max(0.0, eoa - tr.s)
            v_allow = math.sqrt(2 * DEC * dist)
            tr.v = max(0.0, min(tr.v + ACC * mdt, VMAX, v_allow))
            if dist < 0.02:
                tr.v = 0.0
            tr.s = min(tr.s + tr.v * mdt, max(eoa, tr.s))
            if not tr.departed and tr.v > 0:
                tr.departed = True
                self.log("info", tr.tid, f"{tr.service} departed {tr.origin} → {tr.dest}")
            # advance leg index, release locks behind the tail
            while tr.leg + 1 < len(tr.legs) and tr.s > tr.legs[tr.leg].s1 + 0.05:
                tr.leg += 1
            for k, lg in enumerate(tr.legs):
                if k < tr.leg and tr.s - TRAIN_LEN > lg.s1 and self.locks.get(lg.lock) == tr.tid \
                        and tr.legs[tr.leg].lock != lg.lock:
                    self.locks.pop(lg.lock)
            # dwell at platforms / terminal
            lg = tr.legs[tr.leg]
            if lg.dwell and not lg.dwelled and lg.granted and tr.v == 0 and lg.s1 - tr.s < 0.8:
                lg.dwelled = True
                tr.dwell_until = self.t + lg.dwell
                if tr.leg == len(tr.legs) - 1:
                    self.log("info", tr.tid, f"{tr.service} arrived at {tr.dest}")
                    self._turn_round(tr)
        # track circuits
        if self.t >= self.next_tc:
            self.next_tc = self.t + 2.0
            occ = self.occupied()
            for tc, piece in TRACK_CIRCUITS.items():
                self.out.append(self.assets[tc].sample(self.t, occupied=piece in occ))
        # field interventions (demo)
        for due, aid in list(self.pending_repairs):
            if self.t >= due:
                self.pending_repairs.remove((due, aid))
                self._apply_repair(aid)

    def _turn_round(self, tr: Train):
        end_piece = tr.legs[-1].pieces[-1]
        head_new = (tr.path.length - tr.s) + TRAIN_LEN
        lock = tr.legs[-1].lock
        new = self._new_trip(tr.tid, tr.service, -tr.direction, end_piece, head_new)
        new.dwell_until = tr.dwell_until
        idx = self.trains.index(tr)
        self.trains[idx] = new
        self.locks[lock] = new.tid

    # ------------------------------------------------------------------ queries
    def occupied(self) -> set[str]:
        occ = set()
        for tr in self.trains:
            for pid, a, b in tr.path.ranges:
                if a < tr.s and b > tr.s - TRAIN_LEN:
                    occ.add(pid)
        return occ

    def routes(self) -> set[str]:
        r = set()
        for tr in self.trains:
            for lg in tr.legs:
                if lg.granted and lg.s1 > tr.s:
                    for pid in lg.pieces:
                        rng = tr.path.piece_range(pid)
                        if rng and rng[1] > tr.s:
                            r.add(pid)
        return r

    def snapshot(self) -> dict:
        signals = []
        for tr in self.trains:
            k = tr.leg
            while k < len(tr.legs) and tr.legs[k].granted:
                k += 1
            for j in range(tr.leg + 1, min(k + 1, len(tr.legs))):
                s = tr.legs[j].s0 - 0.5
                if s > tr.s:
                    x, y = tr.path.xy(s)
                    signals.append({"x": round(x, 2), "y": round(y, 2), "dir": tr.direction,
                                    "aspect": "green" if j < k else "red", "train": tr.tid})
            if k == tr.leg and k < len(tr.legs) and tr.s < 6:      # starting signal at a terminal
                x, y = tr.path.xy(tr.s + 0.5)
                signals.append({"x": round(x, 2), "y": round(y, 2), "dir": tr.direction,
                                "aspect": "red", "train": tr.tid})
        snap = {
            "t": self.t,
            "speed_factor": SPEED_FACTOR,
            "trains": [{
                "id": tr.tid, "service": tr.service, "dir": tr.direction, "pieces": tr.path.pieces,
                "s": round(tr.s, 3), "v": round(tr.v, 3), "len": TRAIN_LEN,
                "eoa": round(self._lc_stop(tr, self._eoa(tr)), 3), "held": tr.held,
                "origin": tr.origin, "dest": tr.dest,
                "dwell": max(0.0, round(tr.dwell_until - self.t, 1)),
                "timetable": tr.timetable,
            } for tr in self.trains],
            "occupied": sorted(self.occupied()),
            "routes": sorted(self.routes()),
            "points": {pm: {"pos": st["pos"], "moving": st["moving"], "target": st["target"],
                            "failed": st["failed"],
                            "remaining": round(max(0.0, st["until"] - self.t), 2) if st["moving"] else 0}
                       for pm, st in self.points.items()},
            "lcs": {lc: {"state": st["state"], "elapsed": round(self.t - st["t0"], 2), "dur": st["dur"]}
                    for lc, st in self.lcs.items()},
            "signals": signals,
            "events": self.events,
            "completed_work": self.completed_work,
        }
        self.events, self.completed_work = [], []
        return snap

    # ------------------------------------------------------------------ demo hooks
    def schedule_repair(self, aid: str, delay: float = 8.0):
        self.pending_repairs.append((self.t + delay, aid))
        self.log("info", aid, f"maintenance team dispatched to {aid}")

    def _apply_repair(self, aid: str):
        a = self.assets.get(aid)
        if a is None:
            return
        a.t0 = self.t
        if a.kind == "point_machine":
            a.obstruction_at = None
            a.wear_per_day = 0.0
            self.points[aid]["failed"] = False
        elif a.kind == "track_circuit":
            a.bond_decay_per_day = 0.0
        elif a.kind == "level_crossing":
            a.mains_failure = None
            a.gearbox_wear_per_day = 0.0
        for tr in self.trains:
            tr.retry_at = 0.0
        self.completed_work.append(aid)
        self.log("ok", aid, f"maintenance completed on {aid}")

    def obstruct(self, aid: str):
        a = self.assets.get(aid)
        if a is not None and a.kind == "point_machine":
            a.obstruction_at = self.t
            self.log("warn", aid, f"[scenario] obstruction placed in {aid}")

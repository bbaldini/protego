"""Edge datalogger (one per interlocking site / equipment room).

Responsibilities
* extract features at the edge, so the uplink carries ~100x less data
  than the raw signals                                          (SYS-010)
* keep the raw curve only for operations the edge considers anomalous,
  so the maintainer can still see the waveform                  (SYS-011)
* store-and-forward: buffer while the uplink is down, oldest-first
  delivery, bounded capacity with explicit overflow accounting  (SYS-012)
* sign every message (see protocol.py)                          (SYS-020)

The logger is read-only towards the signalling equipment: it only
listens to clamp / voltage taps and never writes to the interlocking
(SYS-001, enforced by architecture, see docs/02-architecture.md).
"""
from __future__ import annotations

import json
import sqlite3
from typing import Callable

import numpy as np

from .protocol import make_envelope

FIRMWARE_VERSION = "1.2.0"


# --------------------------------------------------------------------------- features
def point_machine_features(raw: dict) -> dict:
    i = np.asarray(raw["current"])
    fs = raw["fs"]
    above = np.nonzero(i > 0.5)[0]
    dur = (above[-1] - above[0] + 1) / fs if above.size else 0.0
    steady = i[int(0.25 * fs): int(len(i) * 0.8)] if len(i) > fs else i
    return {
        "throw_s": round(float(dur), 3),
        "i_peak": round(float(i.max()), 3),
        "i_run": round(float(np.median(steady)), 3),
        "energy_As": round(float(i.sum() / fs), 2),
        "completed": bool(raw["completed"]),
    }


def extract(raw: dict) -> dict:
    """Raw signal -> compact record.  # implements: SYS-010"""
    kind = raw["kind"]
    if kind == "point_machine":
        feats = point_machine_features(raw)
    elif kind == "track_circuit":
        feats = {"v_relay": raw["v_relay"], "occupied": raw["occupied"]}
    elif kind == "level_crossing":
        feats = {"lower_s": raw["lower_s"], "battery_v": raw["battery_v"]}
    elif kind == "ixl":   # interlocking state from the one-way diagnostic gateway
        return {"asset_id": "IXL", "kind": kind, "ts": raw["ts"], "f": raw["state"]}
    else:
        raise ValueError(f"unknown asset kind {kind}")
    return {"asset_id": raw["asset_id"], "kind": kind, "ts": raw["ts"], "f": feats}


def adc_bytes(raw: dict) -> int:
    """What the acquisition front-end digitises for this record (16-bit samples).

    point machine : current curve at fs, 3 channels (I, U, detection contacts)
    track circuit : 15-min window at 1 Hz
    level crossing: 10-s operation trace at 50 Hz, 2 channels
    """
    if raw["kind"] == "point_machine":
        return len(raw["current"]) * 3 * 2
    if raw["kind"] == "track_circuit":
        return 900 * 2
    if raw["kind"] == "ixl":
        return 0
    return 500 * 2 * 2


class EdgeReference:
    """Commissioning reference per asset, used only to decide whether to keep the raw curve.

    Raw curves are rate-limited (one per asset every `min_gap_s`) except for
    failed operations, which are always kept: they are what the maintainer
    looks at first.
    """

    def __init__(self, n_ref: int = 30, tol: float = 0.15, min_gap_s: float = 6 * 3600):
        self.n_ref, self.tol, self.min_gap_s = n_ref, tol, min_gap_s
        self.hist: dict[str, list[float]] = {}
        self.last_kept: dict[str, float] = {}

    def keep_raw(self, rec: dict) -> bool:
        if rec["kind"] != "point_machine":
            return False
        f, aid = rec["f"], rec["asset_id"]
        if aid not in self.hist:          # commissioning signature: first curve is always kept
            self.hist[aid] = []
            self.last_kept[aid] = rec["ts"]
            return True
        if not f["completed"]:
            self.last_kept[aid] = rec["ts"]
            return True
        h = self.hist.setdefault(aid, [])
        if len(h) < self.n_ref:
            h.append(f["throw_s"])
            return False
        ref = float(np.median(h))
        if abs(f["throw_s"] - ref) / ref <= self.tol:
            return False
        if rec["ts"] - self.last_kept.get(aid, -1e18) < self.min_gap_s:
            return False
        self.last_kept[aid] = rec["ts"]
        return True


# --------------------------------------------------------------------------- store & forward
class StoreAndForward:
    """Durable FIFO on the edge (SQLite file on the logger's flash).

    capacity is sized for >= 72 h of a fully loaded site (see SYS-012 and
    docs/07-design-to-cost.md for the flash sizing).
    """

    def __init__(self, path: str = ":memory:", capacity: int = 50_000):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS q (id INTEGER PRIMARY KEY, rec TEXT)")
        self.capacity = capacity
        self.dropped = 0

    def __len__(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM q").fetchone()[0]

    def push(self, rec: dict):
        self.db.execute("INSERT INTO q (rec) VALUES (?)", (json.dumps(rec),))
        over = len(self) - self.capacity
        if over > 0:  # drop oldest, but count it: losses must be visible  # implements: SYS-012
            self.db.execute("DELETE FROM q WHERE id IN (SELECT id FROM q ORDER BY id LIMIT ?)", (over,))
            self.dropped += over
        self.db.commit()

    def peek(self, n: int) -> list[tuple[int, dict]]:
        rows = self.db.execute("SELECT id, rec FROM q ORDER BY id LIMIT ?", (n,)).fetchall()
        return [(i, json.loads(r)) for i, r in rows]

    def ack(self, last_id: int):
        self.db.execute("DELETE FROM q WHERE id <= ?", (last_id,))
        self.db.commit()


# --------------------------------------------------------------------------- logger
class Datalogger:
    def __init__(self, node_id: str, key_id: str, key: bytes,
                 buffer: StoreAndForward | None = None, batch: int = 200):
        self.node_id, self.key_id, self.key = node_id, key_id, key
        self.buffer = buffer or StoreAndForward()
        self.batch = batch
        self.seq = 0
        self.ref = EdgeReference()
        self.bytes_raw = 0
        self.bytes_sent = 0
        self.raw_for: set[str] = set()     # assets someone is watching live (from the server ack)
        self.last_ack: dict = {}

    def acquire(self, raw: dict):
        self.bytes_raw += adc_bytes(raw)
        rec = extract(raw)
        keep = self.ref.keep_raw(rec)                               # implements: SYS-011
        if rec["kind"] == "point_machine" and (keep or rec["asset_id"] in self.raw_for):  # implements: SYS-014
            rec["raw"] = {"fs": raw["fs"], "current": raw["current"]}
        self.buffer.push(rec)

    def heartbeat(self, send: Callable[[dict], object], now: float | None = None) -> bool:
        """Empty signed message so the server can tell 'nothing to report' from 'link down'."""
        if len(self.buffer):
            return bool(self.flush(send, now))
        seq = self.seq + 1
        env = make_envelope(self.node_id, self.key_id, seq, [], self.key, sent_ts=now,
                            fw=FIRMWARE_VERSION, meta={"buffered": 0, "dropped": self.buffer.dropped})
        ack = send(env)
        if ack:
            self.seq = seq
            if isinstance(ack, dict):
                self.last_ack = ack
                self.raw_for = set(ack.get("raw_for", []))
        return bool(ack)

    def flush(self, send: Callable[[dict], object], now: float | None = None) -> int:
        """Send buffered records in batches. `send` returns a truthy ack (True or the
        server's JSON reply) or False when the uplink is down.

        The server's reply may carry `raw_for`: assets with a live view open in a
        console, for which raw curves are streamed on demand (SYS-014).

        The sequence number advances only on ack. If the server stored a batch
        but the ack was lost, the retry carries the same sequence number and
        the same records: the server recognises it and acks it again without
        storing it twice (idempotent retransmission).
        """
        delivered = 0
        while True:
            items = self.buffer.peek(self.batch)
            if not items:
                return delivered
            seq = self.seq + 1
            env = make_envelope(self.node_id, self.key_id, seq,
                                [r for _, r in items], self.key, sent_ts=now,
                                fw=FIRMWARE_VERSION,
                                meta={"buffered": len(self.buffer), "dropped": self.buffer.dropped})
            payload_len = len(json.dumps(env))
            ack = send(env)
            if not ack:
                return delivered      # uplink down: keep everything, retry later
            if isinstance(ack, dict):
                self.last_ack = ack
                self.raw_for = set(ack.get("raw_for", []))
            self.seq = seq
            self.bytes_sent += payload_len
            self.buffer.ack(items[-1][0])
            delivered += len(items)

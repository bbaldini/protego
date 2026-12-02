"""Central storage (SQLite; a product baseline would use a time-series DB, see roadmap BL2.0)."""
from __future__ import annotations

import json
import sqlite3
import threading


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        if path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS rec (
            asset_id TEXT, node_id TEXT, kind TEXT, ts REAL, f TEXT, raw TEXT);
        CREATE INDEX IF NOT EXISTS rec_asset_ts ON rec(asset_id, ts);
        CREATE TABLE IF NOT EXISTS asset (
            asset_id TEXT PRIMARY KEY, kind TEXT, node_id TEXT, site TEXT, label TEXT);
        CREATE TABLE IF NOT EXISTS audit (ts REAL, node_id TEXT, event TEXT, detail TEXT);
        CREATE TABLE IF NOT EXISTS repair (asset_id TEXT, ts REAL);
        CREATE TABLE IF NOT EXISTS workorder (
            id TEXT PRIMARY KEY, asset_id TEXT, opened REAL, closed REAL, state TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS node_state (
            node_id TEXT PRIMARY KEY, last_seq INTEGER, last_digest TEXT, lost INTEGER,
            rejected TEXT, last_seen REAL);
        """)

    def register(self, asset_id, kind, node_id, site="", label=""):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO asset VALUES (?,?,?,?,?)",
                            (asset_id, kind, node_id, site, label))
            self.db.commit()

    def add_records(self, node_id: str, records: list[dict]):
        rows = [(r["asset_id"], node_id, r["kind"], r["ts"], json.dumps(r["f"]),
                 json.dumps(r["raw"]) if "raw" in r else None) for r in records]
        with self.lock:
            self.db.executemany("INSERT INTO rec VALUES (?,?,?,?,?,?)", rows)
            for r in records:  # auto-discover assets the first time we hear of them
                self.db.execute("INSERT OR IGNORE INTO asset (asset_id, kind, node_id) VALUES (?,?,?)",
                                (r["asset_id"], r["kind"], node_id))
            self.db.commit()

    def audit(self, ts, node_id, event, detail=""):
        with self.lock:
            self.db.execute("INSERT INTO audit VALUES (?,?,?,?)", (ts, node_id, event, detail))
            self.db.commit()

    def save_node(self, node_id: str, st, last_seen: float | None):
        """Persist sequence state: replay protection must survive a server restart."""
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO node_state VALUES (?,?,?,?,?,?)",
                            (node_id, st.last_seq, st.last_digest, st.lost,
                             json.dumps(st.rejected), last_seen))
            self.db.commit()

    def load_nodes(self) -> list[tuple]:
        with self.lock:
            return self.db.execute(
            "SELECT node_id, last_seq, last_digest, lost, rejected, last_seen FROM node_state").fetchall()

    # --- maintenance
    def add_repair(self, asset_id: str, ts: float):
        with self.lock:
            self.db.execute("INSERT INTO repair VALUES (?,?)", (asset_id, ts))
            self.db.commit()

    def last_repair(self, asset_id: str) -> float | None:
        with self.lock:
            return self.db.execute("SELECT MAX(ts) FROM repair WHERE asset_id=?", (asset_id,)).fetchone()[0]

    def create_workorder(self, asset_id: str, note: str = "") -> str:
        import time
        with self.lock:
            n = self.db.execute("SELECT COUNT(*) FROM workorder").fetchone()[0] + 1
            wo = f"WO-{n:04d}"
            self.db.execute("INSERT INTO workorder VALUES (?,?,?,?,?,?)",
                            (wo, asset_id, time.time(), None, "dispatched", note))
            self.db.commit()
        return wo

    def close_workorder(self, asset_id: str, ts: float) -> str | None:
        with self.lock:
            row = self.db.execute("SELECT id FROM workorder WHERE asset_id=? AND state!='closed' "
                                  "ORDER BY opened LIMIT 1", (asset_id,)).fetchone()
            if row:
                self.db.execute("UPDATE workorder SET state='closed', closed=? WHERE id=?", (ts, row[0]))
                self.db.commit()
            return row[0] if row else None

    def workorders(self, asset_id: str | None = None) -> list[dict]:
        q = "SELECT id, asset_id, opened, closed, state, note FROM workorder"
        args: tuple = ()
        if asset_id:
            q += " WHERE asset_id=?"
            args = (asset_id,)
        with self.lock:
            rows = self.db.execute(q + " ORDER BY opened DESC LIMIT 50", args).fetchall()
        return [dict(zip(("id", "asset_id", "opened", "closed", "state", "note"), r)) for r in rows]

    def first_curve(self, asset_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT ts, f, raw FROM rec WHERE asset_id=? AND raw IS NOT NULL "
                                  "ORDER BY ts LIMIT 1", (asset_id,)).fetchone()
        return {"ts": row[0], "f": json.loads(row[1]), "raw": json.loads(row[2])} if row else None

    def assets(self) -> list[dict]:
        with self.lock:
            cur = self.db.execute("SELECT asset_id, kind, node_id, site, label FROM asset ORDER BY asset_id").fetchall()
        return [dict(zip(("asset_id", "kind", "node_id", "site", "label"), r)) for r in cur]

    def series(self, asset_id: str) -> list[tuple[float, dict]]:
        with self.lock:
            cur = self.db.execute("SELECT ts, f FROM rec WHERE asset_id=? ORDER BY ts", (asset_id,)).fetchall()
        return [(ts, json.loads(f)) for ts, f in cur]

    def curves(self, asset_id: str, limit: int = 5) -> list[dict]:
        with self.lock:
            cur = self.db.execute(
                "SELECT ts, f, raw FROM rec WHERE asset_id=? AND raw IS NOT NULL ORDER BY ts DESC LIMIT ?",
                (asset_id, limit)).fetchall()
        return [{"ts": ts, "f": json.loads(f), "raw": json.loads(raw)} for ts, f, raw in cur]

    def audit_log(self, limit=100):
        with self.lock:
            cur = self.db.execute("SELECT ts, node_id, event, detail FROM audit ORDER BY rowid DESC LIMIT ?",
                                  (limit,)).fetchall()
        return [dict(zip(("ts", "node_id", "event", "detail"), r)) for r in cur]

    def count_ops_since(self, ts: float) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM rec WHERE ts > ? AND kind != 'track_circuit'",
                                   (ts,)).fetchone()[0]

    def counts(self):
        with self.lock:
            return dict(self.db.execute("SELECT node_id, COUNT(*) FROM rec GROUP BY node_id").fetchall())

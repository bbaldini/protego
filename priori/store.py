"""Central storage (SQLite; a product baseline would use a time-series DB, see roadmap BL2.0)."""
from __future__ import annotations

import json
import sqlite3
import threading


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS rec (
            asset_id TEXT, node_id TEXT, kind TEXT, ts REAL, f TEXT, raw TEXT);
        CREATE INDEX IF NOT EXISTS rec_asset_ts ON rec(asset_id, ts);
        CREATE TABLE IF NOT EXISTS asset (
            asset_id TEXT PRIMARY KEY, kind TEXT, node_id TEXT, site TEXT, label TEXT);
        CREATE TABLE IF NOT EXISTS audit (ts REAL, node_id TEXT, event TEXT, detail TEXT);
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
        return self.db.execute(
            "SELECT node_id, last_seq, last_digest, lost, rejected, last_seen FROM node_state").fetchall()

    def assets(self) -> list[dict]:
        cur = self.db.execute("SELECT asset_id, kind, node_id, site, label FROM asset ORDER BY asset_id")
        return [dict(zip(("asset_id", "kind", "node_id", "site", "label"), r)) for r in cur]

    def series(self, asset_id: str) -> list[tuple[float, dict]]:
        cur = self.db.execute("SELECT ts, f FROM rec WHERE asset_id=? ORDER BY ts", (asset_id,))
        return [(ts, json.loads(f)) for ts, f in cur]

    def curves(self, asset_id: str, limit: int = 5) -> list[dict]:
        cur = self.db.execute(
            "SELECT ts, f, raw FROM rec WHERE asset_id=? AND raw IS NOT NULL ORDER BY ts DESC LIMIT ?",
            (asset_id, limit))
        return [{"ts": ts, "f": json.loads(f), "raw": json.loads(raw)} for ts, f, raw in cur]

    def audit_log(self, limit=100):
        cur = self.db.execute("SELECT ts, node_id, event, detail FROM audit ORDER BY rowid DESC LIMIT ?", (limit,))
        return [dict(zip(("ts", "node_id", "event", "detail"), r)) for r in cur]

    def counts(self):
        return dict(self.db.execute("SELECT node_id, COUNT(*) FROM rec GROUP BY node_id").fetchall())

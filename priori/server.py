"""Central maintenance server: ingestion, condition assessment, REST API, dashboard."""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from .config import SITES, dev_keys
from .analytics import LIMITS, STATUS_ORDER, assess
import json

from .protocol import NodeState, Rejected, Verifier
from .store import Store

DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard" / "index.html"


def asset_view(store: Store, asset: dict, now: float | None = None) -> dict:
    rows = store.series(asset["asset_id"])
    kind = asset["kind"]
    failed = [ts for ts, f in rows if f.get("completed") is False]
    if kind == "point_machine":
        rows = [(ts, f) for ts, f in rows if f.get("completed", True)]
    if kind == "track_circuit":
        rows = [(ts, f) for ts, f in rows if not f.get("occupied")]
    if not rows:
        return {**asset, "site": SITES.get(asset["node_id"], ""), "status": "WATCH", "health": None, "rul_days": None,
                "reasons": ["no data yet"], "features": {}, "last_ts": None}
    ts = np.array([r[0] for r in rows])
    feats = {lim.feature: np.array([r[1][lim.feature] for r in rows]) for lim in LIMITS[kind]}
    a = assess(kind, ts, feats, now=now, failed_ops=failed)
    asset = {**asset, "site": SITES.get(asset["node_id"], asset["node_id"])}
    return {**asset, **a, "last_ts": float(ts[-1]), "n": len(rows), "failed_ops": len(failed)}


def create_app(db_path: str = ":memory:", keys=None) -> FastAPI:
    app = FastAPI(title="Priori — signalling remote diagnostics", version="1.2.0")
    store = Store(db_path)
    verifier = Verifier(keys or dev_keys())
    last_seen: dict[str, float] = {}
    for node, seq, digest, lost, rejected, seen in store.load_nodes():   # implements: SYS-026
        verifier.nodes[node] = NodeState(seq, digest, lost, json.loads(rejected))
        if seen:
            last_seen[node] = seen
    app.state.store, app.state.verifier = store, verifier

    @app.post("/api/v1/ingest")
    async def ingest(request: Request):
        env = await request.json()
        node = str(env.get("node_id", "?"))
        try:
            res = verifier.verify(env)
        except Rejected as e:                                         # implements: SYS-024
            store.audit(time.time(), node, "rejected", e.reason)
            if node in verifier.nodes:
                store.save_node(node, verifier.nodes[node], last_seen.get(node))
            raise HTTPException(status_code=401 if "mac" in e.reason or "key" in e.reason else 409,
                                detail=e.reason)
        if res["duplicate"]:
            return {"ack": env["seq"], "stored": 0, "duplicate": True}
        if res["gap"]:
            store.audit(time.time(), node, "sequence_gap", f"{res['gap']} message(s) lost")
        store.add_records(node, env["records"])
        last_seen[node] = time.time()
        store.save_node(node, verifier.nodes[node], last_seen[node])
        return {"ack": env["seq"], "stored": len(env["records"]), "duplicate": False}

    @app.get("/api/v1/fleet")
    def fleet():
        views = [asset_view(store, a) for a in store.assets()]
        for v in views:
            v.pop("features", None)
        views.sort(key=lambda v: (-STATUS_ORDER.index(v["status"]), v["asset_id"]))
        summary = {s: sum(v["status"] == s for v in views) for s in STATUS_ORDER}
        return {"summary": summary, "assets": views}

    @app.get("/api/v1/assets/{asset_id}")
    def asset(asset_id: str):
        match = [a for a in store.assets() if a["asset_id"] == asset_id]
        if not match:
            raise HTTPException(404, "unknown asset")
        view = asset_view(store, match[0])
        rows = store.series(asset_id)
        step = max(1, len(rows) // 1500)  # decimate for the browser
        view["series"] = [{"ts": ts, **f} for ts, f in rows[::step]]
        view["curves"] = store.curves(asset_id)
        return view

    @app.get("/api/v1/links")
    def links():
        out = []
        counts = store.counts()
        for node, st in verifier.nodes.items():
            out.append({"node_id": node, "last_seq": st.last_seq, "lost_msgs": st.lost,
                        "rejected": st.rejected, "records": counts.get(node, 0),
                        "last_seen": last_seen.get(node)})
        return {"links": sorted(out, key=lambda x: x["node_id"]), "audit": store.audit_log(30)}

    @app.get("/")
    def dashboard():
        return FileResponse(DASHBOARD)

    return app


def main():
    import uvicorn
    db = os.environ.get("PRIORI_DB", "priori.db")
    port = int(os.environ.get("PRIORI_PORT", "8820"))
    uvicorn.run(create_app(db), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()

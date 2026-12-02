"""Central maintenance server: ingestion, condition assessment, live stream, REST API, console."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse

from .analytics import LIMITS, STATUS_ORDER, assess
from .config import GATEWAYS, SITES, dev_keys
from .layout import layout_json
from .sbb import Board
from .network import MTTR_MIN, Network
from .twin import WORK_MIN, Twin
from .tracks import TrackIndex
from .geo import load_geo
from .protocol import NodeState, Rejected, Verifier
from .store import Store

DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard" / "index.html"
LIVE_WINDOW_S = 60          # records younger than this are pushed to live consoles
OFFLINE_AFTER_S = 6.0       # a live node silent for longer is shown offline
WATCH_TTL_S = 15.0


def asset_view(store: Store, asset: dict, now: float | None = None) -> dict:
    rows = store.series(asset["asset_id"])
    kind = asset["kind"]
    reset = store.last_repair(asset["asset_id"])
    failed = [ts for ts, f in rows if f.get("completed") is False]
    if kind == "point_machine":
        rows = [(ts, f) for ts, f in rows if f.get("completed", True)]
    if kind == "track_circuit":
        rows = [(ts, f) for ts, f in rows if not f.get("occupied")]
    site = SITES.get(asset["node_id"], asset["node_id"])
    if not rows:
        return {**asset, "site": site, "status": "WATCH", "health": None, "rul_days": None,
                "reasons": ["no data yet"], "features": {}, "last_ts": None, "n": 0, "failed_ops": 0}
    ts = np.array([r[0] for r in rows])
    feats = {lim.feature: np.array([r[1][lim.feature] for r in rows]) for lim in LIMITS[kind]}
    a = assess(kind, ts, feats, now=now or time.time(), failed_ops=failed, reset_ts=reset)
    last_failed = failed[-1] if failed and not (reset and failed[-1] <= reset) else None
    return {**asset, "site": site, **a, "last_ts": float(ts[-1]), "n": len(rows),
            "failed_ops": len(failed), "last_failed": last_failed, "last_repair": reset}


def create_app(db_path: str = ":memory:", keys=None) -> FastAPI:
    store = Store(db_path)
    verifier = Verifier(keys or dev_keys())
    last_seen: dict[str, float] = {}
    node_meta: dict[str, dict] = {}
    offline: set[str] = set()
    live_nodes: set[str] = set()     # nodes streaming in real time (not replaying history)
    watch: dict[str, float] = {}
    demo_cmds: deque = deque()
    events: deque = deque(maxlen=400)
    subscribers: set[asyncio.Queue] = set()
    live = {"state": None}
    cache = {"fleet": None, "at": 0.0, "dirty": True}

    for node, seq, digest, lost, rejected, seen in store.load_nodes():   # implements: SYS-026
        verifier.nodes[node] = NodeState(seq, digest, lost, json.loads(rejected))
        if seen:
            last_seen[node] = seen

    # ------------------------------------------------------------------ live hub
    def publish(msg: dict):
        for q in list(subscribers):
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(msg)

    def event(level: str, source: str, text: str, ts: float | None = None):
        e = {"t": ts or time.time(), "level": level, "source": source, "text": text}
        events.append(e)
        publish({"type": "event", "event": e})

    def fleet_payload():
        views = [asset_view(store, a) for a in store.assets()]
        for v in views:
            v.pop("features", None)
        views.sort(key=lambda v: (-STATUS_ORDER.index(v["status"]), v["asset_id"]))
        summary = {s: sum(v["status"] == s for v in views) for s in STATUS_ORDER}
        healths = [v["health"] for v in views if v["health"] is not None]
        return {"summary": summary, "assets": views, "ops_1h": store.count_ops_since(time.time() - 3600),
                "avg_health": round(float(np.mean(healths)), 1) if healths else None}

    def fleet_cached(max_age=2.5):
        if cache["fleet"] is None or (cache["dirty"] and time.time() - cache["at"] > max_age):
            cache.update(fleet=fleet_payload(), at=time.time(), dirty=False)
        return cache["fleet"]

    def links_payload():
        out = []
        counts = store.counts()
        now = time.time()
        known = [*SITES, *GATEWAYS]
        for node in known + sorted(n for n in verifier.nodes if n not in known and n in {
                b for b, _ in verifier.keys.values()}):
            st = verifier.nodes.get(node, NodeState())
            seen = last_seen.get(node)
            out.append({"node_id": node, "label": SITES.get(node) or GATEWAYS.get(node),
                        "last_seq": st.last_seq, "lost_msgs": st.lost, "rejected": st.rejected,
                        "records": counts.get(node, 0), "last_seen": seen,
                        "online": bool(seen and now - seen < OFFLINE_AFTER_S),
                        "buffered": node_meta.get(node, {}).get("buffered", 0),
                        "fw": node_meta.get(node, {}).get("fw")})
        return out

    def asset_status(aid: str) -> str:
        for a in (cache["fleet"] or {}).get("assets", []):
            if a["asset_id"] == aid:
                return a["status"]
        return "OK"

    def op_event(r: dict):
        f, aid = r["f"], r["asset_id"]
        if r["kind"] == "point_machine":
            if not f["completed"]:
                event("error", aid, f"{aid} did not complete its throw (timeout {f['throw_s']:.1f} s) "
                                    f"— obstruction suspected", r["ts"])
            else:
                lvl = "warn" if asset_status(aid) in ("ALERT", "FAULT") else "info"
                event(lvl, aid, f"{aid} thrown in {f['throw_s']:.2f} s · running current {f['i_run']:.2f} A",
                      r["ts"])
        elif r["kind"] == "level_crossing":
            lvl = "warn" if f["battery_v"] < 24.0 or asset_status(aid) in ("ALERT", "FAULT") else "info"
            event(lvl, aid, f"{aid} barriers down in {f['lower_s']:.1f} s · battery {f['battery_v']:.1f} V",
                  r["ts"])

    async def watchdog():
        while True:
            await asyncio.sleep(1.0)
            now = time.time()
            for node, seen in list(last_seen.items()):
                if node in live_nodes and node not in offline and OFFLINE_AFTER_S < now - seen < 120:
                    offline.add(node)
                    event("error", node, f"{node} uplink lost — datalogger buffering locally")

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(watchdog())
        yield
        task.cancel()

    app = FastAPI(title="Protego — signalling remote diagnostics", version="2.0.0", lifespan=lifespan)
    app.state.store, app.state.verifier = store, verifier

    # ------------------------------------------------------------------ ingest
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
            event("security", node, f"message claiming to be {node} rejected: {e.reason}")
            raise HTTPException(status_code=401 if "mac" in e.reason or "key" in e.reason else 409,
                                detail=e.reason)
        now = time.time()
        reply = {"ack": env["seq"], "stored": 0, "duplicate": res["duplicate"],
                 "raw_for": [a for a, exp in watch.items() if exp > now]}
        if node in GATEWAYS and demo_cmds:
            reply["demo"] = [demo_cmds.popleft() for _ in range(len(demo_cmds))]
        if res["duplicate"]:
            return reply
        if res["gap"]:
            store.audit(now, node, "sequence_gap", f"{res['gap']} message(s) lost")
            event("warn", node, f"{res['gap']} message(s) from {node} lost (sequence gap)")
        meta = env.get("meta") or {}
        node_meta[node] = {**meta, "fw": env.get("fw")}
        if node in offline:
            offline.discard(node)
            n = len(env["records"]) + meta.get("buffered", 0)
            event("ok", node, f"{node} back online — delivering {n} buffered records, nothing lost")

        if not env["records"] or any(r["kind"] == "ixl" or now - r["ts"] < 10 for r in env["records"]):
            live_nodes.add(node)
        records = [r for r in env["records"] if r["kind"] != "ixl"]
        for r in env["records"]:
            if r["kind"] != "ixl":
                continue
            st = r["f"]
            live["state"] = st
            publish({"type": "state", "state": st})
            for e in st.get("events", []):
                event(e["level"], e["source"], e["text"], e["t"])
            for aid in st.get("completed_work", []):
                wo = store.close_workorder(aid, r["ts"])
                store.add_repair(aid, r["ts"])
                cache.update(fleet=None, dirty=True)
                event("ok", aid, f"{wo + ' closed — ' if wo else ''}{aid} back in service")
        if records:
            store.add_records(node, records)
            cache["dirty"] = True
            for r in records:
                if now - r["ts"] < LIVE_WINDOW_S:
                    publish({"type": "op", "node": node, "rec": r})
                    op_event(r)
        last_seen[node] = now
        store.save_node(node, verifier.nodes[node], now)
        reply["stored"] = len(records)
        return reply

    # ------------------------------------------------------------------ read API
    @app.get("/api/v1/layout")
    def layout():
        return layout_json()

    board = Board(online=os.environ.get("PROTEGO_OFFLINE") != "1")
    board.departures()                  # start the first fetch in the background

    @app.get("/api/v1/timetable")
    def timetable():
        """Next S9 departures at Hochdorf (SBB real-time data via transport.opendata.ch)."""
        rows = board.departures()
        return {"station": "Hochdorf", "rows": rows[:8], "fetched": board.fetched, "error": board.error}

    # ------------------------------------------------------------------ real Swiss rail service
    net = Network(online=os.environ.get("PROTEGO_OFFLINE") != "1")
    app.state.network = net
    if os.environ.get("PROTEGO_NETWORK", "1") != "0":
        threading.Thread(target=net.start, daemon=True, name="network-load").start()
    svc_cache = {"at": 0.0, "data": None}

    def asset_ll(aid: str) -> tuple[float, float] | None:
        """Real coordinates of a (simulated) asset on the Seetal line."""
        g = load_geo() or {}
        if aid in g.get("points", {}):
            return tuple(g["points"][aid])
        for lc in g.get("level_crossings", []):
            if lc.get("asset") == aid:
                return lc["lat"], lc["lon"]
        piece = layout_json()["track_circuits"].get(aid)
        pts = g.get("pieces", {}).get(piece)
        if pts:
            return tuple(pts[len(pts) // 2])
        return None

    def service_payload():                                           # implements: SYS-037
        if svc_cache["data"] is not None and time.time() - svc_cache["at"] < 30:
            return svc_cache["data"]
        out = {}
        if net.available:
            fl = fleet_cached()
            for v in fl["assets"]:
                ll = asset_ll(v["asset_id"])
                if ll:
                    im = net.impact(v["asset_id"], v["kind"], *ll)
                    im["next"] = im["next"][:3]
                    out[v["asset_id"]] = im
        risky = [a for a in fleet_cached()["assets"] if a["status"] in ("ALERT", "FAULT") and a["asset_id"] in out]
        data = {"assets": out, "status": net.status(),
                "at_risk": {"assets": [a["asset_id"] for a in risky],
                            "trains": sum(out[a["asset_id"]]["if_fails_now"]["trains"] for a in risky),
                            "delay_min": sum(out[a["asset_id"]]["if_fails_now"]["delay_min"] for a in risky),
                            "trains_today": sum(out[a["asset_id"]]["trains_today"] for a in risky)}}
        svc_cache.update(at=time.time(), data=data)
        return data

    @app.get("/api/v1/network/status")
    def network_status():
        return net.status()

    @app.get("/api/v1/network/trains")
    def network_trains(bbox: str | None = None):
        """Estimated positions of all running trains (timetable + live delay, along the track)."""
        bb = None
        if bbox:
            try:
                bb = tuple(float(x) for x in bbox.split(","))[:4]
            except ValueError:
                raise HTTPException(400, "bbox = south,west,north,east")
        now = time.time()
        return {"t": now, "lookahead_s": 5.0, "trains": net.trains(now, bb), "status": net.status()}

    @app.get("/api/v1/network/alerts")
    def network_alerts(lang: str = "en"):
        """Live rail disruptions in Switzerland (GTFS Service Alerts)."""
        return {"alerts": net.alerts(lang=lang), "status": net.status()}

    @app.get("/api/v1/service")
    def service():
        """Real trains over each monitored asset and what a failure now would cost."""
        return service_payload()

    @app.get("/api/v1/assets/{asset_id}/service")
    def asset_service(asset_id: str):
        match = [a for a in store.assets() if a["asset_id"] == asset_id]
        ll = asset_ll(asset_id)
        if not match or not ll:
            raise HTTPException(404, "unknown asset")
        if not net.available:
            return {"available": False, "status": net.status()}
        im = net.impact(asset_id, match[0]["kind"], *ll)
        im["alerts"] = net.alerts_near(*ll, radius_m=8000)
        im["available"] = True
        return im

    # ------------------------------------------------------------------ digital twin (what-if)
    twin = Twin(net)
    scenarios: dict[str, object] = {}
    plan_cache: dict[tuple, tuple] = {}

    def asset_links(aid: str):
        match = [a for a in fleet_cached()["assets"] if a["asset_id"] == aid]
        ll = asset_ll(aid)
        if not match or not ll:
            raise HTTPException(404, "unknown asset")
        if not net.available:
            raise HTTPException(503, "Swiss timetable not loaded (tools/build_rail.py)")
        return match[0], {(a, b): f for a, b, f in net.link_asset(aid, *ll)}

    track_index = TrackIndex()

    def place_links(lat: float, lon: float, mode: str = "point"):
        """Any point of the Swiss network.

        station: everything through the station is stopped (e.g. its object controller failed),
                 trains whose track passes within 60 m, one closure for all.
        point:   one track at a point picked on the map: snapped to the nearest OSM track, only
                 the line through it (25 m), and the parallel tracks there stay open."""
        if not net.available:
            raise HTTPException(503, "Swiss timetable not loaded (tools/build_rail.py)")
        if not (45.7 <= lat <= 48.0 and 5.8 <= lon <= 10.6):
            raise HTTPException(400, "lat/lon outside Switzerland")
        tracks, radius = 1, 60.0
        if mode == "point":
            sn = track_index.snap(lat, lon)
            if sn is None:
                return f"loc:{lat:.5f},{lon:.5f}", None, {}, 1, (lat, lon)
            lat, lon, tracks = sn
            radius = 25.0
        key = f"{mode}:{lat:.5f},{lon:.5f}"
        near = min(net.stops, key=lambda x: (x[2] - lat) ** 2 + ((x[3] - lon) * 0.68) ** 2)
        links = {(a, b): f for a, b, f in net.link_asset(key, lat, lon, radius)}
        return key, near[1], links, tracks, (lat, lon)

    def run_view(r) -> dict:
        st = lambda i: net.stops[r.trip.stops[i]][1]  # noqa: E731
        return {"id": r.trip.key, "label": r.trip.label, "to": r.trip.to, "from": st(0), "cause": r.cause,
                "held_at": st(r.held_at) if r.held_at is not None else None,
                "held_from": r.dep0[r.held_at] if r.held_at is not None else None,
                "held_min": round(r.held_s / 60, 1), "extra_end_min": round(r.extra_end / 60, 1),
                "extra_max_min": round(r.extra_max / 60, 1), "dep": r.dep[0], "arr": r.arr[-1]}

    @app.get("/api/v1/assets/{asset_id}/twin")
    def twin_plan(asset_id: str, minutes: float | None = None):
        """Intervene now, or when? Planned work at every slot of the next 24 h vs. the risk of waiting.
        # implements: SYS-045"""
        a, links = asset_links(asset_id)
        key = (asset_id, minutes, a["status"], a.get("rul_days"), net._rt_ver)
        hit = plan_cache.get(key)
        if hit and time.time() - hit[0] < 120:
            return hit[1]
        with net._lock:
            p = twin.plan(links, a["kind"], a["status"], a.get("rul_days"), minutes=minutes)
        p.update(asset_id=asset_id, status=a["status"], rul_days=a.get("rul_days"), linked=bool(links))
        if len(plan_cache) > 64:
            plan_cache.clear()
        plan_cache[key] = (time.time(), p)
        return p

    reparo = {"at": 0.0, "data": None}
    REPARO_URL = os.environ.get("REPARO_URL", "http://127.0.0.1:8830").rstrip("/")
    TWIN_STATUS = {"alarm": "FAULT", "degraded": "ALERT", "minor": "WATCH", "watch": "WATCH", "ok": "OK"}

    @app.get("/api/v1/fieldservice")
    def fieldservice():
        """Installed base and open tickets of the technical-assistance desk (Reparo), for the map."""
        if reparo["data"] is not None and time.time() - reparo["at"] < 30:
            return reparo["data"]
        try:
            import httpx
            lines = httpx.get(f"{REPARO_URL}/api/map", timeout=3).json()
            queue = httpx.get(f"{REPARO_URL}/api/queue", timeout=3).json()
        except Exception as e:  # Reparo not running: the layer is simply empty
            data = {"available": False, "url": REPARO_URL, "error": type(e).__name__}
        else:
            sites = []
            for ln in lines:
                for st in ln["stations"]:
                    if st.get("lat") is None:
                        continue
                    status = TWIN_STATUS.get(st["status"], "OK")
                    rul = st.get("risk_days")
                    if st["status"] == "watch" and rul is not None and rul < 14:
                        status = "ALERT"
                    tickets = [{k: q.get(k) for k in ("id", "ci", "kind", "severity", "symptom", "opened",
                                                      "restore_left_h", "restore_due")}
                               for q in queue if q["site"] == st["code"]]
                    sites.append({**st, "line": ln["name"], "line_kind": ln["kind"], "twin_status": status,
                                  "tickets": tickets})
            data = {"available": True, "url": REPARO_URL, "sites": sites}
        reparo.update(at=time.time(), data=data)
        return data

    @app.get("/api/v1/twin/place")
    def twin_place(lat: float, lon: float, kind: str = "point_machine", status: str = "OK",
                   rul_days: float | None = None, minutes: float | None = None, mode: str = "point"):
        """The same decision for any point of the network (a station of the field-service base,
        or a point picked on the map). Condition comes from the caller.  # implements: SYS-045"""
        if kind not in MTTR_MIN or status not in ("OK", "WATCH", "ALERT", "FAULT"):
            raise HTTPException(400, "kind or status not recognised")
        key, near, links, tracks, ll = place_links(lat, lon, "station" if mode == "station" else "point")
        ck = (key, kind, status, rul_days, minutes, net._rt_ver)
        hit = plan_cache.get(ck)
        if hit and time.time() - hit[0] < 120:
            return hit[1]
        with net._lock:
            p = twin.plan(links, kind, status, rul_days, minutes=minutes, tracks=tracks)
        p.update(asset_id=key, near=near, snapped=ll, mode=mode, status=status, rul_days=rul_days, linked=bool(links),
                 trains_today=len(twin._passages(links, time.time() - 12 * 3600, time.time() + 12 * 3600)))
        plan_cache[ck] = (time.time(), p)
        return p

    @app.post("/api/v1/twin/scenarios")
    async def twin_run(request: Request):
        """Run one scenario: close the track over an asset from `start` for `minutes`.  # implements: SYS-044"""
        b = await request.json()
        if b.get("lat") is not None:
            try:
                lat, lon = float(b["lat"]), float(b["lon"])
            except (TypeError, ValueError, KeyError):
                raise HTTPException(400, "lat and lon must be numbers")
            key, _, links, tracks, ll = place_links(lat, lon, "station" if b.get("mode") == "station" else "point")
            k = b.get("asset_kind") if b.get("asset_kind") in MTTR_MIN else "point_machine"
            a = {"asset_id": key, "kind": k, "ll": ll}
        else:
            a, links = asset_links(str(b.get("asset_id", "")))
        kind = "failure" if b.get("kind") == "failure" else "planned"
        try:
            start = float(b.get("start") or time.time())
            minutes = float(b.get("minutes") or 0) or None
        except (TypeError, ValueError):
            raise HTTPException(400, "start (epoch s) and minutes must be numbers")
        minutes = minutes or (MTTR_MIN if kind == "failure" else WORK_MIN).get(a["kind"], 60)
        if not 1 <= minutes <= 24 * 60 or abs(start - time.time()) > 36 * 3600:
            raise HTTPException(400, "minutes 1..1440, start within 36 h")
        tracks = tracks if b.get("lat") is not None else 1
        with net._lock:
            r = twin.simulate(links, start, minutes, kind, tracks)
        sid = f"sc-{int(time.time() * 1000) % 10**9}"
        scenarios[sid] = r
        while len(scenarios) > 12:
            scenarios.pop(next(iter(scenarios)))
        ll = a.get("ll") or asset_ll(a["asset_id"])
        last = max([x.arr[-1] for x in r.runs] + [r.end])
        return {"id": sid, "asset_id": a["asset_id"], "asset_ll": ll, **r.summary(),
                "trains": [run_view(x) for x in r.runs], "play_from": start - 300, "play_to": last + 300}

    @app.get("/api/v1/twin/scenarios/{sid}/positions")
    def twin_positions(sid: str, t: float, t2: float | None = None, bbox: str | None = None):
        """Every train at time t under the scenario (affected trains carry their extra delay)."""
        r = scenarios.get(sid)
        if r is None:
            raise HTTPException(404, "scenario expired, run it again")
        bb = None
        if bbox:
            try:
                bb = tuple(float(x) for x in bbox.split(","))[:4]
            except ValueError:
                raise HTTPException(400, "bbox = south,west,north,east")
        now = twin.positions(r, t, bb)
        if t2 is not None and 0 < t2 - t <= 3600:
            later = {x["id"]: x for x in twin.positions(r, t2, None)}
            for x in now:
                y = later.get(x["id"])
                x["p2"] = y["p"] if y else x["p"]
        return {"t": t, "t2": t2, "closed": r.start <= t < r.end, "start": r.start, "end": r.end,
                "trains": now}

    @app.get("/api/v1/fleet")
    def fleet():
        return fleet_cached(0)

    @app.get("/api/v1/assets/{asset_id}")
    def asset(asset_id: str):
        match = [a for a in store.assets() if a["asset_id"] == asset_id]
        if not match:
            raise HTTPException(404, "unknown asset")
        view = asset_view(store, match[0])
        rows = store.series(asset_id)
        step = max(1, len(rows) // 1200)
        view["series"] = [{"ts": ts, **f} for ts, f in rows[::step]]
        view["curves"] = store.curves(asset_id, 3)
        view["reference"] = store.first_curve(asset_id)
        view["workorders"] = store.workorders(asset_id)
        return view

    @app.get("/api/v1/links")
    def links():
        return {"links": links_payload(), "audit": store.audit_log(30)}

    @app.get("/api/v1/workorders")
    def workorders():
        return store.workorders()

    # ------------------------------------------------------------------ actions
    @app.post("/api/v1/watch/{asset_id}")
    def watch_asset(asset_id: str):
        """A console has a live view open: the edge streams raw curves on demand (SYS-014)."""
        watch[asset_id] = time.time() + WATCH_TTL_S
        return {"watching": asset_id, "until": watch[asset_id]}

    @app.post("/api/v1/workorders")
    async def create_workorder(request: Request):
        body = await request.json()
        aid = body.get("asset_id")
        if aid not in {a["asset_id"] for a in store.assets()}:
            raise HTTPException(404, "unknown asset")
        wo = store.create_workorder(aid, body.get("note", ""))
        demo_cmds.append({"action": "repair", "target": aid})    # the simulated field team
        event("info", aid, f"{wo} opened — maintenance team dispatched to {aid}")
        return {"id": wo}

    @app.post("/api/v1/demo")
    async def demo(request: Request):
        """Scenario injection for the demo (delivered to the simulator, never to a product node)."""
        body = await request.json()
        if body.get("action") not in ("obstruct", "outage", "attack"):
            raise HTTPException(400, "unknown action")
        demo_cmds.append(body)
        return {"queued": body}

    # ------------------------------------------------------------------ live stream (SSE)
    @app.get("/api/v1/stream")
    async def stream(request: Request):
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        subscribers.add(q)

        async def gen():
            try:
                hello = {"type": "hello", "state": live["state"], "events": list(events)[-80:],
                         "fleet": await run_in_threadpool(fleet_cached, 0),
                         "links": links_payload(), "workorders": store.workorders()}
                yield f"data: {json.dumps(hello)}\n\n"
                last_periodic = time.time()
                while not await request.is_disconnected():
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=1.0)
                        yield f"data: {json.dumps(msg)}\n\n"
                    except asyncio.TimeoutError:
                        pass
                    if time.time() - last_periodic > 2.0:
                        last_periodic = time.time()
                        fl = await run_in_threadpool(fleet_cached)
                        yield f"data: {json.dumps({'type': 'fleet', 'fleet': fl})}\n\n"
                        links_msg = {"type": "links", "links": links_payload(),
                                     "workorders": store.workorders()}
                        yield f"data: {json.dumps(links_msg)}\n\n"
            finally:
                subscribers.discard(q)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/")
    def dashboard():
        return FileResponse(DASHBOARD)

    return app


def main():
    import uvicorn
    db = os.environ.get("PROTEGO_DB", "protego.db")
    port = int(os.environ.get("PROTEGO_PORT", "8820"))
    uvicorn.run(create_app(db), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()

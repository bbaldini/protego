"""One command demo: fresh server + 30 days of history + live trains, console opens in the browser.

    python -m trackwatch.demo [--port 8820] [--days 30] [--no-browser]
"""
from __future__ import annotations

import argparse
import contextlib
import os
import tempfile
import threading
import time
import webbrowser

import httpx
import uvicorn

from . import sim
from .server import create_app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8820)
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    db = os.path.join(tempfile.gettempdir(), "trackwatch-demo.db")
    for suffix in ("", "-journal"):
        with contextlib.suppress(FileNotFoundError):
            os.remove(db + suffix)
    app = create_app(db)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port,
                                           log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{args.port}"
    client = httpx.Client(base_url=base, timeout=30)
    for _ in range(100):
        with contextlib.suppress(httpx.HTTPError):
            if client.get("/api/v1/layout").status_code == 200:
                break
        time.sleep(0.1)

    def send_http(env):
        try:
            r = client.post("/api/v1/ingest", json=env)
            return r.json() if r.status_code == 200 else False
        except httpx.HTTPError:
            return False

    def send_raw(env):
        with contextlib.suppress(httpx.HTTPError):
            client.post("/api/v1/ingest", json=env)

    print(f"building {args.days:.0f} days of history…")
    from fastapi.testclient import TestClient
    local = TestClient(app)                     # same app object, no network: fast backfill

    def send_local(env):
        r = local.post("/api/v1/ingest", json=env)
        return r.json() if r.status_code == 200 else False

    fleet, loggers, rng = sim.run(send_local, days=args.days)
    print(f"console: {base}")
    if not args.no_browser:
        webbrowser.open(base)
    try:
        sim.live(send_http, send_raw, fleet, loggers, rng)
    except KeyboardInterrupt:
        server.should_exit = True


if __name__ == "__main__":
    main()

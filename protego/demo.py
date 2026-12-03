"""One command demo: fresh server + 30 days of history + live trains, console opens in the browser.

    python -m protego.demo [--port 8820] [--days 30] [--no-browser] [--reparo PATH | --no-reparo]

Starts Reparo (the technical-assistance desk, ../reparo by default) too, if it is
not already running, so its stations appear on the map.
"""
from __future__ import annotations

import argparse
import contextlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser

import httpx
import uvicorn

from . import sim
from .server import create_app


def start_reparo(path: str | None) -> None:
    """Start the technical-assistance desk (Reparo) if it is not running yet, so the
    field-service layer of the map is filled. Stopped together with the demo."""
    url = os.environ.get("REPARO_URL", "http://127.0.0.1:8830").rstrip("/")
    with contextlib.suppress(httpx.HTTPError):
        if httpx.get(f"{url}/api/map", timeout=1).status_code == 200:
            print(f"Reparo already running at {url}")
            return
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.abspath(path or os.path.join(os.path.dirname(here), "reparo"))
    if not os.path.isfile(os.path.join(path, "reparo", "server.py")):
        print(f"Reparo not found at {path}: field-service layer off "
              "(clone github.com/bbaldini/reparo next to this repo, or pass --reparo)")
        return
    port = url.rsplit(":", 1)[-1].split("/")[0]
    env = {**os.environ, "REPARO_PORT": port if port.isdigit() else "8830"}
    proc = subprocess.Popen([sys.executable, "-m", "reparo.server"], cwd=path, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import atexit
    atexit.register(proc.terminate)
    for _ in range(150):
        with contextlib.suppress(httpx.HTTPError):
            if httpx.get(f"{url}/api/map", timeout=1).status_code == 200:
                print(f"Reparo started at {url}")
                return
        if proc.poll() is not None:
            break
        time.sleep(0.2)
    print("Reparo did not start: field-service layer off")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8820)
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--reparo", default=os.environ.get("REPARO_DIR"),
                    help="Reparo checkout to start next to Protego (default: ../reparo)")
    ap.add_argument("--no-reparo", action="store_true")
    args = ap.parse_args()

    import socket
    with socket.socket() as so:
        if so.connect_ex(("127.0.0.1", args.port)) == 0:
            sys.exit(f"port {args.port} is busy: is the demo already running? "
                     f"Open http://127.0.0.1:{args.port}/ or pass --port")
    db = os.path.join(tempfile.gettempdir(), f"protego-demo-{args.port}.db")
    for suffix in ("", "-journal", "-wal", "-shm"):
        with contextlib.suppress(FileNotFoundError):
            os.remove(db + suffix)
    if not args.no_reparo:
        start_reparo(args.reparo)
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

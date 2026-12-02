"""Live SBB timetable for the demo line (S9 at Hochdorf).

Source: transport.opendata.ch (Swiss public transport API, no key needed),
which serves the official SBB/opentransportdata.swiss real-time data.
Only the timetable is real: train positions on the map are simulated from it.
Without network access the board falls back to the regular half-hourly pattern.
"""
from __future__ import annotations

import datetime as dt
import threading
import time

import httpx

STATION = "Hochdorf"
URL = "https://transport.opendata.ch/v1/stationboard"
SOUTH, NORTH = "Luzern", "Lenzburg"           # direction +1 / -1 in the world
REFRESH_S = 60.0


def _parse(board: list[dict]) -> list[dict]:
    out = []
    for j in board:
        if j.get("category") != "S" or j.get("number") != "9":
            continue
        stop = j.get("stop") or {}
        dep = stop.get("departure")
        if not dep or j.get("to") not in (SOUTH, NORTH):
            continue
        prog = stop.get("prognosis") or {}
        out.append({
            "train": f"S9 {int(j['name'])}" if str(j.get("name", "")).isdigit() else "S9",
            "to": j["to"], "dir": 1 if j["to"] == SOUTH else -1,
            "dep": dt.datetime.strptime(dep, "%Y-%m-%dT%H:%M:%S%z").timestamp(),
            "delay": stop.get("delay") or 0,
            "platform": prog.get("platform") or stop.get("platform"),
            "source": "SBB live",
        })
    return out


def _pattern(now: float) -> list[dict]:
    """Offline fallback: the S9 crosses at Hochdorf at :29 and :59."""
    base = dt.datetime.fromtimestamp(now).replace(second=0, microsecond=0)
    out = []
    for k in range(4):
        t = base.replace(minute=0) + dt.timedelta(minutes=29 + 30 * k)
        for d, to, pf in ((1, SOUTH, "1"), (-1, NORTH, "2")):
            out.append({"train": "S9", "to": to, "dir": d, "dep": t.timestamp(), "delay": 0,
                        "platform": pf, "source": "timetable (offline)"})
    return [x for x in out if x["dep"] > now - 120]


class Board:
    def __init__(self, online: bool = True):
        self.online = online
        self.rows: list[dict] = []
        self.fetched = 0.0
        self.error = ""
        self._lock = threading.Lock()
        self._busy = False

    def _fetch(self):
        try:
            r = httpx.get(URL, params={"station": STATION, "limit": 12}, timeout=8.0)
            r.raise_for_status()
            rows = _parse(r.json().get("stationboard", []))
            with self._lock:
                if rows:
                    self.rows, self.error = rows, ""
                self.fetched = time.time()
        except Exception as e:                    # offline, rate limited, ...
            with self._lock:
                self.error, self.fetched = type(e).__name__, time.time()
        finally:
            self._busy = False

    def departures(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        if self.online and not self._busy and now - self.fetched > REFRESH_S:
            self._busy = True
            threading.Thread(target=self._fetch, daemon=True).start()
        with self._lock:
            rows = [r for r in self.rows if r["dep"] + 60 * (r["delay"] or 0) > now - 120]
        return rows or _pattern(now)

    def next_service(self, direction: int, taken: set[str] = frozenset()) -> dict:
        for r in self.departures():
            if r["dir"] == direction and (r["train"] == "S9" or r["train"] not in taken):
                return r
        return {"train": "S9", "to": SOUTH if direction > 0 else NORTH, "dir": direction,
                "dep": None, "delay": 0, "platform": None, "source": "timetable (offline)"}

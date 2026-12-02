"""Swiss rail network, live: estimated train positions, real disruptions, service impact.

What is real and what is estimated:
- timetable   official Swiss GTFS (tools/build_rail.py), every rail trip of the day
- delays      GTFS-RT trip updates from opentransportdata.swiss, refreshed every 30 s
- disruptions GTFS Service Alerts from opentransportdata.swiss, refreshed every 2 min
- position    ESTIMATED: scheduled time + real delay, interpolated along the OSM
              track between the two stops (tools/build_paths.py). No public feed
              publishes the GPS position of Swiss trains.

The asset sensors stay simulated (that data is not public). This module links
them to the real service: which real trains pass over an asset, and what a
failure would cost in delay if it happened now.

API keys are read from ~/.config/protego/gtfs-rt.key and gtfs-sa.key (or the
PROTEGO_GTFS_RT_KEY / PROTEGO_GTFS_SA_KEY environment variables) and are never
logged or returned by the API.
"""
from __future__ import annotations

import bisect
import functools
import datetime as dt
import gzip
import json
import math
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from . import gtfsrt

TZ = ZoneInfo("Europe/Zurich")
CACHE = Path(os.environ.get("PROTEGO_CACHE", Path.home() / ".cache" / "protego"))
KEYS = Path(os.environ.get("PROTEGO_KEYS", Path.home() / ".config" / "protego"))
RT_URL = "https://api.opentransportdata.swiss/la/gtfs-rt"
SA_URL = "https://api.opentransportdata.swiss/la/gtfs-sa"
RT_EVERY_S, SA_EVERY_S = 30.0, 120.0
LOOKAHEAD_S = 5.0                     # client interpolates between now and now + 5 s

# Assumed time to restore service after a failure (call-out + repair), minutes.
# Planning assumptions, not measured: in a product they would come from the
# maintainer's own incident history.
MTTR_MIN = {"point_machine": 90, "track_circuit": 75, "level_crossing": 60}
NEAR_ASSET_M = 60.0
CH_BBOX = (45.75, 5.85, 47.88, 10.55)    # Switzerland + border stations; trains beyond are not shown

LAT0 = 46.8
KX, KY = 111320 * math.cos(math.radians(LAT0)), 110540


def _xy(lat, lon):
    return lon * KX, lat * KY


def station_of(stop_id: str) -> str:
    """ch:1:sloid:2024:1:1 (platform) -> ch:1:sloid:2024 (station)."""
    p = stop_id.split(":")
    return ":".join(p[:4]) if len(p) > 4 and p[2] == "sloid" else stop_id


def read_key(name: str) -> str | None:
    env = os.environ.get(f"PROTEGO_{name.upper().replace('-', '_')}_KEY")
    if env:
        return env.strip()
    p = KEYS / f"{name}.key"
    try:
        k = p.read_text().strip()
        return k or None
    except OSError:
        return None


def ease(u: float) -> float:
    """Fraction of distance covered at fraction u of the running time (accelerate, cruise, brake)."""
    u = min(1.0, max(0.0, u))
    return u - math.sin(2 * math.pi * u) / (2 * math.pi) * 0.6


def ease_inv(f: float) -> float:
    return _ease_inv(round(f, 4))


@functools.lru_cache(maxsize=65536)
def _ease_inv(f: float) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(30):
        m = (lo + hi) / 2
        if ease(m) < f:
            lo = m
        else:
            hi = m
    return (lo + hi) / 2


@dataclass
class Trip:
    tid: str
    line: str
    cat: str
    num: str
    to: str
    op: str
    route: str
    stops: list[int]
    arr: list[float]
    dep: list[float]
    day: str = ""                   # service date YYYYMMDD: trip ids repeat every day

    @property
    def key(self) -> str:
        return f"{self.tid}@{self.day}"

    @property
    def label(self) -> str:
        return f"{self.line} {self.num}".strip() if self.num else self.line


@dataclass
class Path_:
    pts: list[tuple[float, float]]
    cum: list[float]

    @classmethod
    def of(cls, pts):
        xy = [_xy(a, b) for a, b in pts]
        cum = [0.0]
        for p, q in zip(xy, xy[1:]):
            cum.append(cum[-1] + math.hypot(q[0] - p[0], q[1] - p[1]))
        return cls([tuple(p) for p in pts], cum)

    def at(self, f: float) -> tuple[float, float, float]:
        """-> lat, lon, heading (deg, 0 = north, clockwise)."""
        L = self.cum[-1]
        if L <= 0:
            return self.pts[0][0], self.pts[0][1], 0.0
        d = min(L, max(0.0, f * L))
        i = max(0, min(len(self.cum) - 2, bisect.bisect_right(self.cum, d) - 1))
        seg = (self.cum[i + 1] - self.cum[i]) or 1.0
        u = (d - self.cum[i]) / seg
        (a0, o0), (a1, o1) = self.pts[i], self.pts[i + 1]
        hd = math.degrees(math.atan2((o1 - o0) * KX, (a1 - a0) * KY)) % 360
        return a0 + u * (a1 - a0), o0 + u * (o1 - o0), hd


@dataclass
class Network:
    online: bool = True
    stops: list[tuple[str, str, float, float]] = field(default_factory=list)
    trips: list[Trip] = field(default_factory=list)
    paths: dict[str, list] = field(default_factory=dict)
    rt: dict = field(default_factory=dict)
    rt_ts: float = 0.0
    alerts_raw: list = field(default_factory=list)
    sa_ts: float = 0.0
    error: dict = field(default_factory=dict)
    loaded_for: str = ""
    source: str = ""

    def __post_init__(self):
        self._lock = threading.Lock()
        self._pcache: dict[str, Path_] = {}
        self._eff: dict[str, tuple] = {}
        self._rt_ver = 0
        self._started = False
        self._rail_routes: set[str] = set()
        self._rail_trips: set[str] = set()
        self._rail_stations: dict[str, int] = {}
        self._asset_links: dict[str, list] = {}

    # ------------------------------------------------------------------ static data
    @property
    def available(self) -> bool:
        return bool(self.trips)

    def load(self, today: dt.date | None = None, files: list[Path] | None = None,
             paths_file: Path | None = None):
        today = today or dt.datetime.now(TZ).date()
        if files is None:
            files = [CACHE / f"rail-{d:%Y%m%d}.json.gz" for d in (today - dt.timedelta(days=1), today,
                                                                    today + dt.timedelta(days=1))]
        stops: dict[str, int] = {}
        S: list = []
        trips: list[Trip] = []
        for p in files:
            if not p.exists():
                continue
            doc = json.load(gzip.open(p, "rt", encoding="utf-8"))
            day = dt.date.fromisoformat(doc["date"])
            noon = dt.datetime(day.year, day.month, day.day, 12, tzinfo=TZ).timestamp()
            base = noon - 12 * 3600            # GTFS: times are relative to "noon minus 12 h"
            loc = []
            for sid, name, lat, lon in doc["stops"]:
                if sid not in stops:
                    stops[sid] = len(S)
                    S.append((sid, name, lat, lon))
                loc.append(stops[sid])
            for t in doc["trips"]:
                tid, line, cat, num, to, op, st = t[:7]
                route = t[7] if len(t) > 7 else ""
                trips.append(Trip(tid, line, cat, num, to, op, route, [loc[s] for s, _, _ in st],
                                  [base + a for _, a, _ in st], [base + b for _, _, b in st], f"{day:%Y%m%d}"))
            self.source = doc.get("source", "")
        trips.sort(key=lambda t: t.dep[0])
        pp = paths_file or CACHE / "paths.json.gz"
        paths = json.load(gzip.open(pp, "rt", encoding="utf-8")) if pp.exists() else {}
        with self._lock:
            self.stops, self.trips, self.paths = S, trips, paths
            self._pcache.clear()
            self._eff.clear()
            self._starts = [t.dep[0] for t in trips]
            self._max_dur = max((t.arr[-1] - t.dep[0] for t in trips), default=0.0)
            self._rail_routes = {t.route for t in trips if t.route}
            self._rail_trips = {t.tid for t in trips}
            self._rail_stations = {}
            for i, s in enumerate(S):
                self._rail_stations.setdefault(station_of(s[0]), i)
            self._asset_links.clear()
            self.loaded_for = today.isoformat()

    def path(self, a: int, b: int) -> Path_:
        ka, kb = self.stops[a][0], self.stops[b][0]
        k = f"{ka}|{kb}"
        p = self._pcache.get(k)
        if p is None:
            pts = self.paths.get("|".join(sorted((ka, kb))))
            if pts is None:
                pts = [self.stops[a][2:4], self.stops[b][2:4]]
            elif ka > kb:
                pts = pts[::-1]
            p = self._pcache[k] = Path_.of(pts)
        return p

    # ------------------------------------------------------------------ live feeds
    def start(self):
        if self._started:
            return
        self._started = True
        if not self.available:
            self.load()
        if self.online:
            threading.Thread(target=self._loop, daemon=True, name="gtfs-feeds").start()

    def _get(self, url: str, key: str) -> bytes:
        r = httpx.get(url, headers={"Authorization": f"Bearer {key}", "User-Agent": "protego/2.0"},
                      timeout=60, follow_redirects=True)
        r.raise_for_status()
        return r.content

    def fetch_rt(self):
        key = read_key("gtfs-rt")
        if not key:
            self.error["rt"] = "no GTFS-RT key (see README)"
            return
        try:
            ts, tu = gtfsrt.trip_updates(self._get(RT_URL, key))
            tu = {k: v for k, v in tu.items() if v["trip"] in self._rail_trips} if self._rail_trips else tu
            with self._lock:
                self.rt, self.rt_ts = tu, float(ts or time.time())
                self._rt_ver += 1
                self._eff.clear()
            self.error.pop("rt", None)
        except Exception as e:  # network or server error: keep the last good data
            self.error["rt"] = f"{type(e).__name__}"

    def fetch_sa(self):
        key = read_key("gtfs-sa")
        if not key:
            self.error["sa"] = "no GTFS-SA key (see README)"
            return
        try:
            al = gtfsrt.alerts(self._get(SA_URL, key))
            with self._lock:
                self.alerts_raw, self.sa_ts = al, time.time()
            self.error.pop("sa", None)
        except Exception as e:
            self.error["sa"] = f"{type(e).__name__}"

    def _loop(self):
        last_sa = 0.0
        while True:
            today = dt.datetime.now(TZ).date().isoformat()
            if today != self.loaded_for:
                self.load()
            self.fetch_rt()
            if time.time() - last_sa > SA_EVERY_S:
                self.fetch_sa()
                last_sa = time.time()
            time.sleep(RT_EVERY_S)

    # ------------------------------------------------------------------ positions
    def effective(self, t: Trip) -> tuple[list[float], list[float], bool, bool]:
        """Scheduled times shifted by the real delay -> (arr, dep, has_realtime, canceled)."""
        e = self._eff.get(t.key)
        if e is not None:
            return e
        u = self.rt.get(t.key) or self.rt.get(t.tid)       # updates without a start date: any instance
        if not u:
            e = (t.arr, t.dep, False, False)
        else:
            ids, seqs = u["ids"], u["stops"]
            known = [ids.get(self.stops[s][0], seqs.get(i + 1)) for i, s in enumerate(t.stops)]
            cur = next((d for d in known if d is not None), u.get("delay") or 0)
            arr, dep = [], []
            for i in range(len(t.stops)):
                if known[i] is not None:
                    cur = known[i]
                a = t.arr[i] + cur
                d = max(a, t.dep[i] + cur)
                if arr and a < dep[-1]:          # a delay never makes a train arrive before it left
                    a = d = max(dep[-1], d)
                arr.append(a)
                dep.append(d)
            e = (arr, dep, True, u["canceled"])
        self._eff[t.key] = e
        return e

    def locate(self, t: Trip, now: float):
        """-> None if not running, else dict with position, heading, delay, stop info."""
        arr, dep, rt, canceled = self.effective(t)
        if canceled or now > arr[-1] or now < min(dep[0], t.dep[0]):
            return None
        if now < dep[0]:                    # departure time passed, train still waiting at the origin
            s = self.stops[t.stops[0]]
            hd = self.path(t.stops[0], t.stops[1]).at(0.0)[2] if len(t.stops) > 1 else 0.0
            return {"lat": s[2], "lon": s[3], "hd": hd, "next": 0, "at_stop": True,
                    "delay": round(dep[0] - t.dep[0]), "rt": rt}
        i = bisect.bisect_right(dep, now) - 1          # last departure at or before now
        i = max(0, i)
        if i + 1 < len(arr) and now < arr[i + 1]:
            p = self.path(t.stops[i], t.stops[i + 1])
            span = max(1.0, arr[i + 1] - dep[i])
            lat, lon, hd = p.at(ease((now - dep[i]) / span))
            nxt, at_stop = i + 1, False
        else:
            j = min(i + 1, len(arr) - 1) if now >= arr[min(i + 1, len(arr) - 1)] else i
            s = self.stops[t.stops[j]]
            lat, lon = s[2], s[3]
            prev = self.path(t.stops[max(0, j - 1)], t.stops[j]) if j > 0 else None
            hd = prev.at(1.0)[2] if prev else 0.0
            nxt, at_stop = j, True
        delay = (dep[nxt] - t.dep[nxt]) if at_stop else (arr[nxt] - t.arr[nxt])
        return {"lat": lat, "lon": lon, "hd": hd, "next": nxt, "at_stop": at_stop,
                "delay": round(delay), "rt": rt}

    def trains(self, now: float | None = None, bbox: tuple | None = None, limit: int = 4000) -> list[dict]:
        now = now or time.time()
        out = []
        with self._lock:
            lo = bisect.bisect_left(self._starts, now - self._max_dur - 4 * 3600)
            hi = bisect.bisect_right(self._starts, now + 600)
            for t in self.trips[lo:hi]:
                a = self.locate(t, now)
                if a is None:
                    continue
                if not (CH_BBOX[0] <= a["lat"] <= CH_BBOX[2] and CH_BBOX[1] <= a["lon"] <= CH_BBOX[3]):
                    continue
                if bbox and not (bbox[0] <= a["lat"] <= bbox[2] and bbox[1] <= a["lon"] <= bbox[3]):
                    continue
                b = self.locate(t, now + LOOKAHEAD_S) or a
                nx = self.stops[t.stops[a["next"]]]
                out.append({"id": t.key, "label": t.label, "line": t.line, "cat": t.cat, "to": t.to,
                            "op": t.op, "delay": a["delay"], "rt": a["rt"], "at_stop": a["at_stop"],
                            "next": nx[1], "p": [round(a["lat"], 6), round(a["lon"], 6), round(a["hd"])],
                            "p2": [round(b["lat"], 6), round(b["lon"], 6), round(b["hd"])]})
                if len(out) >= limit:
                    break
        return out

    def status(self) -> dict:
        return {"available": self.available, "date": self.loaded_for, "trips_today": sum(t.day == self.loaded_for.replace("-", "") for t in self.trips),
                "realtime_trips": len(self.rt), "rt_age_s": round(time.time() - self.rt_ts) if self.rt_ts else None,
                "alerts": len(self.alerts_raw), "sa_age_s": round(time.time() - self.sa_ts) if self.sa_ts else None,
                "errors": dict(self.error), "online": self.online, "source": self.source}

    # ------------------------------------------------------------------ disruptions
    def alerts(self, now: float | None = None, lang: str = "en") -> list[dict]:
        now = now or time.time()
        out = []
        with self._lock:
            routes_line = {}
            for t in self.trips:
                if t.route and t.route not in routes_line:
                    routes_line[t.route] = t.line
            for a in self.alerts_raw:
                if a["periods"] and not any(s <= now <= (e or 1e12) for s, e in a["periods"]):
                    continue
                st = [self._rail_stations[station_of(s)] for s in a["stops"] if station_of(s) in self._rail_stations]
                rail = st or (a["routes"] & self._rail_routes) or (a["trips"] & self._rail_trips)
                if not rail:
                    continue
                h, x = a["header"], a["text"]
                pick = lambda d: d.get(lang) or d.get("de") or next(iter(d.values()), "")  # noqa: E731
                ends = [e for _, e in a["periods"] if e]
                out.append({"id": a["id"], "header": pick(h), "text": pick(x)[:600],
                            "lines": sorted({routes_line[r] for r in a["routes"] if r in routes_line}),
                            "stations": [{"name": self.stops[i][1], "lat": self.stops[i][2], "lon": self.stops[i][3]}
                                         for i in sorted(set(st))][:12],
                            "trips": len(a["trips"] & self._rail_trips),
                            "until": max(ends) if ends else None})
        out.sort(key=lambda a: (-len(a["stations"]), a["header"]))
        return out

    # ------------------------------------------------------------------ assets <-> real service
    def link_asset(self, aid: str, lat: float, lon: float, radius: float = NEAR_ASSET_M) -> list[tuple[int, int, float]]:
        """Consecutive stop pairs whose track passes within NEAR_ASSET_M of the asset -> (a, b, fraction)."""
        if aid in self._asset_links:
            return self._asset_links[aid]
        x, y = _xy(lat, lon)
        seen, links = set(), []
        for t in self.trips:
            for a, b in zip(t.stops, t.stops[1:]):
                if (a, b) in seen:
                    continue
                seen.add((a, b))
                sa, sb = self.stops[a], self.stops[b]
                if not (min(sa[2], sb[2]) - .01 <= lat <= max(sa[2], sb[2]) + .01 and
                        min(sa[3], sb[3]) - .01 <= lon <= max(sa[3], sb[3]) + .01):
                    continue
                p = self.path(a, b)
                best = (1e18, 0.0)
                xy = [_xy(*q) for q in p.pts]
                for i in range(len(xy) - 1):
                    (x0, y0), (x1, y1) = xy[i], xy[i + 1]
                    dx, dy = x1 - x0, y1 - y0
                    L2 = dx * dx + dy * dy or 1.0
                    u = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / L2))
                    d = math.hypot(x0 + u * dx - x, y0 + u * dy - y)
                    if d < best[0]:
                        best = (d, (p.cum[i] + u * math.sqrt(L2)) / (p.cum[-1] or 1.0))
                if best[0] <= radius:
                    links.append((a, b, best[1]))
        self._asset_links[aid] = links
        return links

    def passages(self, aid: str, lat: float, lon: float, t0: float, t1: float) -> list[dict]:
        """Real trains passing over the asset between t0 and t1 (time from timetable + live delay)."""
        links = {(a, b): f for a, b, f in self.link_asset(aid, lat, lon)}
        if not links:
            return []
        out = []
        with self._lock:
            for t in self.trips:
                if t.arr[-1] + 3 * 3600 < t0 or t.dep[0] > t1:
                    continue
                for i, (a, b) in enumerate(zip(t.stops, t.stops[1:])):
                    f = links.get((a, b))
                    if f is None:
                        continue
                    arr, dep, rt, canceled = self.effective(t)
                    when = dep[i] + ease_inv(f) * (arr[i + 1] - dep[i])
                    if t0 <= when <= t1:
                        out.append({"t": when, "label": t.label, "to": t.to, "delay": round(dep[i] - t.dep[i]),
                                    "rt": rt, "canceled": canceled, "id": t.key})
                    break
        out.sort(key=lambda r: r["t"])
        return out

    def impact(self, aid: str, kind: str, lat: float, lon: float, now: float | None = None) -> dict:
        """Service at stake on this asset, from the real timetable and live delays.  # implements: SYS-037"""
        now = now or time.time()
        day0 = dt.datetime.fromtimestamp(now, TZ).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        day = self.passages(aid, lat, lon, day0, day0 + 86400)
        mttr = MTTR_MIN.get(kind, 90)
        window = [r for r in day if now <= r["t"] <= now + mttr * 60 and not r["canceled"]]
        lost = sum((now + mttr * 60 - r["t"]) / 60 for r in window)
        nxt = [r for r in day if r["t"] >= now - 60][:6]
        return {"asset_id": aid, "trains_today": len([r for r in day if not r["canceled"]]),
                "next": nxt, "mttr_min": mttr, "if_fails_now": {"trains": len(window), "delay_min": round(lost)},
                "realtime": bool(self.rt)}

    def alerts_near(self, lat: float, lon: float, radius_m: float = 4000, now: float | None = None) -> list[dict]:
        x, y = _xy(lat, lon)
        out = []
        for a in self.alerts(now):
            if any(math.hypot(*(_xy(s["lat"], s["lon"])[k] - (x, y)[k] for k in (0, 1))) <= radius_m
                   for s in a["stations"]):
                out.append(a)
        return out

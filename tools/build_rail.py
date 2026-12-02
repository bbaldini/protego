"""Extract the Swiss rail timetable for a few service days from the official GTFS.

    python3 tools/build_rail.py [gtfs.zip] [--days N]

Input : the national GTFS feed (opentransportdata.swiss, free download, ~290 MB).
Output: ~/.cache/protego/rail-YYYYMMDD.json.gz, one per service day, holding only
        rail trips (GTFS route types 100-117): stops with coordinates and, per
        trip, [trip_id, line, category, number, headsign, operator,
        [[stop index, arrival s, departure s], ...], route_id]; times are seconds
        after midnight of the service day and may exceed 24 h. The server combines this with the GTFS-RT
        delays to estimate where each train is.

stop_times.txt is ~3.7 GB, so it is streamed once for all requested days.
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import json
import sys
import time
import zipfile
from pathlib import Path

CACHE = Path.home() / ".cache" / "protego"
GTFS_URL = "https://data.opentransportdata.swiss/en/dataset/timetable-{year}-gtfs2020/permalink"
RAIL = {str(t) for t in range(100, 118)}


def rows(z: zipfile.ZipFile, name: str):
    with z.open(name) as f:
        r = csv.reader(io.TextIOWrapper(f, "utf-8-sig"))
        head = next(r)
        yield head
        yield from r


def hms(s: str) -> int:
    h, m, x = s.split(":")
    return int(h) * 3600 + int(m) * 60 + int(x)


def active_services(z: zipfile.ZipFile, days: list[dt.date]) -> dict[str, set[dt.date]]:
    out: dict[str, set[dt.date]] = {}
    it = rows(z, "calendar.txt")
    h = {k: i for i, k in enumerate(next(it))}
    wd = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    for r in it:
        a = dt.datetime.strptime(r[h["start_date"]], "%Y%m%d").date()
        b = dt.datetime.strptime(r[h["end_date"]], "%Y%m%d").date()
        for d in days:
            if a <= d <= b and r[h[wd[d.weekday()]]] == "1":
                out.setdefault(r[h["service_id"]], set()).add(d)
    it = rows(z, "calendar_dates.txt")
    h = {k: i for i, k in enumerate(next(it))}
    want = {d.strftime("%Y%m%d"): d for d in days}
    for r in it:
        d = want.get(r[h["date"]])
        if d is None:
            continue
        sid = r[h["service_id"]]
        if r[h["exception_type"]] == "1":
            out.setdefault(sid, set()).add(d)
        else:
            out.get(sid, set()).discard(d)
    return out


def build(zpath: Path, days: list[dt.date]) -> list[Path]:
    t0 = time.time()
    z = zipfile.ZipFile(zpath)
    it = rows(z, "routes.txt")
    h = {k: i for i, k in enumerate(next(it))}
    routes = {}
    for r in it:
        if r[h["route_type"]] in RAIL:
            routes[r[h["route_id"]]] = (r[h["route_short_name"]], r[h["route_desc"]], r[h["agency_id"]])
    agencies = {}
    it = rows(z, "agency.txt")
    h = {k: i for i, k in enumerate(next(it))}
    for r in it:
        agencies[r[h["agency_id"]]] = r[h["agency_name"]]
    svc = active_services(z, days)
    print(f"{len(routes)} rail routes, {len(svc)} active services ({time.time()-t0:.0f}s)")

    trips: dict[str, dict] = {}
    it = rows(z, "trips.txt")
    h = {k: i for i, k in enumerate(next(it))}
    for r in it:
        ro = routes.get(r[h["route_id"]])
        if not ro:
            continue
        ds = svc.get(r[h["service_id"]])
        if not ds:
            continue
        trips[r[h["trip_id"]]] = {"route": r[h["route_id"]], "line": ro[0], "cat": ro[1], "op": agencies.get(ro[2], ro[2]),
                                  "num": r[h["trip_short_name"]], "to": r[h["trip_headsign"]],
                                  "days": ds, "st": []}
    print(f"{len(trips)} rail trips on {len(days)} days ({time.time()-t0:.0f}s)")

    # stop_times: filter on the raw line before parsing (3.7 GB)
    n = 0
    with z.open("stop_times.txt") as f:
        head = f.readline().decode("utf-8-sig").strip().split(",")
        ia, idp, ist, isq = (head.index(k) for k in ("arrival_time", "departure_time", "stop_id", "stop_sequence"))
        for line in f:
            n += 1
            q = line.index(b'"', 1)
            tr = trips.get(line[1:q].decode())
            if tr is None:
                continue
            c = next(csv.reader([line.decode()]))
            tr["st"].append((int(c[isq]), c[ist], hms(c[ia]), hms(c[idp])))
    print(f"{n/1e6:.1f} M stop times scanned ({time.time()-t0:.0f}s)")

    used = {s for t in trips.values() for _, s, _, _ in t["st"]}
    stops, parent = {}, {}
    it = rows(z, "stops.txt")
    h = {k: i for i, k in enumerate(next(it))}
    for r in it:
        if r[h["stop_id"]] in used:
            stops[r[h["stop_id"]]] = (r[h["stop_name"]], round(float(r[h["stop_lat"]]), 6),
                                      round(float(r[h["stop_lon"]]), 6))
    ids = sorted(stops)
    idx = {s: i for i, s in enumerate(ids)}

    CACHE.mkdir(parents=True, exist_ok=True)
    out = []
    for d in days:
        T = []
        for tid, t in trips.items():
            if d not in t["days"] or len(t["st"]) < 2:
                continue
            st = sorted(t["st"])
            T.append([tid, t["line"], t["cat"], t["num"], t["to"], t["op"],
                      [[idx[s], a, b] for _, s, a, b in st if s in idx], t["route"]])
        doc = {"date": d.isoformat(), "source": f"GTFS {zpath.name}",
               "stops": [[s, *stops[s]] for s in ids], "trips": T}
        p = CACHE / f"rail-{d:%Y%m%d}.json.gz"
        with gzip.open(p, "wt", encoding="utf-8") as g:
            json.dump(doc, g, separators=(",", ":"), ensure_ascii=False)
        print(f"{p}: {len(T)} trips, {p.stat().st_size/1e6:.1f} MB")
        out.append(p)
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    ndays = int(next((a.split("=")[1] for a in sys.argv[1:] if a.startswith("--days=")), "3"))
    zpath = Path(args[0]) if args else CACHE / "gtfs.zip"
    today = dt.date.today()
    days = [today + dt.timedelta(days=k) for k in range(-1, ndays)]
    build(zpath, days)


if __name__ == "__main__":
    main()

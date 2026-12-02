"""Build protego/data/seetal.json: real geometry of the demo line from OpenStreetMap.

    python tools/build_geo.py [overpass.json]

Without an argument the OSM extract is downloaded from the Overpass API.
Railway data (c) OpenStreetMap contributors, ODbL 1.0.
"""
from __future__ import annotations

import heapq
import json
import math
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protego.layout import LEVEL_CROSSINGS, M_PER_UNIT, PIECES, POINTS  # noqa: E402

BBOX = (47.12, 8.25, 47.215, 8.34)            # south, west, north, east
QUERY = ('[out:json][timeout:90];(way["railway"="rail"]({b});'
         'node["railway"~"switch|level_crossing|station|halt|signal|buffer_stop"]({b}););out body geom;')

# OSM node ids of the switches and crossings used by the demo (Seetal line)
SWITCH = {"PM-102": 318619425, "PM-103": 2158145687, "PM-101": 318619406,
          "PM-201": 2028357563, "PM-202": 2028357053, "PM-301": 318619374}
LOOP_END = {"SA": ("PM-102", "PM-103"), "BL": ("PM-201", "PM-202"), "DP": ("PM-301", 318619372)}
LC_NODE = {"LC-301": 444007791, "LC-302": 444007948}
OUT = Path(__file__).resolve().parents[1] / "protego" / "data" / "seetal.json"


def dist(a, b):
    la = math.radians((a[0] + b[0]) / 2)
    return math.hypot((a[1] - b[1]) * 111320 * math.cos(la), (a[0] - b[0]) * 110540)


def fetch():
    b = ",".join(map(str, BBOX))
    data = urllib.parse.urlencode({"data": QUERY.format(b=b)}).encode()
    req = urllib.request.Request("https://overpass-api.de/api/interpreter", data=data,
                                 headers={"User-Agent": "protego-build-geo/1.0"})
    return json.load(urllib.request.urlopen(req, timeout=120))


def main():
    osm = json.load(open(sys.argv[1])) if len(sys.argv) > 1 else fetch()
    el = osm["elements"]
    pos, G, ways = {}, defaultdict(dict), []
    for e in el:
        if e["type"] == "way":
            for n, g in zip(e["nodes"], e["geometry"]):
                pos[n] = (g["lat"], g["lon"])
            ways.append(e)
    for e in ways:
        for a, b in zip(e["nodes"], e["nodes"][1:]):
            G[a][b] = G[b][a] = dist(pos[a], pos[b])
    tags = {e["id"]: e for e in el if e["type"] == "node"}

    def path(a, b, ban=frozenset()):
        best, prev, h = {a: 0.0}, {}, [(0.0, a)]
        while h:
            d, u = heapq.heappop(h)
            if u == b:
                break
            if d > best[u]:
                continue
            for v, w in G[u].items():
                if (u, v) not in ban and d + w < best.get(v, 1e18):
                    best[v], prev[v] = d + w, u
                    heapq.heappush(h, (d + w, v))
        p = [b]
        while p[-1] != a:
            p.append(prev[p[-1]])
        return p[::-1]

    ends = [n for n in G if len(G[n]) == 1]
    north = max(ends, key=lambda n: pos[n][0])
    south = min(ends, key=lambda n: pos[n][0])
    main_p = path(north, south)
    on_main = set(main_p)
    ch = {main_p[0]: 0.0}
    for a, b in zip(main_p, main_p[1:]):
        ch[b] = ch[a] + G[a][b]
    ban = frozenset(x for a, b in zip(main_p, main_p[1:]) for x in ((a, b), (b, a)))

    def cut(m0, m1):
        """Main-line polyline between two chainages (metres)."""
        out = []
        for a, b in zip(main_p, main_p[1:]):
            ca, cb = ch[a], ch[b]
            if cb < m0 or ca > m1:
                continue
            for c in (max(ca, m0), min(cb, m1)):
                f = (c - ca) / ((cb - ca) or 1)
                q = [round(pos[a][0] + f * (pos[b][0] - pos[a][0]), 7),
                     round(pos[a][1] + f * (pos[b][1] - pos[a][1]), 7)]
                if not out or out[-1] != q:
                    out.append(q)
        return out

    def trim(pts, frac):
        L = sum(dist(a, b) for a, b in zip(pts, pts[1:])) * frac
        out = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            d = dist(a, b)
            if d >= L:
                f = L / d
                out.append([a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])])
                return out
            out.append(b)
            L -= d
        return out

    sw = {k: SWITCH[k] for k in SWITCH}
    geo_pieces = {}
    for pid, p in PIECES.items():
        if pid in LOOP_END:
            a, b = LOOP_END[pid]
            a, b = sw.get(a, a), sw.get(b, b)
            pts = [list(pos[n]) for n in path(a, b, ban)]
            geo_pieces[pid] = trim(pts, 0.85) if pid == "DP" else pts
        elif pid == "B1":
            n0 = sw["PM-101"]
            off = next(v for v in G[n0] if v not in on_main)
            seq, prev = [n0, off], n0
            while len(G[seq[-1]]) > 1:
                nxt = [v for v in G[seq[-1]] if v != prev and v not in on_main]
                if not nxt:
                    break
                prev = seq[-1]
                seq.append(nxt[0])
            geo_pieces[pid] = [list(pos[n]) for n in seq]
        else:
            x0, x1 = p["pts"][0][0], p["pts"][-1][0]
            m0 = 0.0 if x0 <= 0 else ch[sw[_at(x0)]] if _at(x0) else x0 * M_PER_UNIT
            m1 = ch[main_p[-1]] if x1 >= 100 else ch[sw[_at(x1)]] if _at(x1) else x1 * M_PER_UNIT
            geo_pieces[pid] = cut(m0, m1)
        geo_pieces[pid] = [[round(a, 7), round(b, 7)] for a, b in geo_pieces[pid]]

    used = {tuple(q) for pts in geo_pieces.values() for q in pts}
    other = []
    for e in ways:
        pts = [[round(g["lat"], 7), round(g["lon"], 7)] for g in e["geometry"]]
        if not all(tuple(q) in used for q in pts):
            other.append(pts)

    def node(e, **kw):
        return {"lat": e["lat"], "lon": e["lon"], **kw}
    lc_ids = {v: k for k, v in LC_NODE.items()}
    crossings = [node(e, asset=lc_ids.get(e["id"]), ch=round(ch.get(e["id"], -1)))
                 for e in tags.values() if e["tags"].get("railway") == "level_crossing" and e["id"] in on_main]
    stations = [node(e, name=e["tags"].get("name"), kind=e["tags"]["railway"])
                for e in tags.values() if e["tags"].get("railway") in ("station", "halt")]
    signals = [node(e, ref=e["tags"].get("ref")) for e in tags.values() if e["tags"].get("railway") == "signal"]
    lats = [q[0] for pts in geo_pieces.values() for q in pts]
    lons = [q[1] for pts in geo_pieces.values() for q in pts]
    out = {
        "name": "SBB Seetal line, Baldegg - Hochdorf - Eschenbach LU",
        "attribution": {"tracks": "© OpenStreetMap contributors (ODbL)",
                        "imagery": "© swisstopo (SWISSIMAGE)"},
        "length_m": round(ch[main_p[-1]]),
        "bounds": [[min(lats), min(lons)], [max(lats), max(lons)]],
        "pieces": geo_pieces,
        "points": {pm: list(pos[n]) for pm, n in sw.items()},
        "level_crossings": crossings, "stations": stations, "signals": signals,
        "other_tracks": other,
    }
    OUT.write_text(json.dumps(out, separators=(",", ":")))
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} kB), line {out['length_m']} m, "
          f"{len(crossings)} level crossings, {len(other)} other tracks")


def _at(x):
    for pm, p in POINTS.items():
        if abs(p["x"] - x) < 1e-6:
            return pm
    return None


if __name__ == "__main__":
    main()

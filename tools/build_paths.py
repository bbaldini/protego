"""Track geometry between consecutive stops, for the network-wide train positions.

    python3 tools/build_paths.py

Input : ~/.cache/protego/rail-*.json.gz (tools/build_rail.py) and the OSM rail
        network of Switzerland plus ~10 km beyond the border (fetched from Overpass
        into osm-rail.json if missing; rail, narrow gauge and light rail, without
        yards, sidings and spurs).
Output: ~/.cache/protego/paths.json.gz  {"A|B": [[lat, lon], ...]} for every
        pair of consecutive stops found in the timetable.

Each stop is snapped to the 4 nearest OSM track nodes (within 400 m) and the
shortest path between the two candidate sets is searched with A*. A pair with
no path, or with a path more than 2x the straight distance (+3 km), keeps the
straight line: the train is then drawn between the two stations only.
"""
from __future__ import annotations

import gzip
import heapq
import json
import math
import time
import urllib.parse
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

CACHE = Path.home() / ".cache" / "protego"
LAT0 = 46.8
KX, KY = 111320 * math.cos(math.radians(LAT0)), 110540
QUERY = ('[out:json][timeout:400][bbox:45.72,5.80,47.92,10.62];'
         'way[railway~"^(rail|narrow_gauge|light_rail)$"][service!~"^(yard|siding|spur)$"];'
         '(._;>;);out skel qt;')

G: dict = {}


def fetch_osm(p: Path):
    data = urllib.parse.urlencode({"data": QUERY}).encode()
    for k in range(5):
        try:
            req = urllib.request.Request("https://overpass-api.de/api/interpreter", data=data,
                                         headers={"User-Agent": "protego-build/1.0"})
            p.write_bytes(urllib.request.urlopen(req, timeout=400).read())
            return
        except Exception as e:  # Overpass is often busy: retry
            print("overpass:", e)
            time.sleep(20 * (k + 1))
    raise SystemExit("Overpass unavailable")


def load_graph():
    p = CACHE / "osm-rail.json"
    if not p.exists():
        fetch_osm(p)
    d = json.loads(p.read_text())
    ids, ll = [], []
    for e in d["elements"]:
        if e["type"] == "node":
            ids.append(e["id"])
            ll.append((e["lat"], e["lon"]))
    ix = {n: i for i, n in enumerate(ids)}
    ll = np.array(ll)
    xy = np.c_[ll[:, 1] * KX, ll[:, 0] * KY]
    adj: list[list[tuple[int, float]]] = [[] for _ in ids]
    used = np.zeros(len(ids), bool)
    for e in d["elements"]:
        if e["type"] != "way":
            continue
        ns = [ix[n] for n in e["nodes"] if n in ix]
        for a, b in zip(ns, ns[1:]):
            w = float(np.hypot(*(xy[a] - xy[b])))
            adj[a].append((b, w))
            adj[b].append((a, w))
            used[a] = used[b] = True
    return ll, xy, adj, used


def init(ll, xy, adj, used):
    G.update(ll=ll, xy=xy, adj=adj)
    sel = np.nonzero(used)[0]
    G["tree"], G["sel"] = cKDTree(xy[sel]), sel


def snap(lat, lon):
    q = np.array([lon * KX, lat * KY])
    d, i = G["tree"].query(q, k=4, distance_upper_bound=400)
    return [int(G["sel"][j]) for dd, j in zip(d, i) if np.isfinite(dd)]


def astar(src, dst, limit):
    xy, adj = G["xy"], G["adj"]
    tgt = set(dst)
    c = xy[dst].mean(axis=0)
    h = lambda n: float(np.hypot(*(xy[n] - c))) * 0.98 - 250  # noqa: E731  admissible-ish
    best = {s: 0.0 for s in src}
    prev = {}
    pq = [(max(0.0, h(s)), 0.0, s) for s in src]
    heapq.heapify(pq)
    while pq:
        f, g, n = heapq.heappop(pq)
        if g > best.get(n, 1e18) or g > limit:
            continue
        if n in tgt:
            path = [n]
            while path[-1] in prev:
                path.append(prev[path[-1]])
            return path[::-1], g
        for m, w in adj[n]:
            ng = g + w
            if ng < best.get(m, 1e18):
                best[m] = ng
                prev[m] = n
                heapq.heappush(pq, (ng + max(0.0, h(m)), ng, m))
    return None, None


def simplify(pts: np.ndarray, tol: float = 6.0) -> list[int]:
    """Douglas-Peucker on metric coordinates, returns kept indices."""
    keep = np.zeros(len(pts), bool)
    keep[[0, -1]] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        p, q = pts[a], pts[b]
        seg = q - p
        L = float(np.hypot(*seg)) or 1.0
        r = pts[a + 1:b] - p
        d = np.abs(seg[0] * r[:, 1] - seg[1] * r[:, 0]) / L
        k = int(np.argmax(d))
        if d[k] > tol:
            m = a + 1 + k
            keep[m] = True
            stack += [(a, m), (m, b)]
    return list(np.nonzero(keep)[0])


def solve(job):
    key, (la, oa), (lb, ob) = job
    straight = math.hypot((ob - oa) * KX, (lb - la) * KY)
    sa, sb = snap(la, oa), snap(lb, ob)
    if not sa or not sb or straight < 1:
        return key, None
    path, length = astar(sa, sb, 2 * straight + 3000)
    if path is None:
        return key, None
    pts = G["xy"][path]
    keep = simplify(pts)
    ll = G["ll"][path][keep]
    out = [[round(la, 6), round(oa, 6)]] + [[round(float(a), 6), round(float(b), 6)] for a, b in ll] + \
          [[round(lb, 6), round(ob, 6)]]
    return key, out


def main():
    t0 = time.time()
    stops, pairs = {}, set()
    for p in sorted(CACHE.glob("rail-*.json.gz")):
        d = json.load(gzip.open(p, "rt", encoding="utf-8"))
        S = d["stops"]
        for t in d["trips"]:
            st = t[6]
            for (a, _, _), (b, _, _) in zip(st, st[1:]):
                ka, kb = S[a][0], S[b][0]
                if ka != kb:
                    pairs.add((ka, kb))
                    stops[ka], stops[kb] = (S[a][2], S[a][3]), (S[b][2], S[b][3])
    # one search per unordered pair; the reverse direction reuses it
    und = {tuple(sorted(p)) for p in pairs}
    print(f"{len(pairs)} stop pairs, {len(und)} unordered ({time.time()-t0:.0f}s)")
    graph = load_graph()
    print(f"graph: {len(graph[0])} nodes ({time.time()-t0:.0f}s)")
    jobs = [(f"{a}|{b}", stops[a], stops[b]) for a, b in und]
    out, miss = {}, 0
    with ProcessPoolExecutor(initializer=init, initargs=graph) as ex:
        for k, (key, pts) in enumerate(ex.map(solve, jobs, chunksize=64)):
            if pts is None:
                miss += 1
            else:
                out[key] = pts
            if k % 5000 == 0:
                print(f"  {k}/{len(jobs)} ({time.time()-t0:.0f}s)")
    p = CACHE / "paths.json.gz"
    with gzip.open(p, "wt", encoding="utf-8") as g:
        json.dump(out, g, separators=(",", ":"))
    print(f"{p}: {len(out)} paths, {miss} straight-line fallbacks, {p.stat().st_size/1e6:.1f} MB "
          f"({time.time()-t0:.0f}s)")


if __name__ == "__main__":
    main()

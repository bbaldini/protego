"""How many parallel tracks run at a point of the network (OpenStreetMap).

Used by the digital twin for a point picked on the map: closing one track of a
double-track line does not stop the trains, they share the other one.

Input: ~/.cache/protego/osm-rail.json, written by tools/build_paths.py (rail,
narrow gauge and light rail, without yards, sidings and spurs). Without it every
point counts as single track, which is the cautious answer (full closure).
"""
from __future__ import annotations

import json
import math
import threading
from pathlib import Path

from .network import CACHE, KX, KY

CELL = 0.002            # grid cell, degrees (~150-220 m)
NEAR_M = 14.0           # a track within this distance runs through the point
SNAP_M = 60.0          # same radius the twin uses to find the trains passing a point
SAME_M = 2.5            # closest points nearer than this are the same track (way split there)


class TrackIndex:
    def __init__(self, path: Path | None = None):
        self.path = path or CACHE / "osm-rail.json"
        self._grid: dict[tuple[int, int], list] | None = None
        self._lock = threading.Lock()

    def _load(self):
        grid: dict[tuple[int, int], list] = {}
        if self.path.exists():
            d = json.loads(self.path.read_text())
            ll = {e["id"]: (e["lat"], e["lon"]) for e in d["elements"] if e["type"] == "node"}
            for e in d["elements"]:
                if e["type"] != "way":
                    continue
                pts = [ll[n] for n in e["nodes"] if n in ll]
                for (a0, o0), (a1, o1) in zip(pts, pts[1:]):
                    seg = (e["id"], o0 * KX, a0 * KY, o1 * KX, a1 * KY)
                    cells = {(int(a // CELL), int(o // CELL)) for a, o in ((a0, o0), (a1, o1), ((a0 + a1) / 2, (o0 + o1) / 2))}
                    for c in cells:
                        grid.setdefault(c, []).append(seg)
        self._grid = grid

    def count(self, lat: float, lon: float) -> int:
        """Number of distinct tracks within NEAR_M of the point (at least 1)."""
        r = self.snap(lat, lon)
        return r[2] if r else 1

    def snap(self, lat: float, lon: float) -> tuple[float, float, int] | None:
        """Nearest track point within SNAP_M -> (lat, lon, tracks there), or None."""
        with self._lock:
            if self._grid is None:
                self._load()
        if not self._grid:
            return None
        x, y = lon * KX, lat * KY
        ci, cj = int(lat // CELL), int(lon // CELL)
        segs = [sg for di in (-1, 0, 1) for dj in (-1, 0, 1) for sg in self._grid.get((ci + di, cj + dj), ())]

        def closest(sg, x, y):
            _, x0, y0, x1, y1 = sg
            dx, dy = x1 - x0, y1 - y0
            L2 = dx * dx + dy * dy or 1.0
            u = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / L2))
            px, py = x0 + u * dx, y0 + u * dy
            return math.hypot(px - x, py - y), px, py

        # snap a click to the nearest track first (a click is rarely exactly on it)
        snap = min((closest(sg, x, y) for sg in segs), default=None)
        if snap is None or snap[0] > SNAP_M:
            return None
        x, y = snap[1], snap[2]
        best: dict[int, tuple[float, float, float]] = {}
        for sg in segs:
            d, px, py = closest(sg, x, y)
            if d <= NEAR_M and d < best.get(sg[0], (1e9,))[0]:
                best[sg[0]] = (d, px, py)
        tracks: list[tuple[float, float]] = []
        for _, px, py in best.values():
            if all(math.hypot(px - qx, py - qy) > SAME_M for qx, qy in tracks):
                tracks.append((px, py))
        return snap[2] / KY, snap[1] / KX, max(1, len(tracks))

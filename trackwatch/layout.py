"""Schematic track layout of the demo line (shared by the simulator and the console).

Coordinates are schematic, like a control-room mimic: x in 0..100 along the
line (1 unit ~ 160 m, so the line is ~16 km), y in lanes (0 = main line).
Every piece is a polyline drawn west -> east.

    West ──M1──┐PM-101                      Station B                         LC-301   LC-302      ┌─ME── East
               ├──M2──┬──M3──┬──M5──PM-201┬──BP──┬PM-202──M6────M7──╫──M8──╫──PM-301┤
    Branch ─B1─┘      └─SA───┘ (goods)     └──BL──┘                                  └─DP── Depot
"""
from __future__ import annotations

PIECES: dict[str, dict] = {
    "M1": {"pts": [(3, 0), (16, 0)], "label": "West approach"},
    "B1": {"pts": [(3, 1.3), (12, 1.3), (16, 0)], "label": "Branch line"},
    "M2": {"pts": [(16, 0), (22, 0)], "label": "Junction A"},
    "M3": {"pts": [(22, 0), (34, 0)], "label": "Main through A"},
    "SA": {"pts": [(22, 0), (25, -1.3), (31, -1.3), (34, 0)], "label": "Goods loop A"},
    "M5": {"pts": [(34, 0), (46, 0)], "label": "Block A-B"},
    "BP": {"pts": [(46, 0), (58, 0)], "label": "Station B platform 1"},
    "BL": {"pts": [(46, 0), (49, 1.3), (55, 1.3), (58, 0)], "label": "Station B platform 2"},
    "M6": {"pts": [(58, 0), (72, 0)], "label": "Block B-C"},
    "M7": {"pts": [(72, 0), (82, 0)], "label": "LC-301 section"},
    "M8": {"pts": [(82, 0), (90, 0)], "label": "LC-302 section"},
    "ME": {"pts": [(90, 0), (97, 0)], "label": "East terminal"},
    "DP": {"pts": [(90, 0), (93, -1.3), (97, -1.3)], "label": "East depot"},
}

# point machine -> location and the two pieces it selects between (on its diverging side)
POINTS: dict[str, dict] = {
    "PM-101": {"x": 16, "y": 0, "normal": "M1", "reverse": "B1", "side": "west"},
    "PM-102": {"x": 22, "y": 0, "normal": "M3", "reverse": "SA", "side": "east"},
    "PM-103": {"x": 34, "y": 0, "normal": "M3", "reverse": "SA", "side": "west"},
    "PM-201": {"x": 46, "y": 0, "normal": "BP", "reverse": "BL", "side": "east"},
    "PM-202": {"x": 58, "y": 0, "normal": "BP", "reverse": "BL", "side": "west"},
    "PM-301": {"x": 90, "y": 0, "normal": "ME", "reverse": "DP", "side": "east"},
}

LEVEL_CROSSINGS: dict[str, dict] = {
    "LC-301": {"x": 77, "piece": "M7", "road": "SP 12 Via Emilia"},
    "LC-302": {"x": 86, "piece": "M8", "road": "Strada dei Prati"},
}

TRACK_CIRCUITS: dict[str, str] = {"TC-101": "M1", "TC-201": "BP", "TC-202": "BL"}

ZONES = [
    {"node": "node-01", "label": "Site A · North junction", "x0": 1, "x1": 37},
    {"node": "node-02", "label": "Site B · Station yard", "x0": 40, "x1": 63},
    {"node": "node-03", "label": "Site C · Level crossings", "x0": 70, "x1": 99},
]

STATIONS = [
    {"label": "West", "x": 3, "y": 0},
    {"label": "Branch", "x": 3, "y": 1.3},
    {"label": "Station B", "x": 52, "y": 0},
    {"label": "East", "x": 97, "y": 0},
    {"label": "Depot", "x": 97, "y": -1.3},
]

KM_PER_UNIT = 0.16

# Route legs, eastbound order. Each leg = alternatives of pieces; the train picks one per trip.
LEGS_EAST = [
    {"lock": "W", "pieces": [["M1", "B1"], ["M2"], ["M3", "SA"], ["M5"]]},
    {"lock": "B", "pieces": [["BP", "BL"]], "dwell": 5.0},
    {"lock": "E", "pieces": [["M6"], ["M7"], ["M8"], ["ME", "DP"]], "dwell": 9.0},
]


def layout_json() -> dict:
    return {
        "pieces": {k: {"pts": v["pts"], "label": v["label"]} for k, v in PIECES.items()},
        "points": POINTS, "level_crossings": LEVEL_CROSSINGS, "track_circuits": TRACK_CIRCUITS,
        "zones": ZONES, "stations": STATIONS, "km_per_unit": KM_PER_UNIT,
    }

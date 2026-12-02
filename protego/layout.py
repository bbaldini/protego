"""Track layout of the demo line: the SBB Seetal line between Baldegg and Eschenbach LU.

The interlocking works on a schematic of the line: x is the real chainage in
units of ~115 m (0 = northern edge of the map, towards Lenzburg; 100 = southern
edge, towards Luzern), y is the track lane (0 = main line). Every piece is a
polyline drawn north -> south ("west" -> "east" in the code).

The console draws the same pieces on their real geometry, taken from
OpenStreetMap and prepared by tools/build_geo.py (see protego/geo/seetal.json).

    Lenzburg ──M1──┬─M3─┬──M4──┬─M5─┬─BP─┬─M6──M7──╫──M8──╫── … ──┬──ME── Luzern
                   └─SA─┘      │    └─BL─┘     LC-301   LC-302     └─DP  Eschenbach track 2
                   Baldegg     B1 Hochdorf industrial siding        Eschenbach LU
                               Hochdorf
"""
from __future__ import annotations

M_PER_UNIT = 114.77
KM_PER_UNIT = M_PER_UNIT / 1000

PIECES: dict[str, dict] = {
    "M1": {"pts": [(0, 0), (26.79, 0)], "label": "Gelfingen - Baldegg"},
    "M3": {"pts": [(26.79, 0), (28.87, 0)], "label": "Baldegg track 1"},
    "SA": {"pts": [(26.79, 0), (27.2, -0.6), (28.46, -0.6), (28.87, 0)], "label": "Baldegg track 2 (crossing loop)"},
    "M4": {"pts": [(28.87, 0), (43.51, 0)], "label": "Baldegg - Hochdorf"},
    "B1": {"pts": [(43.51, 0), (43.0, 0.6), (42.3, 0.6)], "label": "Hochdorf industrial siding"},
    "M5": {"pts": [(43.51, 0), (44.97, 0)], "label": "Hochdorf north throat"},
    "BP": {"pts": [(44.97, 0), (47.61, 0)], "label": "Hochdorf track 1"},
    "BL": {"pts": [(44.97, 0), (45.4, 0.6), (47.18, 0.6), (47.61, 0)], "label": "Hochdorf track 2"},
    "M6": {"pts": [(47.61, 0), (52, 0)], "label": "Hochdorf - Hochdorf Schönau"},
    "M7": {"pts": [(52, 0), (58, 0)], "label": "LC-301 section"},
    "M8": {"pts": [(58, 0), (90.84, 0)], "label": "LC-302 section - Ballwil - Eschenbach"},
    "ME": {"pts": [(90.84, 0), (100, 0)], "label": "Eschenbach - Luzern"},
    "DP": {"pts": [(90.84, 0), (91.3, -0.6), (92.8, -0.6)], "label": "Eschenbach track 2"},
}

# point machine -> location and the two pieces it selects between (on its diverging side)
POINTS: dict[str, dict] = {
    "PM-101": {"x": 43.51, "y": 0, "normal": "M4", "reverse": "B1", "side": "west"},
    "PM-102": {"x": 26.79, "y": 0, "normal": "M3", "reverse": "SA", "side": "east"},
    "PM-103": {"x": 28.87, "y": 0, "normal": "M3", "reverse": "SA", "side": "west"},
    "PM-201": {"x": 44.97, "y": 0, "normal": "BP", "reverse": "BL", "side": "east"},
    "PM-202": {"x": 47.61, "y": 0, "normal": "BP", "reverse": "BL", "side": "west"},
    "PM-301": {"x": 90.84, "y": 0, "normal": "ME", "reverse": "DP", "side": "east"},
}

LEVEL_CROSSINGS: dict[str, dict] = {
    "LC-301": {"x": 54.06, "piece": "M7", "road": "road crossing at Hochdorf Schönau"},
    "LC-302": {"x": 61.91, "piece": "M8", "road": "road crossing south of Hochdorf Schönau"},
}

TRACK_CIRCUITS: dict[str, str] = {"TC-101": "M1", "TC-201": "BP", "TC-202": "BL"}

ZONES = [
    {"node": "node-01", "label": "Site A · Baldegg", "x0": 20, "x1": 44.2},
    {"node": "node-02", "label": "Site B · Hochdorf", "x0": 44.2, "x1": 50},
    {"node": "node-03", "label": "Site C · Level crossings to Eschenbach", "x0": 52, "x1": 100},
]

TERMINALS = {"M1": "Lenzburg", "ME": "Luzern", "DP": "Eschenbach LU"}

# Route legs, southbound order. Each leg = alternatives of pieces; the train picks one per trip.
LEGS_EAST = [
    {"lock": "W", "pieces": [["M1"], ["M3", "SA"], ["M4"], ["M5"]]},
    {"lock": "B", "pieces": [["BP", "BL"]], "dwell": 5.0},
    {"lock": "E", "pieces": [["M6"], ["M7"], ["M8"], ["ME", "DP"]], "dwell": 9.0},
]


def layout_json() -> dict:
    from .geo import load_geo
    return {
        "pieces": {k: {"pts": v["pts"], "label": v["label"]} for k, v in PIECES.items()},
        "points": POINTS, "level_crossings": LEVEL_CROSSINGS, "track_circuits": TRACK_CIRCUITS,
        "zones": ZONES, "terminals": TERMINALS, "km_per_unit": KM_PER_UNIT, "geo": load_geo(),
    }

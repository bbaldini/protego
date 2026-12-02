"""Real geometry of the demo line (built by tools/build_geo.py from OpenStreetMap)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

GEO_FILE = Path(__file__).with_name("data") / "seetal.json"


@lru_cache(maxsize=1)
def load_geo() -> dict | None:
    try:
        return json.loads(GEO_FILE.read_text())
    except FileNotFoundError:
        return None

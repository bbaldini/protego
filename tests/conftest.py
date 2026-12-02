import os
os.environ.setdefault("PROTEGO_OFFLINE", "1")
os.environ.setdefault("PROTEGO_NETWORK", "0")   # tests do not load the national timetable
import sys
import warnings
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
warnings.filterwarnings("ignore", category=DeprecationWarning)


def pytest_configure(config):
    config.addinivalue_line("markers", "req(*ids): requirement(s) verified by this test")


@pytest.fixture(scope="session")
def demo():
    """A full 30-day fleet simulation pushed through the real HTTP API."""
    from fastapi.testclient import TestClient
    from protego import sim
    from protego.server import create_app

    client = TestClient(create_app(":memory:"))
    fleet, loggers, rng = sim.run(
        lambda e: client.post("/api/v1/ingest", json=e).status_code == 200, days=30, verbose=False)
    responses = []
    sim.attacks(lambda e: responses.append(client.post("/api/v1/ingest", json=e)), loggers)
    fleet_view = {a["asset_id"]: a for a in client.get("/api/v1/fleet").json()["assets"]}
    return {"client": client, "loggers": loggers, "fleet": fleet_view, "attack_responses": responses}

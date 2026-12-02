import numpy as np
import pytest

from trackwatch.assets import DAY, PointMachine, Weather
from trackwatch.datalogger import Datalogger, StoreAndForward
from trackwatch.protocol import Verifier


def pm(**kw):
    return PointMachine("PM-T", Weather(), np.random.default_rng(0), **kw)


@pytest.mark.req("SYS-010")
def test_uplink_reduction_at_least_5x(demo):
    from trackwatch.config import SITES
    for n in SITES:
        lg = demo["loggers"][n]
        assert lg.bytes_raw / lg.bytes_sent >= 5


@pytest.mark.req("SYS-011")
def test_failed_throw_keeps_raw_curve():
    m = pm(obstruction_at=50 * 1800.0)
    lg = Datalogger("n", "k", b"s")
    for i in range(60):
        lg.acquire(m.throw(i * 1800.0))
    recs = [r for _, r in lg.buffer.peek(100)]
    failed = [r for r in recs if not r["f"]["completed"]]
    assert failed and all("raw" in r for r in failed)
    assert "raw" in recs[0]                           # commissioning signature
    assert not any("raw" in r for r in recs[1:50])    # healthy throws: features only


@pytest.mark.req("SYS-011")
def test_anomalous_raw_curves_are_rate_limited():
    m = pm(wear_per_day=0.3)                          # strong drift: every throw anomalous
    lg = Datalogger("n", "k", b"s")
    for i in range(200):
        lg.acquire(m.throw(i * 600.0))                # 10-min period over ~33 h
    kept = sum("raw" in r for _, r in lg.buffer.peek(500))
    assert 1 <= kept <= 33 * 3600 / (6 * 3600) + 1


@pytest.mark.req("SYS-012")
def test_store_and_forward_survives_outage():
    m = pm()
    lg = Datalogger("node-a", "k-a", b"secret-a", batch=10)
    v = Verifier({"k-a": ("node-a", b"secret-a")})
    got, link_up = [], [False]

    def send(env):
        if not link_up[0]:
            return False
        v.verify(env)
        got.extend(env["records"])
        return True

    for i in range(100):
        lg.acquire(m.throw(i * 1800.0))
        lg.flush(send)                                # link down: nothing leaves
    assert got == [] and len(lg.buffer) == 100
    link_up[0] = True
    lg.flush(send)
    assert [r["ts"] for r in got] == [i * 1800.0 for i in range(100)]   # complete, in order
    assert v.nodes["node-a"].lost == 0


@pytest.mark.req("SYS-012")
def test_buffer_overflow_is_counted():
    b = StoreAndForward(capacity=10)
    for i in range(25):
        b.push({"i": i})
    assert len(b) == 10 and b.dropped == 15
    assert b.peek(1)[0][1] == {"i": 15}               # oldest dropped first


@pytest.mark.req("SYS-012")
def test_outage_in_demo_lost_nothing(demo):
    links = demo["client"].get("/api/v1/links").json()["links"]
    assert all(n["lost_msgs"] == 0 for n in links)
    assert all(lg.buffer.dropped == 0 and len(lg.buffer) == 0 for lg in demo["loggers"].values())


@pytest.mark.req("SYS-014")
def test_raw_curves_streamed_on_demand():
    m = pm()
    lg = Datalogger("node-a", "k-a", b"secret-a")
    for i in range(40):                       # past commissioning, healthy: no raw kept
        lg.acquire(m.throw(i * 1800.0))
    lg.flush(lambda env: {"ack": env["seq"], "raw_for": ["PM-T"]})   # a console opened the live view
    lg.acquire(m.throw(41 * 1800.0))
    assert "raw" in lg.buffer.peek(10)[-1][1]
    lg.flush(lambda env: {"ack": env["seq"], "raw_for": []})         # view closed
    lg.acquire(m.throw(42 * 1800.0))
    assert "raw" not in lg.buffer.peek(10)[-1][1]


@pytest.mark.req("SYS-014")
def test_server_ack_carries_watched_assets():
    from fastapi.testclient import TestClient
    from trackwatch.protocol import make_envelope
    from trackwatch.server import create_app

    c = TestClient(create_app(":memory:", {"k-a": ("node-a", b"secret-a")}))
    c.post("/api/v1/watch/PM-T")
    ack = c.post("/api/v1/ingest", json=make_envelope("node-a", "k-a", 1, [], b"secret-a")).json()
    assert ack["raw_for"] == ["PM-T"]


@pytest.mark.req("SYS-015")
def test_heartbeat_keeps_idle_node_online_and_silence_is_detected():
    import time as _t
    from fastapi.testclient import TestClient
    from trackwatch.server import create_app

    app = create_app(":memory:", {"k-a": ("node-a", b"secret-a")})
    lg = Datalogger("node-a", "k-a", b"secret-a")
    with TestClient(app) as c:                       # runs the server watchdog
        send = lambda env: c.post("/api/v1/ingest", json=env).json()  # noqa: E731
        assert lg.heartbeat(send) and lg.seq == 1
        node = {n["node_id"]: n for n in c.get("/api/v1/links").json()["links"]}["node-a"]
        assert node["online"] and node["lost_msgs"] == 0
        _t.sleep(7.5)                                # silence > 6 s
        node = {n["node_id"]: n for n in c.get("/api/v1/links").json()["links"]}["node-a"]
        assert not node["online"]

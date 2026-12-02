import numpy as np
import pytest

from priori.assets import DAY, PointMachine, Weather
from priori.datalogger import Datalogger, StoreAndForward
from priori.protocol import Verifier


def pm(**kw):
    return PointMachine("PM-T", Weather(), np.random.default_rng(0), **kw)


@pytest.mark.req("SYS-010")
def test_uplink_reduction_at_least_5x(demo):
    for lg in demo["loggers"].values():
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
    assert not any("raw" in r for r in recs[:50])      # healthy throws: features only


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

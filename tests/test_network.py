"""Real-service layer: GTFS-RT decoding, position estimate, impact of a failure.

Synthetic data only: the tests never download the national timetable.
"""
import datetime as dt
import gzip
import json

import pytest

from protego import gtfsrt
from protego.network import TZ, Network


# --------------------------------------------------------------------------- protobuf encoding helpers
def _v(n: int) -> bytes:
    n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def fv(f, n):
    return _v(f << 3) + _v(n)


def fb(f, b):
    b = b.encode() if isinstance(b, str) else b
    return _v(f << 3 | 2) + _v(len(b)) + b


def trip_update(trip_id, updates, canceled=False):
    td = fb(1, trip_id) + (fv(4, 3) if canceled else b"")
    stus = b"".join(fb(2, fv(1, seq) + fb(4, sid) + fb(3, fv(1, d))) for seq, sid, d in updates)
    return fb(2, fb(1, "e-" + trip_id) + fb(3, fb(1, td) + stus))


@pytest.mark.req("SYS-038")
def test_decoder_keeps_readable_entities_of_a_damaged_feed():
    head = fb(1, fb(1, "2.0") + fv(3, 1_800_000_000))
    good = trip_update("T1", [(1, "A", 60), (2, "B", -30)])
    canceled = trip_update("T2", [], canceled=True)
    damaged = fb(2, fb(1, "e-T3") + b"\x0b\xff")          # group start tag: invalid in proto3 feeds
    ts, tu = gtfsrt.trip_updates(head + good + damaged + canceled)
    assert ts == 1_800_000_000
    assert tu["T1"]["ids"] == {"A": 60, "B": -30}          # negative delays survive (early trains)
    assert tu["T2"]["canceled"] is True
    assert "T3" not in tu

    text = fb(1, fb(1, "Interruption Hochdorf - Eschenbach") + fb(2, "en"))
    alert = fb(1, fv(1, 100) + fv(2, 200)) + fb(5, fb(5, "ch:1:sloid:2024")) + fb(10, text)
    al = gtfsrt.alerts(fb(2, fb(1, "A1") + fb(5, alert)) + fb(2, fb(1, "A2") + b"\x0c"))
    assert al[0]["header"]["en"].startswith("Interruption")
    assert al[0]["stops"] == {"ch:1:sloid:2024"} and al[0]["periods"] == [(100, 200)]


# --------------------------------------------------------------------------- a two-stop line
DAY = dt.date(2026, 12, 2)
BASE = dt.datetime(2026, 12, 2, 0, 0, tzinfo=TZ).timestamp()
A = ("ch:1:sloid:1:1:1", "Aheim", 47.0, 8.0)
B = ("ch:1:sloid:2:1:1", "Bdorf", 47.0, 8.0 + 0.06)              # ~4.5 km east


@pytest.fixture
def net(tmp_path):
    trips = [[f"T{k}", "S9", "S", str(100 + k), "Bdorf", "Test Rail",
              [[0, 3600 * 10 + 1800 * k, 3600 * 10 + 1800 * k], [1, 3600 * 10 + 1800 * k + 300, 3600 * 10 + 1800 * k + 300]],
              "R9"] for k in range(6)]
    p = tmp_path / "rail.json.gz"
    with gzip.open(p, "wt") as g:
        json.dump({"date": DAY.isoformat(), "stops": [list(A), list(B)], "trips": trips}, g)
    n = Network(online=False)
    n.load(DAY, files=[p], paths_file=tmp_path / "none.json.gz")
    return n


@pytest.mark.req("SYS-043")
def test_position_is_interpolated_between_stops_and_shifted_by_live_delay(net):
    t = BASE + 3600 * 10 + 150                                   # T0 halfway (on time)
    tr = {x["id"].split("@")[0]: x for x in net.trains(t)}
    assert set(tr) == {"T0"} and not tr["T0"]["rt"]
    assert 8.02 < tr["T0"]["p"][1] < 8.04 and round(tr["T0"]["p"][2]) == 90   # heading east
    assert tr["T0"]["p2"][1] > tr["T0"]["p"][1]                  # lookahead is further along

    net.rt = {"T0": {"canceled": False, "stops": {}, "ids": {A[0]: 240, B[0]: 240}, "delay": None}}
    net._eff.clear()
    tr = {x["id"].split("@")[0]: x for x in net.trains(t)}
    assert tr["T0"]["delay"] == 240 and tr["T0"]["rt"]
    assert tr["T0"]["at_stop"] and tr["T0"]["p"][1] == pytest.approx(8.0)   # still waiting at Aheim

    net.rt = {"T0": {"canceled": True, "stops": {}, "ids": {}, "delay": None}}
    net._eff.clear()
    assert net.trains(t) == []                                   # canceled trains are not drawn


@pytest.mark.req("SYS-037")
def test_failure_impact_counts_real_trains_within_restoration_time(net):
    now = BASE + 3600 * 10 + 600                                 # 10:10
    im = net.impact("PM-X", "point_machine", 47.0, 8.03, now=now)   # asset midway, MTTR 90 min
    assert im["trains_today"] == 6
    # trains pass the asset ~2.5 min after leaving Aheim: 10:32:30, 11:02:30, 11:32:30 -> 3 inside 90 min
    assert im["if_fails_now"]["trains"] == 3
    waits = [(now + 90 * 60 - (BASE + 3600 * 10 + 1800 * k + 150)) / 60 for k in (1, 2, 3)]
    assert im["if_fails_now"]["delay_min"] == pytest.approx(sum(waits), abs=2)
    assert [r["label"] for r in im["next"]][:2] == ["S9 101", "S9 102"]
    assert net.impact("PM-Y", "point_machine", 47.3, 8.5, now=now)["trains_today"] == 0   # off the line

"""Digital twin: what a closure of the track over an asset does to the real service.

Synthetic three-station line, so every number can be checked by hand:

    Aheim --(asset)-- Bdorf ---- Cstadt      5 min per section, 1 min stop at Bdorf
"""
import datetime as dt
import gzip
import json

import pytest

from protego.network import TZ, Network
from protego.twin import HEADWAY_S, MIN_TURN_S, Twin

DAY = dt.date(2026, 12, 2)
BASE = dt.datetime(2026, 12, 2, 0, 0, tzinfo=TZ).timestamp()
H10 = 10 * 3600
STOPS = [["ch:1:sloid:1:1:1", "Aheim", 47.0, 8.0], ["ch:1:sloid:2:1:1", "Bdorf", 47.0, 8.06],
         ["ch:1:sloid:3:1:1", "Cstadt", 47.0, 8.12]]


def up(name, line, t):           # Aheim -> Cstadt
    return [name, line, "S", name, "Cstadt", "Test", [[0, t, t], [1, t + 300, t + 360], [2, t + 660, t + 660]], "R"]


def down(name, line, t):         # Cstadt -> Aheim
    return [name, line, "S", name, "Aheim", "Test", [[2, t, t], [1, t + 300, t + 360], [0, t + 660, t + 660]], "R"]


def make(tmp_path, trips):
    p = tmp_path / "rail.json.gz"
    with gzip.open(p, "wt") as g:
        json.dump({"date": DAY.isoformat(), "stops": STOPS, "trips": trips}, g)
    n = Network(online=False)
    n.load(DAY, files=[p], paths_file=tmp_path / "none.json.gz")
    return n, Twin(n), {(0, 1): 0.5, (1, 0): 0.5}          # asset halfway Aheim-Bdorf, both directions


def at(h, m=0, s=0):
    return BASE + h * 3600 + m * 60 + s


@pytest.mark.req("SYS-044")
def test_closure_holds_trains_releases_them_one_headway_apart_and_delay_recovers(tmp_path):
    # different lines in the two directions: no vehicle rotation in this test
    trips = [up(f"U{k}", "S9", H10 + 1800 * k) for k in range(5)] + \
            [down(f"D{k}", "S8", H10 + 900 + 1800 * k) for k in range(5)]
    net, tw, links = make(tmp_path, trips)
    r = tw.simulate(links, at(10), 45, "planned")
    # passages over the asset scheduled 10:02:30 (U0), 10:23:30 (D0), 10:32:30 (U1) fall in the closure;
    # D1 (10:53:30) is not in it but finds the queue still passing: it waits 30 s
    assert [x.trip.tid for x in r.held] == ["U0", "D0", "U1", "D1"]
    assert r.held[3].held_s == pytest.approx(30)
    assert r.summary()["trains_knock_on"] == 0
    # they reach the asset one headway apart from the reopening; U2 (11:02:30) runs as planned
    reach = [x.dep[x.held_at] + 150 for x in r.held]
    assert reach == pytest.approx([at(10, 45) + k * HEADWAY_S for k in range(4)])
    assert "U2" not in {x.trip.tid for x in r.runs}
    u0 = r.held[0]
    assert u0.held_at == 0 and u0.held_s == pytest.approx(42.5 * 60)       # waits at Aheim
    # recovery: 5 % of 2 x 300 s running time + 30 s of the 60 s dwell
    assert u0.extra_end == pytest.approx(42.5 * 60 - 0.05 * 600 - 30)
    # nothing happens to a closure that falls between trains
    assert tw.simulate(links, at(12, 40), 10).runs == []


@pytest.mark.req("SYS-044")
def test_late_vehicle_delays_its_next_trip(tmp_path):
    # U0 arrives at Cstadt 10:11 and its vehicle works D0 back at 10:20 (same line)
    net, tw, links = make(tmp_path, [up("U0", "S9", H10), down("D0", "S9", H10 + 1200)])
    r = tw.simulate(links, at(10), 30, "failure")
    u0 = r.held[0]
    d0 = next(x for x in r.runs if x.trip.tid == "D0")
    assert d0.cause == "rotation"
    assert d0.dep[0] == pytest.approx(u0.arr[-1] + MIN_TURN_S)
    # during the closure the held train stands at Aheim, the playback says so
    pos = {p["id"].split("@")[0]: p for p in tw.positions(r, at(10, 10))}
    assert pos["U0"]["held"] and pos["U0"]["next"] == "Aheim" and pos["U0"]["extra"] == 1650   # 27.5 min


@pytest.mark.req("SYS-047")
def test_closing_one_of_two_tracks_slows_trains_instead_of_stopping_them(tmp_path):
    trips = [up(f"U{k}", "S9", H10 + 1800 * k) for k in range(5)] + \
            [down(f"D{k}", "S8", H10 + 900 + 1800 * k) for k in range(5)]
    net, tw, links = make(tmp_path, trips)
    single = tw.simulate(links, at(10), 45, "planned", tracks=1)
    double = tw.simulate(links, at(10), 45, "planned", tracks=2)
    # trains 20 min apart easily share the remaining track: nobody waits
    assert single.delay_min > 60 and double.runs == []


@pytest.mark.req("SYS-045")
def test_plan_moves_work_out_of_service_unless_the_asset_is_failing(tmp_path):
    trips = [up(f"U{k}", "S9", H10 + 1800 * k) for k in range(5)] + \
            [down(f"D{k}", "S8", H10 + 900 + 1800 * k) for k in range(5)]
    net, tw, links = make(tmp_path, trips)
    ok = tw.plan(links, "point_machine", "OK", None, now=at(10), minutes=45, horizon_h=6)
    assert ok["now"]["trains_held"] == 4 and ok["now"]["delay_min"] > 60
    assert ok["best"]["delay_min"] == 0 and ok["best"]["start"] >= at(12, 30)
    assert ok["best"]["p_fail_before"] < 0.01
    # an asset in FAULT fails before any later slot: fix it now
    fault = tw.plan(links, "point_machine", "FAULT", None, now=at(10), minutes=45, horizon_h=6)
    assert fault["best"]["start"] == at(10)

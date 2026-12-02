"""Self-tests of the test bench (simulated line). Not product requirements."""
import time

import numpy as np

from protego import sim
from protego.world import World


def make_world(seed=2):
    fleet, _ = sim.build_fleet(time.time() - 30 * 86400, 30)
    assets = {a.asset_id: a for v in fleet.values() for a in v}
    return World(assets, np.random.default_rng(seed)), assets


def run(w, seconds, dt=0.1):
    events = []
    for i in range(int(seconds / dt)):
        w.step(dt)
        if i % 5 == 0:
            events += w.snapshot()["events"]
    return events


def test_trains_keep_running_without_deadlock():
    w, _ = make_world()
    w.schedule_repair("PM-201", 0.5)                 # start from a healthy line
    ev = run(w, 1800)
    arrivals = sum("arrived" in e["text"] for e in ev)
    assert arrivals >= 25                            # both trains keep cycling for 30 minutes


def test_failed_point_holds_train_at_signal_and_repair_releases_it():
    w, _ = make_world()                              # PM-201 is obstructed in the scenario
    ev = run(w, 400)
    assert any("PM-201 failed to move" in e["text"] for e in ev)
    assert any(t.held for t in w.trains)
    w.schedule_repair("PM-201", 1.0)
    ev = run(w, 600)
    assert any("maintenance completed on PM-201" in e["text"] for e in ev)
    assert sum("arrived" in e["text"] for e in ev) >= 4


def test_level_crossing_is_down_whenever_a_train_is_on_it():
    w, _ = make_world()
    from protego.layout import LEVEL_CROSSINGS
    from protego.world import TRAIN_LEN
    for i in range(int(900 / 0.1)):
        w.step(0.1)
        for lc, cfg in LEVEL_CROSSINGS.items():
            for tr in w.trains:
                sl = tr.path.s_of(cfg["x"], 0)
                if sl is not None and tr.s - TRAIN_LEN <= sl <= tr.s:
                    assert w.lcs[lc]["state"] == "down", (lc, tr.tid)

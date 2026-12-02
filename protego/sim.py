"""Fleet simulation: three sites, eleven assets, scripted failure scenarios.

    python -m protego.sim --server http://127.0.0.1:8820 --days 30 [--live]

Scenarios (what the dashboard should reveal)
    PM-101  lubrication loss: running current and throw time drift up -> RUL
    PM-201  ballast stone in the switch on the last day -> failed throw
    PM-202  slow wear -> nothing urgent yet (no false alarm expected)
    TC-201  rail bond corrosion: margin eaten, fails during rain
    LC-301  gearbox wear + mains failure on the last day (battery discharge)
    node-02 uplink outage on days 12-14 -> store-and-forward, no data loss
    attacker replayed / tampered / masqueraded messages -> rejected and logged
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import time

import httpx
import numpy as np

from .config import GATEWAYS, SITES
from .assets import DAY, LevelCrossing, PointMachine, TrackCircuit, Weather
from .datalogger import Datalogger
from .protocol import sign
from .world import World



def build_fleet(t0: float, days: float, seed: int = 7):
    rng = np.random.default_rng(seed)
    end = t0 + days * DAY
    wx = Weather(seed=1, rain_episodes=[(t0 + 6.2 * DAY, t0 + 6.8 * DAY),
                                        (t0 + 19.3 * DAY, t0 + 20.1 * DAY),
                                        (end - 0.9 * DAY, end - 0.3 * DAY)])
    g = lambda: np.random.default_rng(rng.integers(1 << 31))  # noqa: E731
    fleet = {
        "node-01": [PointMachine("PM-101", wx, g(), wear_per_day=0.012, t0=t0),
                    PointMachine("PM-102", wx, g(), t0=t0),
                    PointMachine("PM-103", wx, g(), t0=t0),
                    TrackCircuit("TC-101", wx, g(), t0=t0)],
        "node-02": [PointMachine("PM-201", wx, g(), t0=t0, obstruction_at=end - 0.25 * DAY),
                    PointMachine("PM-202", wx, g(), wear_per_day=0.004, t0=t0),
                    TrackCircuit("TC-201", wx, g(), bond_decay_per_day=0.0075, t0=t0),
                    TrackCircuit("TC-202", wx, g(), t0=t0)],
        "node-03": [LevelCrossing("LC-301", wx, g(), gearbox_wear_per_day=0.005, t0=t0,
                                  mains_failure=(end - 0.3 * DAY, end + DAY)),
                    LevelCrossing("LC-302", wx, g(), t0=t0),
                    PointMachine("PM-301", wx, g(), t0=t0)],
    }
    return fleet, rng


MEAN_PERIOD = {"point_machine": 1800.0, "track_circuit": 900.0, "level_crossing": 2400.0}


def events(asset, t_start: float, t_end: float, rng):
    """Operation / sampling instants for one asset (Poisson, deterministic for sampling)."""
    period = MEAN_PERIOD[asset.kind]
    if asset.kind == "track_circuit":
        return list(np.arange(t_start, t_end, period))
    n = rng.poisson((t_end - t_start) / period)
    return sorted(rng.uniform(t_start, t_end, n))


def raw_signal(asset, ts, rng):
    if asset.kind == "point_machine":
        return asset.throw(ts)
    if asset.kind == "track_circuit":
        return asset.sample(ts, occupied=bool(rng.random() < 0.08))
    return asset.operate(ts)


def make_loggers():
    return {n: Datalogger(n, f"k-{n}", f"demo-secret-{n}".encode()) for n in [*SITES, *GATEWAYS]}


def run(send_http, days: float = 30, outage=(12.0, 14.5), seed: int = 7, verbose=True):
    """Backfill `days` of history ending now. `send_http(env) -> bool`."""
    now = time.time()
    t0 = now - days * DAY
    fleet, rng = build_fleet(t0, days, seed)
    loggers = make_loggers()
    timeline = []
    for node, assets in fleet.items():
        for a in assets:
            timeline += [(ts, node, a) for ts in events(a, t0, now, rng)]
    timeline.sort(key=lambda x: x[0])

    next_flush = t0 + 3600
    out_a, out_b = t0 + outage[0] * DAY, t0 + outage[1] * DAY

    def uplink(node, sim_ts):
        def send(env):
            if node == "node-02" and out_a <= sim_ts <= out_b:
                return False                      # cellular link down at site B
            return send_http(env)
        return send

    for ts, node, a in timeline:
        while ts >= next_flush:
            for n, lg in loggers.items():
                lg.flush(uplink(n, next_flush))
            next_flush += 3600
        loggers[node].acquire(raw_signal(a, ts, rng))
    for n, lg in loggers.items():
        lg.flush(uplink(n, now))
    if verbose:
        for n, lg in loggers.items():
            if n in GATEWAYS:
                continue
            ratio = lg.bytes_raw / max(1, lg.bytes_sent)
            print(f"{n}: digitised {lg.bytes_raw/1e6:.1f} MB -> uplink {lg.bytes_sent/1e6:.2f} MB "
                  f"(x{ratio:.1f}), buffer dropped {lg.buffer.dropped}")
    return fleet, loggers, rng


def attacks(send_raw, loggers):
    """Three classic attacks on the open channel; all must be rejected (SYS-020/021)."""
    lg = loggers["node-01"]
    rec = {"asset_id": "PM-101", "kind": "point_machine", "ts": time.time(),
           "f": {"throw_s": 3.6, "i_peak": 6.5, "i_run": 2.1, "energy_As": 8.0, "completed": True}}
    # 1. replay: re-send an already accepted sequence number with different content
    env = {"v": 1, "fw": "1.2.0", "node_id": "node-01", "key_id": "k-node-01",
           "seq": lg.seq, "sent_ts": time.time(), "records": [rec]}
    send_raw(sign(env, lg.key))
    # 2. tampering: valid message, then a value changed in transit ("all healthy")
    env2 = sign({**env, "seq": lg.seq + 1000}, lg.key)
    forged = copy.deepcopy(env2)
    forged["records"][0]["f"]["i_run"] = 1.0
    send_raw(forged)
    # 3. masquerade: node-03's key used to speak for node-01
    send_raw(sign({**env, "key_id": "k-node-03", "seq": lg.seq + 2000}, loggers["node-03"].key))


def live(send_http, send_raw, fleet, loggers, rng):
    """Real-time mode: trains run on the line, the interlocking gateway streams its state."""
    assets = {a.asset_id: a for v in fleet.values() for a in v}
    node_of = {a.asset_id: n for n, v in fleet.items() for a in v}
    from .sbb import Board
    board = Board()
    board._fetch()                      # first timetable read before the trains are named
    world = World(assets, rng, board=board)
    gw = loggers["ixl-gw"]
    outage_until: dict[str, float] = {}
    next_snap = next_flush = 0.0
    t_prev = time.time()
    print("live: trains running — open the console. Ctrl+C to stop.")
    while True:
        now = time.time()
        world.step(min(0.5, now - t_prev))
        t_prev = now
        for raw in world.out:
            loggers[node_of[raw["asset_id"]]].acquire(raw)
        world.out.clear()
        if now >= next_snap:
            next_snap = now + 0.25
            gw.acquire({"kind": "ixl", "ts": now, "state": world.snapshot()})
            gw.flush(send_http)
            for cmd in gw.last_ack.pop("demo", []):
                act, target = cmd.get("action"), cmd.get("target")
                if act == "repair":
                    world.schedule_repair(target, 10.0)
                elif act == "obstruct":
                    world.obstruct(target)
                elif act == "outage":
                    outage_until[target] = now + 30
                    world.log("warn", target, f"[scenario] uplink of {target} cut for 30 s")
                elif act == "attack":
                    world.log("warn", "attacker", "[scenario] forged, replayed and masqueraded messages sent")
                    attacks(send_raw, loggers)
        if now >= next_flush:
            next_flush = now + 0.5
            beat = int(now * 2) % 4 == 0           # every ~2 s an empty message if idle
            for n, lg in loggers.items():
                if n != "ixl-gw" and outage_until.get(n, 0) <= now:
                    if len(lg.buffer):
                        lg.flush(send_http)
                    elif beat:
                        lg.heartbeat(send_http)
        time.sleep(max(0.0, 0.05 - (time.time() - now)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8820")
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args()
    client = httpx.Client(base_url=args.server, timeout=30)

    def send_http(env):
        try:
            r = client.post("/api/v1/ingest", json=env)
            return r.json() if r.status_code == 200 else False
        except httpx.HTTPError:
            return False

    def send_raw(env):
        with contextlib.suppress(httpx.HTTPError):
            client.post("/api/v1/ingest", json=env)

    fleet, loggers, rng = run(send_http, days=args.days)
    attacks(send_raw, loggers)
    print("attacks sent (see the Security tab)")
    if args.live:
        live(send_http, send_raw, fleet, loggers, rng)


if __name__ == "__main__":
    main()

import numpy as np
import pytest

from priori.analytics import LIMITS, assess
from priori.assets import DAY, PointMachine, Weather
from priori.datalogger import extract


def pm_history(days, wear, seed=3, period=1800.0):
    m = PointMachine("PM-T", Weather(seed=2), np.random.default_rng(seed), wear_per_day=wear)
    ts = np.arange(0, days * DAY, period)
    recs = [extract(m.throw(t)) for t in ts]
    feats = {lim.feature: np.array([r["f"][lim.feature] for r in recs]) for lim in LIMITS["point_machine"]}
    return ts, feats


@pytest.mark.req("SYS-030")
def test_healthy_asset_full_health():
    ts, f = pm_history(10, 0.0)
    a = assess("point_machine", ts, f)
    assert a["status"] == "OK" and a["health"] > 85
    assert abs(a["features"]["i_run"]["baseline"] - 2.1) < 0.15


@pytest.mark.req("SYS-031")
def test_rul_estimate_close_to_truth():
    wear = 0.01
    ts, f = pm_history(20, wear)
    a = assess("point_machine", ts, f)
    lim = a["features"]["i_run"]
    true_days = (lim["fault"] - lim["recent"]) / (2.1 * wear)
    assert lim["rul_days"] == pytest.approx(true_days, rel=0.35)


@pytest.mark.req("SYS-032")
def test_alert_at_least_7_days_before_fault():
    ts, f = pm_history(50, 0.01)
    day = (ts // DAY).astype(int)
    fault_limit = None
    first_alert = fault_day = None
    for d in range(3, 50):
        m = day <= d
        a = assess("point_machine", ts[m], {k: v[m] for k, v in f.items()})
        fault_limit = a["features"]["i_run"]["fault"]
        if first_alert is None and a["status"] in ("ALERT", "FAULT"):
            first_alert = d
        if fault_day is None and np.median(f["i_run"][day == d]) >= fault_limit:
            fault_day = d
    assert fault_day is not None and first_alert is not None
    assert fault_day - first_alert >= 7


@pytest.mark.req("SYS-033")
def test_failed_operation_sets_fault(demo):
    assert demo["fleet"]["PM-201"]["status"] == "FAULT"


@pytest.mark.req("SYS-034")
def test_no_false_alarms_on_healthy_assets(demo):
    for aid in ("PM-102", "PM-103", "PM-301", "TC-101", "TC-202", "LC-302"):
        assert demo["fleet"][aid]["status"] in ("OK", "WATCH"), aid


@pytest.mark.req("SYS-031", "SYS-032")
def test_demo_degradations_detected(demo):
    fl = demo["fleet"]
    assert fl["PM-101"]["status"] in ("ALERT", "FAULT")
    assert fl["TC-201"]["status"] != "OK" and fl["TC-201"]["rul_days"] is not None
    assert fl["LC-301"]["status"] in ("ALERT", "FAULT")


@pytest.mark.req("SYS-035")
def test_every_non_ok_status_is_explained(demo):
    for a in demo["fleet"].values():
        if a["status"] != "OK":
            assert a["reasons"], a["asset_id"]

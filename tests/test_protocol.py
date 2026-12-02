import copy
import time

import pytest

from trackwatch.protocol import Rejected, Verifier, make_envelope

KEYS = {"k-a": ("node-a", b"secret-a"), "k-b": ("node-b", b"secret-b")}
REC = [{"asset_id": "PM-1", "kind": "point_machine", "ts": 1.0, "f": {"i_run": 2.1}}]


def env(seq, key_id="k-a", node="node-a", key=b"secret-a", records=REC, sent_ts=None):
    return make_envelope(node, key_id, seq, records, key, sent_ts=sent_ts)


@pytest.mark.req("SYS-020")
def test_valid_message_accepted():
    assert Verifier(KEYS).verify(env(1)) == {"gap": 0, "duplicate": False}


@pytest.mark.req("SYS-020")
def test_corrupted_payload_rejected():
    e = env(1)
    e["records"] = copy.deepcopy(e["records"])
    e["records"][0]["f"]["i_run"] = 1.0
    with pytest.raises(Rejected, match="bad_mac"):
        Verifier(KEYS).verify(e)


@pytest.mark.req("SYS-020")
def test_masquerade_rejected():
    # node-b's valid key used to speak as node-a
    with pytest.raises(Rejected, match="key_node_mismatch"):
        Verifier(KEYS).verify(env(1, key_id="k-b", key=b"secret-b"))


@pytest.mark.req("SYS-020")
def test_unknown_key_rejected():
    with pytest.raises(Rejected, match="unknown_key"):
        Verifier(KEYS).verify(env(1, key_id="k-x"))


@pytest.mark.req("SYS-021")
def test_replay_and_reorder_rejected():
    v = Verifier(KEYS)
    v.verify(env(5))
    other = [{**REC[0], "ts": 2.0}]
    with pytest.raises(Rejected, match="replay_or_reorder"):
        v.verify(env(5, records=other))       # same seq, different content
    with pytest.raises(Rejected, match="replay_or_reorder"):
        v.verify(env(3))                      # older seq


@pytest.mark.req("SYS-021")
def test_identical_retransmission_is_idempotent():
    v = Verifier(KEYS)
    v.verify(env(1))
    assert v.verify(env(1)) == {"gap": 0, "duplicate": True}   # lost ack, resent


@pytest.mark.req("SYS-022")
def test_gap_counted_as_loss():
    v = Verifier(KEYS)
    v.verify(env(1))
    assert v.verify(env(4))["gap"] == 2
    assert v.nodes["node-a"].lost == 2


@pytest.mark.req("SYS-023")
def test_stale_message_rejected():
    with pytest.raises(Rejected, match="stale"):
        Verifier(KEYS).verify(env(1, sent_ts=time.time() - 3600))


@pytest.mark.req("SYS-024", "SYS-020", "SYS-021")
def test_attacks_rejected_and_audited(demo):
    codes = [r.status_code for r in demo["attack_responses"]]
    assert codes == [409, 401, 401]
    events = demo["client"].get("/api/v1/links").json()["audit"]
    reasons = {e["detail"] for e in events if e["event"] == "rejected"}
    assert {"replay_or_reorder", "bad_mac", "key_node_mismatch"} <= reasons


@pytest.mark.req("SYS-026")
def test_replay_protection_survives_server_restart(tmp_path):
    from fastapi.testclient import TestClient
    from trackwatch.server import create_app

    db = str(tmp_path / "srv.db")
    keys = {"k-a": ("node-a", b"secret-a")}
    first = env(7)
    assert TestClient(create_app(db, keys)).post("/api/v1/ingest", json=first).status_code == 200
    restarted = TestClient(create_app(db, keys))                 # fresh process, same database
    replay = env(7, records=[{**REC[0], "ts": 9.0}])
    assert restarted.post("/api/v1/ingest", json=replay).status_code == 409
    links = {n["node_id"]: n for n in restarted.get("/api/v1/links").json()["links"]}
    assert links["node-a"]["last_seq"] == 7

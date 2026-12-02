"""Edge-to-server message envelope.

The diagnostic channel is non-vital (SIL0), but it travels over an open
transmission system, so it is protected against the EN 50159 threat list:

    threat          defence implemented here
    --------------  ---------------------------------------------------------
    repetition      per-node monotonic sequence number      (SYS-021)
    deletion        sequence gap detection -> reported loss (SYS-022)
    insertion       HMAC with per-node key                  (SYS-020)
    resequencing    sequence number must strictly increase  (SYS-021)
    corruption      HMAC-SHA256 over canonical JSON         (SYS-020)
    delay           send-time freshness window              (SYS-023)
    masquerade      key id bound to node id, HMAC           (SYS-020)

Measurement timestamps may be old (store-and-forward after an outage), so
freshness is checked on the *send* time, not on the measurement time.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field

PROTOCOL_VERSION = 1
FRESHNESS_WINDOW_S = 120.0


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def sign(envelope: dict, key: bytes) -> dict:
    """Return a copy of the envelope with the `mac` field set.  # implements: SYS-020"""
    body = {k: v for k, v in envelope.items() if k != "mac"}
    mac = hmac.new(key, canonical(body), hashlib.sha256).hexdigest()
    return {**body, "mac": mac}


def make_envelope(node_id: str, key_id: str, seq: int, records: list[dict],
                  key: bytes, sent_ts: float | None = None, fw: str = "",
                  meta: dict | None = None) -> dict:
    env = {
        "fw": fw,
        "meta": meta or {},
        "v": PROTOCOL_VERSION,
        "node_id": node_id,
        "key_id": key_id,
        "seq": seq,
        "sent_ts": time.time() if sent_ts is None else sent_ts,
        "records": records,
    }
    return sign(env, key)


class Rejected(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class NodeState:
    last_seq: int = 0
    last_digest: str = ""
    lost: int = 0          # messages declared lost because of sequence gaps
    rejected: dict = field(default_factory=dict)


class Verifier:
    """Server-side checks. Keeps per-node sequence state.

    `keys` maps key_id -> (node_id, secret). Binding key to node prevents a
    compromised node from speaking for another one (masquerade).
    """

    def __init__(self, keys: dict[str, tuple[str, bytes]],
                 freshness_s: float = FRESHNESS_WINDOW_S):
        self.keys = keys
        self.freshness_s = freshness_s
        self.nodes: dict[str, NodeState] = {}

    def _reject(self, node_id: str, reason: str):
        st = self.nodes.setdefault(node_id or "?", NodeState())
        st.rejected[reason] = st.rejected.get(reason, 0) + 1
        raise Rejected(reason)

    def verify(self, env: dict, now: float | None = None) -> dict:
        """Validate an envelope; return {'gap': n, 'duplicate': bool}, raise Rejected otherwise."""
        now = time.time() if now is None else now
        node_id = env.get("node_id", "")
        if env.get("v") != PROTOCOL_VERSION:
            self._reject(node_id, "version")
        entry = self.keys.get(env.get("key_id", ""))
        if entry is None:
            self._reject(node_id, "unknown_key")
        bound_node, key = entry
        if bound_node != node_id:                                   # masquerade
            self._reject(node_id, "key_node_mismatch")
        expected = sign(env, key)["mac"]
        if not hmac.compare_digest(expected, str(env.get("mac", ""))):  # corruption / insertion
            self._reject(node_id, "bad_mac")
        if abs(now - float(env["sent_ts"])) > self.freshness_s:       # delay
            self._reject(node_id, "stale")                            # implements: SYS-023
        st = self.nodes.setdefault(node_id, NodeState())
        seq = int(env["seq"])
        digest = hashlib.sha256(canonical(env["records"])).hexdigest()
        if seq == st.last_seq and digest == st.last_digest:
            return {"gap": 0, "duplicate": True}                      # lost ack, safe to re-ack
        if seq <= st.last_seq:                                        # repetition / resequencing
            self._reject(node_id, "replay_or_reorder")                # implements: SYS-021
        gap = seq - st.last_seq - 1                                   # deletion
        st.lost += gap                                                # implements: SYS-022
        st.last_seq = seq
        st.last_digest = digest
        return {"gap": gap, "duplicate": False}

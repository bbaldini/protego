"""Minimal, tolerant GTFS-Realtime decoder (TripUpdates and Alerts only).

Why not the official bindings: the Swiss alerts feed contains entities that
the reference decoder rejects as corrupt (about one in four). Walking the wire
format by hand lets us keep every field we can read and skip the rest, with no
extra dependency. Only the fields Protego uses are decoded.

Field numbers: https://gtfs.org/realtime/reference/
"""
from __future__ import annotations


class Corrupt(Exception):
    pass


def _varint(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        if i >= len(b):
            raise Corrupt("truncated varint")
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        if c < 0x80:
            return r, i
        s += 7
        if s > 70:
            raise Corrupt("varint too long")


def fields(b: bytes):
    """Yield (field number, value) for one message; length-delimited values as bytes.

    Stops quietly at the first malformed field, so a damaged tail does not cost
    the fields before it.  # implements: SYS-038
    """
    i, n = 0, len(b)
    while i < n:
        try:
            k, i = _varint(b, i)
            f, w = k >> 3, k & 7
            if w == 0:
                v, i = _varint(b, i)
            elif w == 2:
                L, i = _varint(b, i)
                if i + L > n:
                    return
                v, i = b[i:i + L], i + L
            elif w == 1:
                v, i = b[i:i + 8], i + 8
            elif w == 5:
                v, i = b[i:i + 4], i + 4
            else:
                return
        except Corrupt:
            return
        yield f, v


def _sint(v: int) -> int:          # int32/int64 encoded as two's complement varint
    return v - (1 << 64) if v >= 1 << 63 else v


def _text(b: bytes) -> dict[str, str]:
    out = {}
    for f, v in fields(b):
        if f == 1 and isinstance(v, bytes):
            t, lang = "", ""
            for g, x in fields(v):
                if g == 1:
                    t = x.decode("utf-8", "replace")
                elif g == 2:
                    lang = x.decode("utf-8", "replace")
            out[lang or "und"] = t
    return out


def trip_updates(raw: bytes) -> tuple[int, dict[str, dict]]:
    """-> (feed timestamp, {"trip_id@YYYYMMDD": {"canceled": bool, "stops": {seq: delay_s}, "ids": {stop_id: delay_s}}})"""
    ts, out = 0, {}
    for f, v in fields(raw):
        if f == 1:
            for g, x in fields(v):
                if g == 3:
                    ts = x
        elif f == 2:
            for g, ent in fields(v):
                if g != 3:
                    continue
                trip, date, rel, seqs, ids, delay = None, "", 0, {}, {}, None
                for h, x in fields(ent):
                    if h == 1:
                        for k, y in fields(x):
                            if k == 1:
                                trip = y.decode()
                            elif k == 3:
                                date = y.decode()
                            elif k == 4:
                                rel = y
                    elif h == 2:
                        seq, sid, d, skip = None, None, None, False
                        for k, y in fields(x):
                            if k == 1:
                                seq = y
                            elif k == 4:
                                sid = y.decode()
                            elif k in (2, 3):
                                for m, z in fields(y):
                                    if m == 1:
                                        dd = _sint(z)
                                        d = dd if k == 3 or d is None else d
                            elif k == 5 and y == 1:
                                skip = True
                        if d is not None and not skip:
                            if seq is not None:
                                seqs[seq] = d
                            if sid:
                                ids[sid] = d
                    elif h == 5:
                        delay = _sint(x)
                if trip:
                    out[f"{trip}@{date}" if date else trip] = {"canceled": rel == 3, "stops": seqs, "ids": ids,
                                                              "delay": delay, "trip": trip, "date": date}
    return ts, out


CAUSE = {1: "unknown", 2: "other", 3: "technical problem", 4: "strike", 5: "demonstration", 6: "accident",
         7: "holiday", 8: "weather", 9: "maintenance", 10: "construction", 11: "police activity",
         12: "medical emergency"}
EFFECT = {1: "no service", 2: "reduced service", 3: "significant delays", 4: "detour", 5: "additional service",
          6: "modified service", 7: "other", 8: "unknown", 9: "stop moved", 10: "no effect",
          11: "accessibility issue"}


def alerts(raw: bytes) -> list[dict]:
    out = []
    for f, v in fields(raw):
        if f != 2:
            continue
        aid, al = None, None
        for g, x in fields(v):
            if g == 1:
                aid = x.decode("utf-8", "replace")
            elif g == 5:
                al = x
        if al is None:
            continue
        a = {"id": aid, "periods": [], "routes": set(), "stops": set(), "trips": set(), "route_types": set(),
             "cause": None, "effect": None, "header": {}, "text": {}}
        for h, x in fields(al):
            if h == 1:
                s = e = 0
                for k, y in fields(x):
                    if k == 1:
                        s = y
                    elif k == 2:
                        e = y
                a["periods"].append((s, e))
            elif h == 5:
                for k, y in fields(x):
                    if k == 2:
                        a["routes"].add(y.decode())
                    elif k == 3:
                        a["route_types"].add(y)
                    elif k == 4:
                        for m, z in fields(y):
                            if m == 1:
                                a["trips"].add(z.decode())
                    elif k == 5:
                        a["stops"].add(y.decode())
            elif h == 6:
                a["cause"] = CAUSE.get(x, "unknown")
            elif h == 7:
                a["effect"] = EFFECT.get(x, "unknown")
            elif h == 10:
                a["header"] = _text(x)
            elif h == 11:
                a["text"] = _text(x)
        out.append(a)
    return out

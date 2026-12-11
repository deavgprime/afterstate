"""Bounded monotonic timing for committed admission decisions."""

import time

KINDS = ("boundary_decision", "verification")
OUTCOMES = ("verified", "failed", "unknown")
LIMIT = 1 << 30


def clock():
    try:
        value = time.monotonic()
        return float(value) if type(value) in (int, float) else None
    except Exception:
        return None


def elapsed(started):
    finished = clock()
    if type(started) not in (int, float) or type(finished) not in (int, float):
        return None
    value = finished - started
    return value if 0 <= value <= LIMIT else None


def empty():
    return {
        **{kind: {outcome: {"count": 0, "sum": 0.0} for outcome in OUTCOMES} for kind in KINDS},
        "unavailable": 0,
    }


def add(timings, kind, outcome, seconds):
    target = timings[kind][outcome]
    if seconds is None or target["count"] == LIMIT or target["sum"] + seconds > LIMIT:
        timings["unavailable"] = min(timings["unavailable"] + 1, LIMIT)
        return
    target["count"] += 1
    target["sum"] += seconds


def valid(timings):
    if not isinstance(timings, dict) or set(timings) != {*KINDS, "unavailable"}:
        return False
    if type(timings["unavailable"]) is not int or not 0 <= timings["unavailable"] <= LIMIT:
        return False
    for kind in KINDS:
        if not isinstance(timings[kind], dict) or set(timings[kind]) != set(OUTCOMES):
            return False
        for value in timings[kind].values():
            if (
                not isinstance(value, dict)
                or set(value) != {"count", "sum"}
                or type(value["count"]) is not int
                or not 0 <= value["count"] <= LIMIT
                or type(value["sum"]) not in (int, float)
                or not 0 <= value["sum"] <= LIMIT
                or (value["count"] == 0 and value["sum"] != 0)
            ):
                return False
    return True

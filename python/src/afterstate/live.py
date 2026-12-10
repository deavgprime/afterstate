"""Read bounded, sanitized admission snapshots without participating in admission."""

import asyncio
import os
from pathlib import Path

from ._journal import LIMIT, JournalError, _directory, _private, decode

PHASES = ("ready", "reserved", "active", "checking", "quarantined", "closed")
REASONS = (
    "initial",
    "allocation_pending",
    "allocation_invalid",
    "admitted",
    "disposal_pending",
    "disposal_verified",
    "disposal_unverified",
    "disposal_failed",
    "disposal_unknown",
    "operation_uncertain",
    "interrupted",
    "callback_failed",
    "finished",
)


def snapshot(work_dir):
    """Read the latest committed state. A snapshot never grants admission.

    The owned work directory is private. Only fixed vocabulary and bounded
    numeric fields are projected. Read errors do not alter the running controller.
    """
    directory = fd = None
    try:
        _, directory = _directory(Path(work_dir) / "admission", create=False)
        fd = os.open(
            "journal.json",
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=directory,
        )
        _private(fd)
        with os.fdopen(fd, "rb") as stream:
            fd = None
            document = decode(stream.read(LIMIT + 1))
        state = document["state"]
        if (
            document.get("version") != "afterstate-runtime/v1"
            or set(state)
            != {"phase", "epoch", "ordinal", "generation", "permit", "reason", "sequence", "counts"}
            or state["phase"] not in PHASES
            or state["reason"] not in REASONS
            or not isinstance(state["counts"], dict)
            or set(state["counts"]) != {"verified", "failed", "unknown"}
            or any(
                type(value) is not int or not 0 <= value <= 1 << 30
                for value in state["counts"].values()
            )
            or any(
                type(state[key]) is not int or not 0 <= state[key] <= 1 << 30
                for key in ("epoch", "ordinal", "sequence")
            )
        ):
            raise ValueError
        return {
            "version": "afterstate/live/v1",
            "sequence": state["sequence"],
            "phase": state["phase"],
            "reason": state["reason"],
            "counts": state["counts"],
        }
    except (OSError, ValueError, TypeError, KeyError, AttributeError, JournalError):
        raise JournalError("live_state_unavailable") from None
    finally:
        if fd is not None:
            os.close(fd)
        if directory is not None:
            os.close(directory)


async def watch(work_dir, *, after=0, interval=0.25):
    """Yield snapshots with explicit sequence gaps; retain no event queue.

    This is state polling, not a lossless event log. A slow reader receives the
    latest state and a gap count. Silence does not mean a verified transition.
    Cancel the iterator to stop; unavailable state raises a fixed diagnostic.
    """
    if type(after) is not int or not 0 <= after <= 1 << 30:
        raise ValueError("invalid sequence")
    if type(interval) not in (int, float) or not 0.05 <= interval <= 60:
        raise ValueError("invalid interval")
    while True:
        current = snapshot(work_dir)
        if current["sequence"] < after:
            raise JournalError("live_sequence_regressed")
        if current["sequence"] > after:
            yield dict(current, skipped=current["sequence"] - after - 1)
            after = current["sequence"]
        if current["phase"] == "closed":
            return
        await asyncio.sleep(interval)


def prometheus(current):
    """Render fixed-label gauges in Prometheus text exposition format.

    Phase gauges and disposal counters come from committed state, not polling counts.
    No listener or network service is started.
    """
    if (
        not isinstance(current, dict)
        or set(current) != {"version", "sequence", "phase", "reason", "counts"}
        or current["version"] != "afterstate/live/v1"
        or current["phase"] not in PHASES
        or current["reason"] not in REASONS
        or not isinstance(current["counts"], dict)
        or set(current["counts"]) != {"verified", "failed", "unknown"}
        or any(
            type(value) is not int or not 0 <= value <= 1 << 30
            for value in current["counts"].values()
        )
        or type(current["sequence"]) is not int
        or not 0 <= current["sequence"] <= 1 << 30
    ):
        raise ValueError("invalid live snapshot")
    lines = [
        "# HELP afterstate_admission_phase Latest observed allocation phase.",
        "# TYPE afterstate_admission_phase gauge",
    ]
    lines.extend(
        f'afterstate_admission_phase{{phase="{phase}"}} {int(phase == current["phase"])}'
        for phase in PHASES
    )
    lines += [
        "# HELP afterstate_admission_sequence Latest observed committed sequence.",
        "# TYPE afterstate_admission_sequence gauge",
        f"afterstate_admission_sequence {current['sequence']}",
    ]
    lines += [
        "# HELP afterstate_admission_outcomes_total Committed verification and quarantine outcomes for this run.",
        "# TYPE afterstate_admission_outcomes_total counter",
    ]
    lines.extend(
        f'afterstate_admission_outcomes_total{{outcome="{outcome}"}} {current["counts"][outcome]}'
        for outcome in ("verified", "failed", "unknown")
    )
    return "\n".join(lines) + "\n"

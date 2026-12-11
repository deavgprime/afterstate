"""Read bounded, sanitized admission snapshots without participating in admission."""

import asyncio
import os
from pathlib import Path

from . import _timing
from ._admission import REASONS
from ._journal import LIMIT, JournalError, _directory, _private, decode

PHASES = ("ready", "reserved", "active", "checking", "quarantined", "closed")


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
            or not {
                "phase",
                "epoch",
                "ordinal",
                "generation",
                "permit",
                "reason",
                "sequence",
                "counts",
            }
            <= set(state)
            or not set(state)
            <= {
                "phase",
                "epoch",
                "ordinal",
                "generation",
                "permit",
                "reason",
                "sequence",
                "counts",
                "reason_counts",
                "timings",
            }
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
        current = {
            "version": "afterstate/live/v1",
            "sequence": state["sequence"],
            "phase": state["phase"],
            "reason": state["reason"],
            "counts": state["counts"],
        }
        if "reason_counts" in state:
            current["reason_counts"] = state["reason_counts"]
        if "timings" in state:
            current["timings"] = state["timings"]
        _validate(current)
        return current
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


def _validate(current):
    if (
        not isinstance(current, dict)
        or not {"version", "sequence", "phase", "reason", "counts"} <= set(current)
        or not set(current)
        <= {"version", "sequence", "phase", "reason", "counts", "reason_counts", "timings"}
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
    if "timings" in current and not _timing.valid(current["timings"]):
        raise ValueError("invalid timing statistics")
    if "reason_counts" in current:
        counts = current["reason_counts"]
        if (
            not isinstance(counts, dict)
            or set(counts) != set(REASONS)
            or any(type(value) is not int or not 0 <= value <= 1 << 30 for value in counts.values())
            or counts["initial"] != 0
            or sum(counts.values()) != current["sequence"]
        ):
            raise ValueError("invalid transition counts")


def prometheus(current):
    """Render fixed-label gauges in Prometheus text exposition format.

    Phase gauges and disposal counters come from committed state, not polling counts.
    No listener or network service is started.
    """
    _validate(current)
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
    if "reason_counts" in current:
        lines += [
            "# HELP afterstate_admission_transitions_total Committed transitions by reason for this run.",
            "# TYPE afterstate_admission_transitions_total counter",
        ]
        lines.extend(
            f'afterstate_admission_transitions_total{{reason="{reason}"}} {current["reason_counts"][reason]}'
            for reason in REASONS
        )
    if "timings" in current:
        lines += [
            "# HELP afterstate_admission_duration_seconds Completed timing samples included in committed decisions.",
            "# TYPE afterstate_admission_duration_seconds summary",
        ]
        for kind in _timing.KINDS:
            for outcome in _timing.OUTCOMES:
                value = current["timings"][kind][outcome]
                labels = f'operation="{kind}",outcome="{outcome}"'
                lines += [
                    f"afterstate_admission_duration_seconds_count{{{labels}}} {value['count']}",
                    f"afterstate_admission_duration_seconds_sum{{{labels}}} {value['sum']}",
                ]
        lines += [
            "# HELP afterstate_admission_timing_unavailable_total Timing samples omitted, capped at 1073741824.",
            "# TYPE afterstate_admission_timing_unavailable_total counter",
            f"afterstate_admission_timing_unavailable_total {current['timings']['unavailable']}",
        ]
    return "\n".join(lines) + "\n"


class ReaderMetrics:
    """Count missed transitions for one watch stream with the same starting sequence.

    Updates reject duplicate or regressed records. This fixed-size local counter
    neither writes the admission journal nor reconstructs loss for other readers.
    """

    def __init__(self, *, after=0):
        if type(after) is not int or not 0 <= after <= 1 << 30:
            raise ValueError("invalid sequence")
        self._sequence = after
        self._skipped = 0

    def update(self, event):
        """Accept one increasing watch record, validating its reader-local gap."""
        if not isinstance(event, dict) or "skipped" not in event:
            raise ValueError("invalid watch record")
        current = {key: value for key, value in event.items() if key != "skipped"}
        _validate(current)
        skipped = event["skipped"]
        if (
            type(skipped) is not int
            or skipped < 0
            or current["sequence"] <= self._sequence
            or skipped != current["sequence"] - self._sequence - 1
            or self._skipped + skipped > 1 << 30
        ):
            raise ValueError("invalid watch sequence")
        self._sequence = current["sequence"]
        self._skipped += skipped

    def prometheus(self):
        """Render this reader's counter without resource or reader labels."""
        return (
            "# HELP afterstate_reader_skipped_transitions_total Transitions missed by this watch reader.\n"
            "# TYPE afterstate_reader_skipped_transitions_total counter\n"
            f"afterstate_reader_skipped_transitions_total {self._skipped}\n"
        )

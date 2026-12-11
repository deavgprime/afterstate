"""Opt-in fixed-size measurements for public owned recovery operations."""

import asyncio
import math
import time
from dataclasses import dataclass

from . import recovery

_OUTCOMES = {
    "recover": ("complete", "incomplete", "error", "cancelled"),
    "verify": ("verified", "failed", "unknown", "error", "cancelled"),
}
_LIMIT = 1 << 30


@dataclass(frozen=True)
class OperationMeasurement:
    """One completed public call, without its target or original result."""

    operation: str
    outcome: str
    seconds: float
    version: str = "afterstate/operation-measurement/v1"


class RecoveryMetrics:
    """Measure one operation at a time without changing results or exceptions.

    Counts and sums cover this object's lifetime. Legacy recovery calls do not
    record durations automatically. Rendering runs separately from cleanup.
    """

    def __init__(self):
        self._busy = False
        self._last = None
        self._unavailable = 0
        self._totals = {
            (operation, outcome): (0, 0.0)
            for operation, outcomes in _OUTCOMES.items()
            for outcome in outcomes
        }

    @property
    def last(self):
        """Last immutable measurement, or None when its timing was unavailable."""
        return self._last

    async def recover(self, work_dir):
        """Return the original cleanup result; propagate its original exception."""
        return await self._run("recover", work_dir)

    async def verify(self, work_dir):
        """Return the original verification result, including failed or unknown."""
        return await self._run("verify", work_dir)

    async def _run(self, operation, work_dir):
        if self._busy:
            raise RuntimeError("measurement already active")
        self._busy = True
        self._last = None
        started = self._clock()
        outcome = "error"
        try:
            if operation == "recover":
                result = await recovery.recover(work_dir)
                outcome = "complete" if result.status == "complete" else "incomplete"
            else:
                result = await recovery.verify(work_dir)
                outcome = result["decision"]
            return result
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            self._record(operation, outcome, started, self._clock())
            self._busy = False

    @staticmethod
    def _clock():
        try:
            value = time.monotonic()
            return float(value) if type(value) in (int, float) else None
        except Exception:
            return None

    def _record(self, operation, outcome, started, finished):
        # Invalid clocks or exhausted counters disable this sample, not cleanup.
        if (
            type(started) not in (int, float)
            or type(finished) not in (int, float)
            or not math.isfinite(started)
            or not math.isfinite(finished)
            or not 0 <= finished - started <= _LIMIT
            or (operation, outcome) not in self._totals
        ):
            self._unavailable = min(self._unavailable + 1, _LIMIT)
            return
        elapsed = float(finished - started)
        count, total = self._totals[operation, outcome]
        if count == _LIMIT or total + elapsed > _LIMIT:
            self._unavailable = min(self._unavailable + 1, _LIMIT)
            return
        self._last = OperationMeasurement(operation, outcome, elapsed)
        self._totals[operation, outcome] = count + 1, total + elapsed

    def prometheus(self):
        """Render fixed operation/outcome labels, without callbacks or a listener."""
        lines = [
            "# HELP afterstate_recovery_operation_seconds Duration of measured public recovery operations.",
            "# TYPE afterstate_recovery_operation_seconds summary",
        ]
        for (operation, outcome), (count, total) in self._totals.items():
            labels = f'operation="{operation}",outcome="{outcome}"'
            lines += [
                f"afterstate_recovery_operation_seconds_count{{{labels}}} {count}",
                f"afterstate_recovery_operation_seconds_sum{{{labels}}} {total}",
            ]
        lines += [
            "# HELP afterstate_recovery_timing_unavailable_total Measurements omitted because timing was unavailable, capped at 1073741824.",
            "# TYPE afterstate_recovery_timing_unavailable_total counter",
            f"afterstate_recovery_timing_unavailable_total {self._unavailable}",
        ]
        return "\n".join(lines) + "\n"

"""Internal serial admission state for exclusively owned replacement slots."""

import asyncio
import time
import uuid
from dataclasses import dataclass

from . import _timing
from ._journal import Journal
from .observation import observe_disposal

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


class Held(RuntimeError):
    """Admission is unavailable; the diagnostic never contains caller data."""


@dataclass(frozen=True)
class Permit:
    nonce: str
    ordinal: int
    epoch: int


class Gate:
    """One controller lifetime. Persisted permits are never resumed.

    The provider must verify disposal independently before calling disposed.
    This internal class is not an evidence authenticator or distributed lock.
    """

    def __init__(self, journal):
        self._journal = journal
        self._lock = asyncio.Lock()
        self._permit = None
        self._deadline = 0.0
        self._pending = 0
        self._broken = False
        self._boundary = None
        self._verification = None

    @classmethod
    def create(cls, path, *, owner, daemon, contract):
        return cls(
            Journal.create(
                path,
                {"owner": owner, "daemon": daemon, "contract": contract},
                {
                    "phase": "ready",
                    "epoch": 0,
                    "ordinal": 0,
                    "generation": None,
                    "permit": None,
                    "reason": "initial",
                    "sequence": 0,
                    "counts": {"verified": 0, "failed": 0, "unknown": 0},
                    "reason_counts": {reason: 0 for reason in REASONS},
                    "timings": _timing.empty(),
                },
            )
        )

    @property
    def state(self):
        return self._journal.state

    def _commit(self, **changes):
        state = self.state
        state.update(changes)
        state["sequence"] += 1
        state["reason_counts"][state["reason"]] += 1
        if changes.get("reason") == "disposal_verified":
            state["counts"]["verified"] += 1
        elif changes.get("phase") == "quarantined":
            outcome = "failed" if changes.get("reason") == "disposal_failed" else "unknown"
            state["counts"][outcome] += 1
        terminal = (
            changes.get("reason") == "disposal_verified" or changes.get("phase") == "quarantined"
        )
        if terminal:
            outcome = (
                "verified"
                if changes.get("reason") == "disposal_verified"
                else "failed"
                if changes.get("reason") == "disposal_failed"
                else "unknown"
            )
            if self._boundary is not None:
                _timing.add(
                    state["timings"],
                    "boundary_decision",
                    outcome,
                    _timing.elapsed(self._boundary[0]),
                )
            if self._verification is not None:
                observed, seconds = self._verification
                _timing.add(state["timings"], "verification", observed, seconds)
        try:
            self._journal.update(state)
        except BaseException:
            self._broken = True
            self._permit = None
            raise
        if terminal:
            self._boundary = None
            self._verification = None

    def _check(self, permit, phase):
        if (
            self._broken
            or not isinstance(permit, Permit)
            or permit is not self._permit
            or self.state["phase"] != phase
        ):
            raise Held("admission_held")
        self._journal._check_lock()

    async def reserve(self, ordinal):
        async with self._lock:
            state = self.state
            if (
                self._broken
                or state["phase"] != "ready"
                or type(ordinal) is not int
                or ordinal != state["ordinal"] + 1
                or self._pending
            ):
                raise Held("admission_held")
            permit = Permit(uuid.uuid4().hex, ordinal, state["epoch"] + 1)
            self._commit(
                phase="reserved",
                epoch=permit.epoch,
                ordinal=ordinal,
                permit=permit.nonce,
                reason="allocation_pending",
            )
            self._permit = permit
            self._deadline = time.monotonic() + 120
            return permit

    async def activate(self, permit, generation):
        async with self._lock:
            self._check(permit, "reserved")
            if (
                time.monotonic() >= self._deadline
                or not isinstance(generation, str)
                or generation == self.state["generation"]
                or len(generation) != 64
                or any(c not in "0123456789abcdef" for c in generation)
            ):
                self._commit(phase="quarantined", reason="allocation_invalid")
                self._permit = None
                raise Held("admission_held")
            self._commit(phase="active", generation=generation, reason="admitted")

    async def call(self, permit, operation):
        async with self._lock:
            self._check(permit, "active")
            self._pending += 1
        try:
            result = await operation()
            async with self._lock:
                self._check(permit, "active")
            return result
        except BaseException:
            # Revoke synchronously so repeated cancellation cannot leave authority live.
            self._permit = None
            try:
                await self.hold("operation_uncertain")
            except BaseException:
                self._broken = True
            raise
        finally:
            self._pending -= 1

    async def begin_disposal(self, permit):
        async with self._lock:
            self._check(permit, "active")
            self._commit(phase="checking", reason="disposal_pending")
            self._boundary = (_timing.clock(),)
            self._permit = None

    async def verify(self, operation):
        """Measure an absence query used by the current decision, without committing it."""
        epoch = self.state["epoch"]
        started = _timing.clock()
        outcome = "unknown"
        try:
            result = await operation()
            outcome = "verified" if result is True else "failed" if result is False else "unknown"
            return result
        finally:
            state = self.state
            if state["phase"] == "checking" and state["epoch"] == epoch:
                self._verification = (outcome, _timing.elapsed(started))

    async def disposed(self, permit, *, absent):
        async with self._lock:
            state = self.state
            if (
                self._broken
                or state["phase"] != "checking"
                or not isinstance(permit, Permit)
                or state["permit"] != permit.nonce
                or state["epoch"] != permit.epoch
                or state["ordinal"] != permit.ordinal
            ):
                raise Held("admission_held")
            observation = observe_disposal(absent=absent, pending=self._pending)
            if observation.would_hold:
                self._commit(
                    phase="quarantined",
                    reason="disposal_failed"
                    if observation.outcome == "failed"
                    else "disposal_unknown",
                )
                raise Held("admission_held")
            self._commit(phase="ready", permit=None, reason="disposal_verified")

    async def hold(self, reason):
        if reason not in {
            "operation_uncertain",
            "disposal_unverified",
            "disposal_unknown",
            "allocation_invalid",
            "interrupted",
            "callback_failed",
        }:
            raise ValueError("invalid admission reason")
        async with self._lock:
            self._permit = None
            if not self._broken and self.state["phase"] not in {"closed", "quarantined"}:
                self._commit(phase="quarantined", reason=reason)

    def finish(self):
        """Retire a verified idle slot; quarantine remains visible after cleanup."""
        if not self._broken and self.state["phase"] == "ready":
            self._commit(phase="closed", reason="finished")

    def close(self):
        self._permit = None
        self._broken = True
        self._journal.close()

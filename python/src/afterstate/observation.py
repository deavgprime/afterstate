"""Non-authoritative observations of supplied disposal evidence."""

from dataclasses import dataclass


@dataclass(frozen=True)
class DisposalObservation:
    """A classification of supplied evidence, never an admission permit."""

    outcome: str

    @property
    def would_hold(self):
        return self.outcome != "verified"


def observe_disposal(*, absent, pending=0):
    """Classify evidence without performing cleanup or authorizing successor work.

    Only the exact boolean True establishes absence. Pending operations prevent
    a verified decision even when the observed allocation is absent. Callers own
    evidence collection and must not treat this observation as proof of cleanup.
    """
    if type(pending) is not int or pending < 0:
        raise ValueError("invalid pending operation count")
    outcome = (
        "verified"
        if absent is True and pending == 0
        else "failed"
        if absent is False
        else "unknown"
    )
    return DisposalObservation(outcome)

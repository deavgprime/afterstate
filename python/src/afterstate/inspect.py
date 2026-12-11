"""Owned local Docker evaluations for the supported Inspect version."""

import copy
from dataclasses import dataclass
from typing import Any

from ._client import AuditError

__all__ = ["EvaluationResult", "OwnedDocker", "evaluate_async", "recover"]


@dataclass(frozen=True)
class OwnedDocker:
    """A digest-pinned image for a new, exclusively owned sample container."""

    image: str


@dataclass(frozen=True)
class EvaluationResult:
    """Private original Inspect logs and a separate normalized audit summary."""

    logs: list[Any]
    _summary: dict[str, Any]
    _admission: dict[str, Any] | None = None

    @property
    def admission(self):
        return copy.deepcopy(self._admission)

    @property
    def summary(self):
        return copy.deepcopy(self._summary)

    @property
    def reports(self):
        return tuple(copy.deepcopy(self._summary["entries"]))

    @property
    def usable(self):
        entries = self._summary["entries"]
        return (
            self._summary["status"] == "complete"
            and bool(entries)
            and all(entry["eligible"] for entry in entries)
        )


async def evaluate_async(
    task, *, binary, work_dir, contract, docker, model, max_samples=1, enforce_disposal=False
):
    """Audit one ordinary finite Task using Inspect 0.3.297 and local Docker.

    The original solver is the reset/resume operation. Audit findings never
    replace scores. Results are final only after independent owned cleanup.
    enforce_disposal adds a serial pre-staging gate requiring verified disposal
    before replacement. It does not support same-container warm reuse. Streaming
    and interactive connections are unsupported in this mode.
    Inspect logs and the work directory contain private operational evidence.
    """
    import importlib.metadata

    try:
        version = importlib.metadata.version("inspect-ai")
    except importlib.metadata.PackageNotFoundError:
        raise AuditError("install the haawklabs-afterstate[inspect] optional dependency") from None
    if version != "0.3.297":
        raise AuditError("Inspect 0.3.297 is required")
    from ._inspect import evaluate

    return await evaluate(
        task,
        binary=binary,
        work_dir=work_dir,
        contract=contract,
        docker=docker,
        model=model,
        max_samples=max_samples,
        enforce_disposal=enforce_disposal,
    )


async def recover(work_dir):
    """Recover journal-owned allocations without Inspect or the core executable.

    An active run is refused. Recovery never changes the original audit result.
    """
    from ._runtime import recover as recover_owned

    return await recover_owned(work_dir)

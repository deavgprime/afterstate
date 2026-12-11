"""Optional serial disposal admission for supported local Harbor trials."""

import copy
import importlib.metadata
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class EvaluationResult:
    """Original private trial results and separate normalized lifecycle status."""

    trials: tuple
    _summary: dict
    _admission: dict

    @property
    def summary(self):
        return copy.deepcopy(self._summary)

    @property
    def admission(self):
        return copy.deepcopy(self._admission)

    @property
    def complete(self):
        return self._summary["status"] == "complete" and self._admission["phase"] == "closed"


async def evaluate_async(configs, *, image, work_dir, configure_trial=None):
    """Run copied local TrialConfig objects, requiring verified disposal between them.

    Requires Harbor 0.28.0 and Python 3.12 or later. Only the documented offline,
    digest-pinned Docker subset is accepted. No guest audit eligibility or model
    reward claim follows from disposal success. Hooks and agent imports are
    trusted Python code, not isolated by this wrapper.
    """
    try:
        supported = sys.version_info >= (3, 12) and importlib.metadata.version("harbor") == "0.28.0"
    except importlib.metadata.PackageNotFoundError:
        supported = False
    if not supported:
        raise RuntimeError("Harbor 0.28.0 and Python 3.12 or later are required")
    from ._harbor import evaluate_async as evaluate

    return await evaluate(configs, image=image, work_dir=work_dir, configure_trial=configure_trial)

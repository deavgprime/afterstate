"""Serial owned Harbor trials with verified disposal before the next trial."""

import asyncio
import copy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from harbor.trial.trial import Trial

from ._admission import Gate, Held
from ._harbor_preflight import preflight
from ._harbor_provider import _BINDING
from ._ownership import Ownership
from ._runtime import RuntimeFailure, _bounded_finalizer
from .harbor import EvaluationResult


async def evaluate_async(configs, *, image, work_dir, configure_trial=None):
    """Run local offline trials serially, holding admission after lifecycle errors.

    The work directory must be new. Framework results and logs remain private.
    Caller-provided agent classes and hooks are trusted Python code.
    """

    def check_cancellation():
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError

    check_cancellation()
    planned = preflight(configs, image)
    identifiers = [uuid4() for _ in planned]
    runtime = await Ownership.create(
        work_dir, image=image, trials=[item.hex for item in identifiers]
    )
    gate = None
    results = []
    error = None
    completed = None
    try:
        gate = Gate.create(
            Path(work_dir) / "admission",
            owner=runtime._identity["owner"],
            daemon=runtime._identity["daemon"],
            contract="verified-disposal/v1",
        )
        for ordinal, ((config, steps), expected_id) in enumerate(
            zip(planned, identifiers, strict=True), 1
        ):
            if gate.state["phase"] != "ready":
                break
            permit = await gate.reserve(ordinal)
            binding = SimpleNamespace(runtime=runtime, gate=gate, permit=permit, environment=None)
            config.trials_dir = Path(work_dir) / "trials"
            token = _BINDING.set(binding)
            result = None
            healthy = False
            primary = None
            try:
                trial = await Trial.create(config, trial_id=expected_id)
                if (
                    trial.id != expected_id
                    or trial.agent_environment is not binding.environment
                    or binding.environment.context_id != expected_id
                ):
                    raise RuntimeFailure("harbor_binding_invalid")
                if configure_trial is not None:
                    await configure_trial(trial)
                check_cancellation()
                result = await trial.run()
                results.append(result)
                check_cancellation()
                healthy = (
                    result.id == expected_id
                    and trial.id == expected_id
                    and binding.environment.context_id == expected_id
                    and result.finished_at is not None
                    and not result.recorded_exceptions()
                    and tuple(item.step_name for item in result.step_results or []) == steps
                )
            except BaseException as exc:
                primary = exc
            finally:
                _BINDING.reset(token)
                try:
                    if not healthy:
                        await gate.hold("callback_failed")
                    if binding.environment is not None:
                        await binding.environment.stop(True)
                except BaseException as exc:
                    healthy = False
                    if primary is None and (
                        result is None
                        or isinstance(exc, asyncio.CancelledError)
                        or not isinstance(exc, Exception)
                    ):
                        primary = exc
                    try:
                        await gate.hold("disposal_unknown")
                    except BaseException:
                        pass
            if primary is not None:
                raise primary
            check_cancellation()
            if healthy:
                try:
                    await gate.disposed(permit, absent=binding.environment.disposal)
                except Held:
                    healthy = False
            records = [
                item for item in runtime.state["attempts"] if item["binding"]["ordinal"] == ordinal
            ]
            if records:
                runtime.completed(ordinal, succeeded=healthy and gate.state["phase"] == "ready")
    except BaseException as exc:
        error = exc
        if gate is not None:
            try:
                await gate.hold("interrupted")
            except BaseException:
                pass
    finally:

        async def finalize():
            cleanup = await runtime.finalize()
            if gate is not None and cleanup.status != "complete":
                await gate.hold("disposal_unknown")
            result = runtime.finish()
            if gate is not None:
                gate.finish()
            return result

        try:
            completed = await _bounded_finalizer(finalize)
        except BaseException as exc:
            error = error or exc
            if gate is not None:
                try:
                    await gate.hold("disposal_unknown")
                except BaseException:
                    pass
        admission = copy.deepcopy(gate.state) if gate else {"phase": "quarantined"}
        if gate is not None:
            gate.close()
        runtime.close()
    if error is not None:
        raise error
    # Expose only normalized state, never permits or generation identifiers.
    admission = {
        key: value
        for key, value in admission.items()
        if key in {"phase", "reason", "sequence", "counts"}
    }
    return EvaluationResult(tuple(results), completed, admission)

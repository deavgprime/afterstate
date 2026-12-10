"""Public Inspect composition and exact planned-sample reconciliation."""

import asyncio
import copy
import hashlib
import json
import os
import posixpath
import stat
from dataclasses import dataclass
from pathlib import Path

from inspect_ai import Task, eval_async, task_with
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.solver import chain, solver
from inspect_ai.util import SandboxEnvironmentSpec, sandbox

from ._client import AuditError, Client
from ._journal import decode
from ._runtime import AdmissionFailure, Runtime
from .inspect import EvaluationResult, OwnedDocker


@dataclass
class _Record:
    ordinal: int
    sample_id: int | str
    attempt: object = None
    before: object = None
    after: object = None
    setup_done: bool = False
    solver_started: bool = False
    solver_done: bool = False
    callback: str = "unknown"
    failed: bool = False
    admission_failed: bool = False


def _key(value):
    return type(value), value


def _samples(task, docker, model, max_samples):
    if not isinstance(task, Task) or not isinstance(docker, OwnedDocker):
        raise AuditError("a Task and OwnedDocker configuration are required")
    if (
        not isinstance(model, str)
        or not model
        or type(max_samples) is not int
        or not 1 <= max_samples <= 256
    ):
        raise AuditError("invalid model or sample concurrency")
    if (
        task.sample_source is not None
        or not isinstance(task.dataset, MemoryDataset)
        or task.sandbox is not None
        or task.checkpoint not in (None, False)
        or task.on_checkpoint is not None
        or task.on_resume is not None
        or task.epochs not in (None, 1)
        or task.epochs_reducer is not None
        or task.early_stopping is not None
        or task.sentinel is not None
    ):
        raise AuditError("unsupported task lifecycle configuration")
    count = len(task.dataset)
    if not 1 <= count <= 256:
        raise AuditError("the task requires between 1 and 256 finite samples")
    samples, identifiers = [], set()
    for ordinal in range(1, count + 1):
        original = task.dataset[ordinal - 1]
        if (
            not isinstance(original, Sample)
            or original.sandbox is not None
            or original.checkpoint is not None
        ):
            raise AuditError("unsupported sample lifecycle configuration")
        sample = original.model_copy(deep=True)
        if sample.id is None:
            sample.id = ordinal
        if not (type(sample.id) is int or (type(sample.id) is str and 0 < len(sample.id) <= 256)):
            raise AuditError("invalid sample identifier")
        normalized = str(sample.id)
        if normalized in identifiers:
            raise AuditError("sample identifiers must be unique without normalization ambiguity")
        identifiers.add(normalized)
        for name in sample.files or {}:
            if ":" in name:
                environment, name = name.split(":", 1)
                if environment != "default":
                    raise AuditError("sample files require the default owned environment")
            path = posixpath.normpath("/" + name.lstrip("/"))
            if path == "/afterstate" or path.startswith("/afterstate/"):
                raise AuditError("sample files overlap the reserved audit directory")
        samples.append(sample)
    return samples


def _contract(value):
    fd = None
    try:
        if isinstance(value, (str, Path)):
            fd = os.open(value, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("contract must be a regular file")
            with os.fdopen(fd, "rb") as stream:
                fd = None
                value = decode(stream.read((1 << 20) + 1))
        return copy.deepcopy(value)
    except (OSError, ValueError, TypeError):
        raise AuditError("contract is unavailable or invalid") from None
    finally:
        if fd is not None:
            os.close(fd)


def _digest(contract):
    normalized = {
        "version": contract["version"],
        "operation": contract["operation"],
        "rules": [
            {"probe": rule["probe"], "expectation": rule["expectation"]}
            for rule in sorted(contract["rules"], key=lambda rule: rule["probe"])
        ],
    }
    return hashlib.sha256(json.dumps(normalized, separators=(",", ":")).encode()).hexdigest()


def _document(record, contract, cleanup):
    attempt = record.attempt
    if attempt is None or record.before is None:
        return None
    digest = _digest(contract)
    if attempt.contract_digest != digest:
        raise AuditError("audit evidence binding mismatch")
    document = {
        "version": "afterstate/v1",
        "contract": copy.deepcopy(contract),
        "source": attempt.generation,
        "destination": attempt.generation,
    }
    for sequence, (name, phase) in enumerate(
        (
            ("prepared", "prepared"),
            ("transition", "transitioned"),
            ("observed", "observed"),
            ("cleanup", "cleaned"),
        ),
        1,
    ):
        document[name] = {
            "binding": {
                "session": attempt.session,
                "attempt": attempt.nonce,
                "contract": digest,
                "generation": attempt.generation,
                "sequence": sequence,
                "phase": phase,
            },
            "status": "complete",
            "observations": [],
        }
    document["prepared"]["observations"] = copy.deepcopy(record.before)
    document["transition"]["status"] = "complete" if record.solver_done else "error"
    document["observed"].update(
        status="complete" if record.after is not None else "error",
        observations=copy.deepcopy(record.after) if record.after is not None else [],
    )
    document["cleanup"]["status"] = cleanup
    return document


async def _settle(operation, *, cancel_on_request=False):
    """Join a tracked operation without losing caller cancellation."""
    pending = asyncio.create_task(operation())
    cancellation = None
    while not pending.done():
        try:
            await asyncio.shield(pending)
        except asyncio.CancelledError as error:
            cancellation = cancellation or error
            if cancel_on_request:
                pending.cancel()
        except BaseException:
            break
    error, result = None, None
    try:
        result = pending.result()
    except BaseException as caught:
        error = caught
    return result, cancellation or error


async def evaluate(
    task, *, binary, work_dir, contract, docker, model, max_samples, enforce_disposal=False
):
    if type(enforce_disposal) is not bool or (enforce_disposal and max_samples != 1):
        raise AuditError("disposal admission requires serial evaluation")
    samples = _samples(task, docker, model, max_samples)
    contract = _contract(contract)
    client = await Client.create_async(binary)
    runtime = await Runtime.create(
        work_dir,
        image=docker.image,
        samples=[sample.id for sample in samples],
        contract=contract,
        binary=client.binary,
    )
    contract = runtime.contract
    records = {
        _key(sample.id): _Record(ordinal, sample.id) for ordinal, sample in enumerate(samples, 1)
    }
    controller = None
    if enforce_disposal:
        from ._inspect_gate import Controller

        try:
            controller = Controller(runtime)
        except BaseException:
            runtime.close()
            raise
    failed = False

    def note(code, record=None):
        nonlocal failed
        failed = True
        if record is not None:
            record.failed = True
        try:
            runtime.record_failure(code)
        except Exception:
            # Persistence must not replace an original consumer exception.
            pass

    def current(state, bound=True):
        record = records.get(_key(state.sample_id))
        if record is None or type(state.epoch) is not int or state.epoch != 1:
            note("binding_error")
            raise AuditError("sample identity does not match its planned attempt")
        if bound and (record.attempt is None or state.uuid != record.attempt.sample_uuid):
            note("binding_error", record)
            raise AuditError("sample identity does not match its planned attempt")
        return record

    def callback_status(record, status):
        record.callback = status
        try:
            runtime.record_callback(record.attempt, status)
        except Exception:
            note("callback_error", record)

    async def admit(record, environment):
        try:
            if record.admission_failed:
                raise AdmissionFailure("container_admission_failed")
            await runtime.admit(record.attempt, environment)
        except AdmissionFailure:
            record.admission_failed = True
            note("admission_error", record)
            raise

    original_setup = chain(task.setup) if isinstance(task.setup, (list, tuple)) else task.setup

    @solver
    def setup_wrapper():
        async def setup(state, generate):
            record = current(state, False)
            if record.attempt is not None:
                note("binding_error", record)
                raise AuditError("duplicate sample admission")
            try:
                connection = await sandbox().connection()
                if connection.type != "docker" or not connection.container:
                    raise AuditError("sandbox admission failed")
                if controller:
                    record.attempt = runtime.confirm_sample(
                        controller.records[record.ordinal]["attempt"], state.uuid
                    )
                else:
                    record.attempt = await runtime.bind(
                        record.ordinal,
                        sample_uuid=state.uuid,
                        epoch=state.epoch,
                        container_name=connection.container,
                    )
            except BaseException:
                note("admission_error", record)
                raise
            try:
                returned = await original_setup(state, generate) if original_setup else state
                if current(returned) is not record:
                    raise AuditError("sample identity does not match its planned attempt")
                record.setup_done = True
                return returned
            except BaseException:
                note("setup_error", record)
                raise

        return setup

    @solver
    def solver_wrapper():
        async def solve(state, generate):
            record = current(state)
            if not record.setup_done or record.solver_started:
                note("binding_error", record)
                raise AuditError("invalid sample boundary")
            record.solver_started = True
            environment = sandbox()
            try:
                await runtime.install(record.attempt, environment)
                record.before = await runtime.prepare(record.attempt, environment)
            except asyncio.CancelledError:
                note("cancelled", record)
                raise
            except AdmissionFailure:
                record.admission_failed = True
                note("admission_error", record)
                raise
            except Exception:
                note("observation_error", record)
            await admit(record, environment)
            original_error, returned = None, None
            try:
                returned = await task.solver(state, generate)
                if current(returned) is not record:
                    raise AuditError("sample identity does not match its planned attempt")
                record.solver_done = True
            except BaseException as error:
                original_error = error
                note("step_error", record)
            if record.before is not None:
                try:
                    record.after = await runtime.observe(record.attempt, environment)
                except BaseException as error:
                    note("observation_error", record)
                    if isinstance(error, AdmissionFailure):
                        record.admission_failed = True
                        note("admission_error", record)
                    if (
                        isinstance(error, AdmissionFailure) or not isinstance(error, Exception)
                    ) and original_error is None:
                        original_error = error
            if original_error is not None:
                raise original_error
            return returned

        return solve

    async def cleanup(state):
        record = current(state)
        if record.callback != "unknown":
            note("binding_error", record)
            raise AuditError("duplicate sample cleanup callback")
        await admit(record, sandbox())
        callback_status(record, "entered")
        try:
            if task.cleanup is not None:
                await task.cleanup(state)
        except BaseException:
            callback_status(record, "error")
            note("callback_error", record)
            raise
        else:
            callback_status(record, "complete")

    logs, original_error = [], None

    async def finalize():
        if controller and controller.gate.state["phase"] != "ready":
            note("admission_error")
        cleanup_status = "error"
        try:
            cleanup_status = (await runtime.finalize()).status
        except Exception:
            note("finalization_error")
        matched = {}
        manifest_valid = len(logs) == 1 and logs[0].status == "success"
        logged_samples = (logs[0].samples or []) if len(logs) == 1 else []
        if len(logged_samples) != len(records):
            manifest_valid = False
        for sample in logged_samples:
            key = _key(sample.id)
            record = records.get(key)
            if (
                key in matched
                or record is None
                or record.attempt is None
                or (
                    sample.uuid != record.attempt.sample_uuid
                    or type(sample.epoch) is not int
                    or sample.epoch != 1
                )
            ):
                manifest_valid = False
            else:
                matched[key] = sample
        if not manifest_valid:
            note("missing_attempt")
        entries = []
        for key, record in records.items():
            sample = matched.get(key)
            complete = bool(
                manifest_valid
                and sample is not None
                and sample.error is None
                and sample.limit is None
                and sample.invalidation is None
                and not sample.error_retries
                and record.setup_done
                and record.solver_done
                and record.callback == "complete"
                and not record.failed
                and record.before is not None
                and record.after is not None
            )
            lifecycle = (
                "complete"
                if complete
                else (
                    "error"
                    if record.failed or (sample is not None and sample.error is not None)
                    else "incomplete"
                )
            )
            if not complete:
                note("sample_error", record)
            entries.append(
                {
                    "ordinal": record.ordinal,
                    "lifecycle": lifecycle,
                    "cleanup": cleanup_status,
                    "eligible": False,
                    "report": None,
                }
            )

        async def report(record, entry):
            try:
                document = _document(record, contract, cleanup_status)
                if document is not None:
                    entry["report"] = await client.evaluate_async(document)
            except Exception:
                note("observation_error", record)
                entry["lifecycle"] = "error"

        try:
            async with asyncio.timeout(120):
                semaphore = asyncio.Semaphore(max_samples)

                async def limited(record, entry):
                    async with semaphore:
                        await report(record, entry)

                await asyncio.gather(
                    *(
                        limited(record, entry)
                        for record, entry in zip(records.values(), entries, strict=True)
                    )
                )
        except TimeoutError:
            note("finalization_error")
            for entry in entries:
                entry["lifecycle"] = "error"
        for entry in entries:
            entry["eligible"] = bool(
                not failed
                and entry["lifecycle"] == "complete"
                and cleanup_status == "complete"
                and entry["report"] is not None
                and entry["report"]["exit_code"] == 0
            )
        summary = {
            "status": "error"
            if any(
                entry["lifecycle"] != "complete" or entry["cleanup"] != "complete"
                for entry in entries
            )
            else "complete",
            "entries": entries,
        }
        return summary

    try:
        for sample, record in zip(samples, records.values(), strict=True):
            sample.sandbox = SandboxEnvironmentSpec(
                "afterstate_disposal" if controller else "docker",
                str(runtime.config(record.ordinal)),
            )
        wrapped = task_with(
            copy.copy(task),
            dataset=samples,
            setup=setup_wrapper(),
            solver=solver_wrapper(),
            cleanup=cleanup,
        )
        logs, original_error = await _settle(
            lambda: eval_async(
                wrapped,
                model=model,
                epochs=1,
                retry_on_error=0,
                task_retry_attempts=0,
                checkpoint=False,
                sandbox_cleanup=True,
                sandbox_prebuilt=True,
                max_samples=max_samples,
                max_sandboxes=max_samples,
                max_tasks=1,
                fail_on_error=task.fail_on_error,
                score_on_error=task.score_on_error,
                log_dir=str(Path(work_dir).absolute() / "logs"),
                log_format="json",
                log_samples=True,
                log_header_only=False,
                log_model_api=False,
                log_shared=False,
                log_realtime=False,
                sample_shuffle=False,
                run_samples=True,
                score=True,
                ctl_server=False,
                acp_server=False,
                notification=False,
            ),
            cancel_on_request=True,
        )
        logs = logs or []
        if original_error is not None:
            note(
                "cancelled" if isinstance(original_error, asyncio.CancelledError) else "step_error"
            )
    except BaseException as error:
        original_error = error
        note("cancelled" if isinstance(error, asyncio.CancelledError) else "step_error")
    finally:
        summary, final_error = await _settle(finalize)
        if summary is None:
            summary = {
                "status": "error",
                "entries": [
                    {
                        "ordinal": record.ordinal,
                        "lifecycle": "error",
                        "cleanup": "error",
                        "eligible": False,
                        "report": None,
                    }
                    for record in records.values()
                ],
            }
        if original_error is not None or final_error is not None:
            note(
                "cancelled"
                if isinstance(final_error, asyncio.CancelledError)
                else "finalization_error"
            )
            summary["status"] = "error"
            for entry in summary["entries"]:
                entry.update(lifecycle="error", eligible=False)
        if controller:
            try:
                controller.gate.finish()
            except Exception:
                note("finalization_error")
                summary["status"] = "error"
                for entry in summary["entries"]:
                    entry.update(lifecycle="error", eligible=False)
        try:
            summary = runtime.finish(summary)
        except Exception:
            final_error = final_error or AuditError("audit finalization unavailable")
        admission = controller.summary() if controller else None
        if controller:
            controller.close()
        try:
            runtime.close()
        except Exception:
            final_error = final_error or AuditError("audit finalization unavailable")
    if original_error is not None:
        raise original_error
    if final_error is not None:
        if isinstance(final_error, asyncio.CancelledError):
            raise final_error
        raise AuditError("audit finalization unavailable") from None
    return EvaluationResult(logs, summary, admission)

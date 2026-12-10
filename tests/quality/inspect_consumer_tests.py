"""Task composition, identity reconciliation and primary-error preservation."""

import asyncio
import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from afterstate import AuditError
from afterstate import _inspect as integration
from afterstate._runtime import AdmissionFailure, Attempt
from afterstate.inspect import OwnedDocker, evaluate_async
from inspect_ai import Task
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelName, ModelOutput
from inspect_ai.scorer import Score, Target, scorer
from inspect_ai.solver import TaskState, solver

CONTRACT = {
    "version": "afterstate/v1",
    "operation": "resume",
    "rules": [
        {"probe": "tmp_visible", "expectation": "retain"},
    ],
}
IMAGE = "python@sha256:" + "a" * 64


def report(code=0):
    return {"exit_code": code}


class RuntimeFixture:
    def __init__(self, contract):
        self.contract = copy.deepcopy(contract)
        self.attempts, self.callbacks, self.failures = {}, {}, []
        self.finished, self.closed, self.finalized = None, False, False
        self.install_error = None
        self.finalizer_gate = None
        self.finish_error = None

    def config(self, ordinal):
        return Path("/synthetic") / str(ordinal)

    async def bind(self, ordinal, *, sample_uuid, epoch, container_name):
        attempt = Attempt(
            ordinal,
            ordinal,
            sample_uuid,
            epoch,
            "a" * 32,
            str(ordinal) * 32,
            str(ordinal) * 64,
            "c" * 32,
            integration._digest(self.contract),
        )
        self.attempts[ordinal] = attempt
        return attempt

    async def install(self, attempt, environment):
        if self.install_error:
            raise self.install_error

    async def admit(self, attempt, environment):
        pass

    async def prepare(self, attempt, environment):
        return [{"probe": "tmp_visible", "state": "matching"}]

    async def observe(self, attempt, environment):
        return [{"probe": "tmp_visible", "state": "matching"}]

    def record_callback(self, attempt, status):
        self.callbacks[attempt.ordinal] = status

    def record_failure(self, code):
        self.failures.append(code)

    async def finalize(self):
        if self.finalizer_gate is not None:
            await self.finalizer_gate.wait()
        self.finalized = True
        return SimpleNamespace(status="complete")

    def finish(self, result):
        if self.finish_error:
            raise self.finish_error
        self.finished = copy.deepcopy(result)
        return copy.deepcopy(result)

    def close(self):
        self.closed = True


class ConsumerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runtime = RuntimeFixture(CONTRACT)
        self.client = SimpleNamespace(
            binary=Path("/synthetic/afterstate"), evaluate_async=AsyncMock(return_value=report())
        )
        self.environment = SimpleNamespace(
            connection=AsyncMock(return_value=SimpleNamespace(type="docker", container="synthetic"))
        )
        self.callbacks, self.logged, self.original_errors = [], [], []
        self.log_mutation = lambda values: values
        self.setup_error = self.solver_error = self.cleanup_error = None
        self.early_complete = False
        self.final_limit = None
        self.calls = None

    def task(self, samples=None):
        @solver
        def setup():
            async def apply(state, generate):
                self.callbacks.append(("setup", state.sample_id))
                if self.setup_error:
                    raise self.setup_error
                state.metadata["ordinary"] = {"value": 19}
                state.completed = self.early_complete
                return state

            return apply

        @solver
        def solve():
            async def apply(state, generate):
                self.callbacks.append(("solver", state.sample_id))
                if self.solver_error:
                    raise self.solver_error
                state.output = ModelOutput.from_content("mockllm/model", "answer")
                return state

            return apply

        @scorer(metrics=[])
        def score():
            async def apply(state, target):
                self.callbacks.append(("score", state.sample_id))
                return Score(value=7, metadata={"preserved": True})

            return apply

        async def cleanup(state):
            self.callbacks.append(("cleanup", state.sample_id))
            if self.cleanup_error:
                raise self.cleanup_error

        return Task(
            dataset=samples or [Sample(id=1, input="input", metadata={"source": 3})],
            setup=setup(),
            solver=solve(),
            scorer=score(),
            cleanup=cleanup,
        )

    async def engine(self, task, **options):
        self.calls = options

        async def run(sample):
            state = TaskState(
                model=ModelName("mockllm/model"),
                sample_id=sample.id,
                epoch=1,
                input=sample.input,
                messages=[],
                target=Target(sample.target),
                metadata=copy.deepcopy(sample.metadata),
                sample_uuid="sample-" + str(sample.id),
            )
            error, scores = None, {}
            try:
                state = await task.setup(state, None)
                if not state.completed:
                    state = await task.solver(state, None)
                for scorer_fn in task.scorer:
                    scores["ordinary"] = await scorer_fn(state, state.target)
            except Exception as caught:
                self.original_errors.append(caught)
                error = caught
            finally:
                try:
                    await task.cleanup(state)
                except Exception as caught:
                    self.original_errors.append(caught)
            return SimpleNamespace(
                id=state.sample_id,
                epoch=state.epoch,
                uuid=state.uuid,
                error=error,
                limit=self.final_limit,
                invalidation=None,
                error_retries=None,
                scores=scores,
                output=state.output,
                metadata=state.metadata,
            )

        values = await asyncio.gather(*(run(sample) for sample in task.dataset))
        self.logged = self.log_mutation(values)
        return [SimpleNamespace(status="success", samples=self.logged)]

    async def evaluate(self, task=None, engine=None):
        with (
            patch.object(integration.Runtime, "create", AsyncMock(return_value=self.runtime)),
            patch.object(integration.Client, "create_async", AsyncMock(return_value=self.client)),
            patch.object(integration, "sandbox", return_value=self.environment),
            patch.object(integration, "eval_async", side_effect=engine or self.engine),
        ):
            return await evaluate_async(
                task or self.task(),
                binary="/synthetic/afterstate",
                work_dir="/synthetic/run",
                contract=CONTRACT,
                docker=OwnedDocker(IMAGE),
                model="mockllm/model",
                max_samples=2,
            )

    async def test_scores_metadata_task_and_concurrent_sample_identity_preserved(self):
        task = self.task([Sample(id=1, input="one"), Sample(id=2, input="two")])
        fields = {
            key: getattr(task, key) for key in ("setup", "solver", "cleanup", "dataset", "sandbox")
        }
        samples = [sample.model_dump() for sample in task.dataset]
        result = await self.evaluate(task)
        self.assertTrue(result.usable)
        self.assertEqual(len(result.reports), 2)
        self.assertTrue(all(getattr(task, key) is value for key, value in fields.items()))
        self.assertEqual([sample.model_dump() for sample in task.dataset], samples)
        for sample in result.logs[0].samples:
            self.assertEqual(
                sample.scores["ordinary"], Score(value=7, metadata={"preserved": True})
            )
            self.assertEqual(sample.output.completion, "answer")
            self.assertEqual(sample.metadata["ordinary"], {"value": 19})
        self.assertTrue(self.runtime.finalized and self.runtime.closed)
        self.assertEqual(self.calls["retry_on_error"], 0)
        self.assertEqual(self.calls["epochs"], 1)
        self.assertTrue(self.calls["log_samples"])
        self.assertFalse(self.calls["checkpoint"])
        summary = result.summary
        summary["entries"][0]["eligible"] = False
        self.assertTrue(result.usable)

    async def test_audit_failures_preserve_ordinary_scores(self):
        for outcome in (1, 3):
            with self.subTest(outcome=outcome):
                self.client.evaluate_async.return_value = report(outcome)
                result = await self.evaluate()
                self.assertFalse(result.usable)
                self.assertEqual(result.logs[0].samples[0].scores["ordinary"].value, 7)
        self.runtime.install_error = RuntimeError("private diagnostic")
        result = await self.evaluate()
        self.assertFalse(result.usable)
        self.assertIsNone(result.reports[0]["report"])
        self.assertEqual(result.logs[0].samples[0].scores["ordinary"].value, 7)

    async def test_consumer_error_policy_is_preserved(self):
        for policy in (None, False, True, 0.5, 2):
            with self.subTest(policy=policy):
                task = self.task()
                task.fail_on_error = policy
                task.score_on_error = policy if policy in (None, False, True) else False
                await self.evaluate(task)
                self.assertEqual(self.calls["fail_on_error"], policy)
                self.assertEqual(self.calls["score_on_error"], task.score_on_error)

    def test_nonregular_contract_files_are_rejected_without_blocking(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fifo = root / "fifo"
            os.mkfifo(fifo, 0o600)
            target = root / "contract.json"
            target.write_text("{}")
            link = root / "link"
            link.symlink_to(target)
            probe = """
import sys, signal
from afterstate import AuditError
from afterstate._inspect import _contract
signal.alarm(2)
try:
    _contract(sys.argv[1])
except AuditError:
    pass
else:
    raise AssertionError('nonregular input accepted')
signal.alarm(0)
"""
            for path in (fifo, link, root):
                with self.subTest(kind=path.name):
                    result = subprocess.run(
                        [sys.executable, "-c", probe, str(path)],
                        capture_output=True,
                        timeout=60,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0)

    async def test_failed_admission_skips_consumer_callbacks(self):
        self.runtime.bind = AsyncMock(side_effect=RuntimeError("container_admission_failed"))
        result = await self.evaluate()
        self.assertFalse(result.usable)
        self.assertEqual(self.callbacks, [])
        self.assertTrue(self.runtime.finalized and self.runtime.closed)

    async def test_lost_admission_stops_later_consumer_callbacks(self):
        failure = AdmissionFailure("container_admission_failed")
        for phase in ("install", "prepare", "observe", "admit"):
            with self.subTest(phase=phase):
                self.callbacks = []
                with patch.object(self.runtime, phase, AsyncMock(side_effect=failure)):
                    result = await self.evaluate()
                self.assertFalse(result.usable)
                self.assertNotIn(("cleanup", 1), self.callbacks)
                if phase != "observe":
                    self.assertNotIn(("solver", 1), self.callbacks)
                self.assertIn(failure, self.original_errors)

    async def test_plain_observation_failure_preserves_callbacks_and_scores(self):
        self.runtime.observe = AsyncMock(side_effect=RuntimeError("guest_observation_invalid"))
        result = await self.evaluate()
        self.assertFalse(result.usable)
        self.assertEqual(
            self.callbacks, [("setup", 1), ("solver", 1), ("score", 1), ("cleanup", 1)]
        )
        self.assertEqual(result.logs[0].samples[0].scores["ordinary"].value, 7)

    async def test_changed_returned_state_and_duplicate_callback_never_pass(self):
        task = self.task()

        async def replace_state(state, generate):
            return TaskState(
                model=ModelName("mockllm/model"),
                sample_id=state.sample_id,
                epoch=1,
                input=state.input,
                messages=[],
                sample_uuid="substituted-state",
            )

        task.solver = replace_state
        self.assertFalse((await self.evaluate(task)).usable)
        self.assertTrue(any(isinstance(error, AuditError) for error in self.original_errors))

        async def duplicate_cleanup(task, **options):
            logs = await self.engine(task, **options)
            sample = logs[0].samples[0]
            state = TaskState(
                model=ModelName("mockllm/model"),
                sample_id=sample.id,
                epoch=sample.epoch,
                input="input",
                messages=[],
                sample_uuid=sample.uuid,
            )
            with self.assertRaises(AuditError):
                await task.cleanup(state)
            return logs

        self.callbacks = []
        self.assertFalse((await self.evaluate(engine=duplicate_cleanup)).usable)
        self.assertEqual(self.callbacks.count(("cleanup", 1)), 1)

    async def test_manifest_missing_duplicate_uuid_and_limits_never_pass(self):
        for mutate in (
            lambda values: [],
            lambda values: values + values,
            lambda values: [SimpleNamespace(**(vars(values[0]) | {"uuid": "other"}))],
        ):
            self.log_mutation = mutate
            result = await self.evaluate()
            self.assertFalse(result.usable)
        self.log_mutation = lambda values: values
        self.final_limit = SimpleNamespace(type="operator")
        self.assertFalse((await self.evaluate()).usable)
        self.final_limit = None
        self.early_complete = True
        self.assertFalse((await self.evaluate()).usable)

    async def test_consumer_exceptions_and_cleanup_warning_are_preserved(self):
        for field in ("setup_error", "solver_error", "cleanup_error"):
            primary = ValueError("consumer private failure")
            setattr(self, field, primary)
            result = await self.evaluate()
            self.assertFalse(result.usable)
            self.assertIn(primary, self.original_errors)
            self.assertIs(self.original_errors[-1], primary)
            setattr(self, field, None)

    async def test_primary_outer_exception_survives_persistence_error(self):
        primary = LookupError("original evaluation failure")
        self.runtime.finish_error = OSError("private persistence error")

        async def fail(*args, **kwargs):
            raise primary

        with self.assertRaises(LookupError) as caught:
            await self.evaluate(engine=fail)
        self.assertIs(caught.exception, primary)
        self.assertTrue(self.runtime.finalized and self.runtime.closed)

    async def test_repeated_cancellation_joins_finalizer_and_never_commits_success(self):
        self.runtime.finalizer_gate = asyncio.Event()
        task = asyncio.create_task(self.evaluate())
        while not self.logged:
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        self.assertFalse(task.done())
        self.runtime.finalizer_gate.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.runtime.finalized and self.runtime.closed)
        self.assertEqual(self.runtime.finished["status"], "error")
        self.assertFalse(any(entry["eligible"] for entry in self.runtime.finished["entries"]))

    async def test_inspect_cannot_swallow_caller_cancellation(self):
        entered = asyncio.Event()
        joined = asyncio.Event()

        async def consumes_cancellation(task, **options):
            logs = await self.engine(task, **options)
            entered.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                joined.set()
                return logs

        pending = asyncio.create_task(self.evaluate(engine=consumes_cancellation))
        await entered.wait()
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertTrue(joined.is_set())
        self.assertTrue(self.runtime.finalized and self.runtime.closed)
        self.assertEqual(self.runtime.finished["status"], "error")
        self.assertFalse(any(entry["eligible"] for entry in self.runtime.finished["entries"]))

    async def test_options_rejected_before_client_or_resource_creation(self):
        invalid = [
            self.task([Sample(id=1, input="one"), Sample(id="1", input="two")]),
            self.task([Sample(input="one", files={"/tmp/../afterstate/bin": "content"})]),
        ]
        for name in (
            "default:/afterstate/bin",
            "default:afterstate/bin",
            "default:/tmp/../afterstate/bin",
            "other:/tmp/ordinary",
        ):
            invalid.append(self.task([Sample(input="one", files={name: "content"})]))
        for field, value in (
            ("checkpoint", True),
            ("epochs", 2),
            ("sandbox", "docker"),
            ("on_resume", lambda: None),
        ):
            task = self.task()
            setattr(task, field, value)
            invalid.append(task)
        with patch.object(integration.Client, "create_async", AsyncMock()) as create:
            for task in invalid:
                with self.assertRaises(AuditError):
                    await evaluate_async(
                        task,
                        binary="/synthetic",
                        work_dir="/synthetic",
                        contract=CONTRACT,
                        docker=OwnedDocker(IMAGE),
                        model="mockllm/model",
                    )
            create.assert_not_called()

    def test_receipts_are_bound_to_independent_attempt(self):
        attempt = Attempt(
            1, 1, "sample", 1, "a" * 32, "b" * 32, "c" * 64, "d" * 32, integration._digest(CONTRACT)
        )
        record = integration._Record(1, 1, attempt=attempt, before=[], after=[], solver_done=True)
        document = integration._document(record, CONTRACT, "complete")
        self.assertEqual(document["observed"]["binding"]["attempt"], attempt.nonce)
        changed = copy.deepcopy(CONTRACT)
        changed["rules"][0]["expectation"] = "remove"
        with self.assertRaises(AuditError):
            integration._document(record, changed, "complete")


if __name__ == "__main__":
    unittest.main()

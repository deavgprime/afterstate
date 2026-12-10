"""Serial Harbor admission preserves results and fences lifecycle failures."""

import asyncio
import json
import logging
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from afterstate import _harbor as wrapper
from afterstate import _harbor_provider as provider
from afterstate import _ownership, _runtime
from afterstate._harbor_provider import _BINDING, OwnedEnvironment
from afterstate._journal import Journal, JournalError
from afterstate._runtime import RuntimeFailure
from harbor.models.task.config import EnvironmentConfig, NetworkPolicy
from harbor.models.trial.paths import TrialPaths
from harbor.trial.trial import Trial as NativeTrial

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python" / "tests"))
from test_runtime import IMAGE, FakeDocker


async def control(mode):
    with tempfile.TemporaryDirectory() as temp, ExitStack() as patches:
        root = Path(temp)
        envdir = root / "environment"
        envdir.mkdir()
        fake = FakeDocker()
        fake.delay_remove = 0.05 if mode == "internal_cancel" else 0
        created = []
        observed = []
        primary = ValueError("original callback exception")

        async def command(snapshot, *args, **kwargs):
            if args[:2] == ("container", "create"):
                b = _BINDING.get()
                identifier = f"{b.permit.ordinal:x}" * 64
                fake.allocate(b.runtime, b.permit.ordinal, identifier)
                return identifier.encode()
            if args[:2] == ("container", "start"):
                return b""
            return await fake.command(snapshot, *args, **kwargs)

        for module in (_ownership, _runtime):
            patches.enter_context(
                patch.object(
                    module, "_snapshot", return_value={"fixture": "docker", "executable": "fake"}
                )
            )
            patches.enter_context(
                patch.object(module, "_daemon", new=AsyncMock(return_value="daemon"))
            )
        patches.enter_context(patch.object(_runtime, "_command", side_effect=command))
        patches.enter_context(patch.object(provider, "_command", side_effect=command))
        if mode == "commit_error":
            original_update = Journal.update

            def failed_update(journal, state):
                if (
                    journal.identity.get("kind") == "afterstate/ownership/v1"
                    and state.get("result") is not None
                ):
                    raise JournalError("injected_result_write")
                return original_update(journal, state)

            patches.enter_context(patch.object(Journal, "update", new=failed_update))
        plans = [
            (
                SimpleNamespace(environment=SimpleNamespace(delete=True), trial_name="fixture"),
                ("step",) if mode == "step_error" else (),
            )
            for _ in range(1 if mode in {"final_cleanup_error", "commit_error"} else 2)
        ]
        patches.enter_context(patch.object(wrapper, "preflight", return_value=plans))

        class FakeTrial:
            @classmethod
            async def create(cls, config, *, trial_id):
                return cls(config, trial_id)

            def __init__(self, config, trial_id):
                self.id = trial_id
                self.config = config
                created.append(self)
                self.agent_environment = OwnedEnvironment(
                    environment_dir=envdir,
                    environment_name="fixture",
                    session_id="fixture",
                    trial_paths=TrialPaths(root / "trial"),
                    task_env_config=EnvironmentConfig(
                        docker_image=IMAGE, network_mode="no-network"
                    ),
                    network_policy=NetworkPolicy(network_mode="no-network"),
                )
                self.agent_environment.context_id = trial_id
                self._is_agent_environment_stopped = False
                self.logger = logging.getLogger("fixture")
                self.result = SimpleNamespace(
                    id=trial_id,
                    finished_at=datetime.now(),
                    step_results=[],
                    verifier_result=SimpleNamespace(rewards={"reward": 7}),
                    recorded_exceptions=lambda: [],
                )

            def _record_exception(self, exc):
                observed.append(exc)

            async def run(self):
                await self.agent_environment.start()
                if mode == "original_exception":

                    async def broken_stop(*a, **kw):
                        raise RuntimeFailure("secondary disposal error")

                    self.agent_environment.stop = broken_stop
                    raise primary
                if mode == "step_error":
                    self.result.step_results = [
                        SimpleNamespace(step_name="step", exception_info="failure")
                    ]
                    self.result.recorded_exceptions = lambda: ["failure"]
                if mode == "wrong_result":
                    self.result.id = uuid4()
                # Execute the pinned Harbor method, including its cancellation handler.
                await NativeTrial._stop_agent_environment(self)
                if mode == "final_cleanup_error":
                    fake.fail_discovery = True
                if mode == "late_cancel":

                    async def cancelled_stop(*a, **kw):
                        raise asyncio.CancelledError("late stop cancellation")

                    self.agent_environment.stop = cancelled_stop
                return self.result

        patches.enter_context(patch.object(wrapper, "Trial", FakeTrial))
        task = asyncio.create_task(
            wrapper.evaluate_async([None, None], image=IMAGE, work_dir=root / "run")
        )
        if mode == "internal_cancel":
            await fake.removal_started.wait()
            task.cancel()
        try:
            result = await task
        except JournalError:
            assert mode == "commit_error"
            phase = json.loads((root / "run/admission/journal.json").read_text())["state"]["phase"]
            assert phase == "quarantined", phase
            return
        except asyncio.CancelledError:
            assert mode in {"internal_cancel", "late_cancel"}
            assert len(created) == 1 and not fake.values
            return
        except ValueError as exc:
            assert mode == "original_exception" and exc is primary
            assert len(created) == 1 and not fake.values
            return
        finally:
            fake.fail_discovery = False
        if mode == "internal_cancel":
            raise AssertionError(f"cancel swallowed: {len(created)} trials")
        if mode == "baseline":
            assert result.complete and len(created) == 2
            assert all(a is b.result for a, b in zip(result.trials, created, strict=True))
        else:
            assert not result.complete and len(created) == 1
            assert result.trials[0] is created[0].result
            assert result.admission["phase"] == "quarantined"
            assert result.trials[0].verifier_result.rewards == {"reward": 7}
        assert not fake.values


class WrapperTests(unittest.IsolatedAsyncioTestCase):
    async def test_lifecycle_controls(self):
        for mode in [
            "baseline",
            "internal_cancel",
            "original_exception",
            "step_error",
            "wrong_result",
            "final_cleanup_error",
            "late_cancel",
            "commit_error",
        ]:
            with self.subTest(mode=mode):
                await control(mode)


if __name__ == "__main__":
    unittest.main()

"""Provider lifecycle controls against a deterministic owned Docker transport."""

import asyncio

# Share the deterministic engine fixture, never a framework or host allocation.
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from afterstate import _ownership, _runtime
from afterstate._admission import Gate, Held
from afterstate._harbor_provider import _BINDING, OwnedEnvironment
from afterstate._ownership import Ownership
from afterstate._runtime import RuntimeFailure
from harbor.models.task.config import EnvironmentConfig, NetworkPolicy
from harbor.models.trial.paths import TrialPaths

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python/tests"))
from test_runtime import IMAGE, FakeDocker  # noqa: E402


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.docker = FakeDocker()
        self.delay = 0
        self.create_entered = asyncio.Event()
        self.unknown = False
        self.patches = []
        for module in (_runtime, _ownership):
            self.patches += [
                patch.object(
                    module, "_snapshot", return_value={"fixture": "docker", "executable": "docker"}
                ),
                patch.object(module, "_daemon", new=AsyncMock(return_value="daemon")),
            ]
        self.patches.append(patch.object(_runtime, "_command", side_effect=self.command))
        self.patches.append(patch("afterstate._harbor_provider._command", side_effect=self.command))
        for item in self.patches:
            item.start()
        self.trial_id = uuid.uuid4()
        self.runtime = await Ownership.create(
            self.root / "run", image=IMAGE, trials=[self.trial_id.hex]
        )
        self.gate = Gate.create(
            self.root / "run/admission",
            owner=self.runtime._identity["owner"],
            daemon="daemon",
            contract="disposal",
        )
        self.binding = SimpleNamespace(
            runtime=self.runtime,
            gate=self.gate,
            permit=await self.gate.reserve(1),
            environment=None,
        )
        self.token = _BINDING.set(self.binding)
        (self.root / "environment").mkdir()
        self.environment = self.make_environment()
        self.environment.context_id = self.trial_id

    def make_environment(self, **changes):
        config = dict(docker_image=IMAGE, network_mode="no-network")
        config.update(changes)
        return OwnedEnvironment(
            environment_dir=self.root / "environment",
            environment_name="fixture",
            session_id="fixture",
            trial_paths=TrialPaths(self.root / "trial"),
            task_env_config=EnvironmentConfig(**config),
            network_policy=NetworkPolicy(network_mode="no-network"),
        )

    async def command(self, snapshot, *args, **kwargs):
        if args[:2] == ("container", "create"):
            self.create_entered.set()
            await asyncio.sleep(self.delay)
            self.docker.allocate(self.runtime)
            if self.unknown:
                raise RuntimeFailure("docker_operation_failed")
            return ("a" * 64).encode()
        if args[:2] == ("container", "start"):
            return b""
        return await self.docker.command(snapshot, *args, **kwargs)

    async def asyncTearDown(self):
        _BINDING.reset(self.token)
        await self.runtime.finalize()
        self.gate.close()
        self.runtime.close()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    async def test_failed_directory_setup_does_not_admit(self):
        from harbor.environments.base import ExecResult

        with patch.object(
            self.environment, "ensure_dirs", new=AsyncMock(return_value=ExecResult(return_code=1))
        ):
            with self.assertRaises(RuntimeFailure):
                await self.environment.start(False)
        self.assertEqual(self.gate.state["phase"], "quarantined")

    async def test_ignore_resource_policy_is_rejected(self):
        self.binding.environment = None
        with self.assertRaises(RuntimeFailure):
            OwnedEnvironment(
                environment_dir=self.root / "environment",
                environment_name="fixture",
                session_id="fixture",
                trial_paths=TrialPaths(self.root / "trial"),
                task_env_config=EnvironmentConfig(docker_image=IMAGE, network_mode="no-network"),
                network_policy=NetworkPolicy(network_mode="no-network"),
                cpu_enforcement_policy="ignore",
            )
        self.assertFalse(self.create_entered.is_set())

    async def test_exclusion_download_applies_uncompressed_limit(self):
        await self.environment.start(False)
        with patch(
            "afterstate._harbor_provider.capture",
            new=AsyncMock(return_value=(0, b"x" * ((16 << 20) + 1), b"")),
        ):
            with self.assertRaises(RuntimeFailure):
                await self.environment.download_dir_with_exclusions(
                    source_dir="/tmp", target_dir=self.root / "output", exclude=[]
                )
        self.assertEqual(self.gate.state["phase"], "quarantined")

    async def test_stop_revokes_old_handle_and_is_idempotent(self):
        await self.environment.start(False)
        await self.environment.stop(True)
        await self.environment.stop(True)
        self.assertEqual(self.gate.state["phase"], "checking")
        with patch("afterstate._harbor_provider.capture") as command:
            with self.assertRaises(Held):
                await self.environment.exec("must not execute")
            command.assert_not_called()
        await self.gate.disposed(self.binding.permit, absent=self.environment.disposal)
        self.assertEqual(self.gate.state["phase"], "ready")
        self.assertEqual(self.docker.removed, ["a" * 64])

    async def test_confirmed_survivor_is_failed_not_unknown(self):
        await self.environment.start(False)
        with patch("afterstate._harbor_provider._command", new=AsyncMock(return_value=b"")):
            with self.assertRaises(Held):
                await self.environment.stop(True)
        state = self.gate.state
        self.assertEqual(state["reason"], "disposal_failed")
        self.assertEqual(state["counts"], {"verified": 0, "failed": 1, "unknown": 0})
        for kind in ("boundary_decision", "verification"):
            self.assertEqual(state["timings"][kind]["failed"]["count"], 1)
        with self.assertRaises(Held):
            await self.gate.reserve(2)

    async def test_failed_absence_query_remains_unknown(self):
        await self.environment.start(False)
        with patch.object(
            self.runtime, "_survivors", new=AsyncMock(side_effect=RuntimeFailure("query_failed"))
        ):
            with self.assertRaises(RuntimeFailure):
                await self.environment.stop(True)
        state = self.gate.state
        self.assertEqual(state["reason"], "disposal_unknown")
        self.assertEqual(state["counts"], {"verified": 0, "failed": 0, "unknown": 1})

    async def test_cancelled_start_joins_late_creation_before_return(self):
        self.delay = 0.05
        task = asyncio.create_task(self.environment.start(False))
        await self.create_entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.environment._start_task.done())
        self.assertEqual(self.gate.state["phase"], "quarantined")
        self.assertEqual(self.runtime.state["intents"], ["bound"])
        await self.environment.stop(True)
        self.assertFalse(self.docker.values)

    async def test_unknown_creation_stays_unknown_after_removal(self):
        self.unknown = True
        with self.assertRaises(RuntimeFailure):
            await self.environment.start(False)
        self.assertTrue(self.runtime.uncertain)
        self.assertEqual(self.gate.state["phase"], "quarantined")
        self.assertEqual((await self.runtime.finalize()).status, "error")
        self.assertFalse(self.docker.values)

    async def test_wrong_context_prevents_creation(self):
        self.environment.context_id = uuid.uuid4()
        with self.assertRaises(RuntimeFailure):
            await self.environment.start(False)
        self.assertFalse(self.create_entered.is_set())
        self.assertFalse(self.docker.values)

    async def test_configuration_rejected_without_allocation(self):
        for changes in ({"memory_mb": 512}, {"docker_image": "untrusted"}, {"storage_mb": 1}):
            self.binding.environment = None
            with self.subTest(changes=changes), self.assertRaises(RuntimeFailure):
                self.make_environment(**changes)
        self.assertFalse(self.create_entered.is_set())

    async def test_exec_preserves_output_and_context(self):
        await self.environment.start(False)
        self.environment.default_user = "1000"
        self.environment._persistent_env = {"A": "persistent"}
        with patch(
            "afterstate._harbor_provider.capture", new=AsyncMock(return_value=(7, b"out", b"err"))
        ) as command:
            with self.environment.scoped_exec_env({"A": "scoped"}):
                result = await self.environment.exec("exit 7", cwd="/tmp", env={"A": "call"})
        self.assertEqual((result.return_code, result.stdout, result.stderr), (7, "out", "err"))
        args = command.call_args.args[0]
        self.assertIn("1000", args)
        self.assertIn("A=scoped", args)
        self.assertIn("/tmp", args)
        self.assertEqual(args[-4:], ["a" * 64, "sh", "-lc", "exit 7"])


if __name__ == "__main__":
    unittest.main()

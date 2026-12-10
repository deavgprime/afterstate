"""Ownership-only recovery cannot manufacture audit eligibility or lost allocations."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from afterstate import _ownership, _runtime
from afterstate._ownership import Ownership, validate
from afterstate._runtime import RuntimeFailure, _recovery_runtime, recover
from afterstate.recovery import verify
from test_runtime import IMAGE, FakeDocker


class OwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "run"
        self.docker = FakeDocker()
        self.patches = [
            patch.object(module, name, **options)
            for module, name, options in [
                (_ownership, "_snapshot", {"return_value": {"fixture": "docker"}}),
                (_runtime, "_snapshot", {"return_value": {"fixture": "docker"}}),
                (_ownership, "_daemon", {"new": AsyncMock(return_value="daemon")}),
                (_runtime, "_daemon", {"new": AsyncMock(return_value="daemon")}),
                (_runtime, "_command", {"side_effect": self.docker.command}),
            ]
        ]
        for item in self.patches:
            item.start()
        self.runtime = await Ownership.create(self.path, image=IMAGE, trials=["1" * 32])

    async def asyncTearDown(self):
        self.runtime.close()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    async def bind(self):
        self.runtime.intent(1, "creating")
        self.docker.allocate(self.runtime)
        await self.runtime.bind(1, "a" * 64)

    async def test_finish_requires_final_cleanup(self):
        self.runtime.intent(1, "creating")
        self.runtime.intent(1, "unknown")
        with self.assertRaises(RuntimeFailure):
            self.runtime.finish()
        await self.runtime.finalize()
        self.runtime.finish()
        self.runtime.close()
        for _ in range(2):
            self.assertEqual((await recover(self.path)).status, "error")

    async def test_result_ordinals_require_exact_integer_type(self):
        from types import SimpleNamespace

        await self.runtime.finalize()
        self.runtime.finish()
        for ordinal in (True, 1.0):
            changed = SimpleNamespace(
                identity=self.runtime._journal.identity, state=self.runtime.state
            )
            changed.state["result"]["entries"][0]["ordinal"] = ordinal
            with self.assertRaises(RuntimeFailure):
                validate(changed)

    async def test_finalization_prevents_new_allocation(self):
        await self.runtime.finalize()
        with self.assertRaises(RuntimeFailure):
            self.runtime.intent(1, "creating")
        self.assertEqual(self.runtime.finish()["status"], "error")

    async def test_normal_disposal_and_repeated_recovery(self):
        await self.bind()
        self.runtime.completed(1, succeeded=True)
        self.docker.values.clear()
        self.assertEqual((await self.runtime.finalize()).status, "complete")
        result = self.runtime.finish()
        self.assertEqual(result["status"], "complete")
        self.assertNotIn("eligible", str(result))
        validate(self.runtime._journal)
        self.runtime.close()
        for _ in range(2):
            self.assertEqual((await recover(self.path)).status, "complete")
            self.assertEqual((await verify(self.path))["decision"], "verified")

    async def test_lost_create_response_never_claims_absence(self):
        self.runtime.intent(1, "creating")
        self.runtime.intent(1, "unknown")
        self.assertEqual((await self.runtime.finalize()).status, "error")
        self.runtime.finish()
        self.runtime.close()
        self.assertEqual((await verify(self.path))["decision"], "unknown")
        self.assertEqual((await recover(self.path)).status, "error")

    async def test_crash_during_create_is_also_uncertain(self):
        self.runtime.intent(1, "creating")
        self.runtime.close()
        self.assertEqual((await verify(self.path))["decision"], "unknown")

    async def test_retained_container_is_not_repaired_into_original_success(self):
        await self.bind()
        self.runtime.completed(1, succeeded=True)
        self.assertEqual((await self.runtime.finalize()).status, "error")
        self.assertFalse(self.docker.values)
        self.assertEqual(self.runtime.finish()["status"], "error")
        validate(self.runtime._journal)

    async def test_binding_and_completion_are_single_use(self):
        await self.bind()
        with self.assertRaises(RuntimeFailure):
            await self.runtime.bind(1, "a" * 64)
        self.runtime.completed(1, succeeded=False)
        with self.assertRaises(RuntimeFailure):
            self.runtime.completed(1, succeeded=True)

    async def test_mixed_journals_and_substituted_records_are_rejected(self):
        await self.bind()
        identity = self.runtime._journal.identity
        state = self.runtime.state
        for change in ("kind", "contract", "uuid", "container", "intent", "result"):
            with self.subTest(change=change):
                from types import SimpleNamespace

                changed = SimpleNamespace(
                    identity=copy.deepcopy(identity), state=copy.deepcopy(state)
                )
                if change == "kind":
                    del changed.identity["kind"]
                elif change == "contract":
                    changed.identity["contract"] = {}
                elif change == "uuid":
                    changed.state["attempts"][0]["binding"]["trial_id"] = "2" * 32
                elif change == "container":
                    changed.state["attempts"][0]["binding"]["container"] = "not-an-id"
                elif change == "intent":
                    changed.state["intents"] = ["planned"]
                else:
                    changed.state["result"] = {"eligible": True}
                with self.assertRaises(RuntimeFailure):
                    _recovery_runtime(changed)


if __name__ == "__main__":
    unittest.main()

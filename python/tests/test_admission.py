"""Adversarial local admission controls, independent of optional frameworks."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from afterstate._admission import Gate, Held, Permit
from afterstate._journal import Journal, JournalError


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "gate"
        self.gate = Gate.create(self.path, owner="a" * 32, daemon="synthetic", contract="b" * 64)

    async def asyncTearDown(self):
        self.gate.close()
        self.directory.cleanup()

    async def active(self):
        permit = await self.gate.reserve(1)
        await self.gate.activate(permit, "c" * 64)
        return permit

    async def test_lifecycle_and_single_use(self):
        permit = await self.active()

        async def work():
            return 7

        self.assertEqual(await self.gate.call(permit, work), 7)
        with self.assertRaises(Held):
            await self.gate.activate(permit, "c" * 64)
        await self.gate.begin_disposal(permit)
        await self.gate.disposed(permit, absent=True)
        with self.assertRaises(Held):
            await self.gate.disposed(permit, absent=True)
        successor = await self.gate.reserve(2)
        await self.gate.activate(successor, "d" * 64)
        with self.assertRaises(Held):
            await self.gate.call(permit, work)
        self.assertEqual(await self.gate.call(successor, work), 7)

    async def test_concurrent_claimants(self):
        results = await asyncio.gather(
            self.gate.reserve(1), self.gate.reserve(1), return_exceptions=True
        )
        self.assertEqual(sum(isinstance(result, Permit) for result in results), 1)
        self.assertEqual(sum(isinstance(result, Held) for result in results), 1)

    async def test_expiry_and_cloned_permit(self):
        permit = await self.gate.reserve(1)
        clone = Permit(permit.nonce, permit.ordinal, permit.epoch)
        with self.assertRaises(Held):
            await self.gate.activate(clone, "c" * 64)
        with patch("afterstate._admission.time.monotonic", return_value=float("inf")):
            with self.assertRaises(Held):
                await self.gate.activate(permit, "c" * 64)
        self.assertEqual(self.gate.state["phase"], "quarantined")

    async def test_retention_and_unknown_hold(self):
        for index, value in enumerate((False, None, 1)):
            with self.subTest(absent=value):
                gate = Gate.create(
                    Path(self.directory.name) / f"case-{index}",
                    owner="a" * 32,
                    daemon="synthetic",
                    contract="b" * 64,
                )
                try:
                    permit = await gate.reserve(1)
                    await gate.activate(permit, "c" * 64)
                    await gate.begin_disposal(permit)
                    with self.assertRaises(Held):
                        await gate.disposed(permit, absent=value)
                    with self.assertRaises(Held):
                        await gate.reserve(2)
                    with self.assertRaises(Held):
                        await gate.disposed(permit, absent=True)
                finally:
                    gate.close()

    async def test_late_operation_cannot_release_slot(self):
        permit = await self.active()
        entered, release = asyncio.Event(), asyncio.Event()

        async def work():
            entered.set()
            await release.wait()
            return "late"

        task = asyncio.create_task(self.gate.call(permit, work))
        await entered.wait()
        await self.gate.begin_disposal(permit)
        with self.assertRaises(Held):
            await self.gate.disposed(permit, absent=True)
        release.set()
        with self.assertRaises(Held):
            await task
        with self.assertRaises(Held):
            await self.gate.reserve(2)
        self.assertEqual(self.gate.state["phase"], "quarantined")

    async def test_operation_cancellation_is_terminal(self):
        permit = await self.active()
        entered = asyncio.Event()

        async def work():
            entered.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(self.gate.call(permit, work))
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.gate.state["phase"], "quarantined")
        with self.assertRaises(Held):
            await self.gate.begin_disposal(permit)

    async def test_quarantine_write_failure_preserves_primary_error(self):
        for index, error in enumerate((ValueError("original"), asyncio.CancelledError())):
            gate = Gate.create(
                Path(self.directory.name) / f"primary-{index}",
                owner="a" * 32,
                daemon="synthetic",
                contract="b" * 64,
            )
            try:
                permit = await gate.reserve(1)
                await gate.activate(permit, "c" * 64)

                async def work(error=error):
                    raise error

                with patch.object(gate._journal, "update", side_effect=JournalError("injected")):
                    with self.assertRaises(type(error)) as caught:
                        await gate.call(permit, work)
                    self.assertIs(caught.exception, error)
                with self.assertRaises(Held):
                    await gate.reserve(2)
            finally:
                gate.close()

    async def test_failed_persistence_never_authorizes(self):
        with patch.object(self.gate._journal, "update", side_effect=JournalError("injected")):
            with self.assertRaises(JournalError):
                await self.gate.reserve(1)
        with self.assertRaises(Held):
            await self.gate.reserve(1)

    async def test_restart_cannot_resume_or_replace_active_journal(self):
        permit = await self.active()
        with self.assertRaises(JournalError):
            Journal.open(self.path)
        self.gate.close()
        with self.assertRaises(Held):
            await self.gate.call(permit, lambda: asyncio.sleep(0))
        recovered = Journal.open(self.path)
        try:
            self.assertEqual(recovered.state["phase"], "active")
        finally:
            recovered.close()
        with self.assertRaises(JournalError):
            Gate.create(self.path, owner="a" * 32, daemon="synthetic", contract="b" * 64)


if __name__ == "__main__":
    unittest.main()

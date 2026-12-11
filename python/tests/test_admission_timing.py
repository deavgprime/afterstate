"""Timing must describe committed decisions without changing authority or outcomes."""

import asyncio
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from afterstate import _timing
from afterstate._admission import Gate, Held
from afterstate._journal import Journal, JournalError
from afterstate.live import prometheus, snapshot


class AdmissionTimingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.gate = Gate.create(
            self.root / "admission", owner="private", daemon="private", contract="private"
        )
        self.permit = await self.gate.reserve(1)
        await self.gate.activate(self.permit, "c" * 64)

    async def asyncTearDown(self):
        self.gate.close()
        self.directory.cleanup()

    async def test_success_durations_commit_with_decision_only(self):
        with patch("afterstate._timing.clock", side_effect=[10, 12, 15, 20]):
            await self.gate.begin_disposal(self.permit)
            self.assertIs(await self.gate.verify(lambda: asyncio.sleep(0, result=True)), True)
            self.assertEqual(snapshot(self.root)["timings"], _timing.empty())
            await self.gate.disposed(self.permit, absent=True)
        timings = snapshot(self.root)["timings"]
        self.assertEqual(timings["boundary_decision"]["verified"], {"count": 1, "sum": 10})
        self.assertEqual(timings["verification"]["verified"], {"count": 1, "sum": 3})
        self.gate.finish()
        self.gate.finish()
        self.assertEqual(snapshot(self.root)["timings"], timings)
        self.assertIn("afterstate_admission_duration_seconds", prometheus(snapshot(self.root)))

    async def test_failed_query_and_terminal_hold(self):
        with patch("afterstate._timing.clock", side_effect=[10, 12, 15, 20]):
            await self.gate.begin_disposal(self.permit)
            self.assertIs(await self.gate.verify(lambda: asyncio.sleep(0, result=False)), False)
            with self.assertRaises(Held):
                await self.gate.disposed(self.permit, absent=False)
        timings = snapshot(self.root)["timings"]
        self.assertEqual(timings["boundary_decision"]["failed"]["count"], 1)
        self.assertEqual(timings["verification"]["failed"]["count"], 1)
        await self.gate.hold("interrupted")
        self.assertEqual(snapshot(self.root)["timings"], timings)

    async def test_cancelled_query_preserves_exception_and_records_unknown(self):
        error = asyncio.CancelledError()

        async def query():
            raise error

        with patch("afterstate._timing.clock", side_effect=[10, 12, 15, 20]):
            await self.gate.begin_disposal(self.permit)
            with self.assertRaises(asyncio.CancelledError) as caught:
                await self.gate.verify(query)
            self.assertIs(caught.exception, error)
            await self.gate.hold("interrupted")
        timings = snapshot(self.root)["timings"]
        self.assertEqual(timings["verification"]["unknown"], {"count": 1, "sum": 3})
        self.assertEqual(timings["boundary_decision"]["unknown"], {"count": 1, "sum": 10})

    async def test_failed_commit_does_not_publish_measurements(self):
        await self.gate.begin_disposal(self.permit)
        await self.gate.verify(lambda: asyncio.sleep(0, result=True))
        before = snapshot(self.root)
        with patch.object(self.gate._journal, "update", side_effect=JournalError("injected")):
            with self.assertRaises(JournalError):
                await self.gate.disposed(self.permit, absent=True)
        self.assertEqual(snapshot(self.root), before)
        with self.assertRaises(Held):
            await self.gate.reserve(2)

    async def test_invalid_clocks_do_not_invent_durations_or_block_success(self):
        with patch("afterstate._timing.clock", return_value=float("nan")):
            await self.gate.begin_disposal(self.permit)
            await self.gate.verify(lambda: asyncio.sleep(0, result=True))
            await self.gate.disposed(self.permit, absent=True)
        timings = snapshot(self.root)["timings"]
        expected = _timing.empty()
        expected["unavailable"] = 2
        self.assertEqual(timings, expected)
        self.assertEqual(self.gate.state["phase"], "ready")

    async def test_hold_before_boundary_does_not_invent_duration(self):
        await self.gate.hold("interrupted")
        self.assertEqual(snapshot(self.root)["timings"], _timing.empty())

    async def test_malformed_metrics_rejected_and_legacy_omitted(self):
        original = snapshot(self.root)
        for invalid in (-1, float("nan"), float("inf"), True, "1"):
            value = copy.deepcopy(original)
            value["timings"]["verification"]["verified"]["sum"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                prometheus(value)
        del original["timings"]
        self.assertNotIn("afterstate_admission_duration_seconds", prometheus(original))

    async def test_restart_does_not_complete_unfinished_interval(self):
        await self.gate.begin_disposal(self.permit)
        await self.gate.verify(lambda: asyncio.sleep(0, result=True))
        self.gate.close()
        recovered = Journal.open(self.root / "admission")
        try:
            self.assertEqual(recovered.state["phase"], "checking")
            self.assertEqual(recovered.state["timings"], _timing.empty())
        finally:
            recovered.close()
        with self.assertRaises(JournalError):
            Gate.create(self.root / "admission", owner="x", daemon="x", contract="x")
        self.assertEqual(snapshot(self.root)["timings"], _timing.empty())

    async def test_unknown_result_is_not_reported_as_verified(self):
        await self.gate.begin_disposal(self.permit)
        result = await self.gate.verify(lambda: asyncio.sleep(0, result=None))
        self.assertIsNone(result)
        with self.assertRaises(Held):
            await self.gate.disposed(self.permit, absent=result)
        timings = snapshot(self.root)["timings"]
        self.assertEqual(timings["verification"]["unknown"]["count"], 1)
        self.assertEqual(timings["boundary_decision"]["unknown"]["count"], 1)

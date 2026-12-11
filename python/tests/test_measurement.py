"""Measurements preserve recovery results and exception identity."""

import asyncio
import math
import unittest
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from afterstate.measurement import RecoveryMetrics


class MeasurementTests(unittest.IsolatedAsyncioTestCase):
    async def test_results_remain_original_and_outcomes_distinct(self):
        metrics = RecoveryMetrics()
        for operation, result, outcome in (
            ("recover", SimpleNamespace(status="complete"), "complete"),
            ("recover", SimpleNamespace(status="error"), "incomplete"),
            ("verify", {"decision": "verified"}, "verified"),
            ("verify", {"decision": "failed"}, "failed"),
            ("verify", {"decision": "unknown"}, "unknown"),
        ):
            with (
                patch(
                    "afterstate.measurement.recovery." + operation, AsyncMock(return_value=result)
                ),
                patch.object(metrics, "_clock", side_effect=[10.0, 12.5]),
            ):
                self.assertIs(await getattr(metrics, operation)("private-path"), result)
            self.assertEqual(metrics.last.operation, operation)
            self.assertEqual(metrics.last.outcome, outcome)
            self.assertEqual(metrics.last.seconds, 2.5)
            with self.assertRaises(FrozenInstanceError):
                metrics.last.seconds = 10
        text = metrics.prometheus()
        self.assertNotIn("private", text)
        self.assertIn('operation="verify",outcome="unknown"} 1', text)
        self.assertIn('operation="recover",outcome="incomplete"} 2.5', text)

    async def test_exception_and_cancellation_identity_preserved(self):
        for error, outcome in (
            (RuntimeError("private-error"), "error"),
            (asyncio.CancelledError("private-cancellation"), "cancelled"),
        ):
            metrics = RecoveryMetrics()
            with patch("afterstate.measurement.recovery.recover", AsyncMock(side_effect=error)):
                try:
                    await metrics.recover("private-path")
                except BaseException as caught:
                    self.assertIs(caught, error)
                else:
                    self.fail("original exception was swallowed")
            self.assertEqual(metrics.last.outcome, outcome)
            self.assertGreaterEqual(metrics.last.seconds, 0)
            self.assertNotIn("private", metrics.prometheus())

    async def test_invalid_clock_does_not_replace_results_or_errors(self):
        for clock in ((math.nan, 1.0), (1.0, math.inf), (2.0, 1.0), (True, 1.0), (None, 1.0)):
            metrics = RecoveryMetrics()
            result = SimpleNamespace(status="complete")
            with (
                patch("afterstate.measurement.recovery.recover", AsyncMock(return_value=result)),
                patch.object(metrics, "_clock", side_effect=clock),
            ):
                self.assertIs(await metrics.recover("private-path"), result)
            self.assertIsNone(metrics.last)
            self.assertIn("afterstate_recovery_timing_unavailable_total 1", metrics.prometheus())
        error = OSError("primary")
        metrics = RecoveryMetrics()
        with (
            patch("afterstate.measurement.recovery.recover", AsyncMock(side_effect=error)),
            patch("afterstate.measurement.time.monotonic", side_effect=OSError("clock")),
        ):
            with self.assertRaises(OSError) as caught:
                await metrics.recover("private-path")
        self.assertIs(caught.exception, error)
        self.assertIsNone(metrics.last)

    async def test_concurrent_use_rejected_without_second_operation(self):
        metrics = RecoveryMetrics()
        entered, release = asyncio.Event(), asyncio.Event()

        async def recover(path):
            entered.set()
            await release.wait()
            return SimpleNamespace(status="complete")

        with patch("afterstate.measurement.recovery.recover", side_effect=recover) as call:
            first = asyncio.create_task(metrics.recover("private-path"))
            await entered.wait()
            with self.assertRaisesRegex(RuntimeError, "already active"):
                await metrics.recover("other-private-path")
            release.set()
            await first
            self.assertEqual(call.call_count, 1)
        self.assertEqual(metrics.last.outcome, "complete")

    async def test_repeated_calls_accumulate_and_export_is_separate(self):
        metrics = RecoveryMetrics()
        result = SimpleNamespace(status="complete")
        with (
            patch(
                "afterstate.measurement.recovery.recover", AsyncMock(return_value=result)
            ) as call,
            patch.object(metrics, "_clock", side_effect=[1.0, 2.0, 3.0, 5.0]),
        ):
            self.assertIs(await metrics.recover("private-path"), result)
            self.assertIs(await metrics.recover("private-path"), result)
        text = metrics.prometheus()
        self.assertIn(
            'afterstate_recovery_operation_seconds_count{operation="recover",outcome="complete"} 2',
            text,
        )
        self.assertIn(
            'afterstate_recovery_operation_seconds_sum{operation="recover",outcome="complete"} 3.0',
            text,
        )
        self.assertEqual(metrics.prometheus(), text)
        self.assertEqual(call.call_count, 2)

"""Observations share classification but cannot grant admission authority."""

import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from afterstate._admission import Gate, Held
from afterstate.observation import observe_disposal


class ObservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_classification_matches_enforcement(self):
        with tempfile.TemporaryDirectory() as directory:
            for index, (absent, pending, expected) in enumerate(
                (
                    (True, 0, "verified"),
                    (False, 0, "failed"),
                    (None, 0, "unknown"),
                    (1, 0, "unknown"),
                    (True, 1, "unknown"),
                    (False, 1, "failed"),
                )
            ):
                observation = observe_disposal(absent=absent, pending=pending)
                self.assertEqual(observation.outcome, expected)
                gate = Gate.create(
                    Path(directory) / str(index), owner="x", daemon="x", contract="x"
                )
                try:
                    permit = await gate.reserve(1)
                    await gate.activate(permit, "c" * 64)
                    await gate.begin_disposal(permit)
                    gate._pending = pending
                    if observation.would_hold:
                        with self.assertRaises(Held):
                            await gate.disposed(permit, absent=absent)
                        self.assertEqual(gate.state["phase"], "quarantined")
                    else:
                        await gate.disposed(permit, absent=absent)
                        self.assertEqual(gate.state["phase"], "ready")
                finally:
                    gate.close()

    async def test_observation_is_immutable_and_not_a_permit(self):
        observation = observe_disposal(absent=True)
        with self.assertRaises(FrozenInstanceError):
            observation.outcome = "failed"
        with tempfile.TemporaryDirectory() as directory:
            gate = Gate.create(Path(directory) / "gate", owner="x", daemon="x", contract="x")
            try:
                await gate.reserve(1)
                with self.assertRaises(Held):
                    await gate.activate(observation, "c" * 64)
                self.assertEqual(gate.state["phase"], "reserved")
            finally:
                gate.close()

    async def test_invalid_pending_counts_rejected(self):
        for pending in (-1, True, 1.0, None):
            with self.subTest(pending=pending), self.assertRaises(ValueError):
                observe_disposal(absent=True, pending=pending)

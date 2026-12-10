"""Live readers cannot mutate admission or export arbitrary journal content."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from afterstate._admission import Gate
from afterstate._journal import JournalError
from afterstate.live import prometheus, snapshot, watch


class LiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.gate = Gate.create(
            self.root / "admission",
            owner="private-owner",
            daemon="private-daemon",
            contract="private-contract",
        )

    async def asyncTearDown(self):
        self.gate.close()
        self.directory.cleanup()

    async def test_snapshot_is_sanitized_and_does_not_lock_writer(self):
        await self.gate.reserve(1)
        value = snapshot(self.root)
        self.assertEqual(value["phase"], "reserved")
        self.assertNotIn("private", json.dumps(value))
        self.assertNotIn("permit", json.dumps(value))
        self.assertNotIn(str(self.root), json.dumps(value))
        await self.gate.hold("interrupted")
        self.assertEqual(snapshot(self.root)["phase"], "quarantined")

    async def test_slow_reader_reports_gaps(self):
        stream = watch(self.root, interval=0.05)
        permit = await self.gate.reserve(1)
        await self.gate.activate(permit, "c" * 64)
        await self.gate.begin_disposal(permit)
        first = await anext(stream)
        self.assertEqual(first["sequence"], 3)
        self.assertEqual(first["skipped"], 2)
        await self.gate.disposed(permit, absent=True)
        self.assertEqual((await anext(stream))["skipped"], 0)
        await stream.aclose()
        self.assertEqual(self.gate.state["phase"], "ready")

    async def test_cancelled_reader_does_not_quarantine(self):
        stream = watch(self.root, interval=0.05)
        task = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        permit = await self.gate.reserve(1)
        await self.gate.activate(permit, "c" * 64)
        self.assertEqual(self.gate.state["phase"], "active")

    async def test_malformed_and_symlink_states_fail_closed(self):
        journal = self.root / "admission" / "journal.json"
        journal.write_text('{"state":null}')
        with self.assertRaises(JournalError):
            snapshot(self.root)
        journal.unlink()
        journal.symlink_to(self.root / "missing")
        with self.assertRaises(JournalError):
            snapshot(self.root)

    async def test_metrics_have_fixed_labels(self):
        value = snapshot(self.root)
        text = prometheus(value)
        self.assertIn('afterstate_admission_phase{phase="ready"} 1', text)
        self.assertNotIn("private", text)
        with self.assertRaises(ValueError):
            prometheus(dict(value, phase='injected"} 999'))
        with self.assertRaises(ValueError):
            prometheus(dict(value, owner="private"))

    async def test_finished_stream_stops(self):
        self.gate.finish()
        stream = watch(self.root)
        self.assertEqual((await anext(stream))["phase"], "closed")
        with self.assertRaises(StopAsyncIteration):
            await anext(stream)

    async def test_regression_is_visible(self):
        stream = watch(self.root, after=5)
        with self.assertRaises(JournalError):
            await anext(stream)


if __name__ == "__main__":
    unittest.main()

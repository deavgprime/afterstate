"""Live readers cannot mutate admission or export arbitrary journal content."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from afterstate._admission import Gate
from afterstate._journal import JournalError
from afterstate.live import ReaderMetrics, prometheus, snapshot, watch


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

    async def test_transition_counts_are_committed_once(self):
        self.assertEqual(sum(snapshot(self.root)["reason_counts"].values()), 0)
        permit = await self.gate.reserve(1)
        await self.gate.activate(permit, "c" * 64)
        await self.gate.begin_disposal(permit)
        await self.gate.disposed(permit, absent=True)
        self.gate.finish()
        self.gate.finish()
        current = snapshot(self.root)
        self.assertEqual(sum(current["reason_counts"].values()), current["sequence"])
        for reason in (
            "allocation_pending",
            "admitted",
            "disposal_pending",
            "disposal_verified",
            "finished",
        ):
            self.assertEqual(current["reason_counts"][reason], 1)
        self.assertEqual(current["reason_counts"]["initial"], 0)
        self.assertEqual(snapshot(self.root), current)
        self.assertIn(
            'afterstate_admission_transitions_total{reason="finished"} 1', prometheus(current)
        )

    async def test_noop_hold_and_failed_commit_do_not_increment(self):
        await self.gate.hold("interrupted")
        await self.gate.hold("callback_failed")
        current = snapshot(self.root)
        self.assertEqual(current["reason_counts"]["interrupted"], 1)
        self.assertEqual(current["reason_counts"]["callback_failed"], 0)
        with patch.object(self.gate._journal, "update", side_effect=OSError("private")):
            with self.assertRaises(OSError):
                self.gate._commit(phase="quarantined", reason="disposal_unknown")
        self.assertEqual(snapshot(self.root), current)

    async def test_legacy_counts_unavailable_and_malformed_counts_rejected(self):
        journal = self.root / "admission/journal.json"
        document = json.loads(journal.read_text())
        del document["state"]["reason_counts"]
        journal.write_text(json.dumps(document))
        current = snapshot(self.root)
        self.assertNotIn("reason_counts", current)
        self.assertNotIn("afterstate_admission_transitions_total", prometheus(current))
        counts = self.gate.state["reason_counts"]
        for invalid in (
            None,
            {},
            dict(counts, initial=True),
            dict(counts, interrupted=1),
            dict(counts, injected=0),
        ):
            document["state"]["reason_counts"] = invalid
            journal.write_text(json.dumps(document))
            with self.assertRaises(JournalError):
                snapshot(self.root)

    async def test_reader_counts_only_consistent_increasing_events(self):
        reader = ReaderMetrics(after=0)
        stream = watch(self.root)
        permit = await self.gate.reserve(1)
        await self.gate.activate(permit, "c" * 64)
        await self.gate.begin_disposal(permit)
        event = await anext(stream)
        reader.update(event)
        expected = reader.prometheus()
        self.assertIn("afterstate_reader_skipped_transitions_total 2", expected)
        for invalid in (
            event,
            dict(event, sequence=1),
            dict(event, sequence=4, skipped=True),
            dict(event, owner="private"),
        ):
            with self.assertRaises(ValueError):
                reader.update(invalid)
            self.assertEqual(reader.prometheus(), expected)
        await self.gate.disposed(permit, absent=True)
        reader.update(await anext(stream))
        self.assertEqual(reader.prometheus(), expected)
        await stream.aclose()
        self.assertEqual(self.gate.state["phase"], "ready")

    async def test_reader_start_must_match_watch(self):
        reader = ReaderMetrics(after=1)
        stream = watch(self.root, after=1)
        permit = await self.gate.reserve(1)
        await self.gate.activate(permit, "c" * 64)
        await self.gate.begin_disposal(permit)
        event = await anext(stream)
        with self.assertRaises(ValueError):
            ReaderMetrics().update(event)
        reader.update(event)
        self.assertIn("afterstate_reader_skipped_transitions_total 1", reader.prometheus())
        await stream.aclose()


if __name__ == "__main__":
    unittest.main()

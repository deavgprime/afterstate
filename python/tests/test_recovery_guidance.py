"""Recovery commands remain private, argument-safe and ownership validated."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from afterstate._admission import Gate
from afterstate._journal import JournalError
from afterstate.recovery import guidance, verify


class GuidanceTests(unittest.TestCase):
    def test_argument_vectors_do_not_interpolate_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "spaces $(not-a-command)"
            path.mkdir(mode=0o700)
            gate = Gate.create(
                path / "admission", owner="private", daemon="private", contract="private"
            )
            try:
                value = guidance(path)
                self.assertEqual(value["verify_argv"][-2:], ["verify", str(path)])
                self.assertEqual(value["recover_argv"][-2:], ["recover", str(path)])
                self.assertEqual(value["action"], "stop_controller_then_verify")
                gate.finish()
                self.assertEqual(guidance(path)["action"], "verify_disposal")
            finally:
                gate.close()


class VerificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_absence_check_is_read_only_and_validates_first(self):
        journal = SimpleNamespace(close=Mock())
        runtime = SimpleNamespace(recheck=AsyncMock(), _survivors=AsyncMock(return_value=[]))
        with (
            patch("afterstate.recovery.Journal.open", return_value=journal),
            patch("afterstate.recovery._validate_recovery") as validate,
            patch("afterstate.recovery.Runtime", return_value=runtime),
        ):
            result = await verify("synthetic")
        validate.assert_called_once_with(journal)
        runtime.recheck.assert_awaited_once()
        self.assertEqual(result["decision"], "verified")
        journal.close.assert_called_once()

    async def test_retained_allocation_is_failure(self):
        journal = SimpleNamespace(close=Mock())
        runtime = SimpleNamespace(
            recheck=AsyncMock(), _survivors=AsyncMock(return_value=["private"])
        )
        with (
            patch("afterstate.recovery.Journal.open", return_value=journal),
            patch("afterstate.recovery._validate_recovery"),
            patch("afterstate.recovery.Runtime", return_value=runtime),
        ):
            result = await verify("synthetic")
        self.assertEqual(
            result,
            {
                "version": "afterstate/disposal-verification/v1",
                "decision": "failed",
                "remaining": 1,
            },
        )

    async def test_active_owner_is_refused(self):
        with (
            patch("afterstate.recovery.Journal.open", side_effect=JournalError("journal_busy")),
            patch("afterstate.recovery.Runtime") as runtime,
        ):
            with self.assertRaises(JournalError):
                await verify("synthetic")
        runtime.assert_not_called()

    async def test_invalid_identity_never_contacts_provider(self):
        journal = SimpleNamespace(close=Mock())
        with (
            patch("afterstate.recovery.Journal.open", return_value=journal),
            patch("afterstate.recovery._validate_recovery", side_effect=JournalError("invalid")),
            patch("afterstate.recovery.Runtime") as runtime,
        ):
            with self.assertRaises(JournalError):
                await verify("synthetic")
        runtime.assert_not_called()
        journal.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

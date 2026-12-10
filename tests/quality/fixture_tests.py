"""Regression checks for fixture controls and interruption handling."""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tests/integration/criu/run.py"
SPEC = importlib.util.spec_from_file_location("clone_fixture", MODULE_PATH)
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)


class FixtureTests(unittest.TestCase):
    def test_partial_stream_repetition_is_rejected(self):
        results = [
            {
                "samples": {
                    source: ["a" * 64] * 31
                    + [hashlib.sha256(str(i).encode()).hexdigest()]
                    for source in FIXTURE.SOURCES
                }
            }
            for i in range(4)
        ]
        with self.assertRaises(RuntimeError):
            FIXTURE.validate_fresh(results)
        for invalid in (results[:3], results + results[:1]):
            with self.assertRaises(RuntimeError):
                FIXTURE.validate_fresh(invalid)
        results[0]["samples"]["python"][0] = "invalid"
        with self.assertRaises(RuntimeError):
            FIXTURE.validate_fresh(results)
        for i, result in enumerate(results):
            result["samples"] = {
                source: [
                    hashlib.sha256(f"{i}:{index}".encode()).hexdigest()
                    for index in range(32)
                ]
                for source in FIXTURE.SOURCES
            }
        FIXTURE.validate_fresh(results)
        for invalid in (results[:3], results + results[:1]):
            with self.assertRaises(RuntimeError):
                FIXTURE.validate_fresh(invalid)
        results[0]["samples"]["python"][0] = "invalid"
        with self.assertRaises(RuntimeError):
            FIXTURE.validate_fresh(results)

    def test_sigterm_runs_cleanup(self):
        script = r"""
import importlib.util, os, signal, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("fixture", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
root = Path(sys.argv[2])
stage = sys.argv[3]
class FakeFixture:
    def __init__(self, *args): pass
    def fresh(self):
        if stage == "allocation": os.kill(os.getpid(), signal.SIGTERM)
        raise RuntimeError("begin ordinary cleanup")
    def cleanup(self):
        if stage == "cleanup": os.kill(os.getpid(), signal.SIGTERM)
        (root / "cleaned").touch()
m.Fixture = FakeFixture
sys.argv = ["fixture", "--binary", "unused", "--workdir", str(root)]
signal.signal(signal.SIGTERM, m.interrupted)
try:
    m.main()
except (InterruptedError, RuntimeError):
    sys.exit(3)
"""
        for stage in ("allocation", "cleanup"):
            with tempfile.TemporaryDirectory() as directory:
                result = subprocess.run(
                    [sys.executable, "-c", script, str(MODULE_PATH), directory, stage],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(result.returncode, 3)
                self.assertTrue((Path(directory) / "cleaned").exists())

    def test_malformed_recovery_journal_is_sanitized(self):
        for journal in ({"private": "confidential-value"}, {"token": 7}, []):
            with (
                self.subTest(journal=journal),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                binary_dir = root / "bin"
                binary_dir.mkdir()
                docker = binary_dir / "docker"
                docker.write_text("#!/bin/sh\nprintf synthetic-engine\n")
                docker.chmod(0o700)
                work = root / "private"
                work.mkdir(mode=0o700)
                (work / "journal.json").write_text(json.dumps(journal))
                env = os.environ.copy()
                env["PATH"] = str(binary_dir) + os.pathsep + env["PATH"]
                result = subprocess.run(
                    [
                        sys.executable,
                        str(MODULE_PATH),
                        "--recover",
                        "--workdir",
                        str(work),
                    ],
                    env=env,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(result.returncode, 3)
                self.assertEqual(
                    json.loads(result.stdout),
                    {"suite": "criu-process", "status": "unavailable_or_error"},
                )
                self.assertEqual(result.stderr, b"")
                self.assertNotIn(b"confidential-value", result.stdout)

    def test_private_receipt_replaces_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "unrelated"
            target.write_text("preserve")
            receipt = root / "receipt"
            receipt.symlink_to(target)
            FIXTURE.private_write(receipt, json.dumps({"phase": "cleaned"}).encode())
            self.assertEqual(target.read_text(), "preserve")
            self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()

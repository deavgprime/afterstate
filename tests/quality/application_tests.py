"""Collector ownership, read freshness, binding and failure-path checks."""

import argparse
import copy
import importlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "examples/python"))
MODULE = importlib.import_module("sqlite_probe")
AuditError, SQLiteProbe, evaluate_for = MODULE.AuditError, MODULE.SQLiteProbe, MODULE.evaluate_for

BINARY = None


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="afterstate-application-test-")
        self.root = Path(self.temporary.name)
        self.probes = []

    def tearDown(self):
        for probe in self.probes:
            probe.cleanup()
        self.temporary.cleanup()

    def create(self, name="owned ?#% fixture"):
        probe = SQLiteProbe(self.root / name)
        self.probes.append(probe)
        return probe

    def test_existing_file_mode_and_encoded_uri(self):
        probe = self.create()
        self.assertEqual(probe.observe(), {"continuity": "verified", "state": "matching"})
        with probe.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM fixture_record").fetchone(), (1,)
            )
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
        probe.path.unlink()
        self.assertEqual(probe.observe(), {"continuity": "unknown", "state": "replaced"})
        self.assertFalse(probe.path.exists())

    def test_observation_keeps_initialized_connection_during_path_exchange(self):
        probe = self.create()
        evidence, expected = probe.prepare()
        replacement = probe.directory / "replacement.sqlite3"
        parked = probe.directory / "parked.sqlite3"
        shutil.copyfile(probe.path, replacement)
        probe.register_owned_file(replacement)
        with closing(sqlite3.connect(replacement)) as connection:
            connection.execute("DELETE FROM fixture_record")
            connection.commit()
        continuity = probe._continuity
        checks = 0

        def exchange():
            probe.path.rename(parked)
            replacement.rename(probe.path)
            parked.rename(replacement)

        def around_query():
            nonlocal checks
            checks += 1
            if checks == 1:
                result = continuity()
                exchange()
                return result
            exchange()
            return continuity()

        try:
            with patch.object(probe, "_continuity", side_effect=around_query):
                observation = probe.observe()
        finally:
            if probe._identity(os.stat(probe.path)) != probe._original:
                exchange()
        self.assertEqual(checks, 2)
        self.assertEqual(observation, {"continuity": "verified", "state": "matching"})
        with probe.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT marker FROM fixture_record").fetchone(),
                (probe.marker,),
            )
        evidence["transition"]["status"] = "complete"
        evidence["observed"].update(status="complete", observations=[observation])
        probe.cleanup()
        evidence["cleanup"]["status"] = "complete"
        self.assertEqual(evaluate_for(BINARY, evidence, expected)["exit_code"], 1)

    def test_retained_reader_sees_commits_and_ignores_rolled_back_changes(self):
        probe = self.create()
        self.assertEqual(probe.observe()["state"], "matching")
        with probe.connect() as connection:
            connection.execute("UPDATE fixture_record SET marker = ?", (b"x" * 32,))
        self.assertEqual(probe.observe(), {"continuity": "verified", "state": "changed"})
        with probe.connect() as connection:
            connection.execute("DELETE FROM fixture_record")
            connection.rollback()
        self.assertEqual(probe.observe(), {"continuity": "verified", "state": "changed"})
        with probe.connect() as connection:
            connection.execute("DELETE FROM fixture_record")
        self.assertEqual(probe.observe(), {"continuity": "verified", "state": "absent"})

    def test_locked_database_is_error_then_recovers(self):
        probe = self.create()
        with probe.connect() as connection:
            connection.execute("BEGIN EXCLUSIVE")
            self.assertEqual(probe.observe(), {"continuity": "error", "state": "error"})
        self.assertEqual(probe.observe(), {"continuity": "verified", "state": "matching"})

    @unittest.skipIf(os.geteuid() == 0, "requires enforced directory permissions")
    def test_denied_directory_is_not_cached_record_evidence(self):
        probe = self.create()
        probe.directory.chmod(0)
        try:
            self.assertEqual(probe.observe(), {"continuity": "denied", "state": "denied"})
        finally:
            probe.directory.chmod(0o700)
        self.assertEqual(probe.observe(), {"continuity": "verified", "state": "matching"})

    def test_wal_mode_is_not_supported_removal_evidence(self):
        probe = self.create()
        with probe.connect() as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode = WAL").fetchone(), ("wal",))
            connection.execute("DELETE FROM fixture_record")
        self.assertEqual(probe.observe(), {"continuity": "error", "state": "error"})
        probe.cleanup()
        self.assertFalse(probe.directory.exists())

    def test_unknown_sidecars_are_preserved_when_reader_closes(self):
        for suffix in ("-journal", "-wal", "-shm"):
            probe = self.create("sidecar" + suffix)
            sidecar = Path(str(probe.path) + suffix)
            sidecar.write_bytes(b"synthetic-unregistered-sidecar")
            self.assertEqual(probe.observe(), {"continuity": "error", "state": "error"})
            with self.assertRaises(AuditError):
                probe.cleanup()
            self.assertEqual(sidecar.read_bytes(), b"synthetic-unregistered-sidecar")
            self.assertTrue(probe.path.exists())
            sidecar.unlink()
            probe.cleanup()

    def test_external_connections_do_not_expose_retained_reader(self):
        probe = self.create()
        reader = probe._connection
        with probe.connect() as connection:
            self.assertIsNot(connection, reader)
        self.assertEqual(probe.observe(), {"continuity": "verified", "state": "matching"})
        probe.cleanup()
        with self.assertRaises(sqlite3.ProgrammingError):
            reader.execute("SELECT 1")

    def test_actual_same_key_owner_replacement(self):
        probe = self.create()
        with probe.connect() as connection:
            connection.execute(
                "UPDATE fixture_record SET owner = ? WHERE key = ?", ("f" * 32, probe.record)
            )
        self.assertEqual(probe.observe(), {"continuity": "verified", "state": "replaced"})

    def test_cleanup_preserves_unregistered_files_and_symlinks(self):
        probe, peer = self.create(), self.create("peer")
        unknown = probe.directory / "unknown"
        unknown.write_bytes(b"synthetic-unregistered-control")
        with self.assertRaises(AuditError):
            probe.cleanup()
        self.assertTrue(unknown.exists())
        self.assertTrue(probe.path.exists())
        unknown.unlink()
        unknown.symlink_to(peer.path)
        with self.assertRaises(AuditError):
            probe.cleanup()
        self.assertTrue(unknown.is_symlink())
        self.assertEqual(peer.observe(), {"continuity": "verified", "state": "matching"})
        unknown.unlink()
        self.assertEqual(probe.observe(), {"continuity": "error", "state": "error"})
        probe.cleanup()
        self.assertEqual(peer.observe(), {"continuity": "verified", "state": "matching"})

    def test_changed_path_keeps_replacement_inconclusive(self):
        probe, peer = self.create(), self.create("peer")
        probe.path = peer.path
        self.assertEqual(probe.observe(), {"continuity": "changed", "state": "replaced"})
        probe.cleanup()
        self.assertEqual(peer.observe(), {"continuity": "verified", "state": "matching"})

    def test_partial_initialization_closes_descriptors(self):
        before = len(os.listdir("/proc/self/fd"))
        for target, method, kwargs in (
            (SQLiteProbe, "observe", {"return_value": {"continuity": "error", "state": "error"}}),
            (sqlite3, "connect", {"side_effect": sqlite3.OperationalError("private diagnostic")}),
        ):
            path = self.root / method
            with patch.object(target, method, **kwargs), self.assertRaises(AuditError):
                SQLiteProbe(path)
            self.assertFalse(path.exists())
            self.assertEqual(len(os.listdir("/proc/self/fd")), before)
        existing = self.root / "existing"
        existing.mkdir()
        with self.assertRaises(AuditError):
            SQLiteProbe(existing)
        self.assertTrue(existing.exists())

    def test_failed_initialization_preserves_unknown_file(self):
        path = self.root / "partial"
        before = len(os.listdir("/proc/self/fd"))

        def failure(probe):
            (probe.directory / "unknown").write_bytes(b"synthetic-control")
            return {"continuity": "error", "state": "error"}

        with patch.object(SQLiteProbe, "observe", failure), self.assertRaises(AuditError):
            SQLiteProbe(path)
        self.assertEqual((path / "unknown").read_bytes(), b"synthetic-control")
        self.assertTrue((path / "state.sqlite3").exists())
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)

    def test_injected_collection_faults_never_become_absence(self):
        probe = self.create()
        with patch.object(probe, "_continuity", side_effect=PermissionError):
            self.assertEqual(probe.observe(), {"continuity": "denied", "state": "denied"})
        with patch.object(probe, "_continuity", side_effect=["verified", "changed"]):
            self.assertEqual(probe.observe(), {"continuity": "changed", "state": "replaced"})
        probe._connection.close()
        self.assertEqual(probe.observe(), {"continuity": "error", "state": "error"})

    def test_complete_prior_document_rejected_by_new_ledger(self):
        probe = self.create()
        evidence, expected = probe.prepare()
        evidence["transition"]["status"] = "complete"
        evidence["observed"].update(status="complete", observations=[probe.observe()])
        probe.cleanup()
        evidence["cleanup"]["status"] = "complete"
        report = evaluate_for(BINARY, evidence, expected)
        self.assertEqual(report["exit_code"], 1)
        for ledger in (
            replace(expected, attempt=secrets.token_hex(16)),
            replace(expected, session=secrets.token_hex(16)),
            replace(expected, store=secrets.token_hex(16)),
            replace(expected, record=secrets.token_hex(16)),
        ):
            with self.assertRaises(AuditError):
                evaluate_for(BINARY, evidence, ledger)
        swapped = copy.deepcopy(evidence)
        swapped["observed"]["binding"]["attempt"] = secrets.token_hex(16)
        with self.assertRaises(AuditError):
            evaluate_for(BINARY, swapped, expected)
        private_values = (
            *vars(expected).values(),
            str(probe.directory),
            probe.guard,
            probe.marker.hex(),
        )
        for format_name in ("json", "junit", "sarif"):
            completed = subprocess.run(
                [str(BINARY), "evaluate-application", "--format", format_name],
                input=json.dumps(evidence).encode(),
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(completed.returncode, 1)
            self.assertTrue(completed.stdout)
            for private in private_values:
                self.assertNotIn(private, completed.stdout.decode())
                self.assertNotIn(private, completed.stderr.decode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    BINARY = args.binary.resolve()
    os.umask(0o077)
    result = unittest.TextTestRunner(verbosity=1).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(ApplicationTests)
    )
    print(
        json.dumps(
            {
                "suite": "application-collector",
                "status": "passed" if result.wasSuccessful() else "error",
                "tests": result.testsRun,
            }
        )
    )
    sys.exit(0 if result.wasSuccessful() else 2)

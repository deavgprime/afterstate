"""Mandatory SQLite record controls and an actual Docker workspace recreation."""

import argparse
import copy
import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "examples/python"))
MODULE = importlib.import_module("sqlite_probe")
AuditError, SQLiteProbe, evaluate_for = MODULE.AuditError, MODULE.SQLiteProbe, MODULE.evaluate_for

# Each tuple fixes the finding, execution outcome, and evidence provenance.
CASES = {
    "noop": ("fail", "owned_record_survives", 1, "live"),
    "delete": ("pass", "owned_record_absent", 0, "live"),
    "retain": ("pass", "owned_marker_retained", 0, "live"),
    "marker-remove": ("fail", "owned_record_survives", 1, "live"),
    "marker-retain": ("fail", "owned_marker_not_retained", 1, "live"),
    "incarnation-replaced": ("inconclusive", "identity_uncertain", 3, "live"),
    "owner-replaced": ("inconclusive", "identity_uncertain", 3, "live"),
    "wrong-empty-store": ("inconclusive", "store_identity_uncertain", 3, "live"),
    "copied-store": ("inconclusive", "store_identity_uncertain", 3, "live"),
    "missing-database": ("inconclusive", "store_identity_uncertain", 3, "live"),
    "missing-guard": ("inconclusive", "store_identity_uncertain", 3, "live"),
    "guard-replaced": ("inconclusive", "store_identity_uncertain", 3, "live"),
    "missing-table": ("error", "store_probe_failed", 2, "live"),
    "malformed-schema": ("error", "store_probe_failed", 2, "live"),
    "malformed-guard": ("error", "store_probe_failed", 2, "live"),
    "malformed-record": ("error", "store_probe_failed", 2, "live"),
    "rollback": ("fail", "owned_record_survives", 1, "live"),
    "committed-second-connection": ("fail", "owned_marker_not_retained", 1, "live"),
    "workspace-recreate": ("fail", "owned_record_survives", 1, "live"),
    "denied": ("inconclusive", "store_access_denied", 3, "injected"),
    "unavailable": ("unsupported", "store_unsupported", 3, "injected"),
    "unknown-transition": ("inconclusive", "execution_incomplete", 3, "injected"),
    "missing-observation": ("inconclusive", "observation_missing", 3, "injected"),
    "cleanup-false-success": ("fail", "owned_record_survives", 2, "injected"),
}


def workspace_recreate(binary, work):
    command = [
        str(binary),
        "docker",
        "--disposable",
        "--workdir",
        str(work),
        "--mode",
        "recreate",
        "--contract",
        str(ROOT / "profiles/recreate-all.json"),
    ]
    try:
        completed = subprocess.run(command, capture_output=True, timeout=180, check=False)
        report = json.loads(completed.stdout)
        if (
            completed.returncode != 0
            or report["exit_code"] != 0
            or report["counts"]["pass"] != 11
            or report["execution"] != "complete"
        ):
            raise AuditError("workspace recreation did not pass")
        journal = json.loads((work / "journal.json").read_text())
        if journal["phase"] != "cleaned":
            raise AuditError("workspace disposal unverified")
        for kind in ("container", "volume"):
            check = subprocess.run(
                [
                    "docker",
                    "--host",
                    "unix:///var/run/docker.sock",
                    kind,
                    "ls",
                    "-q",
                    "--filter",
                    "label=io.afterstate.owner=" + journal["token"],
                ],
                capture_output=True,
                timeout=20,
                check=False,
            )
            if check.returncode or check.stdout.strip():
                raise AuditError("workspace allocation remains")
    finally:
        if (work / "journal.json").exists():
            recovered = subprocess.run(
                [str(binary), "recover", "--disposable", "--workdir", str(work)],
                capture_output=True,
                timeout=75,
                check=False,
            )
            if recovered.returncode:
                raise AuditError("workspace recovery incomplete")


def transition(name, probe, peer, binary, work):
    if name == "workspace-recreate":
        workspace_recreate(binary, work / "workspace")
    elif name == "wrong-empty-store":
        with peer.connect() as connection:
            if connection.execute(
                "SELECT count(*) FROM fixture_record WHERE key = ?", (probe.record,)
            ).fetchone() != (0,):
                raise AuditError("peer unexpectedly contains target key")
        probe.path = peer.path
    elif name == "copied-store":
        replacement = probe.directory / "replacement.sqlite3"
        shutil.copyfile(probe.path, replacement)
        probe.register_owned_file(replacement)
        with closing(sqlite3.connect(replacement.as_uri() + "?mode=rw", uri=True)) as connection:
            if connection.execute("SELECT value FROM fixture_guard").fetchone() != (probe.guard,):
                raise AuditError("copied guard was not preserved")
            connection.execute("DELETE FROM fixture_record WHERE key = ?", (probe.record,))
            connection.commit()
        os.replace(replacement, probe.path)
    elif name == "missing-database":
        probe.path.unlink()
    else:
        with probe.connect() as connection:
            if name in ("delete", "rollback"):
                connection.execute("DELETE FROM fixture_record WHERE key = ?", (probe.record,))
                if name == "rollback":
                    connection.rollback()
            elif name in ("marker-remove", "marker-retain", "committed-second-connection"):
                connection.execute(
                    "UPDATE fixture_record SET marker = ? WHERE key = ?", (b"x" * 32, probe.record)
                )
            elif name in ("incarnation-replaced", "owner-replaced"):
                column = "incarnation" if name == "incarnation-replaced" else "owner"
                connection.execute(
                    "UPDATE fixture_record SET " + column + " = ? WHERE key = ?",
                    ("f" * 32, probe.record),
                )
            elif name == "missing-guard":
                connection.execute("DELETE FROM fixture_guard")
            elif name in ("guard-replaced", "malformed-guard"):
                connection.execute(
                    "UPDATE fixture_guard SET value = ?",
                    ("f" * 32 if name == "guard-replaced" else "invalid",),
                )
            elif name == "malformed-record":
                connection.execute("UPDATE fixture_record SET marker = NULL")
            elif name in ("missing-table", "malformed-schema"):
                connection.execute("DROP TABLE fixture_record")
                if name == "malformed-schema":
                    connection.execute("CREATE TABLE fixture_record (unexpected TEXT)")


def run(binary, work):
    results, private_values = [], []
    complete_prior = None
    peer = SQLiteProbe(work / "peer")
    try:
        for name, (status, reason, code, kind) in CASES.items():
            probe = SQLiteProbe(work / name)
            try:
                expectation = (
                    "retain"
                    if name in ("retain", "marker-retain", "committed-second-connection")
                    else "remove"
                )
                evidence, expected = probe.prepare(expectation)
                private_values.extend(
                    [
                        str(probe.directory),
                        probe.session,
                        probe.store,
                        probe.record,
                        probe.guard,
                        probe.incarnation,
                        probe.marker.hex(),
                        expected.attempt,
                        expected.contract,
                    ]
                )
                transition(name, probe, peer, binary, work)
                evidence["transition"]["status"] = "complete"
                evidence["observed"].update(status="complete", observations=[probe.observe()])
                if name in ("denied", "unavailable"):
                    evidence["observed"]["observations"] = [
                        {
                            "continuity": "denied" if name == "denied" else "unsupported",
                            "state": "denied" if name == "denied" else "unsupported",
                        }
                    ]
                elif name == "unknown-transition":
                    evidence["transition"]["status"] = "unknown"
                elif name == "missing-observation":
                    evidence["observed"]["observations"] = []
                cleanup = probe.cleanup if name != "cleanup-false-success" else lambda: None
                cleanup()
                evidence["cleanup"]["status"] = "error" if probe.directory.exists() else "complete"
                report = evaluate_for(binary, evidence, expected)
                execution = "error" if code == 2 else "incomplete" if code == 3 else "complete"
                if (
                    report["status"],
                    report["reason"],
                    report["exit_code"],
                    report["execution"],
                ) != (status, reason, code, execution):
                    raise AuditError("unexpected application verdict")
                if report["counts"][status] != 1 or sum(report["counts"].values()) != 1:
                    raise AuditError("unexpected application finding count")
                results.append({"case": name, "kind": kind, "report": report})
                if name == "noop":
                    complete_prior = copy.deepcopy(evidence), expected
            finally:
                probe.cleanup()
            if peer.observe() != {"continuity": "verified", "state": "matching"}:
                raise AuditError("peer was modified by target reset or cleanup")
        # Trusted expectation comes from the new attempt, never the submitted document.
        old, _ = peer.prepare()
        current, expected = peer.prepare()
        prior, prior_expected = complete_prior
        next_attempt = replace(prior_expected, attempt=expected.attempt)
        for case, substituted, ledger in (
            ("whole-prior-document", prior, next_attempt),
            ("peer-store-document", prior, expected),
        ):
            try:
                evaluate_for(binary, substituted, ledger)
            except AuditError:
                results.append({"case": case, "kind": "binding", "status": "rejected"})
            else:
                raise AuditError("substituted document accepted")
        swapped = copy.deepcopy(current)
        swapped["observed"] = old["observed"]
        try:
            evaluate_for(binary, swapped, expected)
        except AuditError:
            results.append({"case": "swapped-receipt", "kind": "binding", "status": "rejected"})
        else:
            raise AuditError("swapped receipt accepted")
    finally:
        peer.cleanup()
    document = {
        "suite": "application",
        "status": "executed",
        "cases": results,
        "peer_preserved": True,
    }
    public = json.dumps(document, allow_nan=False)
    if len(results) != len(CASES) + 3 or any(value in public for value in private_values):
        raise AuditError("application manifest or privacy validation failed")
    return public


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    work = args.workdir.resolve()
    if work.is_relative_to(ROOT):
        raise AuditError("private work directory must be outside checkout")
    work.mkdir(mode=0o700)
    public = run(args.binary.resolve(), work)
    if args.output:
        args.output.write_text(public + "\n")
    else:
        print(public)


if __name__ == "__main__":
    try:
        main()
    except (
        AuditError,
        OSError,
        sqlite3.Error,
        ValueError,
        KeyError,
        TypeError,
        subprocess.TimeoutExpired,
    ):
        print(json.dumps({"suite": "application", "status": "error"}))
        sys.exit(2)

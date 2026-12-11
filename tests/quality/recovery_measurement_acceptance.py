"""Installed base-only recovery with a controlled owned residual allocation."""

import argparse
import asyncio
import contextlib
import hashlib
import importlib.util
import io
import json
import math
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from afterstate._admission import Gate
from afterstate._ownership import Ownership
from afterstate._runtime import OWNER_LABEL, SAMPLE_LABEL
from afterstate.live import prometheus, snapshot
from afterstate.measurement import RecoveryMetrics

IMAGE = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"


def docker(*args):
    return (
        subprocess.check_output(
            ["docker", "--host", "unix:///var/run/docker.sock", *args],
            timeout=30,
            stderr=subprocess.DEVNULL,
        )
        .decode()
        .strip()
    )


def allocate(owner, token):
    return docker(
        "container",
        "create",
        "--network",
        "none",
        "--cap-drop",
        "DAC_OVERRIDE",
        "--cap-drop",
        "DAC_READ_SEARCH",
        "--memory",
        "256m",
        "--cpus",
        "1",
        "--pids-limit",
        "128",
        "--label",
        OWNER_LABEL + "=" + owner,
        "--label",
        SAMPLE_LABEL + "=" + token,
        IMAGE,
        "sleep",
        "infinity",
    )


async def main(root, output, origin):
    assert importlib.util.find_spec("harbor") is None
    assert importlib.util.find_spec("inspect_ai") is None
    runtime = await Ownership.create(root, image=IMAGE, trials=[uuid4().hex])
    gate = Gate.create(
        root / "admission",
        owner=runtime._identity["owner"],
        daemon=runtime._identity["daemon"],
        contract="verified-disposal/v1",
    )
    identifiers = []
    try:
        peer = allocate(uuid4().hex, uuid4().hex)
        identifiers.append(peer)
        docker("container", "start", peer)
        permit = await gate.reserve(1)
        runtime.intent(1, "creating")
        plan = runtime._plan(1)
        first = allocate(runtime._identity["owner"], plan["token"])
        identifiers.append(first)
        docker("container", "start", first)
        await runtime.bind(1, first)
        await gate.activate(permit, first)
        await gate.hold("callback_failed")
        runtime.completed(1, succeeded=False)
        await runtime.finalize()
        original = runtime.finish()
        assert original["status"] == "error"
        gate.close()
        runtime.close()
        prior = json.loads((root / "journal.json").read_text())["state"]
        admission = (root / "admission/journal.json").read_bytes()
        # Inject another owned allocation to test discovery beyond the recorded ID.
        residual = allocate(runtime._identity["owner"], plan["token"])
        identifiers.append(residual)
        docker("container", "start", residual)
        measurement = RecoveryMetrics()
        records = []
        assert (await measurement.verify(root))["decision"] == "failed"
        records.append(asdict(measurement.last))
        for _ in range(2):
            assert (await measurement.recover(root)).status == "complete"
            records.append(asdict(measurement.last))
            state = json.loads((root / "journal.json").read_text())["state"]
            assert state["original_status"] == prior["original_status"] == "error"
            assert state["result"] == prior["result"]
            assert (root / "admission/journal.json").read_bytes() == admission
            assert not docker(
                "container",
                "ls",
                "-aq",
                "--filter",
                "label=" + OWNER_LABEL + "=" + runtime._identity["owner"],
            )
            assert docker("container", "inspect", "--format", "{{.State.Running}}", peer) == "true"
        assert (await measurement.verify(root))["decision"] == "verified"
        records.append(asdict(measurement.last))
        state = json.loads((root / "journal.json").read_text())["state"]
        assert state["original_status"] == prior["original_status"] == "error"
        assert state["result"] == prior["result"]
        assert (root / "admission/journal.json").read_bytes() == admission
        assert not docker(
            "container",
            "ls",
            "-aq",
            "--filter",
            "label=" + OWNER_LABEL + "=" + runtime._identity["owner"],
        )
        assert docker("container", "inspect", "--format", "{{.State.Running}}", peer) == "true"
        live = snapshot(root)
        assert live["reason_counts"]["callback_failed"] == 1
        assert sum(live["reason_counts"].values()) == live["sequence"]
        text = measurement.prometheus() + prometheus(live)
        assert str(root) not in text and runtime._identity["owner"] not in text
        values = {}
        for line in text.splitlines():
            if not line or line.startswith("#"):
                continue
            key, value = line.split()
            assert key not in values
            values[key] = float(value)
        expected = {"afterstate_recovery_timing_unavailable_total": 0}
        for operation, outcomes in (
            ("recover", ("complete", "incomplete", "error", "cancelled")),
            ("verify", ("verified", "failed", "unknown", "error", "cancelled")),
        ):
            for outcome in outcomes:
                selected = [
                    r["seconds"]
                    for r in records
                    if (r["operation"], r["outcome"]) == (operation, outcome)
                ]
                labels = '{operation="' + operation + '",outcome="' + outcome + '"}'
                expected["afterstate_recovery_operation_seconds_count" + labels] = len(selected)
                expected["afterstate_recovery_operation_seconds_sum" + labels] = sum(selected)
        recovery_values = {
            key: value for key, value in values.items() if key.startswith("afterstate_recovery_")
        }
        assert recovery_values == expected
        assert values['afterstate_admission_transitions_total{reason="callback_failed"}'] == 1
        assert values['afterstate_admission_phase{phase="quarantined"}'] == 1
        assert values['afterstate_admission_outcomes_total{outcome="unknown"}'] == 1
        assert values["afterstate_admission_sequence"] == 3
        expected["afterstate_admission_sequence"] = 3
        expected["afterstate_admission_timing_unavailable_total"] = 0
        for phase in ("ready", "reserved", "active", "checking", "quarantined", "closed"):
            expected['afterstate_admission_phase{phase="' + phase + '"}'] = int(
                phase == "quarantined"
            )
        for outcome in ("verified", "failed", "unknown"):
            expected['afterstate_admission_outcomes_total{outcome="' + outcome + '"}'] = int(
                outcome == "unknown"
            )
            for operation in ("boundary_decision", "verification"):
                labels = '{operation="' + operation + '",outcome="' + outcome + '"}'
                for suffix in ("count", "sum"):
                    expected["afterstate_admission_duration_seconds_" + suffix + labels] = 0
        for reason in (
            "initial",
            "allocation_pending",
            "allocation_invalid",
            "admitted",
            "disposal_pending",
            "disposal_verified",
            "disposal_unverified",
            "disposal_failed",
            "disposal_unknown",
            "operation_uncertain",
            "interrupted",
            "callback_failed",
            "finished",
        ):
            expected['afterstate_admission_transitions_total{reason="' + reason + '"}'] = int(
                reason in {"allocation_pending", "admitted", "callback_failed"}
            )
        assert values == expected
        assert [(record["operation"], record["outcome"]) for record in records] == [
            ("verify", "failed"),
            ("recover", "complete"),
            ("recover", "complete"),
            ("verify", "verified"),
        ]
        assert all(
            math.isfinite(record["seconds"]) and record["seconds"] >= 0 for record in records
        )
    finally:
        gate.close()
        runtime.close()
        for identifier in identifiers:
            if docker("container", "ls", "-aq", "--filter", "id=" + identifier):
                docker("container", "rm", "-f", identifier)

    output.with_suffix(".prom").write_text(text)
    output.write_text(
        json.dumps(
            {
                "status": "passed",
                "origin": origin,
                "owned_remaining": 0,
                "peer_preserved": True,
                "original_error_preserved": True,
                "admission_unchanged": True,
                "measurements": records,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--forbid-root", type=Path, required=True)
    args = parser.parse_args()
    assert not Path.cwd().resolve().is_relative_to(args.forbid_root.resolve())
    assert not Path(__file__).resolve().is_relative_to(args.forbid_root.resolve())
    spec = importlib.util.spec_from_file_location(
        "crash_control", Path(__file__).with_name("crash_control.py")
    )
    control = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = control
    spec.loader.exec_module(control)
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        control.verify_install(hashlib.sha256(args.wheel.read_bytes()).hexdigest())
    origin = json.loads(captured.getvalue())
    origin["control_hashes"] = {
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ("recovery_measurement_acceptance.py", "crash_control.py")
    }
    asyncio.run(main(args.work_dir, args.output, origin))

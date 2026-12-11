"""Shared process and recovery controls for installed admission crash tests."""

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

OWNER = "io.afterstate.runtime-owner"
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


class Checkpoints:
    """Pause only after an actual write or provider operation has returned."""

    def __init__(self, root, target):
        self.root, self.target, self.events = root, target, []

    def __call__(self, event):
        self.events.append(event)
        (self.root / "events.json").write_text(json.dumps(self.events))
        if len(self.events) == self.target:
            (self.root / "ready").write_text("ready")
            while True:
                time.sleep(0.05)

    def journal(self):
        from afterstate._journal import Journal

        original = Journal.update

        def update(journal, state):
            original(journal, state)
            self(
                {
                    "kind": "commit",
                    "role": "admission" if "phase" in state else "ownership",
                    "phase": state.get("phase"),
                    "ordinal": state.get("ordinal"),
                    "attempts": len(state.get("attempts", [])),
                    "intents": list(state.get("intents", [])),
                    "original_status": state.get("original_status"),
                    "cleanup_status": state.get("cleanup_status"),
                }
            )

        Journal.update = update


def run_child(command, root, target):
    with (root / "child.log").open("wb") as log:
        child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 180
            while child.poll() is None and not (root / "ready").exists():
                if time.monotonic() > deadline:
                    raise AssertionError("checkpoint timeout")
                time.sleep(0.05)
            if target:
                assert child.poll() is None and (root / "ready").exists()
                child.kill()
                assert child.wait(timeout=10) == -signal.SIGKILL
            else:
                assert child.wait(timeout=10) == 0 and (root / "complete").exists()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


def recover_case(root, recovery_python, variant, peer):
    journal = root / "run/journal.json"
    document = json.loads(journal.read_bytes())
    owner, before = document["identity"]["owner"], document["state"]
    filters = ("--filter", "label=" + OWNER + "=" + owner)
    survivors = docker("container", "ls", "-aq", *filters).split()
    admission = root / "run/admission/journal.json"
    if variant in {"missing", "corrupt"}:
        assert len(survivors) == 1, "metadata control requires a surviving allocation"
    if variant == "missing":
        admission.unlink()
    elif variant == "corrupt":
        admission.write_text("{invalid")
    saved = admission.read_bytes() if admission.exists() else None
    initialized = all(
        (root / "run" / plan["config"]).exists() for plan in document["identity"]["samples"]
    )
    unresolved = any(value in {"creating", "unknown"} for value in before.get("intents", []))
    statuses = []
    try:
        for _ in range(2):
            result = subprocess.run(
                [
                    str(recovery_python),
                    "-I",
                    "-m",
                    "afterstate.recovery",
                    "recover",
                    str(root / "run"),
                ],
                capture_output=True,
                timeout=60,
            )
            value = json.loads(result.stdout)
            expected = "error" if unresolved or not initialized else "complete"
            assert value["status"] == expected
            assert result.returncode == (1 if expected == "error" else 0)
            if not initialized:
                assert not survivors
            statuses.append(expected)
            after = json.loads(journal.read_bytes())["state"]
            assert after["original_status"] == before["original_status"]
            assert after["result"] == before["result"]
            assert (admission.read_bytes() if admission.exists() else None) == saved
            assert not docker("container", "ls", "-aq", *filters)
            assert docker("container", "inspect", "--format", "{{.State.Running}}", peer) == "true"
        return {
            "variant": variant,
            "owned_before": len(survivors),
            "owned_after": 0,
            "recovery": statuses,
            "original_preserved": True,
            "admission_unchanged": True,
            "peer_preserved": True,
        }
    finally:
        for identifier in docker("container", "ls", "-aq", *filters).split():
            docker("container", "rm", "--force", identifier)


def reject_restart(root, command):
    ownership = root / "run/journal.json"
    admission = root / "run/admission/journal.json"
    before = ownership.read_bytes()
    saved = admission.read_bytes() if admission.exists() else None
    with (root / "restart.log").open("wb") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=60)
    assert result.returncode == 0 and (root / "restart-refused").exists()
    assert not (root / "restart-forbidden").exists()
    assert ownership.read_bytes() == before
    assert (admission.read_bytes() if admission.exists() else None) == saved
    owner = json.loads(before)["identity"]["owner"]
    assert not docker("container", "ls", "-aq", "--filter", "label=" + OWNER + "=" + owner)


def run_matrix(args, child_command, origin):
    if sys.flags.optimize or not sys.flags.isolated:
        raise RuntimeError("Crash controls require isolated Python with assertions enabled")
    checked = subprocess.run(
        [
            str(args.recovery_python),
            "-I",
            str(Path(__file__).resolve()),
            "--verify-install",
            origin["wheel_sha256"],
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    base_origin = json.loads(checked.stdout)
    os.umask(0o077)
    args.work_dir.mkdir(mode=0o700)
    peer = docker("container", "create", "--network", "none", IMAGE, "sleep", "infinity")
    results, owned_roots = [], []
    try:
        docker("container", "start", peer)
        baseline = args.work_dir / "baseline"
        baseline.mkdir(mode=0o700)
        owned_roots.append(baseline)
        run_child(child_command(baseline, 0), baseline, 0)
        events = json.loads((baseline / "events.json").read_bytes())
        assert len(events) >= 15
        assert {"kind": "configured", "role": "ownership"} in events
        for ordinal in (1, 2):
            phases = {event.get("phase") for event in events if event.get("ordinal") == ordinal}
            assert {"reserved", "active", "checking", "ready"} <= phases
        for operation in ("allocate", "remove"):
            assert (
                sum(event == {"kind": "provider", "operation": operation} for event in events) == 2
            )
        assert any(event.get("phase") == "closed" for event in events)
        assert any(event.get("original_status") == "complete" for event in events)
        if origin["framework"] == "harbor":
            for ordinal in (0, 1):
                intents = {
                    event["intents"][ordinal]
                    for event in events
                    if len(event.get("intents", [])) == 2
                }
                assert {"planned", "creating", "bound"} <= intents
        cases = [(index, "intact") for index in range(1, len(events) + 1)]
        active = next(
            index
            for index, event in enumerate(events, 1)
            if event.get("phase") == "active" and event.get("ordinal") == 1
        )
        cases.extend((active, variant) for variant in ("missing", "corrupt"))
        clean = recover_case(baseline, args.recovery_python, "intact", peer)
        results.append(dict(clean, checkpoint=0, event={"kind": "baseline"}))
        for index, variant in cases:
            current = args.work_dir / f"checkpoint-{index}-{variant}"
            current.mkdir(mode=0o700)
            owned_roots.append(current)
            run_child(child_command(current, index), current, index)
            actual = json.loads((current / "events.json").read_bytes())
            assert actual == events[:index]
            result = recover_case(current, args.recovery_python, variant, peer)
            reject_restart(current, child_command(current, 0, resume=True))
            results.append(dict(result, checkpoint=index, event=actual[-1], restart_refused=True))
        assert any(result["owned_before"] for result in results)
    finally:
        try:
            for root in owned_roots:
                journal = root / "run/journal.json"
                if journal.exists():
                    owner = json.loads(journal.read_bytes())["identity"]["owner"]
                    if not isinstance(owner, str) or re.fullmatch("[a-f0-9]{32}", owner) is None:
                        raise AssertionError("invalid control owner")
                    for identifier in docker(
                        "container", "ls", "-aq", "--filter", "label=" + OWNER + "=" + owner
                    ).split():
                        docker("container", "rm", "--force", identifier)
        finally:
            docker("container", "rm", "--force", peer)

    args.output.write_text(
        json.dumps(
            {
                "version": "afterstate/admission-crash-control/v1",
                "status": "passed",
                "origin": origin,
                "base_origin": base_origin,
                "checkpoints": len(events),
                "cases": results,
            },
            indent=2,
        )
        + "\n"
    )


def verify_install(expected):
    import base64
    import hashlib
    import importlib.metadata
    import importlib.util

    if sys.flags.optimize or not sys.flags.isolated:
        raise RuntimeError("Isolated non-optimized Python is required")
    assert importlib.util.find_spec("harbor") is None
    assert importlib.util.find_spec("inspect_ai") is None
    distribution = importlib.metadata.distribution("haawklabs-afterstate")
    direct = json.loads(distribution.read_text("direct_url.json") or "{}")
    assert direct.get("archive_info", {}).get("hashes", {}).get("sha256") == expected
    assert not direct.get("dir_info", {}).get("editable")
    files = set()
    for item in distribution.files or []:
        if str(item).startswith("afterstate/") and str(item).endswith(".py"):
            assert item.hash is not None and item.hash.mode == "sha256"
            path = Path(distribution.locate_file(item)).resolve()
            digest = base64.urlsafe_b64encode(hashlib.sha256(path.read_bytes()).digest()).rstrip(
                b"="
            )
            assert digest.decode() == item.hash.value
            files.add(path)
    import afterstate.recovery

    assert files and Path(afterstate.recovery.__file__).resolve() in files
    print(
        json.dumps({"wheel_sha256": expected, "record_verified": True, "frameworks_absent": True})
    )


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--verify-install":
        raise RuntimeError("Invalid provenance invocation")
    verify_install(sys.argv[2])

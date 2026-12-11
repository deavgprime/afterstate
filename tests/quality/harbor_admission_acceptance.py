"""Real local Harbor controls. Raw framework output is private."""

import argparse
import asyncio
import base64
import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from afterstate import _harbor_provider, _process
from afterstate._runtime import OWNER_LABEL, SAMPLE_LABEL, RuntimeFailure
from afterstate.harbor import evaluate_async
from afterstate.live import snapshot
from afterstate.recovery import recover, verify
from harbor.agents.base import BaseAgent
from harbor.models.trial.config import (
    AgentConfig,
    EnvironmentConfig,
    TaskConfig,
    TrialConfig,
)
from harbor.trial.hooks import TrialEvent

IMAGE = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"
CASES = (
    "clean",
    "retained",
    "unknown",
    "step-error",
    "start-hook",
    "end-hook",
    "cancel-start",
    "cancel-exec",
    "cancel-stop",
    "cancel-upload",
    "cancel-download",
    "cancel-upload-inflight",
    "cancel-download-inflight",
    "swapped-result",
    "lost-create-response",
)
STATE = {}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def installed_origin(forbidden):
    require(sys.flags.optimize == 0, "optimized Python disables acceptance assertions")
    require(sys.flags.isolated == 1, "run the copied harness with Python isolated mode")
    distribution = importlib.metadata.distribution("haawklabs-afterstate")
    files = {Path(distribution.locate_file(item)).resolve() for item in distribution.files or []}
    for item in distribution.files or []:
        if item.hash:
            require(item.hash.mode == "sha256", "unsupported distribution RECORD digest")
            data = Path(distribution.locate_file(item)).read_bytes()
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            require(digest == item.hash.value, "installed RECORD digest mismatch")
        elif str(item).startswith("afterstate/") and str(item).endswith(".py"):
            raise AssertionError("package source lacks a RECORD digest")
    for name, module in tuple(sys.modules.items()):
        if name == "afterstate" or name.startswith("afterstate."):
            origin = Path(module.__file__).resolve()
            require(
                origin in files,
                "package module is outside installed distribution files",
            )
            require(
                not any(origin.is_relative_to(root) for root in forbidden),
                "source import detected",
            )
    direct = json.loads(distribution.read_text("direct_url.json") or "{}")
    require(not direct.get("dir_info", {}).get("editable"), "editable install detected")
    wheel_digest = direct.get("archive_info", {}).get("hashes", {}).get("sha256", "")
    require(
        re.fullmatch("[a-f0-9]{64}", wheel_digest) is not None,
        "wheel provenance digest is missing",
    )
    for path in (Path.cwd().resolve(), Path(__file__).resolve()):
        require(
            not any(path.is_relative_to(root) for root in forbidden),
            "consumer execution is inside a source checkout",
        )
    require(distribution.version == "0.1.0.dev0", "unexpected installed package version")
    require(importlib.metadata.version("harbor") == "0.28.0", "unexpected Harbor version")
    return {
        "isolated": True,
        "installed_distribution": True,
        "editable": False,
        "source_imports": False,
        "record_verified": True,
        "wheel_sha256": wheel_digest,
    }


class ControlError(RuntimeError):
    pass


class Agent(BaseAgent):
    @staticmethod
    def name():
        return "afterstate-control"

    def version(self):
        return "1"

    async def setup(self, environment):
        STATE["setup"].append(environment.context_id)
        assert (await environment.exec("cat /staging")).stdout == "staged"
        if STATE["case"] == "clean":
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / "payload"
                source.write_text("contents")
                await environment.upload_file(source, "/tmp/renamed")
                await environment.download_file("/tmp/renamed", root / "returned")
                assert (root / "returned").read_text() == "contents"
                tree = root / "tree"
                (tree / "nested").mkdir(parents=True)
                (tree / "nested/item").write_text("nested contents")
                await environment.upload_dir(tree, "/tmp/tree")
                await environment.upload_file(source, "/tmp/tree/")
                await environment.download_dir("/tmp/tree", root / "copied")
                assert (root / "copied/nested/item").read_text() == "nested contents"
                await environment.download_dir_filtered(
                    source_dir="/tmp/tree",
                    target_dir=root / "filtered",
                    include=["nested/*"],
                    exclude=["nested/item"],
                    protect=["nested/item"],
                )
                assert (root / "filtered/nested/item").read_text() == "nested contents"
                assert not (root / "filtered/payload").exists()
                await environment.download_dir_with_exclusions(
                    source_dir="/tmp/tree",
                    target_dir=root / "excluded",
                    exclude=["nested"],
                )
                assert not (root / "excluded/nested").exists()
                assert (root / "excluded/payload").read_text() == "contents"
                assert (await environment.exec("id -u", user="65534")).stdout.strip() == "65534"
                with environment.with_default_user("65534"):
                    assert (await environment.exec("id -u")).stdout.strip() == "65534"
                assert (
                    await environment.exec('printf "$CONTROL"', env={"CONTROL": "value"})
                ).stdout == "value"

    async def run(self, instruction, environment, context):
        STATE["agent"].append(environment.context_id)
        if STATE["case"] == "step-error" and instruction == "prepare":
            raise TimeoutError("controlled step timeout")
        if STATE["case"].startswith(("cancel-upload", "cancel-download")):
            with tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / "payload"
                target.write_bytes(b"x" * (1024 * 1024))
                prepared = await environment.exec(
                    "dd if=/dev/zero of=/tmp/download-control bs=1048576 count=1"
                )
                assert prepared.return_code == 0
                STATE["transfer_pending"] = True
                if STATE["case"].startswith("cancel-upload"):
                    await environment.upload_file(target, "/tmp/transfer-control")
                else:
                    await environment.download_file("/tmp/download-control", target)
        if STATE["case"] == "cancel-exec":
            STATE["event"].set()
            await environment.exec("sleep 30")
        result = await environment.exec("printf out; printf err >&2; exit 7")
        assert (result.return_code, result.stdout, result.stderr) == (7, "out", "err")


def fixture(root, multi):
    task = root / "task"
    (task / "environment").mkdir(parents=True)
    (task / "tests").mkdir()
    (task / "environment/staging").write_text("staged")
    (task / "tests/test.sh").write_text("#!/bin/sh\nprintf '7' > /logs/verifier/reward.txt\n")
    text = (
        'schema_version="1.4"\n[environment]\ndocker_image="'
        + IMAGE
        + '"\nnetwork_mode="no-network"\ncpus=1\nmemory_mb=256\n[verifier]\nenvironment_mode="shared"\ntimeout_sec=30\n'
    )
    if multi:
        for name in ("prepare", "observe"):
            path = task / "steps" / name
            path.mkdir(parents=True)
            (path / "instruction.md").write_text(name)
            text += '[[steps]]\nname="' + name + '"\n[steps.agent]\ntimeout_sec=1\n'
    else:
        (task / "instruction.md").write_text("synthetic")
    (task / "task.toml").write_text(text)
    return task


async def scenario(root, case):
    root.mkdir(mode=0o700)
    STATE.clear()
    STATE.update(case=case, setup=[], agent=[], constructed=[], uploads=[], event=asyncio.Event())
    STATE["cleanup_entered"] = asyncio.Event()
    STATE["cleanup_release"] = asyncio.Event()
    task = fixture(root, case == "step-error")
    configs = [
        TrialConfig(
            task=TaskConfig(path=task),
            trial_name="control-" + str(i),
            agent=AgentConfig(import_path=__name__ + ":Agent"),
            environment=EnvironmentConfig(),
        )
        for i in (1, 2)
    ]
    expected_error = None
    if case in ("start-hook", "end-hook"):
        expected_error = ControlError
    if case.startswith("cancel-"):
        expected_error = asyncio.CancelledError
    cancel_task = None
    if case.startswith("cancel-"):
        caller = asyncio.current_task()

        async def cancel():
            await STATE["event"].wait()
            await asyncio.sleep(0.15)
            if case.endswith("-inflight"):
                assert STATE["transfer_process"].poll() is None, "copy exited before cancellation"
                STATE["transfer_live_at_cancel"] = True
            caller.cancel()
            if case.endswith("-inflight"):
                try:
                    await asyncio.wait_for(STATE["cleanup_entered"].wait(), timeout=15)
                    assert STATE.get("transfer_interrupted")
                    assert STATE.get("transfer_child_reaped")
                    STATE["second_cancel_requested"] = caller.cancel()
                finally:
                    STATE["cleanup_release"].set()

        cancel_task = asyncio.create_task(cancel())

    async def configure(trial):
        STATE["constructed"].append(trial.id)
        env = trial.agent_environment
        original_upload = env.upload_dir

        async def upload(source_dir, target_dir):
            STATE["uploads"].append(trial.id)
            return await original_upload(source_dir, target_dir)

        env.upload_dir = upload
        if case == "unknown":
            original = env._binding.runtime._survivors
            calls = 0

            async def uncertain():
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise RuntimeFailure("controlled_discovery_error")
                return await original()

            env._binding.runtime._survivors = uncertain
        if case in ("start-hook", "end-hook", "swapped-result"):

            async def hook(event):
                if case == "swapped-result":
                    event.result.id = uuid4()
                else:
                    raise ControlError("controlled hook failure")

            trial.add_hook(TrialEvent.START if case == "start-hook" else TrialEvent.END, hook)
        if case.endswith("-inflight"):
            original_stop = env._stop

            async def held_cleanup():
                STATE["cleanup_entered"].set()
                await asyncio.wait_for(STATE["cleanup_release"].wait(), timeout=20)
                await original_stop()

            env._stop = held_cleanup
        if case == "cancel-stop":
            original = env._stop

            async def slow_stop():
                STATE["event"].set()
                await asyncio.sleep(0.4)
                await original()

            env._stop = slow_stop
        if case == "cancel-start":
            original = env._start

            async def slow_start():
                await original()
                STATE["event"].set()
                await asyncio.sleep(0.4)

            env._start = slow_start

    original_command = _harbor_provider._command

    async def controlled_command(snapshot, *args, **kwargs):
        if case == "retained" and args[:2] == ("container", "rm"):
            STATE["retained_remove"] = True
            return b""
        output = await original_command(snapshot, *args, **kwargs)
        if case == "lost-create-response" and args[:2] == ("container", "create"):
            raise RuntimeFailure("controlled_lost_create_response")
        return output

    original_capture = _harbor_provider.capture

    async def controlled_capture(args, *positional, **kwargs):
        if STATE.get("transfer_pending") and args[3:4] == ["cp"] and case.endswith("-inflight"):
            real_popen, real_read, real_write = (
                _process.subprocess.Popen,
                _process._read,
                _process._write,
            )
            process = None

            def opened(*args, **kwargs):
                nonlocal process
                process = real_popen(*args, **kwargs)
                return process

            # Hold after a real pipe write/read while Docker cp is still alive.
            # Cancellation must settle that direct child before the trial returns.
            async def pause():
                assert process.poll() is None, "copy child must still be running"
                STATE["transfer_process"] = process
                STATE["transfer_pending"] = False
                STATE["event"].set()
                try:
                    await asyncio.wait_for(asyncio.Event().wait(), timeout=5)
                except asyncio.CancelledError:
                    STATE["transfer_interrupted"] = True
                    raise

            async def write(fd, payload):
                if case == "cancel-upload-inflight":
                    while True:
                        try:
                            count = os.write(fd, payload[:4096])
                            break
                        except BlockingIOError:
                            await _process._ready(fd, writing=True)
                    assert count > 0
                    await pause()
                else:
                    await real_write(fd, payload)

            async def read(fd, limit, *, retain):
                if case == "cancel-download-inflight" and fd == process.stdout.fileno():
                    while True:
                        try:
                            data = os.read(fd, 4096)
                            break
                        except BlockingIOError:
                            await _process._ready(fd)
                    assert data, "download must make progress before cancellation"
                    await pause()
                return await real_read(fd, limit, retain=retain)

            try:
                with (
                    patch.object(_process.subprocess, "Popen", side_effect=opened),
                    patch.object(_process, "_read", side_effect=read),
                    patch.object(_process, "_write", side_effect=write),
                ):
                    return await original_capture(args, *positional, **kwargs)
            finally:
                STATE["transfer_child_reaped"] = (
                    process is not None and process.returncode is not None
                )
        output = await original_capture(args, *positional, **kwargs)
        # Cancel after real copy completion but before the fenced call returns.
        # In-flight child cancellation requires a separate transport control.
        if STATE.get("transfer_pending") and args[3:4] == ["cp"]:
            assert output[0] == 0, "copy must succeed before cancellation injection"
            STATE["transfer_pending"] = False
            STATE["event"].set()
            try:
                await asyncio.wait_for(asyncio.Event().wait(), timeout=5)
            except asyncio.CancelledError:
                STATE["transfer_interrupted"] = True
                raise
        return output

    result = None
    raised = None
    try:
        with (
            patch.object(_harbor_provider, "_command", side_effect=controlled_command),
            patch.object(_harbor_provider, "capture", side_effect=controlled_capture),
        ):
            result = await evaluate_async(
                configs, image=IMAGE, work_dir=root / "run", configure_trial=configure
            )
    except BaseException as exc:
        raised = exc
        if expected_error is None or not isinstance(exc, expected_error):
            raise
    finally:
        if cancel_task:
            if not cancel_task.done():
                cancel_task.cancel()
            await asyncio.gather(cancel_task, return_exceptions=True)
    assert (raised is not None) == (expected_error is not None), (case, raised)
    if case.startswith(("cancel-upload", "cancel-download")):
        assert STATE.get("transfer_interrupted"), "transfer handoff was not interrupted"
        if case.endswith("-inflight"):
            assert STATE.get("second_cancel_requested"), "second cancellation was not requested"
            assert STATE.get("transfer_child_reaped"), "copy child was not reaped"
            assert STATE.get("transfer_live_at_cancel"), "copy was not live at cancellation"
    expected = 2 if case == "clean" else 1
    assert len(STATE["constructed"]) == expected, (case, STATE)
    admitted_ids = set(STATE["constructed"])
    for stage in ("setup", "agent", "uploads"):
        assert set(STATE[stage]) <= admitted_ids, (case, stage)
    final = snapshot(root / "run")
    if case == "clean":
        assert len(set(STATE["setup"])) == 2 and len(set(STATE["agent"])) == 2
        assert len(set(STATE["uploads"])) == 2
        assert result.complete and len(result.trials) == 2
        assert tuple(item.id for item in result.trials) == tuple(STATE["constructed"])
        assert final["phase"] == "closed"
        assert final["counts"] == {"verified": 2, "failed": 0, "unknown": 0}
        assert final["timings"]["unavailable"] == 0
        for operation in ("boundary_decision", "verification"):
            timing = final["timings"][operation]
            assert timing["verified"]["count"] == 2
            assert 0 < timing["verified"]["sum"] < float("inf")
            assert timing["failed"]["count"] == timing["unknown"]["count"] == 0
        for item in result.trials:
            assert item.id in admitted_ids and not item.recorded_exceptions()
            assert item.verifier_result.rewards == {"reward": 7.0}
            assert STATE["setup"].count(item.id) == 1
            assert STATE["agent"].count(item.id) == 1
    else:
        assert snapshot(root / "run")["phase"] == "quarantined", (
            case,
            snapshot(root / "run"),
        )
        if result:
            assert not result.complete
    if case == "retained":
        assert STATE.get("retained_remove")
        assert final["reason"] == "disposal_failed"
        assert final["counts"] == {"verified": 0, "failed": 1, "unknown": 0}
        for kind in ("boundary_decision", "verification"):
            assert final["timings"][kind]["failed"]["count"] == 1
    if result and case != "lost-create-response":
        assert result.trials[0].verifier_result.rewards == {"reward": 7.0}, (
            case,
            result.trials[0],
        )
    if case == "step-error":
        first = result.trials[0]
        assert first.exception_info is None
        assert first.recorded_exceptions() and len(first.step_results) == 2
        assert first.verifier_result.rewards == {"reward": 7.0}
    # This check must not erase the original failure or reward.
    ledger = (root / "run/journal.json").read_bytes()
    expected_decision = "unknown" if case == "lost-create-response" else "verified"
    assert (await verify(root / "run"))["decision"] == expected_decision
    assert (root / "run/journal.json").read_bytes() == ledger
    owner = json.loads(ledger)["identity"]["owner"]
    assert (
        docker(
            "container",
            "ls",
            "--all",
            "--quiet",
            "--filter",
            "label=" + OWNER_LABEL + "=" + owner,
        )
        == ""
    )
    if case == "lost-create-response":
        assert json.loads(ledger)["state"]["intents"][0] == "unknown"
        assert not STATE["uploads"] and not STATE["setup"] and not STATE["agent"]
        original_result = json.loads(ledger)["state"]["result"]
        original_admission = snapshot(root / "run")
        for _ in range(2):
            assert (await recover(root / "run")).status == "error"
            assert (await verify(root / "run"))["decision"] == "unknown"
            current = json.loads((root / "run/journal.json").read_bytes())
            assert current["state"]["result"] == original_result
            assert snapshot(root / "run") == original_admission
    return {
        "case": case,
        "passed": True,
        "trials_created": expected,
        "owned_survivors": 0,
        "phase": snapshot(root / "run")["phase"],
        "verification": expected_decision,
    }


def docker(*args):
    return (
        subprocess.check_output(
            ["docker", "--host", "unix:///var/run/docker.sock", *args],
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        .decode()
        .strip()
    )


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--forbid-root", required=True, type=Path)
    parser.add_argument("--wheel", required=True, type=Path)
    args = parser.parse_args()
    origin = installed_origin([args.forbid_root.resolve()])
    assert origin["wheel_sha256"] == hashlib.sha256(args.wheel.read_bytes()).hexdigest()
    args.work_dir.mkdir(mode=0o700)
    results = []
    peer = docker(
        "container",
        "create",
        "--network",
        "none",
        "--label",
        OWNER_LABEL + "=" + uuid4().hex,
        "--label",
        SAMPLE_LABEL + "=" + uuid4().hex,
        IMAGE,
        "sleep",
        "infinity",
    )
    try:
        docker("container", "start", peer)
        for case in CASES:
            # Separate tasks keep delivered cancellation local to each scenario.
            current = await asyncio.create_task(scenario(args.work_dir / case, case))
            assert docker("container", "inspect", "--format", "{{.State.Running}}", peer) == "true"
            current["peer_preserved"] = True
            results.append(current)
    finally:
        docker("container", "rm", "--force", peer)
    assert installed_origin([args.forbid_root.resolve()]) == origin
    args.output.write_text(
        json.dumps(
            {
                "version": "afterstate/harbor-admission-acceptance/v1",
                "status": "passed",
                "origin": origin,
                "cases": results,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    asyncio.run(main())

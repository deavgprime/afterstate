"""Installed Inspect admission controls with real owned local Docker allocations."""

import argparse
import asyncio
import base64
import hashlib
import importlib.metadata
import json
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from afterstate._inspect_gate import _PROVIDERS, Controller, _Fenced
from afterstate._journal import Journal, JournalError
from afterstate.inspect import OwnedDocker, evaluate_async
from afterstate.live import snapshot
from afterstate.recovery import verify
from inspect_ai import Task
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput
from inspect_ai.scorer import Score, scorer
from inspect_ai.solver import solver
from inspect_ai.util import sandbox
from inspect_ai.util._sandbox.docker.docker import DockerSandboxEnvironment

IMAGE = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"
CASES = (
    "clean",
    "retained",
    "unknown",
    "ordinary-errors",
    "timeout",
    "binding-write",
    "activation-write",
    "reservation-write",
)
CONTRACT = {
    "version": "afterstate/v1",
    "operation": "resume",
    "rules": [{"probe": "tmp_visible", "expectation": "retain"}],
}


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
            require(origin in files, "package module is outside installed distribution files")
            require(
                not any(origin.is_relative_to(root) for root in forbidden), "source import detected"
            )
    direct = json.loads(distribution.read_text("direct_url.json") or "{}")
    require(not direct.get("dir_info", {}).get("editable"), "editable install detected")
    wheel_digest = direct.get("archive_info", {}).get("hashes", {}).get("sha256", "")
    require(
        re.fullmatch("[a-f0-9]{64}", wheel_digest) is not None, "wheel provenance digest is missing"
    )
    for path in (Path.cwd().resolve(), Path(__file__).resolve()):
        require(
            not any(path.is_relative_to(root) for root in forbidden),
            "consumer execution is inside a source checkout",
        )
    require(distribution.version == "0.1.0.dev0", "unexpected installed package version")
    require(importlib.metadata.version("inspect-ai") == "0.3.297", "unexpected Inspect version")
    return {
        "isolated": True,
        "installed_distribution": True,
        "editable": False,
        "source_imports": False,
        "record_verified": True,
        "wheel_sha256": wheel_digest,
    }


async def scenario(args, name):
    root = args.work_dir / name
    source = args.work_dir / (name + "-input")
    source.write_text("x")
    trace, writes, active_refused, observed = [], [], [], []

    @solver
    def solve():
        async def run(state, generate):
            trace.append(("solver", state.sample_id))
            try:
                await verify(root)
            except JournalError:
                active_refused.append(state.sample_id)
            else:
                raise AssertionError("verification acquired an active owner")
            response = await sandbox().exec(["cat", "/tmp/staged", "/tmp/setup"])
            assert response.returncode == 0 and response.stdout == "xx"
            if name == "ordinary-errors":
                try:
                    await sandbox().read_file("/nonexistent-afterstate-control")
                except FileNotFoundError:
                    pass
                else:
                    raise AssertionError("missing-file control did not run")
                assert (await sandbox().exec(["false"], concurrency=False)).returncode == 1
            if name == "timeout":
                await sandbox().exec(["sleep", "30"], timeout=1, timeout_retry=False)
                raise AssertionError("timeout control did not run")
            state.output = ModelOutput.from_content("mockllm/model", "done")
            return state

        return run

    @scorer(metrics=[])
    def score():
        async def run(state, target):
            trace.append(("scorer", state.sample_id))
            return Score(value=7)

        return run

    async def cleanup(state):
        trace.append(("cleanup", state.sample_id))

    injected, calls = [], []
    original_update = Journal.update
    original_call = _Fenced._call

    async def track_call(self, operation):
        calls.append(self._permit.ordinal)
        return await original_call(self, operation)

    def fail_update(self, state):
        binding = (
            name == "binding-write"
            and "attempts" in state
            and len(state["attempts"]) == 2
            and len(self.state.get("attempts", [])) == 1
        )
        admission = state.get("ordinal") == 2 and (
            (name == "activation-write" and state.get("phase") == "active")
            or (name == "reservation-write" and state.get("phase") == "reserved")
        )
        if not injected and (binding or admission):
            identity = json.loads((root / "journal.json").read_bytes())["identity"]
            identifiers = (
                subprocess.check_output(
                    [
                        "docker",
                        "--host",
                        "unix:///var/run/docker.sock",
                        "container",
                        "ls",
                        "-aq",
                        "--filter",
                        "label=io.afterstate.runtime-owner=" + identity["owner"],
                        "--filter",
                        "label=io.afterstate.runtime-sample=" + identity["samples"][1]["token"],
                    ],
                    timeout=30,
                )
                .decode()
                .split()
            )
            assert len(identifiers) == (0 if name == "reservation-write" else 1)
            injected.append(name)
            raise JournalError("injected_journal_write_failure")
        return original_update(self, state)

    original_verify = Controller.verify_absence
    original_write = _Fenced.write_file
    original_cleanup = DockerSandboxEnvironment.sample_cleanup.__func__

    async def track(self, file, contents, *, user=None):
        writes.append(self._permit.ordinal)
        return await original_write(self, file, contents, user=user)

    async def observe(self, ordinal, identifier):
        if ordinal == 1 and name == "unknown":
            raise RuntimeError("injected unavailable observation")
        return await original_verify(self, ordinal, identifier)

    async def provider_cleanup(cls, task_name, config, environments, interrupted):
        _, ordinal = _PROVIDERS[str(config)]
        if ordinal == 1 and name == "retained":
            return
        return await original_cleanup(cls, task_name, config, environments, interrupted)

    task = Task(
        dataset=[
            Sample(
                id=i,
                input="synthetic",
                files={"/tmp/staged": str(source)},
                setup="#!/bin/sh\nprintf x > /tmp/setup\n",
            )
            for i in (1, 2)
        ],
        solver=solve(),
        scorer=score(),
        cleanup=cleanup,
        fail_on_error=False,
    )
    with (
        patch.object(Journal, "update", fail_update),
        patch.object(_Fenced, "_call", track_call),
        patch.object(Controller, "verify_absence", observe),
        patch.object(_Fenced, "write_file", track),
        patch.object(DockerSandboxEnvironment, "sample_cleanup", classmethod(provider_cleanup)),
    ):
        operation = asyncio.create_task(
            evaluate_async(
                task,
                binary=args.binary,
                work_dir=root,
                contract=CONTRACT,
                docker=OwnedDocker(image=IMAGE),
                model="mockllm/model",
                enforce_disposal=True,
            )
        )
        while not operation.done():
            if (root / "admission/journal.json").exists():
                observed.append(snapshot(root))
            await asyncio.sleep(0.1)
        result = await operation

    admitted = name in {"clean", "ordinary-errors"}
    assert 1 in writes and 1 in active_refused
    assert bool(result.usable) == admitted
    assert (2 in writes) == admitted
    assert (("solver", 2) in trace) == admitted
    phase = "closed" if admitted else "quarantined"
    if name == "activation-write":
        phase = "reserved"
    elif name == "reservation-write":
        phase = "ready"
    assert result.admission["phase"] == phase
    if name.endswith("-write"):
        assert injected == [name] and 2 not in calls
        assert sorted(sample.id for sample in result.logs[0].samples) == [1, 2]
        successor = next(sample for sample in result.logs[0].samples if sample.id == 2)
        assert successor.error is not None
        assert "injected_journal_write_failure" in successor.error.message
    assert len(result.logs) == 1 and not result.logs[0].stats.model_usage
    first = next(sample for sample in result.logs[0].samples if sample.id == 1)
    if name != "timeout":
        assert list(first.scores.values())[0].value == 7
        assert trace.index(("solver", 1)) < trace.index(("scorer", 1)) < trace.index(("cleanup", 1))
    else:
        assert first.error is not None
    assert observed and all(
        a["sequence"] <= b["sequence"] for a, b in zip(observed, observed[1:], strict=False)
    )
    final = snapshot(root)
    if admitted:
        assert len(result.logs[0].samples) == 2
        for sample in result.logs[0].samples:
            assert sample.error is None
            assert list(sample.scores.values())[0].value == 7
            for stage in ("solver", "scorer", "cleanup"):
                assert trace.count((stage, sample.id)) == 1
            assert trace.index(("solver", sample.id)) < trace.index(("scorer", sample.id))
            assert trace.index(("scorer", sample.id)) < trace.index(("cleanup", sample.id))
        assert final["counts"] == {"verified": 2, "failed": 0, "unknown": 0}
        assert final["timings"]["unavailable"] == 0
        for operation in ("boundary_decision", "verification"):
            timing = final["timings"][operation]
            assert timing["verified"]["count"] == 2
            assert 0 < timing["verified"]["sum"] < float("inf")
            assert timing["failed"]["count"] == timing["unknown"]["count"] == 0
    elif name == "retained":
        assert final["reason"] == "disposal_failed" and final["counts"]["failed"] == 1
    elif name not in {"activation-write", "reservation-write"}:
        assert final["counts"]["unknown"] == 1
    journal = (root / "journal.json").read_bytes()
    assert (await verify(root))["decision"] == "verified"
    assert (root / "journal.json").read_bytes() == journal
    return {
        "case": name,
        "passed": True,
        "next_sample_staged": admitted,
        "active_owner_refused": True,
        "outcomes": final["counts"],
        "owned_survivors": 0,
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--forbid-root", required=True, type=Path)
    parser.add_argument("--wheel", required=True, type=Path)
    args = parser.parse_args()
    origin = installed_origin([args.forbid_root.resolve()])
    assert origin["wheel_sha256"] == hashlib.sha256(args.wheel.read_bytes()).hexdigest()
    args.work_dir.mkdir(mode=0o700)
    args.binary = args.binary.resolve()

    def docker(*arguments):
        return (
            subprocess.check_output(
                ["docker", "--host", "unix:///var/run/docker.sock", *arguments], timeout=30
            )
            .decode()
            .strip()
        )

    peer = docker("container", "create", "--network", "none", IMAGE, "sleep", "infinity")
    try:
        docker("container", "start", peer)
        results = []
        for case in CASES:
            current = await scenario(args, case)
            assert docker("container", "inspect", "--format", "{{.State.Running}}", peer) == "true"
            current["peer_preserved"] = True
            results.append(current)
    finally:
        docker("container", "rm", "--force", peer)
    assert installed_origin([args.forbid_root.resolve()]) == origin
    args.output.write_text(
        json.dumps(
            {
                "version": "afterstate/admission-acceptance/v1",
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

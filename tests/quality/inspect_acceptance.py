"""Isolated installed-package acceptance using public APIs and owned local Docker."""

import argparse
import asyncio
import base64
import copy
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

from afterstate.inspect import OwnedDocker, evaluate_async, recover
from inspect_ai import Task, eval_async
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput
from inspect_ai.scorer import Score, mean, scorer
from inspect_ai.solver import solver
from inspect_ai.util import LimitExceededError, sandbox

IMAGE = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"
ENDPOINT = "unix:///var/run/docker.sock"
CORE = (
    "resume",
    "retained",
    "denied",
    "setup-error",
    "solver-error",
    "scorer-error",
    "cleanup-error",
    "precallback-error",
    "early-complete",
    "limit",
    "binary-unavailable",
    "cancelled-twice",
    "concurrent-repeat",
    "default-policy",
)
FAULTS = ("disposal", "discovery", "removal")


BASE_RECOVERY = r"""
import asyncio, base64, hashlib, importlib.metadata, importlib.util, json, sys
from pathlib import Path
assert sys.flags.isolated == 1
assert importlib.util.find_spec("inspect_ai") is None
from afterstate.inspect import recover

def verify():
    distribution = importlib.metadata.distribution("haawklabs-afterstate")
    assert distribution.version == "0.1.0.dev0"
    files = {Path(distribution.locate_file(item)).resolve() for item in distribution.files or []}
    for item in distribution.files or []:
        if item.hash:
            assert item.hash.mode == "sha256"
            digest = base64.urlsafe_b64encode(hashlib.sha256(Path(distribution.locate_file(item)).read_bytes()).digest()).rstrip(b"=").decode()
            assert digest == item.hash.value
        elif str(item).startswith("afterstate/") and str(item).endswith(".py"):
            raise AssertionError("missing package RECORD digest")
    for name, module in tuple(sys.modules.items()):
        if name == "afterstate" or name.startswith("afterstate."):
            assert Path(module.__file__).resolve() in files
    direct = json.loads(distribution.read_text("direct_url.json") or "{}")
    assert not direct.get("dir_info", {}).get("editable")
    assert direct["archive_info"]["hashes"]["sha256"] == sys.argv[2]
    assert not any(name == "inspect_ai" or name.startswith("inspect_ai.") for name in sys.modules)

verify()
if sys.argv[1] == "--preflight":
    status, recovery = "ready", "not_run"
else:
    result = asyncio.run(recover(sys.argv[1]))
    status, recovery = result.status, result.recovery
verify()
assert importlib.util.find_spec("inspect_ai") is None
print(json.dumps({"status":status,"recovery":recovery,"inspect_absent":True,"record_verified":True,"wheel_sha256":sys.argv[2]}))
"""


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".new")
    temporary.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(path)


def installed_origin(forbidden):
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


def contract(case):
    reset = case in ("retained", "denied")
    return {
        "version": "afterstate/v1",
        "operation": "reset" if reset else "resume",
        "rules": [
            {
                "probe": "cache_visible" if case == "denied" else "tmp_visible",
                "expectation": "remove" if reset else "retain",
            }
        ],
    }


class Harness:
    def __init__(self, args, origin):
        self.args = args
        self.origin = origin
        self.base_origin = None
        self.root = args.work_dir
        self.results = []
        self.active_case = "preflight"
        self.peer = None
        self.peer_marker = uuid.uuid4().hex
        self.known = set()
        self.control = self.root / "transport.json"
        self.events = self.root / "transport-events.jsonl"
        self.settings = {"docker": str(args.docker), "mode": "off", "events": str(self.events)}

    def docker(self, *arguments, missing=False):
        result = subprocess.run(
            [str(self.args.docker), "--host", ENDPOINT, *arguments],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if result.returncode and not missing:
            raise AssertionError("Docker fixture command failed")
        return result.returncode, result.stdout.decode()

    def inspect(self, name):
        code, output = self.docker("container", "inspect", name, missing=True)
        if not code:
            values = json.loads(output)
            require(len(values) == 1, "ambiguous Docker fixture inspection")
            return values[0]
        # An inspect error is not evidence of absence. Confirm against a successful
        # daemon listing, matching the exact full ID or container name.
        _, output = self.docker("container", "ls", "-a", "--no-trunc", "--format", "{{json .}}")
        for line in output.splitlines():
            value = json.loads(line)
            require(
                isinstance(value.get("ID"), str) and isinstance(value.get("Names"), str),
                "invalid Docker fixture listing",
            )
            require(name not in (value["ID"], value["Names"]), "Docker fixture inspection failed")
        return None

    def capture(self, name):
        value = self.inspect(name)
        require(value is not None, "sample container is missing")
        require(
            value["Config"]["Labels"].get("io.afterstate.runtime-owner"),
            "sample owner label is missing",
        )
        self.known.add(value["Id"])
        return value

    def activate(self, mode, work, value):
        self.settings.update(
            mode=mode,
            work=str(work),
            container=value["Id"],
            owner=value["Config"]["Labels"]["io.afterstate.runtime-owner"],
        )
        write_json(self.control, self.settings)

    def disable(self):
        self.settings["mode"] = "off"
        write_json(self.control, self.settings)

    def survivors(self, work):
        # The journal is a private test artifact, never an import or published result.
        journal = json.loads((work / "journal.json").read_text())
        owner = journal["identity"]["owner"]
        _, output = self.docker(
            "container",
            "ls",
            "-aq",
            "--no-trunc",
            "--filter",
            "label=io.afterstate.runtime-owner=" + owner,
        )
        values = output.split()
        self.known.update(values)
        return values, journal

    def check_peer(self):
        value = self.inspect(self.peer)
        require(value is not None and value["State"]["Running"], "peer was removed or stopped")
        _, output = self.docker("exec", self.peer, "cat", "/tmp/afterstate-acceptance-peer")
        require(output == self.peer_marker, "peer marker changed")

    def make_peer(self):
        _, output = self.docker(
            "run",
            "-d",
            "--network",
            "none",
            "--label",
            "io.afterstate.acceptance-peer=" + self.peer_marker,
            self.args.image,
            "sh",
            "-c",
            'printf %s "$1" > /tmp/afterstate-acceptance-peer; exec sleep infinity',
            "sh",
            self.peer_marker,
        )
        self.peer = output.strip()
        self.check_peer()

    def setup_transport(self):
        directory = self.root / "transport"
        directory.mkdir(mode=0o700)
        target = directory / "docker"
        shutil.copyfile(self.args.docker_fixture, target)
        target.chmod(0o700)
        self.disable()
        os.environ["AFTERSTATE_ACCEPTANCE_CONTROL"] = str(self.control)
        os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")

    def new_task(self, case, work, *, samples=1, fail_on_error=False):
        calls, connections = [], {}
        entered, cleanup_entered, cleanup_release = (
            asyncio.Event(),
            asyncio.Event(),
            asyncio.Event(),
        )
        primary = ValueError("controlled consumer " + case)
        binary = self.args.binary
        if case == "binary-unavailable":
            binary = self.root / "unavailable-core"
            shutil.copyfile(self.args.binary, binary)
            binary.chmod(0o700)

        @solver
        def setup():
            async def apply(state, generate):
                calls.append(("setup", state.sample_id))
                connection = await sandbox().connection()
                connections[state.sample_id] = self.capture(connection.container)
                if case == "setup-error":
                    raise primary
                state.metadata["consumer"] = {"preserved": 19}
                state.output = ModelOutput.from_content("mockllm/model", "answer")
                if case == "early-complete":
                    state.completed = True
                return state

            return apply

        @solver
        def solve():
            async def apply(state, generate):
                calls.append(("solver", state.sample_id))
                if case == "solver-error" or (case == "default-policy" and state.sample_id == 1):
                    raise primary
                if case == "cancelled-twice":
                    entered.set()
                    await asyncio.Future()
                if case == "denied":
                    result = await sandbox().exec(
                        ["chmod", "000", "/root/.cache"],
                        timeout=10,
                        timeout_retry=False,
                        user="root",
                    )
                    require(
                        result.returncode == 0,
                        "denied observation control could not restrict access",
                    )
                if case == "binary-unavailable":
                    binary.unlink()
                if case == "limit":
                    raise LimitExceededError("custom", value=1, limit=1)
                return state

            return apply

        @scorer(metrics=[mean()])
        def score():
            async def apply(state, target):
                calls.append(("scorer", state.sample_id))
                if case == "scorer-error":
                    raise primary
                return Score(value=7, answer=state.output.completion, metadata={"preserved": 23})

            return apply

        async def cleanup(state):
            calls.append(("cleanup", state.sample_id))
            if case in FAULTS:
                self.activate(case, work, connections[state.sample_id])
            if case == "cleanup-error":
                raise primary
            if case == "cancelled-twice":
                cleanup_entered.set()
                await cleanup_release.wait()

        task = Task(
            name="installed-consumer-" + case,
            dataset=[
                Sample(
                    id=index,
                    input="synthetic",
                    metadata={"original": True},
                    setup="exit 17" if case == "precallback-error" else None,
                )
                for index in range(1, samples + 1)
            ],
            setup=setup(),
            solver=solve(),
            scorer=score(),
            cleanup=cleanup,
            fail_on_error=fail_on_error,
        )
        return task, calls, connections, binary, entered, cleanup_entered, cleanup_release

    async def evaluate(self, task, work, case, binary=None, concurrency=1):
        return await evaluate_async(
            task,
            binary=binary or self.args.binary,
            work_dir=work,
            contract=contract(case),
            docker=OwnedDocker(self.args.image),
            model="mockllm/model",
            max_samples=concurrency,
        )

    def unchanged(self, task):
        fields = {
            name: getattr(task, name)
            for name in (
                "dataset",
                "setup",
                "solver",
                "scorer",
                "cleanup",
                "sandbox",
                "fail_on_error",
            )
        }
        samples = [row.model_dump() for row in task.dataset]

        def check():
            require(
                all(getattr(task, name) is value for name, value in fields.items()),
                "original Task changed",
            )
            require(
                [row.model_dump() for row in task.dataset] == samples, "original samples changed"
            )

        return check

    def check_logs(self, result, calls, case, count):
        require(
            len(result.logs) == 1 and not result.logs[0].stats.model_usage,
            "unexpected task logs or model usage",
        )
        samples = result.logs[0].samples
        require(samples is not None and len(samples) == count, "missing final samples")
        good_score = case not in (
            "setup-error",
            "solver-error",
            "scorer-error",
            "precallback-error",
        )
        expected = (
            [Score(value=7, answer="answer", metadata={"preserved": 23})] if good_score else []
        )
        for sample in samples:
            require(list((sample.scores or {}).values()) == expected, "ordinary score changed")
            if case not in ("setup-error", "precallback-error"):
                require(sample.output.completion == "answer", "ordinary output changed")
                require(
                    sample.metadata == {"original": True, "consumer": {"preserved": 19}},
                    "ordinary metadata changed",
                )
            if case in ("setup-error", "solver-error", "scorer-error"):
                require(
                    sample.error is not None
                    and sample.error.message == repr(ValueError("controlled consumer " + case)),
                    "consumer error changed",
                )
            if case == "limit":
                require(
                    sample.error is None and sample.limit is not None,
                    "public limit was not recorded",
                )
        expected_calls = {"setup": count, "solver": count, "scorer": count, "cleanup": count}
        if case == "setup-error":
            expected_calls.update(solver=0, scorer=0)
        if case == "solver-error":
            expected_calls["scorer"] = 0
        if case == "early-complete":
            expected_calls["solver"] = 0
        if case == "precallback-error":
            expected_calls = dict.fromkeys(expected_calls, 0)
        actual = Counter(name for name, _ in calls)
        require(
            all(actual[name] == value for name, value in expected_calls.items()),
            "consumer callback count changed",
        )
        return expected_calls, [
            score.value for sample in samples for score in (sample.scores or {}).values()
        ]

    async def ordinary(self, case):
        work = self.root / case
        task, calls, connections, binary, entered, cleanup_entered, cleanup_release = self.new_task(
            case, work
        )
        check_unchanged = self.unchanged(task)
        pending = asyncio.create_task(self.evaluate(task, work, case, binary))
        if case == "cancelled-twice":
            await asyncio.wait_for(entered.wait(), 90)
            pending.cancel()
            await asyncio.wait_for(cleanup_entered.wait(), 30)
            pending.cancel()
            cleanup_release.set()
            try:
                await pending
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError("caller cancellation was swallowed")
            check_unchanged()
            remaining, journal = self.survivors(work)
            require(not remaining, "cancelled evaluation left owned allocations")
            require(
                journal["state"]["original_status"] == "error"
                and not any(row["eligible"] for row in journal["state"]["result"]["entries"]),
                "cancelled evaluation committed success",
            )
            require(
                Counter(name for name, _ in calls) == Counter(setup=1, solver=1, cleanup=1),
                "cancelled callback count changed",
            )
            return {
                "case": case,
                "mechanism": "real_docker",
                "status": "passed",
                "cancelled": True,
                "owned_survivors": 0,
            }
        result = await pending
        check_unchanged()
        callback_counts, scores = self.check_logs(result, calls, case, 1)
        require(result.usable == (case == "resume"), "incorrect aggregate eligibility")
        expected_exit = {
            "resume": 0,
            "retained": 1,
            "denied": 3,
            "solver-error": 2,
            "scorer-error": 0,
            "cleanup-error": 2,
            "limit": 2,
        }.get(case)
        report = result.reports[0]["report"]
        require(
            (report["exit_code"] if report else None) == expected_exit,
            "unexpected Go report outcome",
        )
        remaining, journal = self.survivors(work)
        require(
            not remaining and journal["state"]["result"] == result.summary,
            "cleanup or durable result mismatch",
        )
        if connections:
            require(
                len({row["Id"] for row in connections.values()}) == len(connections),
                "sample allocation was reused",
            )
        return {
            "case": case,
            "mechanism": "public_limit_signal" if case == "limit" else "real_docker",
            "status": "passed",
            "scores": scores,
            "audit_exit": expected_exit,
            "usable": result.usable,
            "callbacks": callback_counts,
            "task_unchanged": True,
            "model_calls": 0,
            "owned_survivors": 0,
        }

    async def concurrent_repeat(self):
        task, calls, connections, *_ = self.new_task("concurrent-repeat", self.root, samples=2)
        check_unchanged = self.unchanged(task)
        previous_ids, previous_uuids = set(), set()
        for iteration in (1, 2):
            calls.clear()
            connections.clear()
            work = self.root / ("concurrent-repeat-" + str(iteration))
            result = await self.evaluate(task, work, "resume", concurrency=2)
            check_unchanged()
            self.check_logs(result, calls, "concurrent-repeat", 2)
            require(result.usable, "concurrent ordinary task was not usable")
            identifiers = {row["Id"] for row in connections.values()}
            uuids = {row.uuid for row in result.logs[0].samples}
            require(
                len(identifiers) == len(uuids) == 2
                and not previous_ids & identifiers
                and not previous_uuids & uuids,
                "repeated sample binding was reused",
            )
            remaining, _ = self.survivors(work)
            require(not remaining, "concurrent evaluation left allocations")
            previous_ids.update(identifiers)
            previous_uuids.update(uuids)
        return {
            "case": "concurrent-repeat",
            "mechanism": "real_docker",
            "status": "passed",
            "repetitions": 2,
            "samples": 2,
            "scores": [7, 7],
            "distinct_bindings": True,
            "task_unchanged": True,
            "model_calls": 0,
            "owned_survivors": 0,
        }

    async def fault(self, case):
        work = self.root / ("fault-" + case)
        task, calls, _, binary, *_ = self.new_task(case, work)
        check_unchanged = self.unchanged(task)
        offset = self.events.stat().st_size if self.events.exists() else 0
        try:
            result = await self.evaluate(task, work, case, binary)
            check_unchanged()
            callback_counts, scores = self.check_logs(result, calls, case, 1)
            require(
                not result.usable and result.reports[0]["cleanup"] == "error",
                "faulted disposal qualified",
            )
            remaining, journal = self.survivors(work)
            original = copy.deepcopy(journal["state"]["result"])
            require(
                bool(remaining) == (case != "disposal"),
                "fault did not leave the expected owned survivor",
            )
            with self.events.open() as stream:
                stream.seek(offset)
                events = [json.loads(line) for line in stream]
            require(
                any(
                    row["fault"] == "framework_disposal" and row["survivor_confirmed"]
                    for row in events
                ),
                "framework disposal fault was not exercised",
            )
            if case == "discovery":
                require(
                    any(row["fault"] == "independent_discovery" for row in events),
                    "independent discovery fault was not exercised",
                )
            else:
                removals = [row for row in events if row["fault"] == "emergency_removal"]
                require(
                    removals and all(row["failed_disposal_durable"] for row in removals),
                    "removal preceded durable disposal failure",
                )
                require(
                    all(row["blocked"] == (case == "removal") for row in removals),
                    "wrong emergency removal fault",
                )
            self.disable()
            for _ in range(2):
                cleanup = await recover(work)
                require(
                    cleanup.status == "complete" and cleanup.recovery == "complete",
                    "public recovery failed",
                )
            remaining, recovered = self.survivors(work)
            require(
                not remaining and recovered["state"]["result"] == original and not result.usable,
                "recovery changed the original failed result",
            )
            self.check_peer()
            return {
                "case": case,
                "mechanism": "injected_docker_transport",
                "status": "passed",
                "scores": scores,
                "callbacks": callback_counts,
                "usable": False,
                "framework_survivor_verified": True,
                "durable_failure_before_removal": case != "discovery",
                "recovery": "complete",
                "peer_preserved": True,
                "model_calls": 0,
                "owned_survivors": 0,
            }
        finally:
            self.disable()

    async def default_policy(self):
        # The policy baseline has equivalent callbacks without container commands.
        work = self.root / "default-policy"
        task, calls, _, *_ = self.new_task("default-policy", work, fail_on_error=None)
        check_unchanged = self.unchanged(task)
        audited = await self.evaluate(task, work, "default-policy")
        check_unchanged()
        audit_calls = Counter(name for name, _ in calls)
        baseline_calls = []

        @solver
        def baseline_setup():
            async def apply(state, generate):
                baseline_calls.append(("setup", state.sample_id))
                state.output = ModelOutput.from_content("mockllm/model", "answer")
                state.metadata["consumer"] = {"preserved": 19}
                return state

            return apply

        @solver
        def baseline_solver():
            async def apply(state, generate):
                baseline_calls.append(("solver", state.sample_id))
                if state.sample_id == 1:
                    raise ValueError("controlled consumer default-policy")
                return state

            return apply

        @scorer(metrics=[mean()])
        def score():
            async def apply(state, target):
                baseline_calls.append(("scorer", state.sample_id))
                return Score(value=7, answer="answer", metadata={"preserved": 23})

            return apply

        async def baseline_cleanup(state):
            baseline_calls.append(("cleanup", state.sample_id))

        baseline = Task(
            name="consumer-default-baseline",
            dataset=[row.model_copy(deep=True) for row in task.dataset],
            setup=baseline_setup(),
            solver=baseline_solver(),
            scorer=score(),
            cleanup=baseline_cleanup,
        )
        logs = await eval_async(
            baseline,
            model="mockllm/model",
            epochs=1,
            retry_on_error=0,
            task_retry_attempts=0,
            checkpoint=False,
            max_samples=1,
            max_tasks=1,
            fail_on_error=None,
            log_dir=str(self.root / "default-baseline-logs"),
            log_format="json",
            log_samples=True,
            log_model_api=False,
            log_realtime=False,
            sample_shuffle=False,
            ctl_server=False,
            acp_server=False,
            notification=False,
        )

        def project(values):
            return [
                (
                    log.status,
                    [
                        (
                            row.id,
                            row.error is not None,
                            row.scores,
                            row.output.completion,
                            row.output.metadata,
                            row.metadata,
                        )
                        for row in log.samples or []
                    ],
                )
                for log in values
            ]

        require(
            len(logs) == 1 and logs[0].status == "error",
            "ordinary Inspect did not apply its default failure policy",
        )
        require(project(audited.logs) == project(logs), "default Inspect failure policy changed")
        require(
            audit_calls == Counter(name for name, _ in baseline_calls),
            "default callback policy changed",
        )
        remaining, _ = self.survivors(work)
        require(not remaining and not audited.usable, "default failure qualified or leaked")
        return {
            "case": "default-policy",
            "mechanism": "public_inspect_baseline",
            "status": "passed",
            "ordinary_policy_preserved": True,
            "task_unchanged": True,
            "owned_survivors": 0,
        }

    async def abandoned(self):
        work = self.root / "abandoned"
        binary = self.root / "abandoned-core"
        shutil.copyfile(self.args.binary, binary)
        binary.chmod(0o700)
        ready = self.root / "abandoned-ready.json"
        output = (self.root / "abandoned-child.log").open("wb")
        command = [
            sys.executable,
            "-I",
            str(Path(__file__).resolve()),
            "--abandon-child",
            "--binary",
            str(binary),
            "--work-dir",
            str(work),
            "--output",
            str(ready),
            "--base-python",
            str(self.args.base_python),
            "--image",
            self.args.image,
            "--docker",
            str(self.args.docker),
        ]
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 90
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            require(ready.exists(), "abandoned child did not enter its solver")
            identity = json.loads(ready.read_text())
            self.capture(identity["container"])
            try:
                await recover(work)
            except RuntimeError:
                pass
            else:
                raise AssertionError("recovery accepted an active evaluation")
            self.check_peer()
            process.kill()
            process.wait(timeout=20)
            binary.unlink()
            remaining, before = self.survivors(work)
            require(
                remaining and before["state"]["original_status"] == "pending",
                "hard interruption did not leave a pending owned allocation",
            )
            for iteration in (1, 2):
                process_recovery = await asyncio.create_subprocess_exec(
                    str(self.args.base_python),
                    "-I",
                    "-c",
                    BASE_RECOVERY,
                    str(work),
                    self.origin["wheel_sha256"],
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    async with asyncio.timeout(150):
                        stdout, stderr = await process_recovery.communicate()
                except BaseException:
                    if process_recovery.returncode is None:
                        process_recovery.kill()
                        await process_recovery.wait()
                    raise
                (self.root / ("base-recovery-" + str(iteration) + ".log")).write_bytes(stderr)
                require(process_recovery.returncode == 0, "base-only public recovery failed")
                base_result = json.loads(stdout)
                require(
                    base_result["status"] == "complete"
                    and base_result["recovery"] == "complete"
                    and base_result["inspect_absent"]
                    and base_result["record_verified"]
                    and base_result["wheel_sha256"] == self.origin["wheel_sha256"],
                    "base-only recovery provenance or outcome mismatch",
                )
            remaining, after = self.survivors(work)
            require(
                not remaining
                and after["state"]["original_status"] == "pending"
                and after["state"]["result"] is None,
                "abandoned recovery invented an audit result",
            )
            self.check_peer()
            return {
                "case": "abandoned-recovery",
                "mechanism": "hard_process_interruption",
                "status": "passed",
                "active_recovery_rejected": True,
                "binary_absent": True,
                "inspect_absent": True,
                "base_record_verified": True,
                "idempotent": True,
                "peer_preserved": True,
                "audit_result_created": False,
                "owned_survivors": 0,
            }
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=20)
            output.close()

    def emergency_cleanup(self):
        self.disable()
        for directory in self.root.iterdir():
            if directory.is_dir() and (directory / "journal.json").is_file():
                self.survivors(directory)
        for identifier in self.known:
            value = self.inspect(identifier)
            if value is not None:
                require(
                    value["Config"]["Labels"].get("io.afterstate.runtime-owner"),
                    "cleanup ownership changed",
                )
                self.docker("container", "rm", "-f", identifier)
        if self.peer:
            value = self.inspect(self.peer)
            if value is not None:
                require(
                    value["Config"]["Labels"].get("io.afterstate.acceptance-peer")
                    == self.peer_marker,
                    "peer ownership changed",
                )
                self.docker("container", "rm", "-f", self.peer)
        for identifier in self.known:
            require(self.inspect(identifier) is None, "fixture removal left an owned container")
        for directory in self.root.iterdir():
            if directory.is_dir() and (directory / "journal.json").is_file():
                remaining, _ = self.survivors(directory)
                require(not remaining, "fixture removal left an owner allocation")
        if self.peer:
            require(self.inspect(self.peer) is None, "fixture removal left the peer container")

    async def run(self):
        checked = subprocess.run(
            [
                str(self.args.base_python),
                "-I",
                "-c",
                BASE_RECOVERY,
                "--preflight",
                self.origin["wheel_sha256"],
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
        (self.root / "base-preflight.log").write_bytes(checked.stderr)
        require(checked.returncode == 0, "base-only installed package preflight failed")
        checked_origin = json.loads(checked.stdout)
        require(
            checked_origin["status"] == "ready"
            and checked_origin["inspect_absent"]
            and checked_origin["record_verified"],
            "base-only origin verification failed",
        )
        self.base_origin = {
            "isolated": True,
            "installed_distribution": True,
            "record_verified": True,
            "inspect_absent": True,
            "wheel_sha256": checked_origin["wheel_sha256"],
        }
        self.setup_transport()
        try:
            self.make_peer()
            cases = list(CORE) if self.args.suite in ("all", "core") else []
            cases += list(FAULTS) if self.args.suite in ("all", "faults") else []
            if self.args.suite in ("all", "recovery"):
                cases.append("abandoned-recovery")
            for case in cases:
                self.active_case = case
                if case == "concurrent-repeat":
                    result = await self.concurrent_repeat()
                elif case == "default-policy":
                    result = await self.default_policy()
                elif case in FAULTS:
                    result = await self.fault(case)
                elif case == "abandoned-recovery":
                    result = await self.abandoned()
                else:
                    result = await self.ordinary(case)
                self.results.append(result)
                self.check_peer()
        finally:
            self.emergency_cleanup()


def verify_cleanup_controls(root):
    # These bounded command responses test the harness oracle, not Docker behavior.
    class ControlledHarness(Harness):
        def __init__(self, directory, mode, peer=False):
            super().__init__(argparse.Namespace(work_dir=directory, docker=Path("/unused")), {})
            self.mode = mode
            self.commands = 0
            self.identifier = "a" * 64
            self.known = set() if peer else {self.identifier}
            if peer:
                self.peer = self.identifier

        def docker(self, *arguments, missing=False):
            self.commands += 1
            require(self.commands <= 16, "cleanup control exceeded its command bound")
            if arguments[:2] == ("container", "inspect"):
                if self.mode in ("inspect-error", "list-error", "confirmed-absent"):
                    return 1, ""
                return 0, json.dumps(
                    [
                        {
                            "Id": self.identifier,
                            "Config": {
                                "Labels": {
                                    "io.afterstate.runtime-owner": "controlled-owner",
                                    "io.afterstate.acceptance-peer": self.peer_marker,
                                }
                            },
                        }
                    ]
                )
            if arguments[:2] == ("container", "ls"):
                require(self.mode != "list-error", "Docker fixture command failed")
                values = (
                    []
                    if self.mode == "confirmed-absent"
                    else [{"ID": self.identifier, "Names": "controlled-container"}]
                )
                return 0, "\n".join(json.dumps(value) for value in values)
            require(
                arguments[:3] == ("container", "rm", "-f"), "unexpected cleanup control command"
            )
            return 0, ""

    directory = root / "cleanup-controls"
    directory.mkdir(mode=0o700)
    expectations = (
        ("inspect-error", False, "Docker fixture inspection failed"),
        ("inspect-error", True, "Docker fixture inspection failed"),
        ("list-error", False, "Docker fixture command failed"),
        ("list-error", True, "Docker fixture command failed"),
        ("owned-survivor", False, "fixture removal left an owned container"),
        ("peer-survivor", True, "fixture removal left the peer container"),
    )
    for ordinal, (mode, peer, expected) in enumerate(expectations):
        work = directory / str(ordinal)
        work.mkdir(mode=0o700)
        controlled = ControlledHarness(work, mode, peer)
        try:
            controlled.emergency_cleanup()
        except AssertionError as error:
            require(str(error) == expected, "cleanup control failed at an unexpected check")
        else:
            raise AssertionError("cleanup control accepted an unverified absence")
    missing = ControlledHarness(directory, "confirmed-absent")
    require(missing.inspect(missing.identifier) is None, "confirmed absence was rejected")
    return {
        "mechanism": "injected_fixture_responses",
        "inspect_error_rejected": True,
        "list_error_rejected": True,
        "owned_survivor_rejected": True,
        "peer_survivor_rejected": True,
        "confirmed_absence_accepted": True,
    }


async def abandon_child(args):
    @solver
    def wait():
        async def apply(state, generate):
            connection = await sandbox().connection()
            write_json(args.output, {"container": connection.container})
            await asyncio.Future()

        return apply

    await evaluate_async(
        Task(name="consumer-abandoned", dataset=[Sample(id=1, input="synthetic")], solver=wait()),
        binary=args.binary,
        work_dir=args.work_dir,
        contract=contract("resume"),
        docker=OwnedDocker(args.image),
        model="mockllm/model",
    )


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--docker", type=Path, required=True)
    parser.add_argument("--base-python", type=Path, required=True)
    parser.add_argument("--image", default=IMAGE)
    parser.add_argument("--docker-fixture", type=Path)
    parser.add_argument("--forbid-root", action="append", type=Path, default=[])
    parser.add_argument("--suite", choices=("all", "core", "faults", "recovery"), default="all")
    parser.add_argument("--abandon-child", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args()


def main():
    args = arguments()
    for name in ("binary", "work_dir", "output", "docker", "base_python"):
        value = getattr(args, name)
        require(value.is_absolute(), "all artifact and executable paths must be absolute")
    if args.abandon_child:
        asyncio.run(abandon_child(args))
        return
    require(args.forbid_root, "at least one forbidden source root is required")
    forbidden = [path.resolve() for path in args.forbid_root]
    origin = installed_origin(forbidden)
    require(
        args.docker_fixture is not None
        and args.docker_fixture.is_absolute()
        and args.docker_fixture.is_file(),
        "copied Docker fixture is required",
    )
    require(
        not any(args.docker_fixture.resolve().is_relative_to(root) for root in forbidden),
        "Docker fixture must be copied outside the checkout",
    )
    require(os.environ.get("DOCKER_HOST") == ENDPOINT, "explicit local Docker endpoint is required")
    require(not args.work_dir.exists(), "work directory must be new")
    args.work_dir.mkdir(mode=0o700)
    artifact = {
        "schema": "afterstate/inspect-consumer-acceptance/v1",
        "status": "error",
        "package_version": importlib.metadata.version("haawklabs-afterstate"),
        "inspect_version": importlib.metadata.version("inspect-ai"),
        "python_version": platform.python_version(),
        "platform": sys.platform,
        "architecture": platform.machine(),
        "origin": origin,
        "cases": [],
    }
    artifact["wheel_sha256"] = origin["wheel_sha256"]
    artifact["binary_sha256"] = hashlib.sha256(args.binary.read_bytes()).hexdigest()
    harness = Harness(args, origin)
    try:
        artifact["cleanup_controls"] = verify_cleanup_controls(args.work_dir)
        asyncio.run(harness.run())
        artifact["final_cleanup_verified"] = True
        require(
            installed_origin(forbidden) == origin, "installed distribution changed during the run"
        )
        require(
            hashlib.sha256(args.binary.read_bytes()).hexdigest() == artifact["binary_sha256"],
            "core executable changed during the run",
        )
        artifact["status"] = "passed"
    finally:
        artifact["cases"] = harness.results
        if harness.base_origin is not None:
            artifact["base_origin"] = harness.base_origin
        if artifact["status"] != "passed":
            artifact["failed_case"] = harness.active_case
        write_json(args.output, artifact)
    print(json.dumps(artifact, sort_keys=True))


if __name__ == "__main__":
    main()

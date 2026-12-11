"""Measure matched local Inspect evaluations through installed public APIs."""

import argparse
import asyncio
import base64
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import statistics
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

import afterstate
import afterstate.inspect
from afterstate import Client
from afterstate.inspect import OwnedDocker, evaluate_async, recover
from inspect_ai import Task, eval_async
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput
from inspect_ai.scorer import Score, mean, scorer
from inspect_ai.solver import solver
from inspect_ai.util import SandboxEnvironmentSpec, sandbox

ENDPOINT = "unix:///var/run/docker.sock"
OWNER_LABEL = "io.afterstate.overhead-owner"
IMAGE = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"
CONTRACT = {
    "version": "afterstate/v1",
    "operation": "resume",
    "rules": [
        {"probe": "tmp_visible", "expectation": "retain"},
        {"probe": "tmp_hidden", "expectation": "retain"},
    ],
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


async def docker(*args, explicit=True):
    command = ["docker", "--host", ENDPOINT] if explicit else ["docker"]
    child = await asyncio.create_subprocess_exec(
        *command, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        output, errors = await asyncio.wait_for(child.communicate(), timeout=30)
        if child.returncode or len(output) > 1 << 20 or len(errors) > 1 << 16:
            raise RuntimeError("Docker verification failed")
        return output
    finally:
        if child.returncode is None:
            child.kill()
        await child.wait()


async def daemon():
    explicit = await docker("info", "--format", "{{.ID}} {{.OSType}}")
    ambient = await docker("info", "--format", "{{.ID}} {{.OSType}}", explicit=False)
    if explicit != ambient or not explicit.endswith(b" linux\n"):
        raise RuntimeError("Docker endpoint mismatch")
    return explicit


def policy(value, image):
    host = value["HostConfig"]
    if (
        re.fullmatch(r"[a-f0-9]{64}", value["Id"]) is None
        or value["Config"]["Image"] != image
        or value["Mounts"]
        or host["Privileged"]
        or host["NetworkMode"] != "none"
        or host["Memory"] != 256 * 1024 * 1024
        or host["NanoCpus"] != 1_000_000_000
        or host["PidsLimit"] != 128
        or host["PidMode"] not in ("", "private")
        or host["IpcMode"] not in ("private", "shareable")
        or not {"DAC_OVERRIDE", "DAC_READ_SEARCH"}
        <= {item.removeprefix("CAP_") for item in host["CapDrop"] or []}
    ):
        raise RuntimeError("Container policy mismatch")


async def inspect_container(name):
    values = json.loads(await docker("container", "inspect", name))
    if not isinstance(values, list) or len(values) != 1:
        raise RuntimeError("Container identity unavailable")
    return values[0]


async def identities(*filters):
    args = ["container", "ls", "-aq", "--no-trunc"]
    for value in filters:
        args.extend(("--filter", value))
    values = (await docker(*args)).decode("ascii").split()
    if len(set(values)) != len(values) or any(
        re.fullmatch(r"[a-f0-9]{64}", value) is None for value in values
    ):
        raise RuntimeError("Container identity unavailable")
    return values


def baseline_config(image, owner):
    return {
        "services": {
            "default": {
                "image": image,
                "command": ["sleep", "infinity"],
                "network_mode": "none",
                "cap_drop": ["DAC_OVERRIDE", "DAC_READ_SEARCH"],
                "mem_limit": "256m",
                "cpus": 1,
                "pids_limit": 128,
                "stop_grace_period": "1s",
                "labels": {OWNER_LABEL: owner},
            }
        }
    }


@solver
def double_integer():
    async def solve(state, generate):
        result = await sandbox().exec(
            ["python", "-c", "import sys; print(int(sys.argv[1]) * 2)", state.input],
            timeout=15,
            timeout_retry=False,
        )
        if result.returncode:
            raise RuntimeError("Local calculation failed")
        state.output = ModelOutput.from_content("mockllm/model", result.stdout.strip())
        state.output.choices[0].message.id = f"answer-{state.sample_id}"
        state.metadata["calculation"] = "double"
        return state

    return solve


@scorer(metrics=[mean()])
def correct_answer():
    async def score(state, target):
        return Score(
            value=7 if state.output.completion == target.text else 0,
            metadata={"rule": "exact"},
        )

    return score


def task_for(image, records):
    @solver
    def capture_identity():
        async def setup(state, generate):
            result = await sandbox().exec(["cat", "/etc/hostname"], timeout=15)
            if result.returncode or state.sample_id in records:
                raise RuntimeError("Unexpected sample connection")
            value = await inspect_container(result.stdout.strip())
            policy(value, image)
            if not value["State"]["Running"]:
                raise RuntimeError("Sample container is not running")
            if any([await identities(f"id={identifier}") for identifier in records.values()]):
                raise RuntimeError("Prior sample still exists during serial handoff")
            records[state.sample_id] = value["Id"]
            return state

        return setup

    return Task(
        name="inspect-overhead",
        dataset=[
            Sample(id=1, input="5", target="10", metadata={"fixture": "integer_double"}),
            Sample(id=2, input="8", target="16", metadata={"fixture": "integer_double"}),
        ],
        setup=capture_identity(),
        solver=double_integer(),
        scorer=correct_answer(),
    )


def outcomes(logs):
    if len(logs) != 1 or logs[0].status != "success" or logs[0].stats.model_usage:
        raise RuntimeError("Evaluation or mock-model verification failed")
    samples = sorted(logs[0].samples or [], key=lambda sample: sample.id)
    if [sample.id for sample in samples] != [1, 2] or any(
        sample.error is not None or sample.limit is not None for sample in samples
    ):
        raise RuntimeError("Evaluation coverage incomplete")
    result = [
        {
            "scores": {key: score.model_dump(mode="json") for key, score in sample.scores.items()},
            "output": sample.output.model_dump(mode="json"),
            "metadata": sample.metadata,
        }
        for sample in samples
    ]
    if [sample.scores["correct_answer"].value for sample in samples] != [7, 7]:
        raise RuntimeError("Unexpected task score")
    if [sample.output.completion for sample in samples] != ["10", "16"]:
        raise RuntimeError("Unexpected task output")
    return result


async def trial(mode, path, args, expected_daemon):
    path.mkdir(mode=0o700)
    owner, records = uuid.uuid4().hex, {}
    task = task_for(args.image, records)
    if mode == "baseline":
        (path / "ownership.json").write_text(json.dumps({"owner": owner, "image": args.image}))
        for ordinal, sample in enumerate(task.dataset, 1):
            config = path / f"sample-{ordinal}-compose.yaml"
            config.write_text(json.dumps(baseline_config(args.image, owner)))
            sample.sandbox = SandboxEnvironmentSpec("docker", str(config))
    clean = False
    try:
        if await daemon() != expected_daemon:
            raise RuntimeError("Docker daemon changed")
        started = time.perf_counter()
        if mode != "baseline":
            result = await evaluate_async(
                task,
                binary=args.binary,
                work_dir=path / "audit",
                contract=CONTRACT,
                docker=OwnedDocker(image=args.image),
                enforce_disposal=(mode == "enforced"),
                model="mockllm/model",
                max_samples=1,
            )
            elapsed = time.perf_counter() - started
            if not result.usable:
                raise RuntimeError("Audit did not complete successfully")
            if mode == "enforced" and (
                result.admission["phase"] != "closed"
                or result.admission["counts"] != {"verified": 2, "failed": 0, "unknown": 0}
            ):
                raise RuntimeError("Serial admission did not verify both disposals")
            if mode == "audited" and result.admission is not None:
                raise RuntimeError("Audit-only unexpectedly enabled disposal enforcement")
            logs = result.logs
            (path / "audit-summary.json").write_text(json.dumps(result.summary))
        else:
            logs = await eval_async(
                task,
                model="mockllm/model",
                epochs=1,
                retry_on_error=0,
                task_retry_attempts=0,
                checkpoint=False,
                sandbox_cleanup=True,
                sandbox_prebuilt=True,
                max_samples=1,
                max_sandboxes=1,
                max_tasks=1,
                fail_on_error=False,
                score_on_error=False,
                log_dir=str(path / "logs"),
                log_format="json",
                log_samples=True,
                log_header_only=False,
                log_model_api=False,
                log_shared=False,
                log_realtime=False,
                sample_shuffle=False,
                run_samples=True,
                score=True,
                ctl_server=False,
                acp_server=False,
                notification=False,
            )
            elapsed = time.perf_counter() - started
        if len(records) != 2 or len(set(records.values())) != 2:
            raise RuntimeError("Serial sample bindings incomplete")
        values = outcomes(logs)
        if await daemon() != expected_daemon:
            raise RuntimeError("Docker daemon changed")
        if any([await identities(f"id={identifier}") for identifier in records.values()]):
            raise RuntimeError("Framework disposal left a sample container")
        if mode == "baseline" and await identities(f"label={OWNER_LABEL}={owner}"):
            raise RuntimeError("Framework disposal left an owned container")
        clean = True
        return elapsed, values
    finally:
        (path / "connections.json").write_text(json.dumps(records))
        if not clean:
            if await daemon() != expected_daemon:
                raise RuntimeError("Cleanup daemon mismatch")
            if mode != "baseline" and (path / "audit").exists():
                recovered = await recover(path / "audit")
                if recovered.status != "complete":
                    raise RuntimeError("Owned recovery incomplete")
            if mode == "baseline":
                for identifier in await identities(f"label={OWNER_LABEL}={owner}"):
                    value = await inspect_container(identifier)
                    policy(value, args.image)
                    if (
                        value["Id"] != identifier
                        or value["Config"]["Labels"].get(OWNER_LABEL) != owner
                    ):
                        raise RuntimeError("Cleanup ownership mismatch")
                    await docker("container", "rm", "-f", identifier)
                if await identities(f"label={OWNER_LABEL}={owner}"):
                    raise RuntimeError("Owned recovery incomplete")
            if any([await identities(f"id={identifier}") for identifier in records.values()]):
                raise RuntimeError("Owned recovery left a sample container")


def package_provenance():
    distribution = importlib.metadata.distribution("afterstate")
    root = Path(distribution.locate_file("afterstate")).resolve()
    for module in (afterstate, afterstate.inspect):
        if not Path(module.__file__).resolve().is_relative_to(root):
            raise RuntimeError("Afterstate import did not come from the installed distribution")
    direct = json.loads(distribution.read_text("direct_url.json") or "{}")
    wheel_hash = direct.get("archive_info", {}).get("hashes", {}).get("sha256")
    if (
        not isinstance(wheel_hash, str)
        or re.fullmatch(r"[a-f0-9]{64}", wheel_hash) is None
        or not direct.get("url", "").startswith("file:")
        or not direct["url"].endswith(".whl")
    ):
        raise RuntimeError("Install a local wheel with recorded SHA256 provenance")
    files = {}
    for item in distribution.files or []:
        if not str(item).startswith("afterstate/") or not str(item).endswith(".py"):
            continue
        content = Path(distribution.locate_file(item)).read_bytes()
        recorded = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=")
        if item.hash is None or item.hash.mode != "sha256" or item.hash.value != recorded.decode():
            raise RuntimeError("Installed package differs from its wheel record")
        files[str(item)] = digest(content)
    if not files:
        raise RuntimeError("Installed package files unavailable")
    return {
        "afterstate_version": distribution.version,
        "wheel_sha256": wheel_hash,
        "installed_python_files_sha256": digest(json.dumps(files, sort_keys=True).encode()),
    }


def summary(values):
    return {
        "min_seconds": min(values),
        "median_seconds": statistics.median(values),
        "max_seconds": max(values),
    }


async def main(args):
    if os.environ.get("DOCKER_HOST") != ENDPOINT or any(
        key in os.environ
        for key in ("DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")
    ):
        raise RuntimeError(
            "Require the explicit local Docker endpoint without context or TLS overrides"
        )
    if importlib.metadata.version("inspect-ai") != "0.3.297":
        raise RuntimeError("Inspect 0.3.297 is required")
    if (
        platform.system() != "Linux"
        or re.fullmatch(r"[a-z0-9./:_-]+@sha256:[a-f0-9]{64}", args.image) is None
    ):
        raise RuntimeError("Require Linux and a digest-pinned image")
    if args.output.exists():
        raise RuntimeError("Output file must not already exist")
    provenance = package_provenance()
    client = await Client.create_async(args.binary)
    provenance.update(
        binary_sha256=digest(args.binary.read_bytes()), core_version=client.core_version
    )
    provenance["measurement_script_sha256"] = digest(Path(__file__).read_bytes())
    expected_daemon = await daemon()
    await docker("image", "inspect", args.image)
    resources = (await docker("info", "--format", "{{.NCPU}} {{.MemTotal}}")).decode().split()
    versions = {
        "python": platform.python_version(),
        "inspect": importlib.metadata.version("inspect-ai"),
        "docker_engine": (await docker("version", "--format", "{{.Server.Version}}"))
        .decode()
        .strip(),
        "docker_compose": (await docker("compose", "version", "--short")).decode().strip(),
    }
    os.umask(0o077)
    args.work_dir.mkdir(mode=0o700)
    timings, expected, warmups = {"baseline": [], "audited": [], "enforced": []}, None, {}
    try:
        for mode in ("baseline", "audited", "enforced"):
            elapsed, values = await trial(
                mode, args.work_dir / f"warmup-{mode}", args, expected_daemon
            )
            expected = values if expected is None else expected
            if values != expected:
                raise RuntimeError("Warmup scores, outputs or metadata differ")
            warmups[mode] = elapsed
        pairs = []
        for repetition in range(1, 4):
            order = ("baseline", "audited", "enforced")
            order = order[repetition - 1 :] + order[: repetition - 1]
            pair = {"repetition": repetition, "order": list(order)}
            for mode in order:
                elapsed, values = await trial(
                    mode, args.work_dir / f"repeat-{repetition}-{mode}", args, expected_daemon
                )
                if values != expected:
                    raise RuntimeError("Measured scores, outputs or metadata differ")
                timings[mode].append(elapsed)
                pair[f"{mode}_seconds"] = elapsed
            pair["added_seconds"] = pair["audited_seconds"] - pair["baseline_seconds"]
            pair["ratio"] = pair["audited_seconds"] / pair["baseline_seconds"]
            pair["enforced_added_seconds"] = pair["enforced_seconds"] - pair["baseline_seconds"]
            pairs.append(pair)
        if digest(args.binary.read_bytes()) != provenance["binary_sha256"] or any(
            provenance[key] != value for key, value in package_provenance().items()
        ):
            raise RuntimeError("Measurement artifacts changed during the run")
        result = {
            "schema": "afterstate-inspect-admission-overhead/v1",
            "status": "pass",
            "measured_at_utc": datetime.now(timezone.utc).isoformat(),
            "provenance": provenance,
            "versions": versions,
            "platform": {
                "system": platform.system(),
                "architecture": platform.machine(),
                "kernel": platform.release(),
                "docker_cpus": int(resources[0]),
                "docker_memory_bytes": int(resources[1]),
            },
            "workload": {
                "image": args.image,
                "samples": 2,
                "concurrency": 1,
                "warmups_per_mode": 1,
                "measured_repetitions_per_mode": 3,
                "cpus_per_container": 1,
                "memory_bytes_per_container": 256 * 1024 * 1024,
                "pids_per_container": 128,
                "network": "none",
                "model_calls": 0,
            },
            "warmup_seconds": warmups,
            "pairs": pairs,
            "baseline": summary(timings["baseline"]),
            "audited": summary(timings["audited"]),
            "enforced": summary(timings["enforced"]),
            "enforced_added": summary([pair["enforced_added_seconds"] for pair in pairs]),
            "paired_added": summary([pair["added_seconds"] for pair in pairs]),
            "paired_ratio": {
                "min": min(pair["ratio"] for pair in pairs),
                "median": statistics.median(pair["ratio"] for pair in pairs),
                "max": max(pair["ratio"] for pair in pairs),
            },
            "checks": {
                "identical_scores_outputs_metadata": True,
                "distinct_serial_containers": True,
                "prior_absent_before_successor_setup": True,
                "enforced_disposals_verified": True,
                "owned_cleanup_verified": True,
                "installed_public_api_only": True,
            },
        }
        with args.output.open("x") as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write("\n")
        print(
            json.dumps(
                {
                    "status": "pass",
                    "baseline": result["baseline"],
                    "audited": result["audited"],
                    "enforced": result["enforced"],
                }
            )
        )
        return 0
    except BaseException:
        (args.work_dir / "failure.txt").write_text(traceback.format_exc())
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--image", default=IMAGE)
    arguments = parser.parse_args()
    arguments.binary = arguments.binary.resolve(strict=True)
    arguments.work_dir = arguments.work_dir.absolute()
    arguments.output = arguments.output.absolute()
    try:
        raise SystemExit(asyncio.run(main(arguments)))
    except Exception:
        print("overhead measurement failed; private evidence retained", file=sys.stderr)
        raise SystemExit(1) from None

"""Run real framework lifecycle controls and evaluate evidence after disposal."""

import argparse
import asyncio
import contextlib
import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import tempfile
import traceback
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
IMAGE = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"
LABEL = "io.afterstate.platform-session"
CASES = (
    "noop",
    "visible",
    "files",
    "file-contract",
    "retained-session",
    "denied-observation",
    "recreate",
    "interrupted-exec",
)


def decode(text):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate platform evidence field")
            result[key] = value
        return result

    return json.loads(text, object_pairs_hook=unique)


def docker(*args):
    return (
        subprocess.run(
            ["docker", "--host", "unix:///var/run/docker.sock", *args],
            capture_output=True,
            check=True,
            timeout=45,
        )
        .stdout.decode()
        .strip()
    )


def allocations(token):
    if not re.fullmatch("[a-f0-9]{32}", token):
        raise ValueError("invalid resource owner")
    return docker(
        "container", "ls", "-aq", "--no-trunc", "--filter", f"label={LABEL}={token}"
    ).split()


def configuration(service, token):
    return {
        "services": {
            service: {
                "image": IMAGE,
                "command": ["sleep", "infinity"],
                "network_mode": "none",
                "cap_drop": ["DAC_OVERRIDE", "DAC_READ_SEARCH"],
                "mem_limit": "256m",
                "cpus": 1,
                "pids_limit": 128,
                "labels": {LABEL: token},
            }
        }
    }


class Session:
    """A disposable framework environment, with discovery outside framework bookkeeping."""

    def __init__(self, root):
        self.root = root
        root.mkdir(mode=0o700)
        self.token = uuid.uuid4().hex
        (root / "ownership.json").write_text(json.dumps({"label": LABEL, "token": self.token}))
        self.generation = None

    def bind(self):
        ids = allocations(self.token)
        if len(ids) != 1:
            raise RuntimeError("framework allocation is not unique")
        container = decode(docker("container", "inspect", ids[0]))[0]
        host = container["HostConfig"]
        if (
            host["Privileged"]
            or host["NetworkMode"] != "none"
            or container["Mounts"]
            or not {"DAC_OVERRIDE", "DAC_READ_SEARCH"}
            <= {value.removeprefix("CAP_") for value in host["CapDrop"] or []}
        ):
            raise RuntimeError("framework fixture isolation differs from its configuration")
        self.generation = hashlib.sha256(ids[0].encode()).hexdigest()[:32]
        (self.root / "allocation.json").write_text(json.dumps({"container": ids[0]}))

    async def checked(self, argv):
        code, output = await self.execute(argv)
        if code != 0:
            raise RuntimeError("framework command failed")
        return output

    async def install(self, binary, owner, manifest=None):
        await self.checked(["mkdir", "-m", "700", "/afterstate"])
        await self.checked(["mkdir", "-p", "/root/.cache"])
        await self.write("/afterstate/bin", binary.read_bytes())
        await self.checked(["chmod", "700", "/afterstate/bin"])
        await self.write("/afterstate/owner", owner.encode())
        if manifest is not None:
            await self.write("/afterstate/manifest.json", manifest)

    @classmethod
    async def finalize(cls):
        pass

    async def dispose(self):
        try:
            await asyncio.wait_for(self.stop(), 60)
            if allocations(self.token):
                raise RuntimeError("framework left an allocation after disposal")
        finally:
            # Emergency cleanup does not turn a failed framework cleanup into a pass.
            for identifier in allocations(self.token):
                docker("container", "rm", "-f", identifier)


async def interrupt(session):
    task = asyncio.create_task(session.checked(["sh", "-c", "touch /afterstate/waiting; sleep 30"]))
    try:
        async with asyncio.timeout(10):
            while True:
                if task.done():
                    raise RuntimeError("command exited before interruption")
                code, _ = await session.execute(["test", "-f", "/afterstate/waiting"])
                if code == 0:
                    break
                await asyncio.sleep(0.01)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            return
        raise RuntimeError("framework did not acknowledge cancellation")
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def evidence(contract, owner, source, destination, before, after, interrupted):
    normalized = {
        "version": contract["version"],
        "operation": contract["operation"],
        "rules": sorted(contract["rules"], key=lambda rule: rule["probe"]),
    }
    fingerprint = hashlib.sha256(json.dumps(normalized, separators=(",", ":")).encode()).hexdigest()
    document = {
        "version": "afterstate/v1",
        "contract": contract,
        "source": source,
        "destination": destination,
    }
    attempt = uuid.uuid4().hex
    for index, (name, phase) in enumerate(
        [
            ("prepared", "prepared"),
            ("transition", "transitioned"),
            ("observed", "observed"),
            ("cleanup", "cleaned"),
        ]
    ):
        document[name] = {
            "binding": {
                "session": owner,
                "attempt": attempt,
                "contract": fingerprint,
                "generation": source if index == 0 else destination,
                "sequence": index + 1,
                "phase": phase,
            },
            "status": "complete",
            "observations": [],
        }
    document["prepared"]["observations"] = before
    document["observed"]["observations"] = after
    if interrupted:
        document["transition"]["status"] = "error"
        document["observed"]["status"] = "unknown"
    return document


def validate(report, case, contract):
    probes = {rule["probe"] for rule in contract["rules"]}
    expected = dict.fromkeys(probes, "fail")
    for probe in probes:
        if case in ("file-contract", "retained-session", "recreate"):
            expected[probe] = "pass"
        elif case == "visible" and probe.endswith("_visible"):
            expected[probe] = "pass"
        elif case == "files" and probe.endswith(("_visible", "_hidden")):
            expected[probe] = "pass"
        elif case == "denied-observation" and probe.startswith("cache_"):
            expected[probe] = "inconclusive"
        elif case == "interrupted-exec":
            expected[probe] = "error"
    actual = {finding["probe"]: finding["status"] for finding in report["findings"]}
    if len(report["findings"]) != len(expected) or actual != expected:
        raise AssertionError("unexpected framework probe outcomes")
    outcome = 0 if all(s == "pass" for s in expected.values()) else 1
    if case == "denied-observation":
        outcome = 3
    elif case == "interrupted-exec":
        outcome = 2
    if report["exit_code"] != outcome:
        raise AssertionError("unexpected framework audit exit status")


async def scenario(factory, binary, root, case):
    profile = {
        "file-contract": "reset-files",
        "retained-session": "resume-all",
        "recreate": "recreate-all",
    }.get(case, "reset-all")
    contract = decode((ROOT / "profiles" / (profile + ".json")).read_text())
    owner = uuid.uuid4().hex
    source = factory(root / "source")
    sessions = [source]
    try:
        await source.start()
        source.bind()
        await source.install(binary, owner)
        await source.checked(["/afterstate/bin", "guest-prepare"])
        before = decode(await source.checked(["/afterstate/bin", "guest-observe"]))
        if len(before) != 11 or any(item["state"] != "matching" for item in before):
            raise AssertionError("required framework preparation did not execute")
        destination = source
        if case in ("visible", "files", "file-contract"):
            pattern = ("" if case == "visible" else "*") + "afterstate-" + owner + "-*"
            await source.checked(
                [
                    "find",
                    "/tmp",
                    "/var/tmp",
                    "/root/.cache",
                    "-maxdepth",
                    "1",
                    "-type",
                    "f",
                    "-name",
                    pattern,
                    "-delete",
                ]
            )
        elif case == "denied-observation":
            await source.checked(["chmod", "000", "/root/.cache"])
        elif case == "recreate":
            manifest = await source.read("/afterstate/manifest.json")
            destination = factory(root / "destination")
            sessions.append(destination)
            await destination.start()
            destination.bind()
            if destination.generation == source.generation:
                raise RuntimeError("framework reused the source environment")
            await destination.install(binary, owner, manifest)
            await source.dispose()
        elif case == "interrupted-exec":
            await interrupt(source)
        after = (
            []
            if case == "interrupted-exec"
            else decode(
                await destination.checked(
                    [
                        "/afterstate/bin",
                        "guest-observe-recreated" if case == "recreate" else "guest-observe",
                    ]
                )
            )
        )
    finally:
        errors = []
        for session in reversed(sessions):
            try:
                await session.dispose()
            except Exception as error:
                errors.append(error)
        if errors:
            raise RuntimeError("framework cleanup failed") from errors[0]
    document = evidence(
        contract,
        owner,
        source.generation,
        destination.generation,
        before,
        after,
        case == "interrupted-exec",
    )
    (root / "evidence.json").write_text(json.dumps(document))
    result = subprocess.run(
        [str(binary), "evaluate"],
        input=json.dumps(document).encode(),
        capture_output=True,
        timeout=15,
        check=False,
    )
    report = decode(result.stdout)
    if result.returncode != report["exit_code"]:
        raise AssertionError("framework report and process status differ")
    validate(report, case, contract)
    return {"case": case, "report": report}


async def suite(factory, binary, root):
    reports = []
    try:
        for case in CASES:
            work = root / case
            work.mkdir(mode=0o700)
            async with asyncio.timeout(240):
                reports.append(await scenario(factory, binary, work, case))
        if [item["case"] for item in reports] != list(CASES):
            raise AssertionError("required platform scenario manifest incomplete")
        return reports
    finally:
        await asyncio.wait_for(factory.finalize(), 60)


@contextlib.contextmanager
def private_output(path):
    saved = [os.dup(1), os.dup(2)]
    try:
        with path.open("w") as log:
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                yield
    finally:
        for fd, backup in zip((1, 2), saved, strict=True):
            os.dup2(backup, fd)
            os.close(backup)


def main(factory, platform, package, version, *, run_suite=suite, suite_name="platform"):
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--workdir", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    os.environ["DOCKER_HOST"] = "unix:///var/run/docker.sock"
    os.environ.pop("DOCKER_CONTEXT", None)
    os.environ["HARBOR_TELEMETRY"] = "0"
    root = None
    code = 0
    try:
        if args.workdir:
            root = args.workdir.resolve()
            if root == ROOT or ROOT in root.parents:
                raise ValueError("private work directory must be outside the checkout")
            root.mkdir(mode=0o700)
        else:
            root = Path(tempfile.mkdtemp(prefix="afterstate-platform-"))
    except OSError:
        print(json.dumps({"suite": suite_name, "platform": platform, "status": "error"}))
        return 2
    except ValueError:
        print(json.dumps({"suite": suite_name, "platform": platform, "status": "error"}))
        return 2
    with private_output(root / "platform.log"):
        try:
            if importlib.metadata.version(package) != version:
                raise RuntimeError("untested platform version")
            reports = asyncio.run(run_suite(factory, args.binary.resolve(), root))
            summary = {
                "suite": suite_name,
                "platform": platform,
                "platform_version": version,
                "status": "executed",
                "cases": reports,
            }
        except (Exception, KeyboardInterrupt):
            traceback.print_exc()
            code = 2
            summary = {"suite": suite_name, "platform": platform, "status": "error"}
    print(json.dumps(summary))
    return code

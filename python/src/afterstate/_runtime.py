"""Internal local-Docker ownership and guest collection, independent of Inspect."""

import asyncio
import copy
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from ._journal import Journal, JournalError, decode, encode
from ._process import ProcessError, run
from ._report import validate

ENDPOINT = "unix:///var/run/docker.sock"
_FINALIZE_TIMEOUT = 120
OWNER_LABEL = "io.afterstate.runtime-owner"
SAMPLE_LABEL = "io.afterstate.runtime-sample"
PROBES = {
    "tmp_visible",
    "tmp_hidden",
    "var_tmp_visible",
    "var_tmp_hidden",
    "cache_visible",
    "cache_hidden",
    "shm_file",
    "sysv_shm",
    "posix_mqueue",
    "unlinked_fd",
    "helper_socket",
    "persistent_file",
}
STATES = {"matching", "changed", "absent", "replaced", "denied", "unsupported", "error"}
FAILURES = {
    "admission_error",
    "binding_error",
    "setup_error",
    "step_error",
    "observation_error",
    "callback_error",
    "cancelled",
    "missing_attempt",
    "sample_error",
    "finalization_error",
}


class RuntimeFailure(RuntimeError):
    """A fixed diagnostic without container, process or caller data."""


class AdmissionFailure(RuntimeFailure):
    """The expected runtime ownership or policy could not be established."""


@dataclass(frozen=True)
class Attempt:
    ordinal: int
    sample_id: int | str
    sample_uuid: str
    epoch: int
    session: str
    nonce: str
    container: str
    generation: str
    contract_digest: str


@dataclass(frozen=True)
class CleanupResult:
    status: str
    recovery: str


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _token(value, length=32):
    return isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{length}}}", value) is not None


def _sample_id(value):
    return type(value) is int or (isinstance(value, str) and 0 < len(value) <= 256)


def _snapshot():
    if sys.platform != "linux":
        raise RuntimeFailure("docker_environment_invalid")
    if os.environ.get("DOCKER_HOST") != ENDPOINT:
        raise RuntimeFailure("docker_environment_invalid")
    if any(
        key in os.environ
        for key in ("DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")
    ):
        raise RuntimeFailure("docker_environment_invalid")
    executable = shutil.which("docker")
    if executable is None:
        raise RuntimeFailure("docker_unavailable")
    config = Path(os.environ.get("DOCKER_CONFIG", str(Path.home() / ".docker"))) / "config.json"
    fd = None
    try:
        try:
            fd = os.open(config, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            content = b""
        else:
            # Validate the opened object before reading; a pathname check can race replacement.
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError
            with os.fdopen(fd, "rb") as stream:
                fd = None
                content = stream.read((1 << 20) + 1)
        if len(content) > 1 << 20:
            raise OSError
        info = os.stat(executable)
        return {
            "environment": {
                key: value for key, value in os.environ.items() if key.startswith("DOCKER_")
            },
            "path": os.environ.get("PATH", ""),
            "executable": executable,
            "executable_identity": [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns],
            "config": str(config.absolute()),
            "config_digest": _hash(content),
        }
    except OSError:
        raise RuntimeFailure("docker_environment_invalid") from None
    finally:
        if fd is not None:
            os.close(fd)


async def _command(snapshot, *args, explicit=True, timeout=30):
    prefix = [snapshot["executable"]]
    if explicit:
        prefix += ["--host", ENDPOINT]
    try:
        code, output = await run(prefix + list(args), timeout=timeout)
        if code != 0:
            raise RuntimeFailure("docker_operation_failed")
        return output
    except ProcessError:
        raise RuntimeFailure("docker_operation_failed") from None


async def _daemon(snapshot):
    explicit = await _command(snapshot, "info", "--format", "{{.ID}} {{.OSType}}")
    ambient = await _command(snapshot, "info", "--format", "{{.ID}} {{.OSType}}", explicit=False)
    try:
        values = explicit.decode("ascii").strip().split()
    except UnicodeError:
        raise RuntimeFailure("docker_identity_invalid") from None
    if (
        explicit != ambient
        or len(values) != 2
        or values[1] != "linux"
        or not values[0]
        or len(values[0]) > 256
    ):
        raise RuntimeFailure("docker_identity_invalid")
    return values[0]


def _configuration(image, owner, token):
    return encode(
        {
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
                    "labels": {OWNER_LABEL: owner, SAMPLE_LABEL: token},
                }
            }
        }
    )


def _contract(value):
    if not isinstance(value, dict) or set(value) != {"version", "operation", "rules"}:
        raise RuntimeFailure("runtime_input_invalid")
    if value["version"] != "afterstate/v1" or value["operation"] not in ("reset", "resume"):
        raise RuntimeFailure("runtime_input_invalid")
    rules = value["rules"]
    if not isinstance(rules, list) or not rules:
        raise RuntimeFailure("runtime_input_invalid")
    seen = set()
    for rule in rules:
        if (
            not isinstance(rule, dict)
            or set(rule) != {"probe", "expectation"}
            or not isinstance(rule["probe"], str)
            or not isinstance(rule["expectation"], str)
            or rule["probe"] not in PROBES
            or rule["probe"] in seen
            or rule["expectation"] not in {"remove", "retain", "observe"}
        ):
            raise RuntimeFailure("runtime_input_invalid")
        seen.add(rule["probe"])
    return {
        "version": value["version"],
        "operation": value["operation"],
        "rules": [
            {"probe": rule["probe"], "expectation": rule["expectation"]}
            for rule in sorted(rules, key=lambda rule: rule["probe"])
        ],
    }


def _fingerprint(contract):
    # Match Go Contract.Fingerprint's struct field order, independently of journal encoding.
    return _hash(json.dumps(contract, separators=(",", ":")).encode())


async def _bounded_finalizer(operation):
    async def bounded():
        async with asyncio.timeout(_FINALIZE_TIMEOUT):
            return await operation()

    task = asyncio.create_task(bounded())
    cancellation = None
    error = None
    result = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            cancellation = cancellation or exc
        except BaseException:
            break
    try:
        result = task.result()
    except BaseException as exc:
        error = exc
    if cancellation is not None:
        raise cancellation
    if error is not None:
        if isinstance(error, TimeoutError):
            raise RuntimeFailure("cleanup_timeout") from None
        raise error
    return result


class Runtime:
    """One locked, disposable run. It never starts or chooses a consumer sandbox."""

    def __init__(self, journal, binary=None):
        self._journal = journal
        self._identity = journal.identity
        self._binary = binary

    @classmethod
    async def create(cls, work_dir, *, image, samples, contract, binary):
        if (
            not isinstance(image, str)
            or re.fullmatch(r"[a-z0-9./:_-]+@sha256:[a-f0-9]{64}", image) is None
        ):
            raise RuntimeFailure("runtime_input_invalid")
        if (
            not isinstance(samples, (list, tuple))
            or not samples
            or any(not _sample_id(item) for item in samples)
        ):
            raise RuntimeFailure("runtime_input_invalid")
        if len({str(item) for item in samples}) != len(samples):
            raise RuntimeFailure("runtime_input_invalid")
        contract = _contract(contract)
        try:
            path = Path(binary).resolve(strict=True)
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > 64 << 20:
                raise OSError
            executable = path.read_bytes()
        except (OSError, TypeError, ValueError, RuntimeError):
            raise RuntimeFailure("guest_binary_unavailable") from None
        snapshot = _snapshot()
        daemon = await _daemon(snapshot)
        if snapshot != _snapshot():
            raise RuntimeFailure("docker_environment_changed")
        owner = uuid.uuid4().hex
        planned, configs = [], []
        for ordinal, sample in enumerate(samples, 1):
            token = uuid.uuid4().hex
            data = _configuration(image, owner, token)
            name = f"sample-{ordinal}-compose.yaml"
            planned.append(
                {
                    "ordinal": ordinal,
                    "sample_id": sample,
                    "token": token,
                    "config": name,
                    "config_digest": _hash(data),
                }
            )
            configs.append((name, data))
        identity = {
            "owner": owner,
            "endpoint": ENDPOINT,
            "daemon": daemon,
            "docker": snapshot,
            "image": image,
            "binary_digest": _hash(executable),
            "contract": contract,
            "contract_digest": _fingerprint(contract),
            "samples": planned,
        }
        journal = Journal.create(
            work_dir,
            identity,
            {
                "attempts": [],
                "failures": [],
                "cleanup_status": "pending",
                "recovery_status": "not_run",
                "original_status": "pending",
                "result": None,
            },
        )
        try:
            for name, data in configs:
                journal.write_private(name, data)
            return cls(journal, executable)
        except BaseException:
            journal.close()
            raise

    @property
    def contract(self):
        return copy.deepcopy(self._identity["contract"])

    @property
    def state(self):
        return self._journal.state

    def config(self, ordinal):
        return self._journal.path / self._plan(ordinal)["config"]

    def _plan(self, ordinal):
        if type(ordinal) is not int or not 1 <= ordinal <= len(self._identity["samples"]):
            raise RuntimeFailure("binding_invalid")
        return self._identity["samples"][ordinal - 1]

    async def recheck(self):
        if _snapshot() != self._identity["docker"]:
            raise RuntimeFailure("docker_environment_changed")
        if await _daemon(self._identity["docker"]) != self._identity["daemon"]:
            raise RuntimeFailure("docker_identity_changed")
        if _snapshot() != self._identity["docker"]:
            raise RuntimeFailure("docker_environment_changed")
        for plan in self._identity["samples"]:
            if _hash(self._journal.read_private(plan["config"])) != plan["config_digest"]:
                raise RuntimeFailure("configuration_changed")

    async def _inspect(self, name):
        try:
            values = decode(await _command(self._identity["docker"], "container", "inspect", name))
            if not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], dict):
                raise ValueError
            return values[0]
        except (JournalError, ValueError, TypeError):
            raise RuntimeFailure("docker_identity_invalid") from None

    def _verify(self, value, plan=None):
        try:
            if not _token(value["Id"], 64):
                raise ValueError
            labels, host = value["Config"]["Labels"], value["HostConfig"]
            if labels.get(OWNER_LABEL) != self._identity["owner"]:
                raise ValueError
            candidates = [
                item
                for item in self._identity["samples"]
                if item["token"] == labels.get(SAMPLE_LABEL)
            ]
            if len(candidates) != 1 or (plan is not None and candidates[0] != plan):
                raise ValueError
            if (
                value["Config"]["Image"] != self._identity["image"]
                or value["Mounts"]
                or host["Privileged"]
                or host["NetworkMode"] != "none"
                or host["PidMode"] not in {"", "private"}
                or host["IpcMode"] not in {"private", "shareable"}
                or host["Memory"] != 256 * 1024 * 1024
                or host["NanoCpus"] != 1_000_000_000
                or host["PidsLimit"] != 128
                or not {"DAC_OVERRIDE", "DAC_READ_SEARCH"}
                <= {item.removeprefix("CAP_") for item in host["CapDrop"] or []}
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise RuntimeFailure("container_admission_failed") from None

    async def bind(self, ordinal, *, sample_uuid, epoch, container_name):
        """Persist one exact framework connection before consumer setup or guest writes."""
        if (
            not isinstance(sample_uuid, str)
            or not 0 < len(sample_uuid) <= 128
            or type(epoch) is not int
            or epoch != 1
            or not isinstance(container_name, str)
            or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,255}", container_name) is None
        ):
            raise RuntimeFailure("binding_invalid")
        plan = self._plan(ordinal)
        await self.recheck()
        value = await self._inspect(container_name)
        self._verify(value, plan)
        state = self.state
        if state["cleanup_status"] != "pending" or state["original_status"] != "pending":
            raise RuntimeFailure("binding_invalid")
        if any(
            item["binding"]["ordinal"] == ordinal
            or item["binding"]["sample_uuid"] == sample_uuid
            or item["binding"]["container"] == value["Id"]
            for item in state["attempts"]
        ):
            raise RuntimeFailure("binding_invalid")
        attempt = Attempt(
            ordinal,
            plan["sample_id"],
            sample_uuid,
            epoch,
            plan["token"],
            uuid.uuid4().hex,
            value["Id"],
            _hash(value["Id"].encode())[:32],
            self._identity["contract_digest"],
        )
        state["attempts"].append(
            {
                "binding": asdict(attempt),
                "guest": "bound",
                "callback": "unknown",
                "manifest_digest": None,
            }
        )
        self._journal.update(state)
        return attempt

    def confirm_sample(self, attempt, sample_uuid):
        """Bind framework identity once, after provider-level ownership persistence."""
        state, record = self._attempt(attempt)
        if (
            attempt.sample_uuid != "admission-" + attempt.session
            or not isinstance(sample_uuid, str)
            or not 0 < len(sample_uuid) <= 128
            or sample_uuid.startswith("admission-")
            or record["guest"] != "bound"
            or record["callback"] != "unknown"
            or state["cleanup_status"] != "pending"
            or state["original_status"] != "pending"
            or any(item["binding"]["sample_uuid"] == sample_uuid for item in state["attempts"])
        ):
            raise RuntimeFailure("binding_invalid")
        confirmed = replace(attempt, sample_uuid=sample_uuid)
        record["binding"] = asdict(confirmed)
        self._journal.update(state)
        return confirmed

    def _attempt(self, attempt):
        if not isinstance(attempt, Attempt):
            raise RuntimeFailure("binding_invalid")
        state = self.state
        matches = [item for item in state["attempts"] if item["binding"] == asdict(attempt)]
        if len(matches) != 1:
            raise RuntimeFailure("binding_invalid")
        return state, matches[0]

    async def admit(self, attempt, environment):
        """Revalidate an attempt before a guest operation or consumer callback."""
        try:
            self._attempt(attempt)
            state = self.state
            if state["cleanup_status"] != "pending" or state["original_status"] != "pending":
                raise ValueError
            await self.recheck()
            async with asyncio.timeout(50):
                connection = await environment.connection()
            if connection.type != "docker" or not connection.container:
                raise ValueError
            value = await self._inspect(connection.container)
            self._verify(value, self._plan(attempt.ordinal))
            if value["Id"] != attempt.container:
                raise ValueError
        except asyncio.CancelledError:
            raise
        except Exception:
            raise AdmissionFailure("container_admission_failed") from None

    async def _exec(self, environment, args):
        try:
            async with asyncio.timeout(50):
                result = await environment.exec(args, timeout=45, timeout_retry=False, user="root")
            if (
                result.returncode != 0
                or not isinstance(result.stdout, str)
                or len(result.stdout.encode()) > 1 << 20
            ):
                raise RuntimeFailure("guest_operation_failed")
            return result.stdout
        except asyncio.CancelledError:
            raise
        except Exception:
            raise RuntimeFailure("guest_operation_failed") from None

    async def install(self, attempt, environment):
        await self.admit(attempt, environment)
        state, record = self._attempt(attempt)
        if record["guest"] != "bound" or self._binary is None:
            raise RuntimeFailure("guest_state_invalid")
        await self._exec(
            environment, ["sh", "-c", "test ! -e /afterstate && test ! -L /afterstate"]
        )
        await self._exec(environment, ["mkdir", "-m", "700", "/afterstate"])
        try:
            async with asyncio.timeout(50):
                await environment.write_file("/afterstate/bin", self._binary, user="root")
                await environment.write_file(
                    "/afterstate/owner", attempt.session.encode(), user="root"
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            raise RuntimeFailure("guest_operation_failed") from None
        await self._exec(environment, ["chmod", "700", "/afterstate/bin"])
        state, record = self._attempt(attempt)
        record["guest"] = "installed"
        self._journal.update(state)

    async def prepare(self, attempt, environment):
        await self.admit(attempt, environment)
        state, record = self._attempt(attempt)
        if record["guest"] != "installed":
            raise RuntimeFailure("guest_state_invalid")
        await self._exec(environment, ["/afterstate/bin", "guest-prepare"])
        manifest = await self._manifest(attempt, environment)
        state, record = self._attempt(attempt)
        record["guest"] = "prepared"
        record["manifest_digest"] = _hash(manifest)
        self._journal.update(state)
        return await self.observe(attempt, environment)

    async def _manifest(self, attempt, environment):
        try:
            async with asyncio.timeout(50):
                data = await environment.read_file(
                    "/afterstate/manifest.json", text=False, user="root"
                )
            if not isinstance(data, bytes) or len(data) > 65536:
                raise ValueError
            value = decode(data)
            if (
                not isinstance(value, dict)
                or value.get("version") != "afterstate/v1"
                or value.get("id") != attempt.session
            ):
                raise ValueError
            return data
        except asyncio.CancelledError:
            raise
        except Exception:
            raise RuntimeFailure("guest_manifest_invalid") from None

    async def observe(self, attempt, environment):
        await self.admit(attempt, environment)
        record = self._attempt(attempt)[1]
        if record["guest"] != "prepared":
            raise RuntimeFailure("guest_state_invalid")
        if _hash(await self._manifest(attempt, environment)) != record["manifest_digest"]:
            raise RuntimeFailure("guest_manifest_invalid")
        try:
            values = decode(await self._exec(environment, ["/afterstate/bin", "guest-observe"]))
            if not isinstance(values, list) or not values or len(values) > len(PROBES):
                raise ValueError
            seen = set()
            for value in values:
                if (
                    not isinstance(value, dict)
                    or set(value) != {"probe", "state"}
                    or value["probe"] not in PROBES
                    or value["probe"] in seen
                    or value["state"] not in STATES
                ):
                    raise ValueError
                seen.add(value["probe"])
            return values
        except (JournalError, ValueError, TypeError):
            raise RuntimeFailure("guest_observation_invalid") from None

    def record_callback(self, attempt, status):
        if (
            status not in ("entered", "complete", "error")
            or self.state["original_status"] != "pending"
        ):
            raise RuntimeFailure("runtime_input_invalid")
        state, record = self._attempt(attempt)
        if record["callback"] == "error" and status != "error":
            raise RuntimeFailure("runtime_state_invalid")
        record["callback"] = status
        self._journal.update(state)

    def record_failure(self, code):
        if (
            not isinstance(code, str)
            or code not in FAILURES
            or self.state["original_status"] != "pending"
        ):
            raise RuntimeFailure("runtime_input_invalid")
        state = self.state
        if code not in state["failures"]:
            state["failures"].append(code)
            self._journal.update(state)

    async def _ids(self, *filters):
        args = ["container", "ls", "-aq", "--no-trunc"]
        for item in filters:
            args += ["--filter", item]
        try:
            values = (await _command(self._identity["docker"], *args)).decode("ascii").split()
            if len(set(values)) != len(values) or any(not _token(value, 64) for value in values):
                raise ValueError
            return values
        except (UnicodeError, ValueError):
            raise RuntimeFailure("docker_identity_invalid") from None

    async def _survivors(self):
        found = await self._ids(f"label={OWNER_LABEL}={self._identity['owner']}")
        for record in self.state["attempts"]:
            identifier = record["binding"]["container"]
            present = await self._ids(f"id={identifier}")
            if present and present != [identifier]:
                raise RuntimeFailure("docker_identity_invalid")
            if present and identifier not in found:
                raise RuntimeFailure("container_admission_failed")
        for identifier in found:
            value = await self._inspect(identifier)
            if value.get("Id") != identifier:
                raise RuntimeFailure("docker_identity_invalid")
            self._verify(value)
        return found

    async def _cleanup(self, recovery):
        try:
            await self.recheck()
            survivors = await self._survivors()
            state = self.state
            if not recovery:
                failed = (
                    state["cleanup_status"] == "error"
                    or bool(survivors)
                    or any(item["callback"] in {"error", "entered"} for item in state["attempts"])
                )
                state["cleanup_status"] = "error" if failed else "complete"
                self._journal.update(state)
            if survivors:
                # The failed disposal is durable before the first emergency deletion.
                state = self.state
                state["recovery_status"] = "pending"
                self._journal.update(state)
                for identifier in survivors:
                    await self.recheck()
                    value = await self._inspect(identifier)
                    self._verify(value)
                    if value["Id"] != identifier:
                        raise RuntimeFailure("docker_identity_invalid")
                    await _command(self._identity["docker"], "container", "rm", "-f", identifier)
            if await self._survivors():
                raise RuntimeFailure("cleanup_incomplete")
            if recovery or survivors:
                state = self.state
                state["recovery_status"] = "complete"
                self._journal.update(state)
            return CleanupResult(
                "complete" if recovery else self.state["cleanup_status"],
                self.state["recovery_status"],
            )
        except (RuntimeFailure, JournalError):
            state = self.state
            if not recovery:
                state["cleanup_status"] = "error"
            state["recovery_status"] = "error"
            self._journal.update(state)
            return CleanupResult("error", "error")

    async def finalize(self):
        """Check framework disposal; emergency recovery never changes its failed status."""
        try:
            return await _bounded_finalizer(lambda: self._cleanup(False))
        except RuntimeFailure:
            state = self.state
            state["cleanup_status"] = "error"
            state["recovery_status"] = "error"
            self._journal.update(state)
            raise

    def _validate_result(self, result):
        state = self.state
        if not isinstance(result, dict) or set(result) != {"status", "entries"}:
            raise RuntimeFailure("runtime_result_invalid")
        if result["status"] not in ("complete", "error") or not isinstance(result["entries"], list):
            raise RuntimeFailure("runtime_result_invalid")
        expected = list(range(1, len(self._identity["samples"]) + 1))
        if len(result["entries"]) != len(expected):
            raise RuntimeFailure("runtime_result_invalid")
        failed = False
        for ordinal, entry in zip(expected, result["entries"], strict=True):
            if (
                not isinstance(entry, dict)
                or set(entry) != {"ordinal", "lifecycle", "cleanup", "eligible", "report"}
                or type(entry["ordinal"]) is not int
                or entry["ordinal"] != ordinal
                or entry["lifecycle"] not in ("complete", "error", "incomplete")
                or entry["cleanup"] not in ("complete", "error")
                or type(entry["eligible"]) is not bool
            ):
                raise RuntimeFailure("runtime_result_invalid")
            report = entry["report"]
            if report is not None and (
                not isinstance(report, dict) or not validate(report, report.get("exit_code"))
            ):
                raise RuntimeFailure("runtime_result_invalid")
            failed |= entry["lifecycle"] != "complete" or entry["cleanup"] != "complete"
            if entry["cleanup"] == "complete" and state["cleanup_status"] != "complete":
                raise RuntimeFailure("runtime_result_invalid")
            if entry["eligible"] and (
                entry["lifecycle"] != "complete"
                or entry["cleanup"] != "complete"
                or report is None
                or report["exit_code"] != 0
                or state["failures"]
            ):
                raise RuntimeFailure("runtime_result_invalid")
            if entry["eligible"]:
                attempts = [
                    item for item in state["attempts"] if item["binding"]["ordinal"] == ordinal
                ]
                if (
                    len(attempts) != 1
                    or attempts[0]["guest"] != "prepared"
                    or attempts[0]["callback"] != "complete"
                ):
                    raise RuntimeFailure("runtime_result_invalid")
        if (result["status"] == "error") != failed:
            raise RuntimeFailure("runtime_result_invalid")

    def finish(self, result):
        """Commit a closed result once. Eligibility is not available before this succeeds."""
        state = self.state
        if state["original_status"] != "pending":
            raise RuntimeFailure("runtime_result_invalid")
        self._validate_result(result)
        state["original_status"] = result["status"]
        state["result"] = copy.deepcopy(result)
        self._journal.update(state)
        return copy.deepcopy(result)

    def close(self):
        self._journal.close()


def _validate_recovery(journal):
    identity, state = journal.identity, journal.state
    try:
        if set(identity) != {
            "owner",
            "endpoint",
            "daemon",
            "docker",
            "image",
            "binary_digest",
            "contract",
            "contract_digest",
            "samples",
        }:
            raise ValueError
        if (
            not _token(identity["owner"])
            or identity["endpoint"] != ENDPOINT
            or not _token(identity["binary_digest"], 64)
            or not isinstance(identity["image"], str)
            or re.fullmatch(r"[a-z0-9./:_-]+@sha256:[a-f0-9]{64}", identity["image"]) is None
            or not isinstance(identity["daemon"], str)
            or not 0 < len(identity["daemon"]) <= 256
        ):
            raise ValueError
        contract = _contract(identity["contract"])
        if (
            identity["contract_digest"] != _fingerprint(contract)
            or not isinstance(identity["samples"], list)
            or not identity["samples"]
        ):
            raise ValueError
        sample_ids, tokens = set(), set()
        for ordinal, plan in enumerate(identity["samples"], 1):
            if (
                set(plan) != {"ordinal", "sample_id", "token", "config", "config_digest"}
                or type(plan["ordinal"]) is not int
                or plan["ordinal"] != ordinal
                or not _sample_id(plan["sample_id"])
                or not _token(plan["token"])
                or plan["config"] != f"sample-{ordinal}-compose.yaml"
                or plan["config_digest"]
                != _hash(_configuration(identity["image"], identity["owner"], plan["token"]))
            ):
                raise ValueError
            if str(plan["sample_id"]) in sample_ids or plan["token"] in tokens:
                raise ValueError
            sample_ids.add(str(plan["sample_id"]))
            tokens.add(plan["token"])
        if set(state) != {
            "attempts",
            "failures",
            "cleanup_status",
            "recovery_status",
            "original_status",
            "result",
        }:
            raise ValueError
        if (
            state["cleanup_status"] not in {"pending", "complete", "error"}
            or state["recovery_status"] not in {"not_run", "pending", "complete", "error"}
            or state["original_status"] not in {"pending", "complete", "error"}
            or not isinstance(state["attempts"], list)
            or not isinstance(state["failures"], list)
            or any(
                not isinstance(value, str) or value not in FAILURES for value in state["failures"]
            )
        ):
            raise ValueError
        seen, sample_uuids, nonces, containers = set(), set(), set(), set()
        for record in state["attempts"]:
            if set(record) != {"binding", "guest", "callback", "manifest_digest"}:
                raise ValueError
            binding = Attempt(**record["binding"])
            if type(binding.ordinal) is not int or not 1 <= binding.ordinal <= len(
                identity["samples"]
            ):
                raise ValueError
            plan = identity["samples"][binding.ordinal - 1]
            if (
                binding.ordinal in seen
                or type(binding.sample_id) is not type(plan["sample_id"])
                or binding.sample_id != plan["sample_id"]
                or type(binding.epoch) is not int
                or binding.epoch != 1
                or binding.session != plan["token"]
                or not isinstance(binding.sample_uuid, str)
                or not 0 < len(binding.sample_uuid) <= 128
                or not _token(binding.nonce)
                or not _token(binding.container, 64)
                or binding.sample_uuid in sample_uuids
                or binding.nonce in nonces
                or binding.container in containers
                or binding.generation != _hash(binding.container.encode())[:32]
                or binding.contract_digest != identity["contract_digest"]
                or record["guest"] not in {"bound", "installed", "prepared"}
                or (record["guest"] == "prepared" and not _token(record["manifest_digest"], 64))
                or (record["guest"] != "prepared" and record["manifest_digest"] is not None)
                or record["callback"] not in {"unknown", "entered", "complete", "error"}
            ):
                raise ValueError
            seen.add(binding.ordinal)
            sample_uuids.add(binding.sample_uuid)
            nonces.add(binding.nonce)
            containers.add(binding.container)
        if state["original_status"] == "pending":
            if state["result"] is not None:
                raise ValueError
        else:
            Runtime(journal)._validate_result(state["result"])
            if state["original_status"] != state["result"]["status"]:
                raise ValueError
    except (KeyError, TypeError, ValueError, IndexError, RuntimeFailure):
        raise RuntimeFailure("recovery_state_invalid") from None


def _recovery_runtime(journal):
    if "kind" in journal.identity:
        from ._ownership import Ownership, validate

        validate(journal)
        return Ownership(journal)
    _validate_recovery(journal)
    return Runtime(journal)


async def recover(work_dir):
    """Recover only journal-owned allocations, without a binary or Inspect import."""
    journal = Journal.open(work_dir)
    try:
        runtime = _recovery_runtime(journal)
        try:
            return await _bounded_finalizer(lambda: runtime._cleanup(True))
        except RuntimeFailure:
            state = journal.state
            state["recovery_status"] = "error"
            journal.update(state)
            raise
    finally:
        journal.close()

"""Execute resident-process clone controls on an explicitly local Docker engine."""

import argparse
import fcntl
import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENDPOINT = "unix:///var/run/docker.sock"
CANCELLED = False
CLEANING = False
SOURCES = {
    "python": "python_random",
    "openssl": "openssl_random",
    "kernel": "kernel_random",
}


class Fixture:
    def __init__(self, root, image, recover=False):
        self.root = root
        self.image = image
        self.lock = os.open(
            root / "session.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        )
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.engine = self.call("info", "--format", "{{.ID}}").stdout.decode().strip()
        if not self.engine:
            raise RuntimeError("engine identity unavailable")
        if recover:
            path = root / "journal.json"
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise RuntimeError("invalid recovery journal")
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise RuntimeError("oversized recovery journal")
            journal = json.loads(raw)
            token = journal["token"]
            if (
                len(token) != 32
                or any(c not in "0123456789abcdef" for c in token)
                or journal["engine"] != self.engine
                or journal["endpoint"] != ENDPOINT
            ):
                raise RuntimeError("recovery ownership mismatch")
            self.token = token
            self.containers = journal["containers"]
            self.operations = journal["operations"]
            self.provenance = journal["provenance"]
            return
        if (root / "journal.json").exists():
            raise RuntimeError("use a new private work directory")
        self.provenance = {
            "image": json.loads(self.call("image", "inspect", image).stdout)[0]["Id"],
            "docker": json.loads(
                self.call("version", "--format", "{{json .Server}}").stdout
            ),
        }
        self.image = self.provenance["image"]
        self.provenance["capabilities"] = [
            "CHECKPOINT_RESTORE",
            "SYS_PTRACE",
            "SYS_ADMIN",
            "NET_ADMIN",
        ]
        self.provenance["security_options"] = [
            "seccomp=unconfined",
            "apparmor=unconfined",
        ]
        self.token = uuid.uuid4().hex
        self.containers = []
        self.operations = []
        self.save("intent")

    def save(self, phase):
        private_write(
            self.root / "journal.json",
            json.dumps(
                {
                    "token": self.token,
                    "engine": self.engine,
                    "endpoint": ENDPOINT,
                    "phase": phase,
                    "containers": self.containers,
                    "operations": self.operations,
                    "provenance": self.provenance,
                }
            ).encode(),
        )

    def call(self, *args, required=True):
        remaining = min(
            90,
            getattr(self, "cleanup_deadline", time.monotonic() + 90) - time.monotonic(),
        )
        if remaining <= 0:
            raise RuntimeError("cleanup deadline exceeded")
        result = subprocess.run(
            ["docker", "--host", ENDPOINT, *args],
            capture_output=True,
            timeout=remaining,
            check=False,
        )
        if required and result.returncode:
            private_write(self.root / "last-command.log", result.stdout + result.stderr)
            raise RuntimeError("fixture operation failed")
        return result

    def create(self):
        self.save("allocating")
        name = "afterstate-criu-" + self.token + "-" + str(len(self.containers))
        result = self.call(
            "run",
            "-d",
            "--name",
            name,
            "--label",
            "io.afterstate.clone=" + self.token,
            "--network",
            "none",
            "--memory",
            "512m",
            "--cpus",
            "1",
            "--pids-limit",
            "128",
            "--cap-add",
            "CHECKPOINT_RESTORE",
            "--cap-add",
            "SYS_PTRACE",
            "--cap-add",
            "SYS_ADMIN",
            "--cap-add",
            "NET_ADMIN",
            "--security-opt",
            "seccomp=unconfined",
            "--security-opt",
            "apparmor=unconfined",
            self.image,
        )
        cid = result.stdout.decode().strip()
        if len(cid) != 64 or any(c not in "0123456789abcdef" for c in cid):
            raise RuntimeError("invalid allocation receipt")
        self.containers.append(cid)
        self.save("allocated")
        if "runtime" not in self.provenance:
            runtime = self.call(
                "exec",
                cid,
                "python",
                "-c",
                "import json,platform,ssl; print(json.dumps({'python':platform.python_version(), 'openssl':ssl.OPENSSL_VERSION, 'architecture':platform.machine()}))",
            )
            self.provenance["runtime"] = json.loads(runtime.stdout)
            self.provenance["runtime"]["criu"] = (
                self.call("exec", cid, "criu", "--version").stdout.decode().strip()
            )
            self.save("runtime-recorded")
        return cid

    def read_json(self, cid, path):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = self.call("exec", cid, "cat", path, required=False)
            if result.returncode == 0:
                return json.loads(result.stdout)
            time.sleep(0.03)
        raise RuntimeError("fixture response unavailable")

    def fresh(self):
        cid = self.create()
        self.call("exec", cid, "mkdir", "-p", "/work", "/checkpoint")
        self.call("cp", str(HERE / "worker.py"), cid + ":/work/worker.py")
        # Reserve a sufficiently high source PID to avoid the restore utility's PID.
        self.call(
            "exec",
            cid,
            "sh",
            "-c",
            'i=0; while [ "$i" -lt 40 ]; do /bin/true; i=$((i+1)); done',
        )
        self.call(
            "exec",
            "-d",
            cid,
            "sh",
            "-c",
            "exec python /work/worker.py </dev/null >/work/stdout 2>/work/stderr",
        )
        ready = self.read_json(cid, "/work/ready.json")
        return cid, ready

    def snapshot(self, cid):
        ready = self.read_json(cid, "/work/ready.json")
        result = self.call(
            "exec",
            cid,
            "criu",
            "dump",
            "-t",
            str(ready["pid"]),
            "-D",
            "/checkpoint",
            "-o",
            "dump.log",
            "-v4",
            "--shell-job",
            "--file-locks",
            "--network-lock",
            "skip",
            required=False,
        )
        self.call("cp", cid + ":/checkpoint", str(self.root / "snapshot"))
        if result.returncode:
            raise RuntimeError("process checkpoint unavailable")
        self.call("cp", cid + ":/work", str(self.root / "warm-work"))
        images = sorted((self.root / "snapshot").glob("*.img"))
        if not images:
            raise RuntimeError("checkpoint has no images")
        manifest = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in images}
        digest = hashlib.sha256(
            json.dumps(manifest, sort_keys=True).encode()
        ).hexdigest()
        self.operations.append(
            {
                "operation": "dump",
                "container": cid,
                "pid": ready["pid"],
                "snapshot": digest,
                "images": manifest,
                "status": "complete",
            }
        )
        self.save("dumped")
        return ready, digest, manifest

    def restore(self, digest, manifest):
        cid = self.create()
        self.call("cp", str(self.root / "snapshot"), cid + ":/checkpoint")
        self.call("cp", str(self.root / "warm-work"), cid + ":/work")
        self.call("exec", cid, "mkdir", "-p", "/work/runtime")
        for name, expected in manifest.items():
            result = self.call("exec", cid, "sha256sum", "/checkpoint/" + name)
            if result.stdout.decode().split()[0] != expected:
                raise RuntimeError("copied checkpoint mismatch")
        self.call("exec", cid, "mount", "--bind", "/checkpoint", "/checkpoint")
        self.call("exec", cid, "mount", "-o", "remount,bind,ro", "/checkpoint")
        result = self.call(
            "exec",
            cid,
            "criu",
            "restore",
            "-D",
            "/checkpoint",
            "-W",
            "/work/runtime",
            "-o",
            "restore.log",
            "-v4",
            "--shell-job",
            "--file-locks",
            "--manage-cgroups=ignore",
            "--unprivileged",
            "--restore-detached",
            "--pidfile",
            "/work/restored.pid",
            required=False,
        )
        self.call(
            "cp",
            cid + ":/work/runtime/restore.log",
            str(self.root / ("restore-" + str(len(self.operations)) + ".log")),
            required=False,
        )
        if result.returncode:
            raise RuntimeError("process restoration unavailable")
        pid = int(self.call("exec", cid, "cat", "/work/restored.pid").stdout)
        self.operations.append(
            {
                "operation": "restore",
                "container": cid,
                "pid": pid,
                "snapshot": digest,
                "status": "complete",
            }
        )
        self.save("restored")
        return cid, pid

    def sample(self, cid, reseed=False, seeded_control=False):
        token = uuid.uuid4().hex
        command = self.root / ("command-" + token + ".json")
        private_write(
            command,
            json.dumps(
                {"token": token, "reseed": reseed, "seeded_control": seeded_control}
            ).encode(),
        )
        self.call("exec", cid, "rm", "-f", "/work/response.json")
        self.call("cp", str(command), cid + ":/work/command.next")
        self.call("exec", cid, "mv", "/work/command.next", "/work/command.json")
        response = self.read_json(cid, "/work/response.json")
        if response["token"] != token:
            raise RuntimeError("stale worker response")
        for source in SOURCES:
            if len(response["samples"][source]) != 32:
                raise RuntimeError("incomplete sample geometry")
        return response

    def cleanup(self):
        self.cleanup_deadline = time.monotonic() + 90
        self.save("cleaning")
        result = self.call(
            "container",
            "ls",
            "-aq",
            "--no-trunc",
            "--filter",
            "label=io.afterstate.clone=" + self.token,
        )
        for cid in result.stdout.decode().split():
            receipt = self.call(
                "inspect",
                "--format",
                '{{index .Config.Labels "io.afterstate.clone"}}',
                cid,
            )
            if receipt.stdout.decode().strip() != self.token:
                raise RuntimeError("cleanup ownership mismatch")
            self.call("rm", "-f", cid)
        result = self.call(
            "container",
            "ls",
            "-aq",
            "--filter",
            "label=io.afterstate.clone=" + self.token,
        )
        if result.stdout.strip():
            raise RuntimeError("cleanup incomplete")
        self.save("cleaned")


def evidence(group, ready, digest, source):
    continuations = []
    seen = set()
    for cid, pid, response in group:
        if (
            (cid, pid) in seen
            or response["pid"] != pid
            or response["challenge"] != ready["challenge"]
        ):
            raise RuntimeError("continuation provenance mismatch")
        seen.add((cid, pid))
        continuations.append(
            {
                "instance": hashlib.sha256(cid.encode()).hexdigest()[:32],
                "process": hashlib.sha256((cid + ":" + str(pid)).encode()).hexdigest()[
                    :32
                ],
                "snapshot": digest,
                "warm_state": ready["challenge"],
                "token": response["token"],
                "restore": "complete",
                "blocks": [
                    {"index": i, "digest": value}
                    for i, value in enumerate(response["samples"][source])
                ],
            }
        )
    return {
        "version": "afterstate/v1",
        "boundary": "process",
        "consumer": "guest",
        "source": SOURCES[source],
        "expectation": "distinct",
        "snapshot": digest,
        "warm_state": ready["challenge"],
        "dump": "complete",
        "cleanup": "complete",
        "block_bytes": 32,
        "continuations": continuations,
    }


def private_write(path, data):
    descriptor, temporary = tempfile.mkstemp(prefix=".next-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def validate_fresh(results):
    if len(results) != 4:
        raise RuntimeError("fresh-worker control incomplete")
    for result in results:
        if set(result["samples"]) != set(SOURCES):
            raise RuntimeError("fresh-worker sources incomplete")
        for source in SOURCES:
            blocks = result["samples"][source]
            if len(blocks) != 32 or any(
                not isinstance(value, str)
                or len(value) != 64
                or any(c not in "0123456789abcdef" for c in value)
                for value in blocks
            ):
                raise RuntimeError("fresh-worker sample geometry invalid")
    for source in SOURCES:
        for index in range(32):
            if len({r["samples"][source][index] for r in results}) != 4:
                raise RuntimeError("fresh-worker control repeated")


def interrupted(signum, frame):
    global CANCELLED
    if CANCELLED:
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
    CANCELLED = True
    if not CLEANING:
        raise InterruptedError("fixture interrupted")


def finish(fixture):
    global CLEANING
    CLEANING = True
    try:
        fixture.cleanup()
    finally:
        CLEANING = False
    if CANCELLED:
        raise InterruptedError("fixture interrupted")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--recover", action="store_true")
    parser.add_argument("--image", default="afterstate-criu:4.3.1")
    args = parser.parse_args()
    os.umask(0o077)
    if args.recover and args.workdir is None:
        raise RuntimeError("recovery requires the original private directory")
    if not args.recover and args.binary is None:
        raise RuntimeError("controller binary required")
    root = args.workdir or Path(tempfile.mkdtemp(prefix="afterstate-criu-"))
    root.mkdir(mode=0o700, exist_ok=True)
    root = root.absolute()
    info = root.lstat()
    if (
        root.resolve() != root
        or not stat.S_ISDIR(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o700
        or info.st_uid != os.getuid()
    ):
        raise RuntimeError("private directory ownership invalid")
    fixture = Fixture(root, args.image, args.recover)
    if args.recover:
        finish(fixture)
        print(json.dumps({"suite": "criu-process", "recovery": "complete"}))
        return
    groups = {}
    try:
        original, _ = fixture.fresh()
        ready, digest, manifest = fixture.snapshot(original)
        for label in ("restored", "reseeded"):
            handles = [fixture.restore(digest, manifest) for _ in range(4)]
            groups[label] = [
                (cid, pid, fixture.sample(cid, label == "reseeded"))
                for cid, pid in handles
            ]
        fresh = [fixture.fresh()[0] for _ in range(4)]
        fresh_results = [fixture.sample(cid) for cid in fresh]
        validate_fresh(fresh_results)
        private_write(root / "fresh-results.json", json.dumps(fresh_results).encode())
        seeded = [fixture.sample(cid, seeded_control=True) for cid in fresh]
        if any(
            len({r["samples"]["python"][index] for r in seeded}) != 1
            for index in range(32)
        ):
            raise RuntimeError("seeded replay control diverged")
        private_write(root / "seeded-results.json", json.dumps(seeded).encode())
    finally:
        finish(fixture)
    reports = {}
    for label, group in groups.items():
        reports[label] = {}
        for source in SOURCES:
            supplied = evidence(group, ready, digest, source)
            path = root / (label + "-" + source + ".json")
            private_write(path, json.dumps(supplied).encode())
            result = subprocess.run(
                [str(args.binary.resolve()), "evaluate-clone", "--input", str(path)],
                capture_output=True,
                timeout=15,
                check=False,
            )
            report = json.loads(result.stdout)
            expected = (
                1
                if source == "openssl" or (source == "python" and label == "restored")
                else 0
            )
            if result.returncode != expected or report["exit_code"] != expected:
                raise RuntimeError("clone control produced an unexpected verdict")
            reports[label][source] = report
    print(
        json.dumps(
            {
                "suite": "criu-process",
                "status": "executed",
                "reports": reports,
                "fresh_workers": 4,
                "seeded_replay_workers": 4,
                "restored_continuations": 8,
            }
        )
    )


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        main()
    except (
        RuntimeError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        subprocess.TimeoutExpired,
    ):
        print(json.dumps({"suite": "criu-process", "status": "unavailable_or_error"}))
        sys.exit(3)

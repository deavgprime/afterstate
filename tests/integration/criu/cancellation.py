"""Exercise interrupted allocation, restoration and forced cleanup recovery."""

import argparse
import json
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENDPOINT = "unix:///var/run/docker.sock"


def wait_state(root, process, predicate):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        path = root / "journal.json"
        if path.exists():
            state = json.loads(path.read_text())
            if predicate(state):
                return state
        if process.poll() is not None:
            break
        time.sleep(0.005)
    raise RuntimeError("required interruption point unavailable")


def recover(binary, root):
    result = subprocess.run(
        [sys.executable, str(HERE / "run.py"), "--recover", "--workdir", str(root)],
        capture_output=True,
        timeout=110,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("interrupted fixture recovery failed")
    journal = json.loads((root / "journal.json").read_text())
    result = subprocess.run(
        [
            "docker",
            "--host",
            ENDPOINT,
            "container",
            "ls",
            "-aq",
            "--filter",
            "label=io.afterstate.clone=" + journal["token"],
        ],
        capture_output=True,
        timeout=15,
        check=False,
    )
    if result.returncode or result.stdout.strip() or journal["phase"] != "cleaned":
        raise RuntimeError("owned fixture remains after recovery")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    cases = []
    for scenario in ("allocation", "restore", "repeated-signal"):
        root = Path(tempfile.mkdtemp(prefix="afterstate-criu-cancel-"))
        process = subprocess.Popen(
            [
                sys.executable,
                str(HERE / "run.py"),
                "--binary",
                str(args.binary.resolve()),
                "--workdir",
                str(root),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:

            def predicate(state, stage=scenario):
                if stage == "allocation":
                    return bool(state["containers"])
                if stage == "restore":
                    return state["phase"] == "allocating" and bool(state["operations"])
                return any(op["operation"] == "restore" for op in state["operations"])

            wait_state(root, process, predicate)
            process.send_signal(signal.SIGTERM)
            if scenario == "repeated-signal":
                wait_state(root, process, lambda state: state["phase"] == "cleaning")
                process.send_signal(signal.SIGTERM)
            process.communicate(timeout=110)
            if process.returncode == 0:
                raise RuntimeError("interrupted fixture passed")
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=10)
            if (root / "journal.json").exists():
                recover(args.binary, root)
                recover(args.binary, root)
        cases.append(scenario)
    print(json.dumps({"suite": "criu-cancellation", "status": "executed", "cases": cases}))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
        print(json.dumps({"suite": "criu-cancellation", "status": "error"}))
        sys.exit(2)

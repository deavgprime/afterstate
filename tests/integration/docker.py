"""Required local Docker controls. Raw operational evidence stays in private storage."""

import argparse
import concurrent.futures
import json
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENDPOINT = "unix:///var/run/docker.sock"


def audit(binary, work, mode, profile, expected, persistent=False):
    command = [
        str(binary),
        "docker",
        "--disposable",
        "--endpoint",
        ENDPOINT,
        "--workdir",
        str(work),
        "--mode",
        mode,
        "--contract",
        str(profile),
    ]
    if persistent:
        command.append("--persistent")
    result = subprocess.run(command, capture_output=True, timeout=180, check=False)
    if not result.stdout:
        raise AssertionError("audit returned no structured report")
    report = json.loads(result.stdout)
    if result.returncode != expected[0] or report["exit_code"] != expected[0]:
        raise AssertionError("unexpected audit outcome")
    if (report["counts"]["pass"], report["counts"]["fail"]) != expected[1:]:
        raise AssertionError("unexpected finding counts")
    if report["execution"] != "complete":
        raise AssertionError("required coverage incomplete")
    journal = json.loads((work / "journal.json").read_text())
    assert_clean(journal["token"])
    if journal["phase"] != "cleaned":
        raise AssertionError("cleanup was not recorded")
    return report


def assert_clean(token):
    for kind in ("container", "volume"):
        result = subprocess.run(
            [
                "docker",
                "--host",
                ENDPOINT,
                kind,
                "ls",
                "-q",
                "--filter",
                "label=io.afterstate.owner=" + token,
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
        if result.returncode or result.stdout.strip():
            raise AssertionError("owned allocation remains or cleanup cannot be verified")


def cancellation(binary, work):
    command = [
        str(binary),
        "docker",
        "--disposable",
        "--workdir",
        str(work),
        "--mode",
        "noop",
        "--contract",
        str(ROOT / "profiles/reset-all.json"),
    ]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    token = None
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            journal = work / "journal.json"
            if journal.exists():
                state = json.loads(journal.read_text())
                token = state["token"]
                if state["containers"]:
                    break
            time.sleep(0.01)
        else:
            raise AssertionError("cancellation allocation point was not reached")
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=75)
        if process.returncode == 0:
            raise AssertionError("cancelled audit passed")
        assert_clean(token)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        if token:
            recovered = subprocess.run(
                [str(binary), "recover", "--disposable", "--workdir", str(work)],
                capture_output=True,
                timeout=75,
                check=False,
            )
            if recovered.returncode:
                raise AssertionError("cancelled run recovery failed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    binary = args.binary.resolve()
    executed = []
    root = Path(tempfile.mkdtemp(prefix="afterstate-integration-"))
    os.chmod(root, 0o700)
    try:
        cases = [
            ("noop", "reset-all", (1, 0, 11)),
            ("visible", "reset-all", (1, 5, 6)),
            ("files", "reset-all", (1, 8, 3)),
            ("files", "reset-files", (0, 6, 0)),
            ("resume", "resume-all", (0, 11, 0)),
            ("recreate", "recreate-all", (0, 11, 0)),
        ]
        for index, (mode, profile, expected) in enumerate(cases):
            audit(
                binary, root / str(index), mode, ROOT / "profiles" / (profile + ".json"), expected
            )
            executed.append(mode + "/" + profile)
        contract = json.loads((ROOT / "profiles/recreate-all.json").read_text())
        contract["rules"].append({"probe": "persistent_file", "expectation": "retain"})
        profile = root / "persistent.json"
        profile.write_text(json.dumps(contract))
        audit(binary, root / "persistent", "recreate", profile, (0, 12, 0), True)
        executed.append("persistent-volume")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    audit,
                    binary,
                    root / ("parallel-" + str(i)),
                    "noop",
                    ROOT / "profiles/reset-all.json",
                    (1, 0, 11),
                )
                for i in range(2)
            ]
            for future in futures:
                future.result()
        executed.append("concurrent-sessions")
        cancellation(binary, root / "cancelled")
        executed.append("cancellation-recovery")
    finally:
        for journal in root.glob("*/journal.json"):
            result = subprocess.run(
                [str(binary), "recover", "--disposable", "--workdir", str(journal.parent)],
                capture_output=True,
                timeout=75,
                check=False,
            )
            if result.returncode:
                raise AssertionError("fixture recovery incomplete; private journal retained")
    required = {
        "noop/reset-all",
        "visible/reset-all",
        "files/reset-all",
        "files/reset-files",
        "resume/resume-all",
        "recreate/recreate-all",
        "persistent-volume",
        "concurrent-sessions",
        "cancellation-recovery",
    }
    if set(executed) != required:
        raise AssertionError("required scenario manifest incomplete")
    print(json.dumps({"suite": "docker", "status": "executed", "cases": executed}))


if __name__ == "__main__":
    main()

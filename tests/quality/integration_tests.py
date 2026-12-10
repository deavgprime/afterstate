"""Check integration-runner failure boundaries without a container engine."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "cancellation_fixture", ROOT / "tests/integration/criu/cancellation.py"
)
CANCELLATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CANCELLATION)
DOCKER_SPEC = importlib.util.spec_from_file_location(
    "docker_fixture", ROOT / "tests/integration/docker.py"
)
DOCKER = importlib.util.module_from_spec(DOCKER_SPEC)
DOCKER_SPEC.loader.exec_module(DOCKER)


class IntegrationTests(unittest.TestCase):
    def test_exited_process_cannot_satisfy_interruption_point(self):
        class ExitedProcess:
            def poll(self):
                return 3

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "journal.json").write_text(json.dumps({"phase": "restoring"}))
            with self.assertRaises(RuntimeError):
                CANCELLATION.wait_state(
                    root, ExitedProcess(), lambda state: state["phase"] == "restoring"
                )

    def test_wrong_file_subset_cannot_satisfy_visible_control(self):
        contract = json.loads((ROOT / "profiles/reset-all.json").read_text())
        wrong_passes = {
            "tmp_hidden",
            "var_tmp_hidden",
            "cache_hidden",
            "unlinked_fd",
            "helper_socket",
        }
        report = {
            "findings": [
                {
                    "probe": rule["probe"],
                    "status": "pass" if rule["probe"] in wrong_passes else "fail",
                }
                for rule in contract["rules"]
            ]
        }
        with self.assertRaises(AssertionError):
            DOCKER.validate_findings(report, "visible", contract)
        for finding in report["findings"]:
            if finding["probe"].endswith("_hidden"):
                finding["status"] = "fail"
            elif finding["probe"].endswith("_visible"):
                finding["status"] = "pass"
        DOCKER.validate_findings(report, "visible", contract)

    def test_exited_docker_audit_cannot_satisfy_cancellation(self):
        script = """#!/usr/bin/env python3
import json,pathlib,sys
if sys.argv[1]=='docker':
    root=pathlib.Path(sys.argv[sys.argv.index('--workdir')+1])
    root.mkdir(mode=0o700)
    (root/'journal.json').write_text(json.dumps({'token':'a'*32,'containers':['b'*64],'phase':'allocating-source'}))
    raise SystemExit(2)
raise SystemExit(0)
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            binary = root / "afterstate"
            binary.write_text(script)
            binary.chmod(0o700)
            real_popen = subprocess.Popen
            children = []

            def completed_before_poll(*args, **kwargs):
                process = real_popen(*args, **kwargs)
                process.wait(timeout=5)
                children.append(process)
                return process

            try:
                with (
                    patch.object(subprocess, "Popen", completed_before_poll),
                    patch.object(DOCKER, "assert_clean", return_value=None),
                ):
                    with self.assertRaises(AssertionError):
                        DOCKER.cancellation(binary, root / "work")
                self.assertEqual(children[0].returncode, 2)
            finally:
                for child in children:
                    child.communicate(timeout=5)

    def test_docker_input_errors_are_sanitized(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = str(Path(directory) / "confidential-missing-binary")
            result = subprocess.run(
                [sys.executable, str(ROOT / "tests/integration/docker.py"), "--binary", missing],
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout), {"suite": "docker", "status": "error"})
            self.assertEqual(result.stderr, b"")
            self.assertNotIn(missing.encode(), result.stdout)


if __name__ == "__main__":
    unittest.main()

"""Negative controls for framework evidence and public result oracles."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "platform_common", ROOT / "tests/integration/platforms/common.py"
)
COMMON = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMMON)


class PlatformTests(unittest.TestCase):
    def test_duplicate_evidence_fields_rejected(self):
        with self.assertRaises(ValueError):
            COMMON.decode('[{"probe":"tmp_visible","state":"absent","state":"matching"}]')

    def test_wrong_passing_subset_rejected(self):
        contract = json.loads((ROOT / "profiles/reset-all.json").read_text())
        report = {
            "exit_code": 1,
            "findings": [
                {
                    "probe": item["probe"],
                    "status": "pass" if item["probe"].endswith("_hidden") else "fail",
                }
                for item in contract["rules"]
            ],
        }
        with self.assertRaises(AssertionError):
            COMMON.validate(report, "visible", contract)
        for item in report["findings"]:
            item["status"] = "pass" if item["probe"].endswith("_visible") else "fail"
        COMMON.validate(report, "visible", contract)
        report["findings"].append(report["findings"][0])
        with self.assertRaises(AssertionError):
            COMMON.validate(report, "visible", contract)

    def test_framework_native_output_stays_private(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private.log"
            script = "import os,sys; sys.path.insert(0,sys.argv[1]); from common import private_output; from pathlib import Path\nwith private_output(Path(sys.argv[2])):\n os.write(1,b'confidential-stdout'); os.write(2,b'confidential-stderr')\nprint('public-summary')"
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                    str(ROOT / "tests/integration/platforms"),
                    str(path),
                ],
                capture_output=True,
                timeout=10,
                check=True,
            )
            self.assertEqual(result.stdout, b"public-summary\n")
            self.assertEqual(result.stderr, b"")
            self.assertIn("confidential-stdout", path.read_text())
            self.assertIn("confidential-stderr", path.read_text())


if __name__ == "__main__":
    unittest.main()

"""Build-artifact checks and isolated installed-client regression tests."""

import argparse
import asyncio
import base64
import copy
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import venv
import zipfile
from email.parser import BytesParser
from pathlib import Path

HARBOR_REQUIREMENT = "harbor==0.28.0; (python_version >= '3.12') and extra == 'harbor'"
INSPECT_REQUIREMENT = "inspect-ai==0.3.297; extra == 'inspect'"

FIXTURE = r"""
import json, os, sys, time
from pathlib import Path
settings = json.loads(Path(__file__).with_suffix('.json').read_text())
receipt = Path(__file__).with_suffix('.pid')
temporary = receipt.with_suffix('.pid.new')
temporary.write_text(str(os.getpid()))
temporary.replace(receipt)
if sys.argv[1] == 'version':
    action = settings.get('version', 'valid')
    if action == 'valid':
        print('afterstate 0.1.0-dev')
        sys.exit(0)
else:
    action = settings.get('action', 'report')
if action == 'hang':
    time.sleep(30)
elif action == 'partial':
    print('{}', flush=True)
    time.sleep(30)
elif action == 'blocked-input':
    sys.stdout.buffer.write(b'x' * 1048577)
    sys.stdout.buffer.flush()
    time.sleep(30)
elif action == 'stdout':
    sys.stdout.buffer.write(b'x' * 1048577)
elif action == 'stderr':
    sys.stderr.buffer.write(b'private-sentinel' * 5000)
elif action == 'both':
    for _ in range(400):
        os.write(1, b'x' * 4096)
        os.write(2, b'y' * 4096)
elif action == 'binary':
    sys.stdout.buffer.write(b'\xff')
elif action == 'empty':
    pass
elif action == 'report':
    sys.stdin.buffer.read()
    sys.stderr.write(settings.get('stderr', 'private-sentinel'))
    print(settings['text'])
else:
    print('afterstate 99.0.0')
sys.exit(settings.get('code', 0))
"""


def execute(args, **kwargs):
    result = subprocess.run(args, check=False, capture_output=True, timeout=180, **kwargs)
    if result.returncode:
        sys.stderr.buffer.write(result.stderr[:8192])
        raise AssertionError("artifact verification command failed")
    return result


def inspect_wheel(wheel):
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        metadata_names = [name for name in names if name.endswith(".dist-info/METADATA")]
        if len(metadata_names) != 1 or len(names) != len(set(names)):
            raise AssertionError("invalid wheel metadata")
        for name in names:
            path = Path(name)
            if path.is_absolute() or ".." in path.parts:
                raise AssertionError("unsafe wheel member")
            package = name.startswith("afterstate/") and path.suffix == ".py"
            metadata = name.startswith("haawklabs_afterstate-0.1.0.dev0.dist-info/")
            if not (package or metadata):
                raise AssertionError("unexpected wheel content")
            if any(part in {"tests", "examples", "__pycache__"} for part in path.parts):
                raise AssertionError("fixture or generated content in wheel")
        metadata = BytesParser().parsebytes(archive.read(metadata_names[0]))
        if metadata["Name"] != "haawklabs-afterstate" or metadata["Version"] != "0.1.0.dev0":
            raise AssertionError("incorrect distribution identity")
        if (
            sorted(metadata.get_all("Requires-Dist") or [])
            != sorted([INSPECT_REQUIREMENT, HARBOR_REQUIREMENT])
            or sorted(metadata.get_all("Provides-Extra") or []) != ["harbor", "inspect"]
            or metadata["Requires-Python"] != ">=3.11"
        ):
            raise AssertionError("unexpected base runtime dependency")
        if metadata["License-Expression"] != "Apache-2.0":
            raise AssertionError("missing license metadata")
        if not any(name.endswith("/licenses/LICENSE") for name in names):
            raise AssertionError("missing license file")
        return {name: hashlib.sha256(archive.read(name)).hexdigest() for name in names}


def extract_sdist(sdist, destination):
    with tarfile.open(sdist, "r:gz") as archive:
        seen = set()
        for member in archive.getmembers():
            path = Path(member.name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or member.name in seen
                or path.parts[0] != "haawklabs_afterstate-0.1.0.dev0"
                or not member.isfile()
                or member.size > 1048576
            ):
                raise AssertionError("invalid source-distribution member")
            relative = Path(*path.parts[1:])
            allowed = str(relative) in {
                "pyproject.toml",
                "docs/python.md",
                "LICENSE",
                "PKG-INFO",
                ".gitignore",
            }
            if not allowed and not (
                str(relative).startswith("python/src/afterstate/") and relative.suffix == ".py"
            ):
                raise AssertionError("unexpected source-distribution content")
            seen.add(member.name)
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
    return destination / "haawklabs_afterstate-0.1.0.dev0"


class InstalledClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global Client, AuditError
        import afterstate
        from afterstate import AuditError, Client

        location = Path(afterstate.__file__).resolve()
        distribution = importlib.metadata.distribution("haawklabs-afterstate")
        recorded = {Path(distribution.locate_file(f)).resolve() for f in distribution.files}
        assert location in recorded
        for installed in distribution.files:
            if installed.hash is not None:
                assert installed.hash.mode == "sha256"
                digest = hashlib.sha256(
                    Path(distribution.locate_file(installed)).read_bytes()
                ).digest()
                assert (
                    base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == installed.hash.value
                )
        assert location.is_relative_to(Path(sys.prefix).resolve())
        assert not location.is_relative_to(Path.cwd())
        assert not any(name.startswith("inspect_ai") for name in sys.modules)
        assert sorted(distribution.requires) == sorted([INSPECT_REQUIREMENT, HARBOR_REQUIREMENT])
        import afterstate.inspect

        assert "inspect_ai" not in sys.modules
        assert callable(afterstate.inspect.recover)
        assert "pytest" not in sys.modules
        cls.evidence = json.loads(Path(OPTIONS.evidence).read_text())
        cls.binary = Path(OPTIONS.binary).resolve()
        cls.client = Client(cls.binary)
        cls.reports = {}
        for outcome in range(4):
            evidence = copy.deepcopy(cls.evidence)
            if outcome == 1:
                evidence["observed"]["observations"][0]["state"] = "matching"
            elif outcome == 2:
                evidence["cleanup"]["status"] = "error"
            elif outcome == 3:
                evidence["observed"]["observations"][0]["state"] = "denied"
            actual = cls.client.evaluate(evidence)
            assert actual["exit_code"] == outcome
            cls.reports[outcome] = (evidence, actual)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.index = 0

    def binary_fixture(self, **settings):
        self.index += 1
        path = self.root / f"executable-{self.index}"
        path.write_text(f"#!{sys.executable}\n" + FIXTURE)
        path.chmod(0o700)
        path.with_suffix(".json").write_text(json.dumps(settings))
        return path

    def assert_reaped(self, path):
        pid_file = path.with_suffix(".pid")
        if pid_file.exists():
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pid_file.read_text()), 0)

    def assert_fixed(self, callback):
        with self.assertRaises(AuditError) as failure:
            callback()
        self.assertNotIn("private-sentinel", str(failure.exception))
        self.assertNotIn(str(self.root), str(failure.exception))
        self.assertIsNone(failure.exception.__cause__)
        self.assertTrue(
            failure.exception.__context__ is None or failure.exception.__suppress_context__
        )

    def test_real_core_outcomes_and_properties(self):
        self.assertEqual(self.client.binary, self.binary)
        self.assertEqual(self.client.core_version, "0.1.0-dev")
        with self.assertRaises(AttributeError):
            self.client.binary = self.root
        for outcome, (evidence, expected) in self.reports.items():
            with self.subTest(outcome=outcome):
                self.assertEqual(self.client.evaluate(evidence), expected)
        self.assertEqual(self.reports[2][1]["counts"]["pass"], 1)

    def test_real_core_report_matrix(self):
        seen = set()
        cases = []
        states = ("matching", "changed", "absent", "replaced", "denied", "unsupported", "error")
        for expectation in ("remove", "retain", "observe"):
            for state in states:
                evidence = copy.deepcopy(self.evidence)
                evidence["contract"]["rules"][0]["expectation"] = expectation
                evidence["observed"]["observations"][0]["state"] = state
                if expectation == "observe":
                    evidence["contract"]["rules"].append(
                        {"probe": "tmp_hidden", "expectation": "remove"}
                    )
                    evidence["prepared"]["observations"].append(
                        {"probe": "tmp_hidden", "state": "matching"}
                    )
                    evidence["observed"]["observations"].append(
                        {"probe": "tmp_hidden", "state": "absent"}
                    )
                cases.append(evidence)
        for state in states:
            evidence = copy.deepcopy(self.evidence)
            evidence["prepared"]["observations"][0]["state"] = state
            cases.append(evidence)
        for phase in ("prepared", "observed"):
            evidence = copy.deepcopy(self.evidence)
            evidence[phase]["observations"] = []
            cases.append(evidence)
        for phase in ("prepared", "transition", "observed", "cleanup"):
            for status in ("error", "unknown", "unsupported"):
                evidence = copy.deepcopy(self.evidence)
                evidence[phase]["status"] = status
                cases.append(evidence)
        for operation in ("resume", "recreate"):
            evidence = copy.deepcopy(self.evidence)
            evidence["contract"]["operation"] = operation
            if operation == "recreate":
                evidence["destination"] = "4" * 32
                for phase in ("transition", "observed", "cleanup"):
                    evidence[phase]["binding"]["generation"] = evidence["destination"]
            cases.append(evidence)
        for evidence in cases:
            contract = copy.deepcopy(evidence["contract"])
            contract["rules"].sort(key=lambda rule: rule["probe"])
            fingerprint = hashlib.sha256(
                json.dumps(contract, separators=(",", ":")).encode()
            ).hexdigest()
            for phase in ("prepared", "transition", "observed", "cleanup"):
                evidence[phase]["binding"]["contract"] = fingerprint
            report = self.client.evaluate(evidence)
            seen.update(finding["reason"] for finding in report["findings"])
        self.assertEqual(
            seen,
            {
                "preflight_missing",
                "probe_unsupported",
                "preflight_unobservable",
                "preflight_failed",
                "execution_failed",
                "execution_incomplete",
                "operation_unsupported",
                "observation_missing",
                "identity_uncertain",
                "access_denied",
                "probe_failed",
                "observation_only",
                "owned_object_absent",
                "owned_object_survives",
                "owned_marker_retained",
                "owned_marker_not_retained",
            },
        )

    def test_valid_go_reports_through_controlled_transport(self):
        for outcome, (_, report) in self.reports.items():
            path = self.binary_fixture(text=json.dumps(report), code=outcome)
            self.assertEqual(Client(path).evaluate(self.evidence), report)
            self.assert_reaped(path)

    def test_invalid_nested_reports(self):
        original = self.reports[0][1]
        mutations = []
        for key, bad_values in {
            "version": [None, "afterstate/v2"],
            "tool_version": ["0.2.0-dev"],
            "evidence": ["verified"],
            "operation": ["clone", {}, False],
            "exit_code": [True, 0.0, -1, 4, 1],
            "execution": ["pending", None, {}],
            "findings": [None, [], {}, [None], [{}]],
            "counts": [None, [], {}],
        }.items():
            for value in bad_values:
                mutated = copy.deepcopy(original)
                mutated[key] = value
                mutations.append(mutated)
        for key, bad_values in {
            "probe": ["foreign", [], None],
            "expectation": ["retain", None, {}],
            "status": ["fail", None, {}],
            "reason": ["owned_object_survives", None, {}],
        }.items():
            for value in bad_values:
                mutated = copy.deepcopy(original)
                mutated["findings"][0][key] = value
                mutations.append(mutated)
        for value in (True, -1, 0.0, 999, float("inf")):
            mutated = copy.deepcopy(original)
            mutated["counts"]["pass"] = value
            mutations.append(mutated)
        for target in ("root", "finding", "counts"):
            mutated = copy.deepcopy(original)
            node = (
                mutated
                if target == "root"
                else (mutated["findings"][0] if target == "finding" else mutated["counts"])
            )
            node["extra"] = "private-sentinel"
            mutations.append(mutated)
        mutated = copy.deepcopy(original)
        mutated["findings"].append(copy.deepcopy(mutated["findings"][0]))
        mutations.append(mutated)
        for changed in mutations:
            with self.subTest(mutation=mutations.index(changed)):
                path = self.binary_fixture(text=json.dumps(changed))
                client = Client(path)
                self.assert_fixed(lambda client=client: client.evaluate(self.evidence))
                self.assert_reaped(path)

    def test_execution_precedence(self):
        for code, (_, original) in self.reports.items():
            for execution in ("complete", "incomplete", "error"):
                changed = copy.deepcopy(original)
                changed["execution"] = execution
                path = self.binary_fixture(text=json.dumps(changed), code=code)
                client = Client(path)
                if execution == original["execution"]:
                    self.assertEqual(client.evaluate(self.evidence), changed)
                else:
                    self.assert_fixed(lambda client=client: client.evaluate(self.evidence))

    def test_encoding_duplicate_fields_and_exit_mismatch(self):
        good = json.dumps(self.reports[0][1])
        for text in (
            "[]",
            "null",
            "{}",
            "{",
            good + good,
            good.replace('"version":', '"version":0,"version":'),
            good.replace('"pass": 1', '"pass":0,"pass":1'),
            good.replace('"pass": 1', '"pass": NaN'),
            good.replace('"pass": 1', '"pass": 1e999'),
        ):
            path = self.binary_fixture(text=text)
            client = Client(path)
            self.assert_fixed(lambda client=client: client.evaluate(self.evidence))
        for code in (-1, 1, 2, 3, 99):
            path = self.binary_fixture(text=good, code=code)
            client = Client(path)
            self.assert_fixed(lambda client=client: client.evaluate(self.evidence))

    def test_exact_transport_limits(self):
        report = self.reports[0][1]
        text = json.dumps(report)
        path = self.binary_fixture(text=text + " " * (1048575 - len(text)), stderr="x" * 65536)
        client = Client(path)
        self.assertEqual(client.evaluate({"padding": "x" * (1048576 - 14)}), report)
        self.assert_reaped(path)

    def test_limits_reap_the_direct_child(self):
        for mode in (
            "stdout",
            "stderr",
            "both",
            "hang",
            "partial",
            "blocked-input",
            "binary",
            "empty",
        ):
            path = self.binary_fixture(action=mode)
            client = Client(path, timeout=0.4)
            start = time.monotonic()
            self.assert_fixed(lambda client=client: client.evaluate({"padding": "x" * 500000}))
            self.assertLess(time.monotonic() - start, 3)
            self.assert_reaped(path)

    def test_version_preflight_limits(self):
        for mode in ("wrong", "stdout", "stderr", "both", "hang", "binary", "empty"):
            path = self.binary_fixture(version=mode)
            start = time.monotonic()
            self.assert_fixed(lambda path=path: Client(path, timeout=0.4))
            self.assertLess(time.monotonic() - start, 3)
            self.assert_reaped(path)

    def test_invalid_input_does_not_start_child(self):
        path = self.binary_fixture(text=json.dumps(self.reports[0][1]))
        client = Client(path)
        pid = path.with_suffix(".pid")
        pid.unlink()
        cycle = []
        cycle.append(cycle)
        for evidence in (
            {"secret": float("nan")},
            {"padding": "x" * 1048576},
            cycle,
            {"secret": object()},
        ):
            self.assert_fixed(lambda evidence=evidence: client.evaluate(evidence))
            self.assertFalse(pid.exists())

    def test_invalid_preflight_inputs(self):
        for timeout in (True, 0, -1, 121, float("nan"), float("inf"), "1", 10**999):
            with self.assertRaises(AuditError):
                Client(self.binary, timeout=timeout)
        for path in ("afterstate", self.root, self.root / "missing"):
            with self.assertRaises(AuditError):
                Client(path)
        loop = self.root / "link-loop"
        loop.symlink_to(loop.name)
        self.assert_fixed(lambda: Client(loop))
        path = self.root / "not-executable"
        path.write_text("private-sentinel")
        with self.assertRaises(AuditError):
            Client(path)

    def test_async_cancellation_and_repeated_cancellation(self):
        async def check():
            client = await Client.create_async(self.binary)
            self.assertEqual(await client.evaluate_async(self.evidence), self.reports[0][1])
            with self.assertRaises(AuditError):
                Client(self.binary)
            with self.assertRaises(AuditError):
                client.evaluate(self.evidence)
            for preflight in (False, True):
                path = (
                    self.binary_fixture(version="hang")
                    if preflight
                    else self.binary_fixture(action="hang")
                )
                if not preflight:
                    prepared_client = await Client.create_async(path)
                    path.with_suffix(".pid").unlink()
                pending = (
                    asyncio.create_task(Client.create_async(path))
                    if preflight
                    else asyncio.create_task(prepared_client.evaluate_async(self.evidence))
                )
                deadline = asyncio.get_running_loop().time() + 10
                while not path.with_suffix(".pid").exists():
                    if pending.done() or asyncio.get_running_loop().time() > deadline:
                        pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)
                        self.fail("fixture did not publish child readiness")
                    await asyncio.sleep(0.01)
                pending.cancel()
                asyncio.get_running_loop().call_soon(pending.cancel)
                with self.assertRaises(asyncio.CancelledError):
                    await pending
                self.assert_reaped(path)

        asyncio.run(check())


def artifacts(options):
    wheel = Path(options.wheel).resolve()
    sdist = Path(options.sdist).resolve()
    binary = Path(options.binary).resolve()
    evidence = Path(options.evidence).resolve()
    summaries = []
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = extract_sdist(sdist, root / "source")
        execute(
            [
                options.build_python,
                "-m",
                "build",
                "--no-isolation",
                "--wheel",
                "--outdir",
                str(root / "built"),
                str(source),
            ]
        )
        from_sdist = list((root / "built").glob("*.whl"))
        if len(from_sdist) != 1:
            raise AssertionError("source distribution did not build one wheel")
        if inspect_wheel(wheel) != inspect_wheel(from_sdist[0]):
            raise AssertionError("wheel and source-distribution contents disagree")
        for name, artifact in (("wheel", wheel), ("sdist", from_sdist[0])):
            environment = root / f"env-{name}"
            venv.EnvBuilder(with_pip=True).create(environment)
            interpreter = environment / "bin/python"
            execute(
                [str(interpreter), "-m", "pip", "install", "--no-index", "--no-deps", str(artifact)]
            )
            consumer = root / f"consumer-{name}"
            consumer.mkdir()
            copied_script = consumer / "installed_tests.py"
            copied_evidence = consumer / "evidence.json"
            shutil.copyfile(__file__, copied_script)
            shutil.copyfile(evidence, copied_evidence)
            result = execute(
                [
                    str(interpreter),
                    "-I",
                    str(copied_script),
                    "--consumer",
                    "--binary",
                    str(binary),
                    "--evidence",
                    str(copied_evidence),
                ],
                cwd=consumer,
            )
            if result.stdout != b"Installed client checks passed.\n":
                raise AssertionError("consumer did not finish its checks")
            summaries.append({"artifact": name, "status": "pass"})
    summary = {
        "suite": "python-package",
        "python": ".".join(map(str, sys.version_info[:2])),
        "cases": summaries,
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
    }
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--wheel")
    parser.add_argument("--sdist")
    parser.add_argument("--build-python", default=sys.executable)
    parser.add_argument("--consumer", action="store_true")
    OPTIONS = parser.parse_args()
    if OPTIONS.consumer:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(InstalledClientTests)
        result = unittest.TextTestRunner().run(suite)
        if not result.wasSuccessful():
            sys.exit(1)
        print("Installed client checks passed.")
    else:
        if not OPTIONS.wheel or not OPTIONS.sdist:
            parser.error("--wheel and --sdist are required for artifact verification")
        artifacts(OPTIONS)

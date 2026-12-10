"""Ownership and recovery controls without requiring a Docker daemon."""

import asyncio
import copy
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from afterstate import _runtime as runtime_module
from afterstate._journal import Journal, JournalError
from afterstate._runtime import (
    OWNER_LABEL,
    SAMPLE_LABEL,
    AdmissionFailure,
    Runtime,
    RuntimeFailure,
    recover,
)

IMAGE = "python@sha256:" + "1" * 64
CONTRACT = {
    "version": "afterstate/v1",
    "operation": "resume",
    "rules": [{"probe": "tmp_visible", "expectation": "retain"}],
}


class FakeDocker:
    def __init__(self):
        self.values = {}
        self.removed = []
        self.fail_discovery = False
        self.fail_remove = False
        self.removal_started = asyncio.Event()
        self.delay_remove = 0
        self.runtime = None

    def allocate(self, runtime, ordinal=1, identifier="a" * 64):
        identity = runtime._identity
        plan = identity["samples"][ordinal - 1]
        value = {
            "Id": identifier,
            "Config": {
                "Image": identity["image"],
                "Labels": {OWNER_LABEL: identity["owner"], SAMPLE_LABEL: plan["token"]},
            },
            "Mounts": [],
            "HostConfig": {
                "Privileged": False,
                "NetworkMode": "none",
                "PidMode": "",
                "IpcMode": "private",
                "Memory": 256 * 1024 * 1024,
                "NanoCpus": 1_000_000_000,
                "PidsLimit": 128,
                "CapDrop": ["DAC_OVERRIDE", "DAC_READ_SEARCH"],
            },
        }
        self.values[identifier] = value
        return value

    async def command(self, snapshot, *args, **kwargs):
        if args[:2] == ("container", "inspect"):
            name = args[2]
            key = next((key for key in self.values if key == name or name == "bound-name"), None)
            if key is None:
                raise RuntimeFailure("docker_operation_failed")
            return json.dumps([self.values[key]]).encode()
        if args[:2] == ("container", "ls"):
            if self.fail_discovery:
                raise RuntimeFailure("docker_operation_failed")
            values = list(self.values)
            for index, arg in enumerate(args):
                if arg != "--filter":
                    continue
                value = args[index + 1]
                if value.startswith("label="):
                    name, expected = value[6:].split("=", 1)
                    values = [
                        key
                        for key in values
                        if self.values[key]["Config"]["Labels"].get(name) == expected
                    ]
                elif value.startswith("id="):
                    values = [key for key in values if key == value[3:]]
            return "\n".join(values).encode()
        if args[:3] == ("container", "rm", "-f"):
            if self.runtime is not None:
                self.assert_failure_persisted()
            self.removal_started.set()
            await asyncio.sleep(self.delay_remove)
            if self.fail_remove:
                raise RuntimeFailure("docker_operation_failed")
            self.removed.append(args[3])
            del self.values[args[3]]
            return args[3].encode()
        raise AssertionError(args)

    def assert_failure_persisted(self):
        value = json.loads((self.runtime._journal.path / "journal.json").read_text())
        assert value["state"]["cleanup_status"] == "error"


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.binary = self.root / "binary"
        self.binary.write_bytes(b"trusted executable fixture")
        self.snapshot = {"fixture": "docker"}
        self.docker = FakeDocker()
        self.patches = [
            patch.object(
                runtime_module, "_snapshot", side_effect=lambda: copy.deepcopy(self.snapshot)
            ),
            patch.object(runtime_module, "_daemon", new=AsyncMock(return_value="daemon")),
            patch.object(runtime_module, "_command", side_effect=self.docker.command),
        ]
        for item in self.patches:
            item.start()
        self.runtime = await Runtime.create(
            self.root / "run", image=IMAGE, samples=[1, 2], contract=CONTRACT, binary=self.binary
        )
        self.docker.runtime = self.runtime

    async def asyncTearDown(self):
        self.runtime.close()
        for item in reversed(self.patches):
            item.stop()
        self.temporary.cleanup()

    async def bind(self, ordinal=1, identifier="a" * 64):
        self.docker.allocate(self.runtime, ordinal, identifier)
        return await self.runtime.bind(
            ordinal, sample_uuid=f"sample-{ordinal}", epoch=1, container_name=identifier
        )

    async def test_pre_staging_ownership_confirmation_is_single_use(self):
        value = self.docker.allocate(self.runtime)
        token = self.runtime._plan(1)["token"]
        candidate = await self.runtime.bind(
            1, sample_uuid="admission-" + token, epoch=1, container_name=value["Id"]
        )
        self.assertEqual(self.runtime.state["attempts"][0]["binding"]["container"], value["Id"])
        confirmed = self.runtime.confirm_sample(candidate, "framework-sample")
        self.assertEqual(confirmed.container, candidate.container)
        self.assertEqual(confirmed.nonce, candidate.nonce)
        with self.assertRaises(RuntimeFailure):
            self.runtime.confirm_sample(candidate, "replayed")
        with self.assertRaises(RuntimeFailure):
            self.runtime.confirm_sample(confirmed, "reassigned")

    async def test_pre_staging_identity_survives_label_loss(self):
        value = self.docker.allocate(self.runtime)
        token = self.runtime._plan(1)["token"]
        await self.runtime.bind(
            1, sample_uuid="admission-" + token, epoch=1, container_name=value["Id"]
        )
        value["Config"]["Labels"].clear()
        with self.assertRaises(RuntimeFailure):
            await self.runtime._survivors()

    async def test_concurrent_bindings_and_substitution(self):
        first, second = await asyncio.gather(self.bind(), self.bind(2, "b" * 64))
        self.assertNotEqual(first.container, second.container)
        self.assertNotEqual(first.nonce, second.nonce)
        self.assertNotEqual(first.session, second.session)
        with self.assertRaisesRegex(RuntimeFailure, "binding_invalid"):
            self.runtime.record_callback(replace(first, nonce=second.nonce), "complete")
        with self.assertRaisesRegex(RuntimeFailure, "binding_invalid"):
            await self.runtime.bind(
                1, sample_uuid="replacement", epoch=1, container_name=first.container
            )

    async def test_substituted_connection_never_gets_guest_write(self):
        attempt = await self.bind()
        peer = self.docker.allocate(self.runtime, 2, "b" * 64)
        environment = SimpleNamespace(
            connection=AsyncMock(return_value=SimpleNamespace(type="docker", container=peer["Id"])),
            exec=AsyncMock(),
            write_file=AsyncMock(),
        )
        with self.assertRaisesRegex(AdmissionFailure, "container_admission_failed"):
            await self.runtime.install(attempt, environment)
        environment.exec.assert_not_called()
        environment.write_file.assert_not_called()

    async def test_callback_admission_rechecks_policy_without_guest_writes(self):
        attempt = await self.bind()
        environment = SimpleNamespace(
            connection=AsyncMock(
                return_value=SimpleNamespace(type="docker", container=attempt.container)
            ),
            exec=AsyncMock(),
            write_file=AsyncMock(),
        )
        await self.runtime.admit(attempt, environment)
        self.snapshot["changed"] = True
        with self.assertRaisesRegex(AdmissionFailure, "container_admission_failed"):
            await self.runtime.admit(attempt, environment)
        environment.exec.assert_not_called()
        environment.write_file.assert_not_called()

    async def test_guest_lifecycle_and_manifest_substitution(self):
        attempt = await self.bind()
        manifest = json.dumps({"version": "afterstate/v1", "id": attempt.session}).encode()
        observations = [{"probe": "tmp_visible", "state": "matching"}]

        async def execute(args, **kwargs):
            output = json.dumps(observations) if args[-1] == "guest-observe" else ""
            return SimpleNamespace(returncode=0, stdout=output)

        environment = SimpleNamespace(
            connection=AsyncMock(
                return_value=SimpleNamespace(type="docker", container=attempt.container)
            ),
            exec=AsyncMock(side_effect=execute),
            write_file=AsyncMock(),
            read_file=AsyncMock(return_value=manifest),
        )
        await self.runtime.install(attempt, environment)
        self.assertEqual(await self.runtime.prepare(attempt, environment), observations)
        self.assertEqual(await self.runtime.observe(attempt, environment), observations)
        self.assertEqual(self.runtime.state["attempts"][0]["guest"], "prepared")
        environment.read_file.return_value = manifest + b" "
        executed = environment.exec.call_count
        with self.assertRaisesRegex(RuntimeFailure, "guest_manifest_invalid"):
            await self.runtime.observe(attempt, environment)
        self.assertEqual(environment.exec.call_count, executed)

    async def test_guest_failure_has_fixed_diagnostic(self):
        attempt = await self.bind()
        environment = SimpleNamespace(
            connection=AsyncMock(
                return_value=SimpleNamespace(type="docker", container=attempt.container)
            ),
            exec=AsyncMock(side_effect=ValueError("private command and container")),
            write_file=AsyncMock(),
        )
        with self.assertRaisesRegex(RuntimeFailure, "^guest_operation_failed$") as raised:
            await self.runtime.install(attempt, environment)
        self.assertTrue(raised.exception.__suppress_context__)
        self.assertEqual(self.runtime.state["attempts"][0]["guest"], "bound")
        environment.write_file.assert_not_called()

    async def test_foreign_label_and_mount_rejected_before_binding(self):
        value = self.docker.allocate(self.runtime)
        value["Config"]["Labels"][OWNER_LABEL] = "foreign"
        with self.assertRaisesRegex(RuntimeFailure, "container_admission_failed"):
            await self.runtime.bind(1, sample_uuid="sample", epoch=1, container_name=value["Id"])
        self.assertEqual(self.runtime.state["attempts"], [])
        value = self.docker.allocate(self.runtime)
        value["Mounts"] = [{"Source": "/host"}]
        with self.assertRaisesRegex(RuntimeFailure, "container_admission_failed"):
            await self.runtime.bind(1, sample_uuid="sample", epoch=1, container_name=value["Id"])

    async def test_survivor_is_durable_error_before_removal_and_stays_error(self):
        attempt = await self.bind()
        peer = self.docker.allocate(self.runtime, 2, "b" * 64)
        peer["Config"]["Labels"][OWNER_LABEL] = "foreign-owner"
        outcome = await self.runtime.finalize()
        self.assertEqual((outcome.status, outcome.recovery), ("error", "complete"))
        self.assertEqual(self.docker.removed, [attempt.container])
        self.assertIn(peer["Id"], self.docker.values)
        self.assertEqual((await self.runtime.finalize()).status, "error")

    async def test_framework_absence_and_callback_failure_are_separate(self):
        attempt = await self.bind()
        self.runtime.record_callback(attempt, "error")
        self.docker.values.clear()
        self.assertEqual((await self.runtime.finalize()).status, "error")
        self.assertEqual(self.docker.removed, [])

    async def test_discovery_failure_never_means_absence(self):
        await self.bind()
        self.docker.fail_discovery = True
        self.assertEqual((await self.runtime.finalize()).status, "error")
        self.assertEqual(self.docker.removed, [])
        self.assertTrue(self.docker.values)

    async def test_missing_binary_and_repeat_recovery_preserve_original(self):
        await self.bind()
        self.docker.fail_remove = True
        self.assertEqual((await self.runtime.finalize()).status, "error")
        self.runtime.close()
        self.binary.unlink()
        self.docker.fail_remove = False
        self.docker.runtime = None
        first = await recover(self.root / "run")
        second = await recover(self.root / "run")
        self.assertEqual((first.status, second.status), ("complete", "complete"))
        with (self.root / "run/journal.json").open() as stream:
            state = json.load(stream)["state"]
        self.assertEqual(state["cleanup_status"], "error")
        self.assertEqual(state["original_status"], "pending")
        self.assertEqual(state["recovery_status"], "complete")

    async def test_recovery_cannot_remove_active_run(self):
        await self.bind()
        with self.assertRaisesRegex(JournalError, "journal_busy"):
            await recover(self.root / "run")
        self.assertEqual(self.docker.removed, [])

    async def test_recovery_rejects_malformed_bindings_and_result(self):
        await self.bind()
        original = self.runtime.state
        for mutation in (
            lambda state: state["attempts"][0]["binding"].update(epoch=True),
            lambda state: state["attempts"][0]["binding"].update(ordinal=0),
            lambda state: state.update(result={"status": "complete", "entries": []}),
            lambda state: state.update(original_status="complete"),
        ):
            state = copy.deepcopy(original)
            mutation(state)
            self.runtime._journal.update(state)
            with self.assertRaisesRegex(RuntimeFailure, "recovery_state_invalid"):
                runtime_module._validate_recovery(self.runtime._journal)
        self.runtime._journal.update(original)
        runtime_module._validate_recovery(self.runtime._journal)
        self.assertEqual(self.docker.removed, [])

    async def test_environment_and_config_changes_fail_closed(self):
        await self.bind()
        self.snapshot["fixture"] = "changed"
        self.assertEqual((await self.runtime.finalize()).status, "error")
        self.assertEqual(self.docker.removed, [])
        self.snapshot["fixture"] = "docker"
        self.runtime.config(1).write_text("changed")
        self.assertEqual((await self.runtime.finalize()).status, "error")
        self.assertEqual(self.docker.removed, [])

    async def test_failed_failure_persistence_prevents_removal(self):
        await self.bind()
        with patch.object(
            self.runtime._journal, "update", side_effect=JournalError("journal_write_failed")
        ):
            with self.assertRaisesRegex(JournalError, "journal_write_failed"):
                await self.runtime.finalize()
        self.assertEqual(self.docker.removed, [])

    async def test_double_cancellation_waits_for_remover(self):
        await self.bind()
        self.docker.delay_remove = 0.08
        finalizer = asyncio.create_task(self.runtime.finalize())
        await self.docker.removal_started.wait()
        finalizer.cancel()
        await asyncio.sleep(0.01)
        finalizer.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await finalizer
        self.assertEqual(self.docker.values, {})
        count = len(self.docker.removed)
        await asyncio.sleep(0.02)
        self.assertEqual(len(self.docker.removed), count)

    async def test_timeout_finishes_remover_before_return(self):
        await self.bind()
        self.docker.delay_remove = 10
        with patch.object(runtime_module, "_FINALIZE_TIMEOUT", 0.03):
            with self.assertRaisesRegex(RuntimeFailure, "cleanup_timeout"):
                await self.runtime.finalize()
        self.assertEqual(self.docker.removed, [])
        self.assertEqual(self.runtime.state["cleanup_status"], "error")

    async def test_finish_requires_durable_cleanup_and_closed_result(self):
        result = {
            "status": "error",
            "entries": [
                {
                    "ordinal": index,
                    "lifecycle": "error",
                    "cleanup": "error",
                    "eligible": False,
                    "report": None,
                }
                for index in (1, 2)
            ],
        }
        with patch.object(
            self.runtime._journal, "update", side_effect=JournalError("journal_write_failed")
        ):
            with self.assertRaises(JournalError):
                self.runtime.finish(result)
        saved = self.runtime.finish(result)
        saved["entries"][0]["ordinal"] = 99
        self.assertEqual(self.runtime.state["result"]["entries"][0]["ordinal"], 1)
        with self.assertRaisesRegex(RuntimeFailure, "runtime_result_invalid"):
            self.runtime.finish(result)


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_lock_inode_is_stable_and_files_are_private(self):
        journal = Journal.create(self.root / "run", {"owner": "example"}, {"value": 1})
        try:
            original = (self.root / "run/lock").stat().st_ino
            journal.update({"value": 2})
            self.assertEqual((self.root / "run/lock").stat().st_ino, original)
            for name in ("lock", "journal.json"):
                self.assertEqual((self.root / "run" / name).stat().st_mode & 0o777, 0o600)
            with self.assertRaisesRegex(JournalError, "journal_busy"):
                Journal.open(self.root / "run")
        finally:
            journal.close()
        reopened = Journal.open(self.root / "run")
        self.assertEqual(reopened.state, {"value": 2})
        reopened.close()

    def test_existing_directory_symlink_and_malformed_input_rejected(self):
        with self.assertRaises(JournalError):
            Journal.create(self.root, {}, {})
        journal = Journal.create(self.root / "run", {}, {})
        journal.close()
        path = self.root / "run/journal.json"
        path.write_text('{"version":')
        with self.assertRaisesRegex(JournalError, "journal_invalid"):
            Journal.open(self.root / "run")
        path.unlink()
        path.symlink_to(self.root / "other")
        with self.assertRaises(JournalError):
            Journal.open(self.root / "run")


class DockerAdmissionTests(unittest.TestCase):
    def test_fingerprint_matches_go_contract_golden(self):
        self.assertEqual(
            runtime_module._fingerprint(runtime_module._contract(CONTRACT)),
            "69534579fe0432f626341d4c6473bba725f9ae1d4c5969961c8b11a951484910",
        )

    def test_explicit_local_endpoint_required(self):
        for values in (
            {},
            {"DOCKER_HOST": "tcp://remote:2375"},
            {"DOCKER_HOST": runtime_module.ENDPOINT, "DOCKER_CONTEXT": ""},
            {"DOCKER_HOST": runtime_module.ENDPOINT, "DOCKER_TLS_VERIFY": "0"},
        ):
            with self.subTest(values=values), patch.dict(os.environ, values, clear=True):
                with self.assertRaisesRegex(RuntimeFailure, "docker_environment_invalid"):
                    runtime_module._snapshot()

    def test_daemon_mismatch_is_rejected(self):
        with patch.object(
            runtime_module, "_command", new=AsyncMock(side_effect=[b"one linux", b"two linux"])
        ):
            with self.assertRaisesRegex(RuntimeFailure, "docker_identity_invalid"):
                asyncio.run(runtime_module._daemon({}))


class NonregularInputTests(unittest.TestCase):
    def assert_prompt_rejection(self, script):
        with tempfile.TemporaryDirectory() as directory:
            child = subprocess.Popen(
                [sys.executable, "-c", textwrap.dedent(script), directory],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                try:
                    output, errors = child.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.communicate()
                    self.fail("nonregular input blocked the child process")
                self.assertEqual(child.returncode, 0, errors)
                self.assertEqual(output, "rejected\n")
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()

    def test_fifo_journal_recovery_rejects_without_blocking(self):
        self.assert_prompt_rejection("""
            import asyncio, os, sys
            from pathlib import Path
            from afterstate._journal import Journal, JournalError
            from afterstate._runtime import recover

            path = Path(sys.argv[1]) / "run"
            journal = Journal.create(path, {}, {})
            journal.close()
            (path / "journal.json").unlink()
            os.mkfifo(path / "journal.json", 0o600)
            try:
                asyncio.run(recover(path))
            except JournalError as error:
                assert str(error) == "journal_invalid"
            else:
                raise AssertionError("FIFO journal was accepted")
            print("rejected")
        """)

    def test_fifo_generated_config_finalization_rejects_without_blocking(self):
        self.assert_prompt_rejection("""
            import asyncio, os, sys
            from pathlib import Path
            from unittest.mock import AsyncMock, patch
            from afterstate import _runtime as module

            async def main():
                path = Path(sys.argv[1])
                binary = path / "binary"
                binary.write_bytes(b"trusted binary fixture")
                with (
                    patch.object(module, "_snapshot", return_value={}),
                    patch.object(module, "_daemon", new=AsyncMock(return_value="daemon")),
                    patch.object(module, "_command", new=AsyncMock()) as command,
                    patch.object(module, "_FINALIZE_TIMEOUT", 0.05),
                ):
                    runtime = await module.Runtime.create(
                        path / "run", image="python@sha256:" + "1" * 64, samples=[1],
                        contract={"version": "afterstate/v1", "operation": "resume",
                                  "rules": [{"probe": "tmp_visible", "expectation": "retain"}]},
                        binary=binary,
                    )
                    try:
                        config = runtime.config(1)
                        config.unlink()
                        os.mkfifo(config, 0o600)
                        result = await runtime.finalize()
                        assert (result.status, result.recovery) == ("error", "error")
                        assert runtime.state["cleanup_status"] == "error"
                        command.assert_not_called()
                    finally:
                        runtime.close()
                print("rejected")

            asyncio.run(main())
        """)

    def test_fifo_docker_config_admission_rejects_without_blocking(self):
        self.assert_prompt_rejection("""
            import os, sys
            from pathlib import Path
            from unittest.mock import patch
            from afterstate._runtime import ENDPOINT, RuntimeFailure, _snapshot

            path = Path(sys.argv[1])
            docker = path / "docker"
            docker.write_text("#!/bin/sh\\nexit 1\\n")
            docker.chmod(0o700)
            os.mkfifo(path / "config.json", 0o600)
            with patch.dict(os.environ, {
                "DOCKER_HOST": ENDPOINT, "DOCKER_CONFIG": str(path), "PATH": str(path),
            }, clear=True):
                try:
                    _snapshot()
                except RuntimeFailure as error:
                    assert str(error) == "docker_environment_invalid"
                else:
                    raise AssertionError("FIFO Docker config was accepted")
            print("rejected")
        """)


if __name__ == "__main__":
    unittest.main()

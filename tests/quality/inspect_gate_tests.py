"""Transport semantics and generation fencing for the pinned Inspect adapter."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from afterstate._admission import Gate, Held
from afterstate._inspect_gate import _Fenced


class FencedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.gate = Gate.create(
            Path(self.directory.name) / "gate",
            owner="a" * 32,
            daemon="synthetic",
            contract="afterstate/disposal/v1",
        )
        self.permit = await self.gate.reserve(1)
        await self.gate.activate(self.permit, "c" * 64)
        self.runtime = SimpleNamespace(
            recheck=AsyncMock(),
            _inspect=AsyncMock(return_value={"Id": "c" * 64}),
            _verify=Mock(),
            _plan=Mock(return_value={}),
        )
        self.original = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(returncode=1, stdout="", stderr="")),
            write_file=AsyncMock(),
            read_file=AsyncMock(return_value=b"value"),
        )
        self.environment = _Fenced(
            self.original,
            SimpleNamespace(runtime=self.runtime, gate=self.gate),
            self.permit,
            "c" * 64,
        )

    async def asyncTearDown(self):
        self.gate.close()
        self.directory.cleanup()

    async def test_nonzero_exit_is_an_ordinary_result(self):
        self.assertEqual((await self.environment.exec(["false"])).returncode, 1)
        self.assertEqual(self.gate.state["phase"], "active")

    async def test_file_permissions_are_declared_and_forwarded(self):
        self.assertTrue(self.environment._supports_file_user("write_file"))
        self.assertTrue(self.environment._supports_file_user("read_file"))
        await self.environment.write_file("/synthetic", b"value", user="root")
        self.original.write_file.assert_awaited_once_with("/synthetic", b"value", user="root")
        self.assertEqual(
            await self.environment.read_file("/synthetic", False, user="root"), b"value"
        )
        self.original.read_file.assert_awaited_once_with("/synthetic", text=False, user="root")

    async def test_missing_file_preserves_semantics(self):
        self.original.read_file.side_effect = FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            await self.environment.read_file("/missing")
        self.assertEqual(self.gate.state["phase"], "active")

    async def test_timeout_quarantines(self):
        self.original.exec.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            await self.environment.exec(["synthetic"])
        self.assertEqual(self.gate.state["phase"], "quarantined")

    async def test_stale_handle_never_invokes_transport(self):
        await self.gate.begin_disposal(self.permit)
        await self.gate.disposed(self.permit, absent=True)
        with self.assertRaises(Held):
            await self.environment.exec(["synthetic"])
        self.original.exec.assert_not_awaited()

    async def test_stale_remote_rpc_uses_fenced_proxy(self):
        from inspect_ai.util._sandbox.events import SandboxEnvironmentProxy
        from inspect_ai.util._sandbox.exec_remote import ExecRemoteCommonOptions, ExecRemoteProcess

        proxy = SandboxEnvironmentProxy(self.environment)
        process = ExecRemoteProcess(proxy, ["sleep", "60"], ExecRemoteCommonOptions(), 2)
        await self.gate.begin_disposal(self.permit)
        await self.gate.disposed(self.permit, absent=True)
        successor = await self.gate.reserve(2)
        await self.gate.activate(successor, "d" * 64)
        with self.assertRaises(Held):
            await process._transport("exec_remote_poll", {"pid": 123}, False)
        self.original.exec.assert_not_awaited()

    async def test_public_proxy_forwards_concurrency(self):
        from inspect_ai.util._sandbox.events import SandboxEnvironmentProxy

        proxy = SandboxEnvironmentProxy(self.environment)
        with proxy.no_events():
            await proxy.exec(["false"], concurrency=False)
        self.assertIs(self.original.exec.await_args.kwargs["concurrency"], False)

    async def test_connection_has_no_mutable_name_or_shell_escape(self):
        connection = await self.environment.connection()
        self.assertEqual(connection.container, "c" * 64)
        self.assertEqual(connection.command, "")
        self.assertIsNone(connection.vscode_command)
        with self.assertRaises(NotImplementedError):
            await self.environment.exec_remote(["synthetic"])


if __name__ == "__main__":
    unittest.main()

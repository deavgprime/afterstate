"""Real child-process stream and cancellation controls."""

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

from afterstate._process import ProcessError, capture, run


class ProcessTests(unittest.IsolatedAsyncioTestCase):
    async def test_separate_streams_and_nonzero_status(self):
        script = "import os; os.write(1,b'out'); os.write(2,b'err'); raise SystemExit(7)"
        self.assertEqual(
            await capture([sys.executable, "-c", script], timeout=5), (7, b"out", b"err")
        )
        self.assertEqual(await run([sys.executable, "-c", script], timeout=5), (7, b"out"))

    async def test_both_stream_limits(self):
        for fd in (1, 2):
            with self.subTest(fd=fd), self.assertRaises(ProcessError):
                await capture(
                    [sys.executable, "-c", f"import os; os.write({fd},b'x'*1024)"],
                    timeout=5,
                    output_limit=128,
                    error_limit=128,
                )

    async def test_payload_and_environment(self):
        result = await capture(
            [
                sys.executable,
                "-c",
                "import os,sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); print(os.environ['CONTROL'],file=sys.stderr)",
            ],
            b"payload",
            timeout=5,
            env={"CONTROL": "value"},
        )
        self.assertEqual(result, (0, b"payload", b"value\n"))

    async def test_cancel_and_timeout_reap_child(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel), tempfile.TemporaryDirectory() as root:
                pid_file = Path(root) / "pid"
                task = asyncio.create_task(
                    capture(
                        [
                            sys.executable,
                            "-c",
                            "import os,sys,time; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(30)",
                            str(pid_file),
                        ],
                        timeout=5 if cancel else 0.5,
                    )
                )
                async with asyncio.timeout(4):
                    while not pid_file.exists() or not pid_file.read_text():
                        await asyncio.sleep(0.01)
                pid = int(pid_file.read_text())
                if cancel:
                    task.cancel()
                with self.assertRaises(asyncio.CancelledError if cancel else ProcessError):
                    await task
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)


if __name__ == "__main__":
    unittest.main()

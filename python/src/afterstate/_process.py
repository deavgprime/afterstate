"""Bounded direct-child transport for trusted Linux executables."""

import asyncio
import contextlib
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence


class ProcessError(RuntimeError):
    """The direct child could not complete within its transport limits."""


async def _ready(fd: int, *, writing: bool = False) -> None:
    loop = asyncio.get_running_loop()
    future = loop.create_future()

    def wake() -> None:
        if not future.done():
            future.set_result(None)

    add = loop.add_writer if writing else loop.add_reader
    remove = loop.remove_writer if writing else loop.remove_reader
    add(fd, wake)
    try:
        await future
    finally:
        remove(fd)


async def _read(fd: int, limit: int, *, retain: bool) -> bytes:
    result = bytearray()
    count = 0
    while True:
        try:
            part = os.read(fd, min(65536, limit - count + 1))
        except BlockingIOError:
            await _ready(fd)
            continue
        if not part:
            return bytes(result)
        count += len(part)
        if count > limit:
            raise ProcessError("process output exceeds its limit")
        if retain:
            result.extend(part)


async def _write(fd: int, payload: bytes) -> None:
    view = memoryview(payload)
    try:
        while view:
            try:
                written = os.write(fd, view[:65536])
            except BlockingIOError:
                await _ready(fd, writing=True)
                continue
            view = view[written:]
    except BrokenPipeError:
        pass


async def _wait(process: subprocess.Popen) -> int:
    while process.poll() is None:
        await asyncio.sleep(0.01)
    return process.returncode


async def _finish(process: subprocess.Popen, tasks: list[asyncio.Task]) -> None:
    await asyncio.gather(*tasks, return_exceptions=True)
    await _wait(process)


async def run(
    args: Sequence[str],
    payload: bytes = b"",
    *,
    timeout: float,
    output_limit: int = 1048576,
    error_limit: int = 65536,
    env: Mapping[str, str] | None = None,
) -> tuple[int, bytes]:
    """Run a bounded child, discarding stderr for existing private diagnostics."""
    code, output, _ = await _run(
        args,
        payload,
        timeout=timeout,
        output_limit=output_limit,
        error_limit=error_limit,
        env=env,
        retain_error=False,
    )
    return code, output


async def capture(
    args: Sequence[str],
    payload: bytes = b"",
    *,
    timeout: float,
    output_limit: int = 1048576,
    error_limit: int = 65536,
    env: Mapping[str, str] | None = None,
) -> tuple[int, bytes, bytes]:
    """Preserve both capped task streams without exposing them in diagnostics."""
    return await _run(
        args,
        payload,
        timeout=timeout,
        output_limit=output_limit,
        error_limit=error_limit,
        env=env,
        retain_error=True,
    )


async def _run(
    args,
    payload,
    *,
    timeout,
    output_limit,
    error_limit,
    env,
    retain_error,
):
    """Reap the trusted direct child before return, including cancellation.

    The executable must not create descendants that retain pipes.
    The caller enforces its input limit.
    """
    if sys.platform != "linux":
        raise ProcessError("process transport requires Linux")
    process = None
    tasks: list[asyncio.Task] = []
    try:
        # Popen completes before the first cancellation point, retaining ownership
        # even if cancellation arrives during process creation.
        process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            env=env,
        )
        for stream in (process.stdin, process.stdout, process.stderr):
            os.set_blocking(stream.fileno(), False)

        async def write() -> None:
            try:
                await _write(process.stdin.fileno(), payload)
            finally:
                process.stdin.close()

        tasks = [
            asyncio.create_task(_read(process.stdout.fileno(), output_limit, retain=True)),
            asyncio.create_task(_read(process.stderr.fileno(), error_limit, retain=retain_error)),
            asyncio.create_task(write()),
            asyncio.create_task(_wait(process)),
        ]
        result = await asyncio.wait_for(asyncio.gather(*tasks), timeout)
        return result[3], result[0], result[1]
    except TimeoutError:
        raise ProcessError("process exceeded its time limit") from None
    except (OSError, ValueError):
        raise ProcessError("process execution unavailable") from None
    finally:
        if process is not None:
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
            for task in tasks:
                task.cancel()
            finish = asyncio.create_task(_finish(process, tasks))
            cancelled = False
            while not finish.done():
                try:
                    await asyncio.shield(finish)
                except asyncio.CancelledError:
                    cancelled = True
            finish.result()
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
            if cancelled and sys.exception() is None:
                raise asyncio.CancelledError

"""Client for the separately installed trusted Afterstate executable."""

import asyncio
import json
import math
import os
import stat
import sys
from pathlib import Path
from typing import Any

from ._process import ProcessError, run
from ._report import validate

_LIMIT = 1048576


class AuditError(RuntimeError):
    """The client could not obtain a valid report; the message contains no evidence."""


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _constant(_: str) -> None:
    raise ValueError


def _sync_available() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AuditError("use the asynchronous client inside an event loop")


class Client:
    """Evaluate supplied OS lifecycle evidence with an explicit compatible binary.

    Linux and Python 3.11/3.12 are the tested platforms. The trusted executable
    must not create descendant processes. Each invocation is limited to timeout
    seconds, 1 MiB input/stdout, and 64 KiB stderr. timeout must be in (0, 120].
    """

    def __init__(self, binary: str | os.PathLike[str], *, timeout: float = 15.0):
        _sync_available()
        self._configure(binary, timeout)
        asyncio.run(self._preflight())

    @classmethod
    async def create_async(
        cls, binary: str | os.PathLike[str], *, timeout: float = 15.0
    ) -> "Client":
        """Validate a client without blocking an existing event loop on I/O."""
        client = cls.__new__(cls)
        client._configure(binary, timeout)
        await client._preflight()
        return client

    def _configure(self, binary: str | os.PathLike[str], timeout: float) -> None:
        if sys.platform != "linux":
            raise AuditError("the client requires Linux")
        if (
            type(timeout) not in (int, float)
            or not 0 < timeout <= 120
            or not math.isfinite(timeout)
        ):
            raise AuditError("timeout must be finite and in (0, 120] seconds")
        try:
            path = Path(binary)
            if not path.is_absolute():
                raise ValueError
            path = path.resolve(strict=True)
            if not stat.S_ISREG(path.stat().st_mode) or not os.access(path, os.X_OK):
                raise ValueError
        except (OSError, ValueError, TypeError, RuntimeError):
            raise AuditError("binary must be an absolute executable file path") from None
        self._binary = str(path)
        self._timeout = float(timeout)

    @property
    def binary(self) -> Path:
        """The resolved explicit executable path."""
        return Path(self._binary)

    @property
    def core_version(self) -> str:
        """The single compatible core version."""
        return "0.1.0-dev"

    async def _preflight(self) -> None:
        try:
            code, output = await run([self._binary, "version"], timeout=self._timeout)
        except ProcessError:
            raise AuditError("binary compatibility check unavailable") from None
        if code != 0 or output != b"afterstate 0.1.0-dev\n":
            raise AuditError("unsupported binary version")

    def evaluate(self, evidence: dict[str, Any]) -> dict[str, Any]:
        """Return a validated report. Valid exit codes 0 through 3 remain data."""
        _sync_available()
        return asyncio.run(self.evaluate_async(evidence))

    async def evaluate_async(self, evidence: dict[str, Any]) -> dict[str, Any]:
        """Evaluate evidence without blocking an existing event loop on I/O."""
        payload = bytearray()
        try:
            for piece in json.JSONEncoder(allow_nan=False, separators=(",", ":")).iterencode(
                evidence
            ):
                if len(payload) + len(piece) > _LIMIT:
                    raise AuditError("evidence exceeds the input limit")
                payload.extend(piece.encode("ascii"))
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise AuditError("evidence is not valid JSON") from None
        try:
            code, output = await run(
                [self._binary, "evaluate"], bytes(payload), timeout=self._timeout
            )
        except ProcessError:
            raise AuditError("audit execution unavailable") from None
        try:
            report = json.loads(
                output.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_constant
            )
        except (ValueError, UnicodeError, RecursionError):
            raise AuditError("invalid report encoding") from None
        if not validate(report, code):
            raise AuditError("invalid report contract")
        return report

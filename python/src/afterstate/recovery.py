"""Targeted local guidance and independent verification of owned disposal."""

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

from ._journal import Journal, JournalError
from ._runtime import RuntimeFailure, _recovery_runtime, recover
from .live import snapshot


def guidance(work_dir):
    """Return private argument vectors, never shell-interpolated commands.

    Guidance is advisory. Verify and recover independently validate ownership,
    the original provider endpoint and the lifetime lock before doing any work.
    """
    current = snapshot(work_dir)
    target = str(Path(work_dir).absolute())
    prefix = [sys.executable, "-m", "afterstate.recovery"]
    return {
        "version": "afterstate/recovery-guidance/v1",
        "reason": current["reason"],
        "requirement": "prior_owned_allocations_absent",
        "action": "verify_disposal"
        if current["phase"] == "closed"
        else "stop_controller_then_verify",
        "verify_argv": prefix + ["verify", target],
        "recover_argv": prefix + ["recover", target],
    }


async def verify(work_dir):
    """Check independent absence without removing resources or changing results.

    An active controller is refused. A verified result applies only to the
    journal-owned allocations at this check, not to arbitrary external state.
    """
    journal = Journal.open(work_dir)
    try:
        runtime = _recovery_runtime(journal)
        await runtime.recheck()
        survivors = await runtime._survivors()
        return {
            "version": "afterstate/disposal-verification/v1",
            "decision": "unknown"
            if getattr(runtime, "uncertain", False)
            else ("failed" if survivors else "verified"),
            "remaining": len(survivors),
        }
    finally:
        journal.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verify or recover one owned local run.")
    parser.add_argument("action", choices=("guidance", "verify", "recover"))
    parser.add_argument("work_dir", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "guidance":
            result = guidance(args.work_dir)
        elif args.action == "verify":
            result = asyncio.run(verify(args.work_dir))
        else:
            result = asdict(asyncio.run(recover(args.work_dir)))
        print(json.dumps(result, sort_keys=True))
        return int(
            result.get("decision") in {"failed", "unknown"} or result.get("status") == "error"
        )
    except (JournalError, RuntimeFailure, OSError, ValueError):
        print("owned recovery or verification unavailable", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

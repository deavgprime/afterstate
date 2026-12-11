"""Installed Inspect hard-crash and non-resumption controls."""

import argparse
import asyncio
import hashlib
import importlib.util
import os
import sys
from pathlib import Path

from afterstate._inspect_gate import _Fenced
from afterstate._journal import JournalError
from afterstate._runtime import Runtime
from afterstate.inspect import OwnedDocker, evaluate_async
from inspect_ai.util._sandbox.docker.docker import DockerSandboxEnvironment


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


async def child(args, control, fixture):
    root = args.child
    if args.resume:

        async def forbidden_allocation(cls, *positional, **kwargs):
            (root / "restart-forbidden").write_text("provider allocation attempted")
            raise AssertionError("restart attempted provider allocation")

        DockerSandboxEnvironment.sample_init = classmethod(forbidden_allocation)

        async def forbidden_guest(self, operation):
            (root / "restart-forbidden").write_text("guest operation attempted")
            raise AssertionError("restart attempted guest operation")

        _Fenced._call = forbidden_guest
    else:
        checkpoint = control.Checkpoints(root, args.target)
        checkpoint.journal()
        create = Runtime.create.__func__

        async def configured(cls, *positional, **kwargs):
            runtime = await create(cls, *positional, **kwargs)
            checkpoint({"kind": "configured", "role": "ownership"})
            return runtime

        Runtime.create = classmethod(configured)
        initialize = DockerSandboxEnvironment.sample_init.__func__

        async def allocated(cls, *positional, **kwargs):
            environments = await initialize(cls, *positional, **kwargs)
            checkpoint({"kind": "provider", "operation": "allocate"})
            return environments

        DockerSandboxEnvironment.sample_init = classmethod(allocated)
        cleanup = DockerSandboxEnvironment.sample_cleanup.__func__

        async def removed(cls, *positional, **kwargs):
            await cleanup(cls, *positional, **kwargs)
            checkpoint({"kind": "provider", "operation": "remove"})

        DockerSandboxEnvironment.sample_cleanup = classmethod(removed)
    task = fixture.task_for(control.IMAGE, {})
    try:
        result = await evaluate_async(
            task,
            binary=args.binary,
            work_dir=root / "run",
            contract=fixture.CONTRACT,
            docker=OwnedDocker(image=control.IMAGE),
            enforce_disposal=True,
            model="mockllm/model",
            max_samples=1,
        )
    except JournalError:
        if not args.resume:
            raise
        (root / "restart-refused").write_text("refused")
        return
    if args.resume:
        raise AssertionError("existing work directory was accepted")
    assert result.usable and result.admission["completed"] == 2
    fixture.outcomes(result.logs)
    (root / "complete").write_text("complete")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--forbid-root", type=Path, required=True)
    parser.add_argument("--recovery-python", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--child", type=Path)
    parser.add_argument("--target", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    control, fixture, acceptance = (
        load("crash_control"),
        load("inspect_overhead"),
        load("admission_acceptance"),
    )
    origin = acceptance.installed_origin([args.forbid_root.resolve()])
    origin["framework"] = "inspect"
    assert origin["wheel_sha256"] == hashlib.sha256(args.wheel.read_bytes()).hexdigest()
    origin["control_hashes"] = {
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in (
            "inspect_crash_acceptance.py",
            "crash_control.py",
            "inspect_overhead.py",
            "admission_acceptance.py",
        )
    }
    if args.child:
        asyncio.run(child(args, control, fixture))
        return
    if args.work_dir is None or args.output is None or args.recovery_python is None:
        parser.error("parent requires work-dir, output, and recovery-python")

    def command(root, target, *, resume=False):
        return [
            sys.executable,
            "-I",
            str(Path(__file__).resolve()),
            "--binary",
            str(args.binary.resolve()),
            "--wheel",
            str(args.wheel.resolve()),
            "--forbid-root",
            str(args.forbid_root.resolve()),
            "--child",
            str(root.resolve()),
            "--target",
            str(target),
            *(["--resume"] if resume else []),
        ]

    control.run_matrix(args, command, origin)


if __name__ == "__main__":
    main()

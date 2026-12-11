"""Installed Harbor hard-crash and non-resumption controls."""

import argparse
import asyncio
import hashlib
import importlib.util
import os
import sys
from pathlib import Path

from afterstate import _harbor_provider
from afterstate._journal import JournalError
from afterstate._ownership import Ownership
from afterstate.harbor import evaluate_async
from harbor.models.trial.config import AgentConfig, EnvironmentConfig, TaskConfig, TrialConfig


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


async def child(args, control, fixture):
    root = args.child
    fixture.STATE.update(case="crash", setup=[], agent=[], constructed=[], uploads=[])
    task = fixture.fixture(root / "restart-fixture" if args.resume else root, False)
    configs = [
        TrialConfig(
            task=TaskConfig(path=task),
            trial_name="control-" + str(i),
            agent=AgentConfig(import_path=fixture.__name__ + ":Agent"),
            environment=EnvironmentConfig(),
        )
        for i in (1, 2)
    ]
    command = _harbor_provider._command
    if args.resume:
        capture = _harbor_provider.capture

        async def guarded_capture(argv, *positional, **kwargs):
            if argv[3:4] in (["exec"], ["cp"]):
                (root / "restart-forbidden").write_text("guest operation attempted")
                raise AssertionError("restart attempted guest operation")
            return await capture(argv, *positional, **kwargs)

        _harbor_provider.capture = guarded_capture

        async def guarded(snapshot, *positional, **kwargs):
            if positional[:2] in (("container", "create"), ("container", "exec")):
                (root / "restart-forbidden").write_text("provider work attempted")
                raise AssertionError("restart attempted provider work")
            return await command(snapshot, *positional, **kwargs)

        _harbor_provider._command = guarded
    else:
        checkpoint = control.Checkpoints(root, args.target)
        checkpoint.journal()
        create = Ownership.create.__func__

        async def configured(cls, *positional, **kwargs):
            ownership = await create(cls, *positional, **kwargs)
            checkpoint({"kind": "configured", "role": "ownership"})
            return ownership

        Ownership.create = classmethod(configured)

        async def checked(snapshot, *positional, **kwargs):
            result = await command(snapshot, *positional, **kwargs)
            if positional[:2] in (("container", "create"), ("container", "rm")):
                operation = "allocate" if positional[1] == "create" else "remove"
                checkpoint({"kind": "provider", "operation": operation})
            return result

        _harbor_provider._command = checked
    try:
        result = await evaluate_async(configs, image=control.IMAGE, work_dir=root / "run")
    except JournalError:
        if not args.resume:
            raise
        (root / "restart-refused").write_text("refused")
        return
    if args.resume:
        raise AssertionError("existing work directory was accepted")
    assert result.complete and len(result.trials) == 2
    for trial in result.trials:
        assert not trial.recorded_exceptions()
        assert trial.verifier_result.rewards == {"reward": 7.0}
    assert len(set(fixture.STATE["setup"])) == 2
    assert len(set(fixture.STATE["agent"])) == 2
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
    control, fixture = load("crash_control"), load("harbor_admission_acceptance")
    origin = fixture.installed_origin([args.forbid_root.resolve()])
    origin["framework"] = "harbor"
    assert origin["wheel_sha256"] == hashlib.sha256(args.wheel.read_bytes()).hexdigest()
    origin["control_hashes"] = {
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in (
            "harbor_crash_acceptance.py",
            "crash_control.py",
            "harbor_admission_acceptance.py",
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

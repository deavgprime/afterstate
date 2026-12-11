"""Installed Harbor successor journal-write failure controls."""

import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from afterstate._harbor_provider import OwnedEnvironment
from afterstate._journal import Journal, JournalError
from afterstate.harbor import evaluate_async
from afterstate.live import snapshot
from afterstate.recovery import recover, verify
from harbor.models.trial.config import AgentConfig, EnvironmentConfig, TaskConfig, TrialConfig


def load_fixture():
    spec = importlib.util.spec_from_file_location(
        "harbor_admission_acceptance", Path(__file__).with_name("harbor_admission_acceptance.py")
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


async def scenario(root, case, fixture, peer):
    root.mkdir(mode=0o700)
    fixture.STATE.clear()
    fixture.STATE.update(case="write-failure", setup=[], agent=[], constructed=[], uploads=[])
    task = fixture.fixture(root, False)
    configs = [
        TrialConfig(
            task=TaskConfig(path=task),
            trial_name="control-" + str(index),
            agent=AgentConfig(import_path=fixture.__name__ + ":Agent"),
            environment=EnvironmentConfig(),
        )
        for index in (1, 2)
    ]
    update, call = Journal.update, OwnedEnvironment._call
    fired, guest_calls, constructed = [], [], []
    first_result = root / "run/trials/control-1/result.json"

    async def configure(trial):
        constructed.append(trial.id)

    async def observed_call(environment, *args, **kwargs):
        guest_calls.append(environment._binding.permit.ordinal)
        return await call(environment, *args, **kwargs)

    def injected(journal, state):
        binding = case == "binding" and state.get("intents") == ["bound", "bound"]
        admission = state.get("ordinal") == 2 and state.get("phase") == {
            "activation": "active",
            "reservation": "reserved",
        }.get(case, "never")
        if not fired and (binding or admission):
            document = json.loads((root / "run/journal.json").read_bytes())
            owner = document["identity"]["owner"]
            survivors = fixture.docker(
                "container", "ls", "-aq", "--filter", "label=" + fixture.OWNER_LABEL + "=" + owner
            ).split()
            assert len(survivors) == (0 if case == "reservation" else 1)
            original = first_result.read_bytes()
            assert json.loads(original)["verifier_result"]["rewards"] == {"reward": 7.0}
            fired.append(original)
            raise JournalError("injected_journal_write_failure")
        return update(journal, state)

    result, raised = None, None
    with (
        patch.object(Journal, "update", injected),
        patch.object(OwnedEnvironment, "_call", observed_call),
    ):
        try:
            result = await evaluate_async(
                configs, image=fixture.IMAGE, work_dir=root / "run", configure_trial=configure
            )
        except JournalError as exc:
            raised = exc
    assert len(fired) == 1
    assert guest_calls and set(guest_calls) == {1}
    assert len(constructed) == (1 if case == "reservation" else 2)
    assert fixture.STATE["setup"] == [constructed[0]]
    assert fixture.STATE["agent"] == [constructed[0]]
    assert first_result.read_bytes() == fired[0]
    if raised is not None:
        assert str(raised) == "injected_journal_write_failure"
    else:
        assert result is not None and not result.complete and len(result.trials) == 2
        assert result.trials[0].verifier_result.rewards == {"reward": 7.0}
        assert result.trials[1].recorded_exceptions()
        assert "injected_journal_write_failure" in result.trials[1].model_dump_json()
    phase = snapshot(root / "run")["phase"]
    assert (
        phase == {"binding": "quarantined", "activation": "reserved", "reservation": "ready"}[case]
    )
    journal = root / "run/journal.json"
    before = journal.read_bytes()
    owner = json.loads(before)["identity"]["owner"]
    expected = "unknown" if case == "binding" else "verified"
    assert (await verify(root / "run"))["decision"] == expected
    assert journal.read_bytes() == before
    admission = (root / "run/admission/journal.json").read_bytes()
    original = json.loads(before)["state"]
    for _ in range(2):
        assert (await recover(root / "run")).status == (
            "error" if case == "binding" else "complete"
        )
        after = json.loads(journal.read_bytes())["state"]
        assert after["result"] == original["result"]
        assert after["original_status"] == original["original_status"]
        assert first_result.read_bytes() == fired[0]
        assert (root / "run/admission/journal.json").read_bytes() == admission
        assert not fixture.docker(
            "container", "ls", "-aq", "--filter", "label=" + fixture.OWNER_LABEL + "=" + owner
        )
        assert (
            fixture.docker("container", "inspect", "--format", "{{.State.Running}}", peer) == "true"
        )
    return {
        "case": case,
        "phase": phase,
        "verification": expected,
        "passed": True,
        "successor_guest_calls": 0,
        "original_preserved": True,
        "owned_survivors": 0,
    }


async def main():
    parser = argparse.ArgumentParser()
    for name in ("work-dir", "output", "forbid-root", "wheel"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    fixture = load_fixture()
    origin = fixture.installed_origin([args.forbid_root.resolve()])
    assert origin["wheel_sha256"] == hashlib.sha256(args.wheel.read_bytes()).hexdigest()
    origin["control_hashes"] = {
        name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ("harbor_write_acceptance.py", "harbor_admission_acceptance.py")
    }
    os.umask(0o077)
    args.work_dir.mkdir(mode=0o700)
    peer = fixture.docker(
        "container", "create", "--network", "none", fixture.IMAGE, "sleep", "infinity"
    )
    results = []
    try:
        fixture.docker("container", "start", peer)
        for case in ("binding", "activation", "reservation"):
            results.append(await scenario(args.work_dir / case, case, fixture, peer))
    finally:
        fixture.docker("container", "rm", "--force", peer)
    args.output.write_text(
        json.dumps({"status": "passed", "origin": origin, "cases": results}, indent=2) + "\n"
    )


if __name__ == "__main__":
    asyncio.run(main())

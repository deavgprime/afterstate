"""Installed Inspect control: non-authoritative observations never gate work."""

import argparse
import asyncio
import importlib.metadata
import importlib.util
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from afterstate.observation import observe_disposal
from inspect_ai import Task, eval_async
from inspect_ai.dataset import Sample
from inspect_ai.scorer import Score, mean, scorer
from inspect_ai.solver import solver
from inspect_ai.util import SandboxEnvironmentSpec, sandbox
from inspect_ai.util._sandbox.docker.docker import DockerSandboxEnvironment


def helpers():
    spec = importlib.util.spec_from_file_location(
        "observer_fixture", Path(__file__).with_name("inspect_overhead.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def run_case(root, retained, fixture):
    root = root.resolve()
    root.mkdir(mode=0o700)
    owner = uuid4().hex
    records, events, observations = {}, [], []
    configs = []
    for ordinal in (1, 2):
        config = root / f"sample-{ordinal}.json"
        config.write_text(json.dumps(fixture.baseline_config(fixture.IMAGE, owner)))
        configs.append(config)

    @solver
    def setup():
        async def run(state, generate):
            result = await sandbox().exec(["cat", "/tmp/staged", "/etc/hostname"], timeout=15)
            assert result.returncode == 0
            content, name = result.stdout.splitlines()
            assert content == "staging-confirmed"
            value = await fixture.inspect_container(name)
            fixture.policy(value, fixture.IMAGE)
            if state.sample_id == 2:
                assert len(observations) == 1
                assert observations[0].would_hold is retained
                present = bool(await fixture.identities(f"id={records[1]}"))
                assert present is retained
            records[state.sample_id] = value["Id"]
            events.extend(((state.sample_id, "staging"), (state.sample_id, "setup")))
            return state

        return run

    @solver
    def solve():
        original = fixture.double_integer()

        async def run(state, generate):
            state = await original(state, generate)
            events.append((state.sample_id, "solver"))
            return state

        return run

    @scorer(metrics=[mean()])
    def correct_answer():
        async def score(state, target):
            events.append((state.sample_id, "scoring"))
            return Score(value=7 if state.output.completion == target.text else 0)

        return score

    original_cleanup = DockerSandboxEnvironment.sample_cleanup

    async def cleanup(cls, task_name, config, environments, interrupted):
        ordinal = configs.index(Path(config)) + 1
        assert not interrupted
        if not (retained and ordinal == 1):
            await original_cleanup(task_name, config, environments, interrupted)
        absent = not await fixture.identities(f"id={records[ordinal]}")
        observation = observe_disposal(absent=absent)
        observations.append(observation)
        events.append((ordinal, "cleanup"))

    task = Task(
        name="disposal-observer-control",
        dataset=[
            Sample(
                id=ordinal,
                input=str(value),
                target=str(value * 2),
                files={"/tmp/staged": "staging-confirmed\n"},
                sandbox=SandboxEnvironmentSpec("docker", str(configs[ordinal - 1])),
            )
            for ordinal, value in ((1, 5), (2, 8))
        ],
        setup=setup(),
        solver=solve(),
        scorer=correct_answer(),
    )
    try:
        with patch.object(DockerSandboxEnvironment, "sample_cleanup", classmethod(cleanup)):
            logs = await eval_async(
                task,
                model="mockllm/model",
                max_samples=1,
                max_sandboxes=1,
                max_tasks=1,
                epochs=1,
                retry_on_error=0,
                task_retry_attempts=0,
                checkpoint=False,
                sandbox_cleanup=True,
                sandbox_prebuilt=True,
                fail_on_error=False,
                score_on_error=False,
                log_dir=str(root / "logs"),
                log_format="json",
                log_samples=True,
                log_header_only=False,
                log_model_api=False,
                log_shared=False,
                log_realtime=False,
                sample_shuffle=False,
                run_samples=True,
                score=True,
                ctl_server=False,
                acp_server=False,
                notification=False,
            )
        assert len(logs) == 1 and logs[0].status == "success"
        assert not logs[0].stats.model_usage
        samples = sorted(logs[0].samples, key=lambda sample: sample.id)
        assert [sample.id for sample in samples] == [1, 2]
        assert all(sample.error is None and sample.limit is None for sample in samples)
        outcomes = [
            (s.output.completion, s.scores["correct_answer"].value, s.metadata) for s in samples
        ]
        assert [x[:2] for x in outcomes] == [("10", 7), ("16", 7)]
        assert len(set(records.values())) == 2
        assert events == [
            (ordinal, stage)
            for ordinal in (1, 2)
            for stage in ("staging", "setup", "solver", "scoring", "cleanup")
        ]
        assert [o.outcome for o in observations] == (
            ["failed", "verified"] if retained else ["verified", "verified"]
        )
        return outcomes
    finally:
        for identifier in await fixture.identities(f"label={fixture.OWNER_LABEL}={owner}"):
            await fixture.docker("container", "rm", "--force", identifier)
        assert not await fixture.identities(f"label={fixture.OWNER_LABEL}={owner}")


async def main(args):
    if sys.flags.optimize:
        raise RuntimeError("Acceptance controls require assertions enabled")
    inspect_version = importlib.metadata.version("inspect-ai")
    if inspect_version != "0.3.297":
        raise RuntimeError("Inspect 0.3.297 is required")
    os.umask(0o077)
    fixture = helpers()
    await fixture.daemon()
    provenance = fixture.package_provenance()
    provenance["inspect_version"] = inspect_version
    provenance["control_sha256"] = fixture.digest(Path(__file__).read_bytes())
    provenance["fixture_sha256"] = fixture.digest(
        Path(__file__).with_name("inspect_overhead.py").read_bytes()
    )
    args.work_dir.mkdir(mode=0o700)
    peer = (
        (
            await fixture.docker(
                "container", "create", "--network", "none", fixture.IMAGE, "sleep", "infinity"
            )
        )
        .decode()
        .strip()
    )
    try:
        await fixture.docker("container", "start", peer)
        baseline = await run_case(args.work_dir / "clean", False, fixture)
        observed = await run_case(args.work_dir / "retained", True, fixture)
        assert observed == baseline
        assert (await fixture.inspect_container(peer))["State"]["Running"]
    finally:
        await fixture.docker("container", "rm", "--force", peer)
    args.output.write_text(
        json.dumps(
            {
                "version": "afterstate/disposal-observer-control/v1",
                "status": "passed",
                "provenance": provenance,
                "retained_observation": "failed",
                "would_hold": True,
                "successor_all_stages_completed": True,
                "outcomes_preserved": True,
                "owned_remaining": 0,
                "peer_preserved": True,
                "mode": "non-enforcing-control",
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    asyncio.run(main(parser.parse_args()))

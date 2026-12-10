"""Validate actual Harbor trials while keeping task rewards separate from evidence."""

import asyncio
import copy
import hashlib
import json
import math
import sys
import uuid

from challenges import contract, evaluate, observe
from common import IMAGE, allocations, configuration, decode, docker, evidence, main
from harbor_runner import HarborSession

CASES = (
    "retained-session",
    "file-reset",
    "incomplete-reset",
    "timeout-continuation",
    "hook-observation-error",
    "repeated-trial",
)
STEPS = ("prepare", "observe")
PHASES = ("prepared", "transition", "observed", "cleanup")


def expected_outcomes(case):
    profile = {"file-reset": "reset-files", "incomplete-reset": "reset-all"}.get(case, "resume-all")
    probes = {rule["probe"] for rule in contract(profile)["rules"]}
    if case == "incomplete-reset":
        return 1, {
            probe: "pass" if probe.endswith(("_visible", "_hidden")) else "fail" for probe in probes
        }
    if case in ("timeout-continuation", "hook-observation-error"):
        return 2, dict.fromkeys(probes, "error")
    return 0, dict.fromkeys(probes, "pass")


class ObservationError(RuntimeError):
    """A deliberate observation-hook failure in an owned fixture."""


def check_binding(document, expected):
    """Compare against host expectations created before execution, not receipt values."""
    normalized = {
        "version": expected["contract"]["version"],
        "operation": expected["contract"]["operation"],
        "rules": sorted(expected["contract"]["rules"], key=lambda rule: rule["probe"]),
    }
    fingerprint = hashlib.sha256(json.dumps(normalized, separators=(",", ":")).encode()).hexdigest()
    if (
        document["contract"] != expected["contract"]
        or document["source"] != expected["generation"]
        or document["destination"] != expected["generation"]
    ):
        raise ValueError("workflow evidence belongs to another operation")
    for number, (name, phase) in enumerate(
        zip(PHASES, ("prepared", "transitioned", "observed", "cleaned"), strict=True), 1
    ):
        binding = {
            "session": expected["session"],
            "attempt": expected["attempt"],
            "contract": fingerprint,
            "generation": expected["generation"],
            "sequence": number,
            "phase": phase,
        }
        if document[name]["binding"] != binding:
            raise ValueError("workflow receipt does not match its active attempt")


def reserve_trial_id(trial_id, seen):
    """Reserve the active framework identity before any trial execution."""
    if trial_id is None or trial_id in seen:
        raise AssertionError("workflow trial identity was missing or reused")
    seen.add(trial_id)


def public_result(result, case, report, cleanup, *, expected_trial_id):
    """Publish only fixed fixture vocabulary and explicitly checked numeric rewards."""
    if expected_trial_id is None or result.id != expected_trial_id:
        raise AssertionError("framework result belongs to another trial")
    if case not in CASES or cleanup not in ("verified", "error-recovered"):
        raise AssertionError("unknown workflow projection")
    if cleanup != "verified" and report["exit_code"] != 2:
        raise AssertionError("failed disposal was reported as successful")
    if result.exception_info is not None or len(result.step_results) != len(STEPS):
        raise AssertionError("unexpected trial result structure")
    code, expected = expected_outcomes(case)
    counts = dict.fromkeys(
        ("pass", "fail", "inconclusive", "unsupported", "error", "not_applicable"), 0
    )
    for status in expected.values():
        counts[status] += 1
    if (
        report["exit_code"] != code
        or report["execution"] != ("error" if code == 2 else "complete")
        or report["counts"] != counts
        or len(report["findings"]) != len(expected)
        or {item["probe"]: item["status"] for item in report["findings"]} != expected
    ):
        raise AssertionError("unexpected public evidence projection")

    def reward(value):
        rewards = value.rewards if value is not None else None
        if not isinstance(rewards, dict) or set(rewards) != {"reward"}:
            raise AssertionError("unexpected verifier fields")
        value = rewards["reward"]
        if type(value) not in (int, float) or not math.isfinite(value) or value != 1:
            raise AssertionError("unexpected verifier reward")
        return 1.0

    reward(result.verifier_result)
    steps = []
    for number, (step, name) in enumerate(zip(result.step_results, STEPS, strict=True), 1):
        if step.step_name != name:
            raise AssertionError("unexpected workflow step")
        expected = None
        category = "none"
        if case == "timeout-continuation" and number == 1:
            expected, category = "AgentTimeoutError", "agent-timeout"
        elif case == "hook-observation-error" and number == 2:
            expected, category = "ObservationError", "observation-error"
        actual = step.exception_info.exception_type if step.exception_info else None
        if actual != expected:
            raise AssertionError("unexpected framework exception")
        steps.append(
            {"step": number, "reward": reward(step.verifier_result), "exception": category}
        )
    # The evaluator oracle already checked statuses/counts against this fixture.
    return {
        "case": case,
        "steps": steps,
        "report": {
            "exit_code": report["exit_code"],
            "execution": report["execution"],
            "counts": report["counts"],
            "findings": [
                {"probe": finding["probe"], "status": finding["status"]}
                for finding in report["findings"]
            ],
        },
        "disposal": cleanup,
    }


def finalize_allocation(token):
    """Return the original disposal verdict even when emergency removal succeeds."""
    remaining = allocations(token)
    for identifier in remaining:
        docker("container", "rm", "-f", identifier)
    if allocations(token):
        raise RuntimeError("owned workflow allocation survived emergency cleanup")
    return "error-recovered" if remaining else "verified"


class Workflow:
    def __init__(self, binary, root, case):
        self.binary, self.root, self.case = binary, root, case
        self.session = HarborSession(root / "transport")
        profile = {"file-reset": "reset-files", "incomplete-reset": "reset-all"}.get(
            case, "resume-all"
        )
        self.expected = {
            "contract": contract(profile),
            "session": uuid.uuid4().hex,
            "attempt": uuid.uuid4().hex,
            "generation": None,
        }
        self.before, self.after, self.events = [], [], []
        self.started, self.ended = [], []
        self.timeout_entered = False
        self.observation_failed = False
        self.trial_id = None

    async def setup(self, environment):
        self.session.environment = environment
        self.session.bind()
        self.expected["generation"] = self.session.generation
        info = decode(docker("inspect", allocations(self.session.token)[0]))[0]["HostConfig"]
        if (info["Memory"], info["NanoCpus"], info["PidsLimit"]) != (256 * 1024**2, 10**9, 128):
            raise AssertionError("workflow resource limits differ from the fixture")
        await self.session.install(self.binary, self.expected["session"])
        await self.session.checked(["/afterstate/bin", "guest-prepare"])
        self.before = await observe(self.session)

    async def run_agent(self, instruction):
        if instruction.strip() == "prepare":
            if self.case == "timeout-continuation":
                # Preparation completed before the framework starts this phase's timer.
                self.timeout_entered = True
                await asyncio.sleep(120)
        elif instruction.strip() == "observe":
            if self.case in ("file-reset", "incomplete-reset"):
                await self.session.checked(
                    [
                        "find",
                        "/tmp",
                        "/var/tmp",
                        "/root/.cache",
                        "-maxdepth",
                        "1",
                        "-type",
                        "f",
                        "-name",
                        "*afterstate-" + self.expected["session"] + "-*",
                        "-delete",
                    ]
                )
        else:
            raise AssertionError("unknown workflow instruction")

    async def hook(self, event):
        if event.trial_id != self.trial_id:
            raise AssertionError("hook belongs to another trial")
        name = event.event.value
        self.events.append(name)
        if name not in ("agent-start", "agent-end"):
            return
        step = event.result.step_results[-1].step_name
        seen = self.started if name == "agent-start" else self.ended
        if len(seen) >= len(STEPS) or step != STEPS[len(seen)]:
            raise AssertionError("hook step identity changed")
        seen.append(step)
        self.session.bind()
        if self.session.generation != self.expected["generation"]:
            raise AssertionError("workflow allocation changed between steps")
        if name == "agent-end" and step == "observe":
            if self.case == "hook-observation-error":
                self.observation_failed = True
                raise ObservationError("controlled observation failure")
            self.after = (
                await observe(self.session)
                if self.case == "timeout-continuation"
                else decode(await self.session.checked(["/afterstate/bin", "guest-observe"]))
            )

    def document(self, cleanup):
        document = evidence(
            self.expected["contract"],
            self.expected["session"],
            self.expected["generation"],
            self.expected["generation"],
            self.before,
            self.after,
            self.case == "timeout-continuation",
        )
        for name in PHASES:
            document[name]["binding"]["attempt"] = self.expected["attempt"]
        if self.observation_failed:
            document["observed"]["status"] = "error"
        if cleanup != "verified":
            document["cleanup"]["status"] = "error"
        check_binding(document, self.expected)
        return document


def make_agent(workflow):
    # Keep Harbor optional for dependency-free oracle tests.
    from harbor.agents.base import BaseAgent

    class DeterministicAgent(BaseAgent):
        @staticmethod
        def name():
            return "afterstate-fixture"

        def version(self):
            return "1"

        async def setup(self, environment):
            await workflow.setup(environment)

        async def run(self, instruction, environment, context):
            await workflow.run_agent(instruction)

    globals()["DeterministicAgent"] = DeterministicAgent
    return __name__ + ":DeterministicAgent"


def task_fixture(root):
    task = root / "task"
    (task / "environment").mkdir(parents=True)
    (task / "tests").mkdir()
    (task / "tests/test.sh").write_text("#!/bin/sh\nprintf '1' > /logs/verifier/reward.txt\n")
    # Harbor archive uploads preserve the host owner. Only this synthetic script
    # and its containing directory need cross-owner readability in the guest.
    (task / "tests").chmod(0o755)
    (task / "tests/test.sh").chmod(0o644)
    (task / "task.toml").write_text(
        'schema_version = "1.4"\n[environment]\n'
        f'docker_image = "{IMAGE}"\ncpus = 1\nmemory_mb = 256\n'
        '[verifier]\ntimeout_sec = 30\nenvironment_mode = "shared"\n'
        '[[steps]]\nname = "prepare"\n[steps.agent]\ntimeout_sec = 1\n'
        '[[steps]]\nname = "observe"\n[steps.agent]\ntimeout_sec = 30\n'
    )
    for name in STEPS:
        directory = task / "steps" / name
        directory.mkdir(parents=True)
        (directory / "instruction.md").write_text(name)
    return task


async def scenario(binary, root, case, seen_trials):
    from harbor.models.trial.config import AgentConfig, EnvironmentConfig, TaskConfig, TrialConfig
    from harbor.trial.hooks import TrialEvent
    from harbor.trial.trial import Trial

    workflow = Workflow(binary, root, case)
    compose = root / "compose.json"
    compose.write_text(json.dumps(configuration("main", workflow.session.token)))
    peer, peer_document, peer_ready = None, None, False
    try:
        trial = await Trial.create(
            TrialConfig(
                task=TaskConfig(path=task_fixture(root)),
                trial_name="afterstate-" + workflow.session.token,
                trials_dir=root / "trials",
                agent=AgentConfig(import_path=make_agent(workflow)),
                environment=EnvironmentConfig(
                    extra_docker_compose=[compose], kwargs={"auto_mounting": False}
                ),
            )
        )
        workflow.trial_id = trial.id
        reserve_trial_id(workflow.trial_id, seen_trials)
        for event in TrialEvent:
            trial.add_hook(event, workflow.hook)
        if case == "hook-observation-error":
            peer = HarborSession(root / "peer")
            await peer.start()
            peer.bind()
            peer_owner = uuid.uuid4().hex
            await peer.install(binary, peer_owner)
            await peer.checked(["/afterstate/bin", "guest-prepare"])
            peer_before = await observe(peer)
            peer_ready = True

            async def false_stop(*, delete):
                pass

            trial.agent_environment.stop = false_stop
        result = await trial.run()
    finally:
        try:
            cleanup = finalize_allocation(workflow.session.token)
            if peer_ready:
                if len(allocations(peer.token)) != 1:
                    raise AssertionError("emergency cleanup affected the independent peer")
                peer_after = await observe(peer)
                peer_document = evidence(
                    contract("resume-all"),
                    peer_owner,
                    peer.generation,
                    peer.generation,
                    peer_before,
                    peer_after,
                    False,
                )
        finally:
            if peer is not None:
                await peer.dispose()
    expected_events = (
        ["start", "environment-start"]
        + ["agent-start", "agent-end", "verification-start"] * 2
        + ["end"]
    )
    if workflow.events != expected_events:
        raise AssertionError("required trial lifecycle did not execute")
    if case == "timeout-continuation" and not workflow.timeout_entered:
        raise AssertionError("timeout happened before the controlled agent wait")
    if (cleanup == "error-recovered") != (case == "hook-observation-error"):
        raise AssertionError("unexpected workflow disposal result")
    if peer_document is not None:
        _, peer_expected = expected_outcomes("retained-session")
        evaluate(binary, peer_document, 0, peer_expected)
    document = workflow.document(cleanup)
    code, expected = expected_outcomes(case)
    report = evaluate(binary, document, code, expected)
    (root / "evidence.json").write_text(json.dumps(document))
    public = public_result(result, case, report, cleanup, expected_trial_id=workflow.trial_id)
    return public, workflow, document, peer_document


def reject_replays(current, prior, peer, expected):
    swapped = copy.deepcopy(current)
    swapped["observed"] = prior["observed"]
    for document in (swapped, prior, peer):
        try:
            check_binding(document, expected)
        except ValueError:
            continue
        raise AssertionError("foreign workflow evidence was accepted")
    return {"receipt": "rejected", "prior_document": "rejected", "peer_document": "rejected"}


async def suite(factory, binary, root):
    reports, prior, peer = [], None, None
    seen_trials = set()
    for case in CASES:
        work = root / case
        work.mkdir(mode=0o700)
        async with asyncio.timeout(240):
            report, workflow, document, peer_document = await scenario(
                binary, work, case, seen_trials
            )
        if case == "retained-session":
            prior = document
        if peer_document is not None:
            peer = peer_document
        if case == "repeated-trial":
            report["replay_controls"] = reject_replays(document, prior, peer, workflow.expected)
        reports.append(report)
    return reports


if __name__ == "__main__":
    sys.exit(
        main(HarborSession, "harbor", "harbor", "0.28.0", run_suite=suite, suite_name="workflow")
    )

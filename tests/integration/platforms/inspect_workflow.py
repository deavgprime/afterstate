"""Exercise Inspect tasks, score separation and post-evaluation disposal locally."""

import asyncio
import copy
import hashlib
import json
import math
import subprocess
import sys
import uuid

from common import (
    IMAGE,
    LABEL,
    ROOT,
    Session,
    allocations,
    configuration,
    decode,
    docker,
    evidence,
    main,
)

CASES = (
    "retained-first",
    "retained-second",
    "file-reset",
    "broad-reset",
    "command-timeout",
    "denied-observation",
    "cleanup-error",
    "setup-error",
    "disposal-error",
)
PHASES = ("prepared", "transition", "observed", "cleanup")


def contract(name):
    return decode((ROOT / "profiles" / (name + ".json")).read_text())


def expected_binding(profile, owner, source, destination):
    return {
        "contract": contract(profile),
        "session": owner,
        "attempt": uuid.uuid4().hex,
        "source": source,
        "destination": destination,
    }


def bound_document(expected, before, after, failed=False):
    document = evidence(
        expected["contract"],
        expected["session"],
        expected["source"],
        expected["destination"],
        before,
        after,
        failed,
    )
    for phase in PHASES:
        document[phase]["binding"]["attempt"] = expected["attempt"]
    document["cleanup"]["status"] = "unknown"
    return document


def check_binding(document, expected):
    """Check supplied evidence against the active workflow's private expectation."""
    template = bound_document(expected, [], [])
    for key in ("version", "contract", "source", "destination"):
        if document.get(key) != template[key]:
            raise ValueError("workflow evidence binding mismatch")
    for phase in PHASES:
        if document.get(phase, {}).get("binding") != template[phase]["binding"]:
            raise ValueError("workflow evidence receipt mismatch")


def evaluate(binary, document, expected):
    check_binding(document, expected)
    result = subprocess.run(
        [str(binary), "evaluate"],
        input=json.dumps(document).encode(),
        capture_output=True,
        timeout=15,
        check=False,
    )
    report = decode(result.stdout)
    if result.stderr or result.returncode != report["exit_code"]:
        raise AssertionError("workflow audit execution failed")
    return report


def healthy(report):
    # Cleanup is still pending here, so the provisional exit code is always 2.
    return bool(report["findings"]) and all(f["status"] == "pass" for f in report["findings"])


def expected_outcomes(case):
    probes = [
        rule["probe"]
        for rule in contract("reset-files" if case == "file-reset" else "reset-all")["rules"]
    ]
    states = dict.fromkeys(probes, "pass")
    if case == "broad-reset":
        states = {p: "pass" if p.endswith(("_visible", "_hidden")) else "fail" for p in probes}
    elif case in ("command-timeout", "setup-error"):
        states = dict.fromkeys(probes, "error")
    elif case == "denied-observation":
        states.update(cache_visible="inconclusive", cache_hidden="inconclusive")
    code = {
        "broad-reset": 1,
        "command-timeout": 2,
        "denied-observation": 3,
        "cleanup-error": 2,
        "setup-error": 2,
        "disposal-error": 2,
    }.get(case, 0)
    scored = case not in ("broad-reset", "command-timeout", "denied-observation", "setup-error")
    return states, code, scored


def assert_report(report, states, operation, code):
    counts = dict.fromkeys(
        ("pass", "fail", "inconclusive", "unsupported", "error", "not_applicable"), 0
    )
    for status in states.values():
        counts[status] += 1
    expectation = "retain" if operation == "resume" else "remove"
    reasons = {
        "pass": "owned_object_absent" if expectation == "remove" else "owned_marker_retained",
        "fail": "owned_object_survives",
        "inconclusive": "identity_uncertain" if operation == "recreate" else "access_denied",
        "error": "execution_failed",
    }
    findings = [
        {"probe": p, "expectation": expectation, "status": status, "reason": reasons[status]}
        for p, status in sorted(states.items())
    ]
    expected = {
        "version": "afterstate/v1",
        "tool_version": "0.1.0-dev",
        "evidence": "supplied",
        "operation": operation,
        "findings": findings,
        "counts": counts,
        "execution": {0: "complete", 1: "complete", 2: "error", 3: "incomplete"}[code],
        "exit_code": code,
    }
    if report != expected:
        raise AssertionError("unexpected public diagnostic report")


def validate(cases):
    if [item["case"] for item in cases] != list(CASES):
        raise AssertionError("workflow scenario manifest differs")
    for ordinal, item in enumerate(cases, 1):
        if set(item) != {
            "case",
            "ordinal",
            "report",
            "reward",
            "sample_error",
            "usable",
            "recreation",
        }:
            raise AssertionError("unexpected public workflow field")
        if item["case"] == "retained-second":
            recreation = item["recreation"]
            if set(recreation) != {"files", "all_probes"}:
                raise AssertionError("unexpected recreation diagnostic")
            for scope, report in recreation.items():
                probes = {
                    r["probe"]
                    for r in contract("reset-files" if scope == "files" else "reset-all")["rules"]
                }
                states = dict.fromkeys(probes, "pass")
                if scope == "all_probes":
                    for finding in report["findings"]:
                        if (
                            finding["probe"]
                            in ("sysv_shm", "posix_mqueue", "unlinked_fd", "helper_socket")
                            and finding["status"] == "inconclusive"
                        ):
                            states[finding["probe"]] = "inconclusive"
                assert_report(
                    report, states, "recreate", 3 if "inconclusive" in states.values() else 0
                )
        elif item["recreation"] is not None:
            raise AssertionError("unexpected recreation observation")
        if (
            type(item["ordinal"]) is not int
            or type(item["sample_error"]) is not bool
            or type(item["usable"]) is not bool
        ):
            raise AssertionError("invalid workflow projection type")
        states, code, scored = expected_outcomes(item["case"])
        report = item["report"]
        findings = report["findings"]
        assert_report(
            report,
            states,
            "reset" if item["case"] in ("file-reset", "broad-reset") else "resume",
            code,
        )
        if (
            len(findings) != len(states)
            or {f["probe"]: f["status"] for f in findings} != states
            or report["exit_code"] != code
            or item["ordinal"] != ordinal
            or item["sample_error"] != (not scored)
            or item["usable"] != (code == 0)
            or item["reward"] != (1 if scored else None)
        ):
            raise AssertionError("workflow score or diagnostic differs")
        if item["reward"] is not None and (
            type(item["reward"]) not in (int, float) or not math.isfinite(item["reward"])
        ):
            raise AssertionError("invalid workflow reward")


class WorkflowSession(Session):
    async def execute(self, argv):
        result = await self.environment.exec(argv, timeout=45, user="root")
        return result.returncode, result.stdout

    async def write(self, path, data):
        await self.environment.write_file(path, data)

    async def read(self, path):
        return await self.environment.read_file(path, text=False)

    def bind(self):
        super().bind()
        host = decode(docker("inspect", allocations(self.token)[0]))[0]["HostConfig"]
        if (
            host["Memory"] != 256 * 1024 * 1024
            or host["NanoCpus"] != 1000000000
            or host["PidsLimit"] != 128
        ):
            raise AssertionError("workflow resource limits differ")


def reconcile(records):
    """Preserve a disposal failure even after removing the owned survivor."""
    errors = []
    for record in records:
        try:
            session = record["session"]
            survivors = allocations(session.token)
            record["disposal_error"] = record.get("disposal_error", False) or bool(survivors)
            for identifier in survivors:
                docker("rm", "-f", identifier)
            if allocations(session.token):
                raise AssertionError("workflow emergency cleanup failed")
        except Exception as error:
            record["disposal_error"] = True
            errors.append(error)
    if errors:
        raise RuntimeError("workflow reconciliation unavailable") from errors[0]


async def evaluation_scope(records, operation):
    try:
        return await operation()
    finally:
        reconcile(records)


async def observe(session):
    return decode(await session.checked(["/afterstate/bin", "guest-observe"]))


async def audit_boundary(binary, record, state, operation):
    """Attach provisional diagnostics before the user scorer can run."""
    failure = None
    try:
        await operation()
    except Exception as error:
        failure = error
    try:
        after = await observe(record["session"])
    except Exception as error:
        after = []
        if failure is None:
            failure = error
    record["document"] = bound_document(
        record["expected"], record["before"], after, failure is not None
    )
    report = evaluate(binary, record["document"], record["expected"])
    state.metadata["afterstate"] = {"phase": "provisional", "healthy": healthy(report)}
    if failure is not None:
        record["error_message"] = str(failure)
        raise failure
    if not healthy(report):
        raise RuntimeError("workflow infrastructure diagnostic did not pass")


async def suite(_factory, binary, root):
    from inspect_ai import Task, eval_async
    from inspect_ai.dataset import Sample
    from inspect_ai.scorer import Score, mean, scorer
    from inspect_ai.solver import solver
    from inspect_ai.util import SandboxTimeoutError, sandbox

    records, scored = [], []
    for ordinal, case in enumerate(CASES, 1):
        session = WorkflowSession(root / str(ordinal))
        config = session.root / "compose.yaml"
        fixture = configuration("default", session.token)
        fixture["services"]["default"]["stop_grace_period"] = "1s"
        config.write_text(json.dumps(fixture))
        records.append(
            {
                "case": case,
                "ordinal": ordinal,
                "session": session,
                "config": config,
                "owner": uuid.uuid4().hex,
                "callback": False,
                "callback_error": False,
            }
        )

    def current(state):
        record = records[int(state.sample_id) - 1]
        if state.sample_id != record["ordinal"] or state.epoch != 1:
            raise AssertionError("unexpected workflow sample")
        return record

    @solver
    def prepare():
        async def setup(state, generate):
            record = current(state)
            session = record["session"]
            session.environment = sandbox()
            session.bind()
            record["workflow"] = (state.sample_id, state.epoch, state.uuid)
            if record["case"] == "retained-second":
                previous = records[0]
                if allocations(previous["session"].token):
                    raise AssertionError("previous sample was not disposed")
                expected = expected_binding(
                    "recreate-all",
                    previous["owner"],
                    previous["session"].generation,
                    session.generation,
                )
                files = copy.deepcopy(expected)
                files["contract"]["rules"] = contract("reset-files")["rules"]
                await session.install(binary, previous["owner"], previous["manifest"])
                after = decode(
                    await session.checked(["/afterstate/bin", "guest-observe-recreated"])
                )
                record["recreation"] = {
                    "files": (bound_document(files, previous["before"], after), files),
                    "all_probes": (bound_document(expected, previous["before"], after), expected),
                }
                if not healthy(evaluate(binary, *record["recreation"]["files"])):
                    raise AssertionError("previous sample files are not observably absent")
                await session.checked(["rm", "-rf", "/afterstate"])
            profile = {"file-reset": "reset-files", "broad-reset": "reset-all"}.get(
                record["case"], "resume-all"
            )
            record["expected"] = expected_binding(
                profile, record["owner"], session.generation, session.generation
            )
            (session.root / "expected.json").write_text(
                json.dumps({"expected": record["expected"], "workflow": record["workflow"]})
            )
            await session.install(binary, record["owner"])
            await session.checked(["/afterstate/bin", "guest-prepare"])
            record["before"] = await observe(session)
            required = {rule["probe"] for rule in contract("reset-all")["rules"]}
            if (
                len(record["before"]) != len(required)
                or {o["probe"] for o in record["before"]} != required
                or any(o["state"] != "matching" for o in record["before"])
            ):
                raise AssertionError("workflow preparation incomplete")
            record["manifest"] = await session.read("/afterstate/manifest.json")
            record["document"] = bound_document(record["expected"], record["before"], [], True)
            if record["case"] == "setup-error":
                state.metadata["afterstate"] = {"phase": "provisional", "healthy": False}
                raise RuntimeError("controlled workflow setup failure")
            return state

        return setup

    @solver
    def diagnostic():
        async def solve(state, generate):
            record, session = current(state), current(state)["session"]

            async def operation():
                case = record["case"]
                if case in ("file-reset", "broad-reset"):
                    await session.checked(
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
                            "*afterstate-" + record["owner"] + "-*",
                            "-delete",
                        ]
                    )
                elif case == "denied-observation":
                    await session.checked(["chmod", "000", "/root/.cache"])
                elif case == "command-timeout":
                    try:
                        await session.environment.exec(
                            ["sh", "-c", "touch /afterstate/waiting; sleep 30"], timeout=1
                        )
                    except SandboxTimeoutError:
                        await session.checked(["test", "-f", "/afterstate/waiting"])
                        record["timeout_observed"] = True
                        raise
                    raise AssertionError("framework command did not time out")
                else:
                    await session.checked(["true"])

            await audit_boundary(binary, record, state, operation)
            return state

        return solve

    @scorer(metrics=[mean()])
    def afterstate_control():
        async def score(state, target):
            record = current(state)
            if state.metadata.get("afterstate") != {"phase": "provisional", "healthy": True}:
                raise AssertionError("scorer received an unhealthy sample")
            scored.append(record["ordinal"])
            return Score(value=1)

        return score

    async def cleanup(state):
        record = current(state)
        record["callback"] = True
        if record["case"] == "cleanup-error":
            record["callback_error"] = True
            raise RuntimeError("controlled workflow cleanup failure")

    async def run(selected, release):
        samples = [
            Sample(
                id=r["ordinal"],
                input="Synthetic lifecycle control",
                sandbox=("docker", str(r["config"])),
            )
            for r in selected
        ]
        task = Task(
            name="afterstate-workflow",
            dataset=samples,
            setup=prepare(),
            solver=diagnostic(),
            cleanup=cleanup,
            scorer=afterstate_control(),
        )

        async def execute():
            return await eval_async(
                task,
                model="mockllm/model",
                fail_on_error=False,
                score_on_error=False,
                retry_on_error=0,
                max_samples=1,
                max_sandboxes=1,
                sandbox_cleanup=release,
                log_dir=str(root / "logs"),
                log_format="json",
                log_model_api=False,
            )

        logs = await evaluation_scope(selected, execute)
        if (
            len(logs) != 1
            or logs[0].stats.model_usage
            or len(logs[0].samples or []) != len(selected)
        ):
            raise AssertionError("unexpected evaluation manifest or model usage")
        samples_by_id = {s.id: s for s in logs[0].samples}
        if set(samples_by_id) != {r["ordinal"] for r in selected}:
            raise AssertionError("evaluation sample manifest differs")
        results = []
        for record in selected:
            sample = samples_by_id[record["ordinal"]]
            if (sample.id, sample.epoch, sample.uuid) != record["workflow"] or sample.model_usage:
                raise AssertionError("evaluation workflow binding differs")
            if record["case"] == "command-timeout" and (
                not record.get("timeout_observed")
                or sample.error is None
                or sample.error.message != repr(RuntimeError(record["error_message"]))
            ):
                raise AssertionError("command timeout was not recorded by Inspect")
            scores = sample.scores or {}
            if set(scores) not in (set(), {"afterstate_control"}):
                raise AssertionError("unexpected scorer key")
            reward = scores["afterstate_control"].value if scores else None
            if (record["ordinal"] in scored) != bool(scores) or scored.count(record["ordinal"]) > 1:
                raise AssertionError("scorer invocation differs from its recorded result")
            failed = record["disposal_error"] or record["callback_error"] or not record["callback"]
            document = record["document"]
            document["cleanup"]["status"] = "error" if failed else "complete"
            report = evaluate(binary, document, record["expected"])
            (record["session"].root / "ledger.json").write_text(
                json.dumps(
                    {
                        "expected": record["expected"],
                        "workflow": record["workflow"],
                        "document": document,
                    }
                )
            )
            recreation_reports = None
            if "recreation" in record:
                recreation_reports = {}
                for scope, (recreation, expected) in record["recreation"].items():
                    recreation["cleanup"]["status"] = "error" if failed else "complete"
                    recreation_reports[scope] = evaluate(binary, recreation, expected)
                    (record["session"].root / (scope + "-recreation.json")).write_text(
                        json.dumps(recreation)
                    )
            results.append(
                {
                    "case": record["case"],
                    "ordinal": record["ordinal"],
                    "report": report,
                    "reward": reward,
                    "sample_error": sample.error is not None,
                    "usable": report["exit_code"] == 0,
                    "recreation": recreation_reports,
                }
            )
        return results

    peer = Session(root / "peer").token
    try:
        async with asyncio.timeout(600):
            results = await run(records[:-1], True)
            for supplied in (records[0]["document"], copy.deepcopy(records[1]["document"])):
                if supplied is not records[0]["document"]:
                    supplied["observed"] = records[0]["document"]["observed"]
                try:
                    check_binding(supplied, records[1]["expected"])
                except ValueError:
                    pass
                else:
                    raise AssertionError("prior workflow evidence was accepted")
            identifier = docker(
                "run",
                "-d",
                "--network",
                "none",
                "--memory",
                "256m",
                "--cpus",
                "1",
                "--pids-limit",
                "128",
                "--label",
                LABEL + "=" + peer,
                IMAGE,
                "sleep",
                "infinity",
            )
            marker = hashlib.sha256(peer.encode()).hexdigest()
            docker("exec", identifier, "sh", "-c", "printf %s " + marker + " > /tmp/peer")
            results += await run(records[-1:], False)
            if (
                allocations(peer) != [identifier]
                or docker("exec", identifier, "cat", "/tmp/peer") != marker
            ):
                raise AssertionError("emergency cleanup changed the peer")
            validate(results)
            return results
    finally:
        try:
            reconcile(records)
        finally:
            for identifier in allocations(peer):
                docker("rm", "-f", identifier)


if __name__ == "__main__":
    sys.exit(main(None, "inspect", "inspect-ai", "0.3.297", run_suite=suite, suite_name="workflow"))

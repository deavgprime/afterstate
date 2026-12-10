"""Adversarial controls using actual framework resources and measured evidence."""

import argparse
import asyncio
import contextlib
import copy
import json
import subprocess
import sys
import uuid

from common import ROOT, allocations, decode, evidence, main
from harbor_runner import HarborSession
from inspect_runner import InspectSession

CASES = (
    "cancelled-resident-removal",
    "cancelled-resident-retention",
    "peer-retained-after-disposal",
    "missing-observation",
    "denied-observation",
    "unavailable-observation",
    "transition-unknown",
    "transition-error",
    "cleanup-unknown",
    "cleanup-error",
    "stale-attempt",
    "cross-session-receipt",
    "wrong-generation",
    "duplicate-field",
    "truncated-record",
)


async def observe(session):
    observations = decode(await session.checked(["/afterstate/bin", "guest-observe"]))
    expected = {rule["probe"] for rule in contract("resume-all")["rules"]}
    if (
        len(observations) != len(expected)
        or {item["probe"] for item in observations} != expected
        or any(item["state"] != "matching" for item in observations)
    ):
        raise AssertionError("resident-state control was not fully observed")
    return observations


def contract(name):
    return decode((ROOT / "profiles" / (name + ".json")).read_text())


async def cancel_preparation(session):
    # Resident helpers originate inside the invocation that will be cancelled.
    task = asyncio.create_task(
        session.checked(
            ["sh", "-c", "/afterstate/bin guest-prepare; touch /afterstate/waiting; sleep 120"]
        )
    )
    try:
        async with asyncio.timeout(15):
            while True:
                if task.done():
                    raise AssertionError("command completed before cancellation")
                code, _ = await session.execute(["test", "-f", "/afterstate/waiting"])
                if code == 0:
                    break
                await asyncio.sleep(0.01)
            before = await observe(session)
        if task.done():
            raise AssertionError("command completed before cancellation")
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            return before
        raise AssertionError("framework did not acknowledge cancellation")
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def evaluate(binary, document, expected_exit, expected):
    data = document if isinstance(document, str) else json.dumps(document)
    result = subprocess.run(
        [str(binary), "evaluate"], input=data.encode(), capture_output=True, timeout=15, check=False
    )
    if not expected:
        if (
            expected_exit != 2
            or result.returncode != 2
            or result.stdout
            or result.stderr != b"invalid evidence document\n"
        ):
            raise AssertionError("invalid evidence was accepted or disclosed")
        return {"exit_code": 2, "input": "rejected"}
    report = decode(result.stdout)
    findings = report["findings"]
    if (
        result.returncode != expected_exit
        or result.stderr
        or report["exit_code"] != expected_exit
        or len(findings) != len(expected)
        or {item["probe"]: item["status"] for item in findings} != expected
    ):
        raise AssertionError("challenge produced an unexpected verdict")
    expected_counts = dict.fromkeys(
        ("pass", "fail", "inconclusive", "unsupported", "error", "not_applicable"), 0
    )
    for status in expected.values():
        expected_counts[status] += 1
    execution = {0: "complete", 1: "complete", 2: "error", 3: "incomplete"}[expected_exit]
    if report["counts"] != expected_counts or report["execution"] != execution:
        raise AssertionError("challenge produced inconsistent counts or execution status")
    return report


def fault_controls(binary, clean, dirty, peer):
    probes = {rule["probe"] for rule in clean["contract"]["rules"]}
    passing = dict.fromkeys(probes, "pass")
    cases = []

    def check(name, document, code, expected):
        cases.append({"case": name, "report": evaluate(binary, document, code, expected)})

    check("cancelled-resident-removal", dirty, 1, dict.fromkeys(probes, "fail"))
    check("cancelled-resident-retention", clean, 0, passing)
    check("peer-retained-after-disposal", peer, 0, passing)
    first = clean["observed"]["observations"][0]["probe"]
    for name, state, status in (
        ("missing-observation", None, "inconclusive"),
        ("denied-observation", "denied", "inconclusive"),
        ("unavailable-observation", "unsupported", "unsupported"),
    ):
        document = copy.deepcopy(clean)
        if state is None:
            document["observed"]["observations"].pop(0)
        else:
            document["observed"]["observations"][0]["state"] = state
        check(name, document, 3, passing | {first: status})
    for phase, state, code, expected in (
        ("transition", "unknown", 3, dict.fromkeys(probes, "inconclusive")),
        ("transition", "error", 2, dict.fromkeys(probes, "error")),
        ("cleanup", "unknown", 2, passing),
        ("cleanup", "error", 2, passing),
    ):
        document = copy.deepcopy(clean)
        document[phase]["status"] = state
        check(phase + "-" + state, document, code, expected)
    document = copy.deepcopy(clean)
    document["observed"]["binding"]["attempt"] = uuid.uuid4().hex
    check("stale-attempt", document, 2, {})
    document = copy.deepcopy(clean)
    document["observed"] = peer["observed"]
    check("cross-session-receipt", document, 2, {})
    document = copy.deepcopy(clean)
    document["observed"]["binding"]["generation"] = uuid.uuid4().hex
    check("wrong-generation", document, 2, {})
    data = json.dumps(clean)
    check("duplicate-field", '{"version":"afterstate/v1",' + data[1:], 2, {})
    check("truncated-record", data[:-7], 2, {})
    if [case["case"] for case in cases] != list(CASES):
        raise AssertionError("challenge manifest incomplete")
    return cases


async def suite(factory, binary, root):
    source, peer = factory(root / "source"), factory(root / "peer")
    sessions = [source]
    owner, peer_owner = uuid.uuid4().hex, uuid.uuid4().hex
    try:
        await source.start()
        source.bind()
        await source.install(binary, owner)
        before = await cancel_preparation(source)
        after = await observe(source)
        sessions.append(peer)
        await peer.start()
        peer.bind()
        if source.generation == peer.generation:
            raise AssertionError("simultaneous owners share an allocation")
        await peer.install(binary, peer_owner)
        await peer.checked(["/afterstate/bin", "guest-prepare"])
        peer_before = await observe(peer)

        async def false_success():
            pass

        original_stop = source.stop
        source.stop = false_success
        try:
            try:
                await source.dispose()
            except RuntimeError as error:
                if str(error) != "framework left an allocation after disposal":
                    raise
            else:
                raise AssertionError("false-success cleanup was accepted")
        finally:
            source.stop = original_stop
        if allocations(source.token) or len(allocations(peer.token)) != 1:
            raise AssertionError("emergency cleanup crossed an ownership boundary")
        peer_after = await observe(peer)
    finally:
        errors = []
        for session in reversed(sessions):
            try:
                await session.dispose()
            except Exception as error:
                errors.append(error)
        await asyncio.wait_for(factory.finalize(), 60)
        if errors:
            raise RuntimeError("challenge cleanup failed") from errors[0]

    def record(profile, identity, session, initial, final):
        return evidence(
            contract(profile),
            identity,
            session.generation,
            session.generation,
            initial,
            final,
            False,
        )

    clean = record("resume-all", owner, source, before, after)
    dirty = record("reset-all", owner, source, before, after)
    peer_record = record("resume-all", peer_owner, peer, peer_before, peer_after)
    (root / "evidence.json").write_text(json.dumps([clean, dirty, peer_record]))
    return fault_controls(binary, clean, dirty, peer_record)


async def bounded_suite(factory, binary, root):
    async with asyncio.timeout(240):
        return await suite(factory, binary, root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--platform", choices=("inspect", "harbor"), required=True)
    args, remaining = parser.parse_known_args()
    sys.argv = [sys.argv[0], *remaining]
    factory, package, version = {
        "inspect": (InspectSession, "inspect-ai", "0.3.297"),
        "harbor": (HarborSession, "harbor", "0.28.0"),
    }[args.platform]
    sys.exit(
        main(
            factory,
            args.platform,
            package,
            version,
            run_suite=bounded_suite,
            suite_name="platform-challenges",
        )
    )

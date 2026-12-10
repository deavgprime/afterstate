"""Negative controls for workflow binding, scoring, disclosure and finalization."""

import asyncio
import copy
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/integration/platforms"))
SPEC = importlib.util.spec_from_file_location(
    "inspect_workflow", ROOT / "tests/integration/platforms/inspect_workflow.py"
)
WORKFLOW = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WORKFLOW)


def passing_cases():
    cases = []
    for ordinal, case in enumerate(WORKFLOW.CASES, 1):
        states, code, scored = WORKFLOW.expected_outcomes(case)
        expectation = "remove" if case in ("file-reset", "broad-reset") else "retain"
        reasons = {
            "pass": "owned_object_absent" if expectation == "remove" else "owned_marker_retained",
            "fail": "owned_object_survives",
            "inconclusive": "access_denied",
            "error": "execution_failed",
        }
        counts = dict.fromkeys(
            ("pass", "fail", "inconclusive", "unsupported", "error", "not_applicable"), 0
        )
        for status in states.values():
            counts[status] += 1
        report = {
            "version": "afterstate/v1",
            "tool_version": "0.1.0-dev",
            "evidence": "supplied",
            "operation": "reset" if expectation == "remove" else "resume",
            "exit_code": code,
            "execution": {0: "complete", 1: "complete", 2: "error", 3: "incomplete"}[code],
            "counts": counts,
            "findings": [
                {
                    "probe": p,
                    "expectation": expectation,
                    "status": status,
                    "reason": reasons[status],
                }
                for p, status in sorted(states.items())
            ],
        }
        cases.append(
            {
                "case": case,
                "ordinal": ordinal,
                "report": report,
                "reward": 1 if scored else None,
                "sample_error": not scored,
                "usable": code == 0,
                "recreation": None,
            }
        )
    cases[1]["recreation"] = {
        "files": copy.deepcopy(cases[2]["report"]),
        "all_probes": copy.deepcopy(cases[0]["report"]),
    }
    for report in cases[1]["recreation"].values():
        report["operation"] = "recreate"
        for finding in report["findings"]:
            finding.update(expectation="remove", reason="owned_object_absent")
    return cases


class WorkflowTests(unittest.TestCase):
    def test_whole_document_and_receipt_replay_rejected(self):
        expected = WORKFLOW.expected_binding("resume-all", "a" * 32, "b" * 32, "b" * 32)
        valid = WORKFLOW.bound_document(expected, [], [])
        WORKFLOW.check_binding(valid, expected)
        for field in ("session", "attempt", "source", "destination"):
            previous = expected | {field: "c" * 32}
            replay = WORKFLOW.bound_document(previous, [], [])
            with self.subTest(field=field), self.assertRaises(ValueError):
                WORKFLOW.check_binding(replay, expected)
        for phase in WORKFLOW.PHASES:
            replay = copy.deepcopy(valid)
            replay[phase]["binding"]["attempt"] = "c" * 32
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                WORKFLOW.check_binding(replay, expected)
        replay = copy.deepcopy(valid)
        replay["contract"]["rules"][0]["expectation"] = "remove"
        with self.assertRaises(ValueError):
            WORKFLOW.check_binding(replay, expected)

    def test_provisional_exit_two_does_not_block_healthy_findings(self):
        self.assertTrue(WORKFLOW.healthy({"exit_code": 2, "findings": [{"status": "pass"}]}))
        for status in ("fail", "inconclusive", "unsupported", "error"):
            self.assertFalse(WORKFLOW.healthy({"exit_code": 0, "findings": [{"status": status}]}))
        self.assertFalse(WORKFLOW.healthy({"findings": []}))

    def test_oracle_rejects_missing_duplicate_and_wrong_manifest(self):
        valid = passing_cases()
        WORKFLOW.validate(valid)
        for mutation in (valid[:-1], valid + [valid[0]], list(reversed(valid))):
            with self.assertRaises(AssertionError):
                WORKFLOW.validate(mutation)
        for index in range(len(valid)):
            changed = copy.deepcopy(valid)
            changed[index]["report"]["findings"][0]["status"] = "unsupported"
            with self.subTest(index=index), self.assertRaises(AssertionError):
                WORKFLOW.validate(changed)

    def test_scores_cleanup_failures_and_private_fields_cannot_disappear(self):
        for index, key, value in (
            (3, "reward", 0),
            (6, "reward", None),
            (8, "usable", True),
            (0, "reward", True),
            (0, "reward", float("nan")),
            (0, "metadata", {"identity": "private-canary"}),
        ):
            cases = passing_cases()
            cases[index][key] = value
            with self.subTest(index=index, key=key), self.assertRaises(AssertionError):
                WORKFLOW.validate(cases)
        for field in ("reason", "probe", "expectation"):
            cases = passing_cases()
            cases[0]["report"]["findings"][0][field] = "private-canary"
            with self.assertRaises(AssertionError):
                WORKFLOW.validate(cases)

    def test_namespace_uncertainty_is_visible_outside_file_scope(self):
        cases = passing_cases()
        report = cases[1]["recreation"]["all_probes"]
        finding = next(f for f in report["findings"] if f["probe"] == "sysv_shm")
        finding.update(status="inconclusive", reason="identity_uncertain")
        report.update(exit_code=3, execution="incomplete")
        report["counts"].update(inconclusive=1, **{"pass": 10})
        WORKFLOW.validate(cases)
        cases[1]["recreation"]["files"]["findings"][0]["status"] = "inconclusive"
        with self.assertRaises(AssertionError):
            WORKFLOW.validate(cases)

    def test_emergency_cleanup_preserves_failure_and_peer(self):
        resources = {"owned": ["owned-container"], "peer": ["peer-container"]}
        records = [{"session": SimpleNamespace(token="owned")}]

        def remove(*args):
            self.assertEqual(args, ("rm", "-f", "owned-container"))
            resources["owned"] = []

        with (
            patch.object(WORKFLOW, "allocations", side_effect=lambda token: list(resources[token])),
            patch.object(WORKFLOW, "docker", side_effect=remove),
        ):
            WORKFLOW.reconcile(records)
            WORKFLOW.reconcile(records)
        self.assertTrue(records[0]["disposal_error"])
        self.assertEqual(resources["peer"], ["peer-container"])


class FinalizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_operation_error_survives_observation_failure(self):
        async def operation():
            raise RuntimeError("original operation failure")

        record = {
            "session": object(),
            "before": [],
            "expected": WORKFLOW.expected_binding("resume-all", "a" * 32, "b" * 32, "b" * 32),
        }
        state = SimpleNamespace(metadata={})
        with (
            patch.object(
                WORKFLOW, "observe", AsyncMock(side_effect=ValueError("observation failure"))
            ),
            patch.object(WORKFLOW, "evaluate", return_value={"findings": [{"status": "error"}]}),
        ):
            with self.assertRaisesRegex(RuntimeError, "original operation failure"):
                await WORKFLOW.audit_boundary(None, record, state, operation)
        self.assertEqual(record["document"]["cleanup"]["status"], "unknown")
        self.assertFalse(state.metadata["afterstate"]["healthy"])

    async def test_outer_failure_and_cancellation_always_reconcile(self):
        for error in (RuntimeError("controlled"), asyncio.CancelledError()):

            async def operation(error=error):
                raise error

            with patch.object(WORKFLOW, "reconcile") as reconcile:
                with self.assertRaises(type(error)):
                    await WORKFLOW.evaluation_scope([], operation)
                reconcile.assert_called_once_with([])


if __name__ == "__main__":
    unittest.main()

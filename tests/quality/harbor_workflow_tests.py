"""Reject replay, unsafe projections and disposal false positives in workflow reports."""

import copy
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Record
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration/platforms"))
import harbor_workflow as workflow  # noqa: E402


def result():
    return Record(
        id="private-canary",
        metadata={"private-canary": "private-canary"},
        exception_info=None,
        verifier_result=Record(rewards={"reward": 1}),
        step_results=[
            Record(
                step_name=name,
                exception_info=None,
                verifier_result=Record(rewards={"reward": 1}),
                agent_result=Record(metadata={"private-canary": "private-canary"}),
            )
            for name in workflow.STEPS
        ],
    )


def report(case="retained-session"):
    code, expected = workflow.expected_outcomes(case)
    counts = dict.fromkeys(
        ("pass", "fail", "inconclusive", "unsupported", "error", "not_applicable"), 0
    )
    for status in expected.values():
        counts[status] += 1
    return {
        "exit_code": code,
        "execution": "error" if code == 2 else "complete",
        "counts": counts,
        "findings": [
            {"probe": probe, "status": status, "reason": "private-canary"}
            for probe, status in expected.items()
        ],
    }


def bound(session, attempt):
    expected = {
        "contract": workflow.contract("resume-all"),
        "session": session,
        "attempt": attempt,
        "generation": "c" * 32,
    }
    document = workflow.evidence(expected["contract"], session, "c" * 32, "c" * 32, [], [], False)
    for name in workflow.PHASES:
        document[name]["binding"]["attempt"] = attempt
    return expected, document


class HarborWorkflowTests(unittest.TestCase):
    def test_final_result_must_match_preexisting_active_trial_identity(self):
        value = result()
        for identity in ("wrong-private-canary", "prior-private-canary"):
            value.id = identity
            with self.assertRaises(AssertionError):
                workflow.public_result(
                    value,
                    "retained-session",
                    report(),
                    "verified",
                    expected_trial_id="active-private-canary",
                )

    def test_trial_identity_cannot_be_reused_across_scenarios(self):
        seen = set()
        workflow.reserve_trial_id("first-private-canary", seen)
        workflow.reserve_trial_id("second-private-canary", seen)
        for identity in ("first-private-canary", "second-private-canary", None):
            with self.assertRaises(AssertionError):
                workflow.reserve_trial_id(identity, seen)
        self.assertEqual(seen, {"first-private-canary", "second-private-canary"})

    def test_replay_requires_active_trusted_binding(self):
        expected, current = bound("a" * 32, "b" * 32)
        _, prior = bound("a" * 32, "d" * 32)
        _, peer = bound("e" * 32, "f" * 32)
        workflow.check_binding(current, expected)
        self.assertEqual(len(workflow.reject_replays(current, prior, peer, expected)), 3)
        for document in (prior, peer):
            with self.assertRaises(ValueError):
                workflow.check_binding(document, expected)
        current["observed"]["binding"]["generation"] = "d" * 32
        with self.assertRaises(ValueError):
            workflow.check_binding(current, expected)

    def test_whole_document_swap_cannot_change_trusted_contract(self):
        expected, current = bound("a" * 32, "b" * 32)
        foreign = copy.deepcopy(current)
        foreign["contract"]["operation"] = "reset"
        with self.assertRaises(ValueError):
            workflow.check_binding(foreign, expected)

    def test_closed_projection_excludes_private_values(self):
        public = workflow.public_result(
            result(), "retained-session", report(), "verified", expected_trial_id="private-canary"
        )
        self.assertNotIn("private-canary", json.dumps(public))
        self.assertEqual([step["step"] for step in public["steps"]], [1, 2])
        value = result()
        value.step_results[0].exception_info = Record(
            exception_type="AgentTimeoutError", exception_message="private-canary"
        )
        public = workflow.public_result(
            value,
            "timeout-continuation",
            report("timeout-continuation"),
            "verified",
            expected_trial_id="private-canary",
        )
        self.assertNotIn("private-canary", json.dumps(public))

    def test_projection_rejects_bad_rewards_steps_errors_and_reports(self):
        mutations = [
            lambda value: setattr(value.verifier_result, "rewards", {}),
            lambda value: setattr(
                value.verifier_result, "rewards", {"reward": 1, "private-canary": 1}
            ),
            lambda value: setattr(value.verifier_result, "rewards", {"reward": float("nan")}),
            lambda value: setattr(value.verifier_result, "rewards", {"reward": float("inf")}),
            lambda value: setattr(value.verifier_result, "rewards", {"reward": True}),
            lambda value: value.step_results.append(value.step_results[0]),
            lambda value: setattr(value.step_results[0], "step_name", "private-canary"),
            lambda value: setattr(
                value.step_results[0], "exception_info", Record(exception_type="private-canary")
            ),
        ]
        for mutate in mutations:
            value = result()
            mutate(value)
            with self.assertRaises(AssertionError):
                workflow.public_result(
                    value,
                    "retained-session",
                    report(),
                    "verified",
                    expected_trial_id="private-canary",
                )
        for field, value in (
            ("counts", {"private-canary": 1}),
            ("findings", []),
            ("execution", "private-canary"),
        ):
            modified = report() | {field: value}
            with self.assertRaises(AssertionError):
                workflow.public_result(
                    result(),
                    "retained-session",
                    modified,
                    "verified",
                    expected_trial_id="private-canary",
                )

    def test_emergency_cleanup_keeps_failure_and_targets_only_owned_resource(self):
        with patch.object(workflow, "allocations", side_effect=[["owned"], []]) as discover:
            with patch.object(workflow, "docker") as docker:
                self.assertEqual(workflow.finalize_allocation("a" * 32), "error-recovered")
                docker.assert_called_once_with("container", "rm", "-f", "owned")
                self.assertTrue(all(call.args == ("a" * 32,) for call in discover.call_args_list))
        with self.assertRaises(AssertionError):
            workflow.public_result(
                result(),
                "retained-session",
                report(),
                "error-recovered",
                expected_trial_id="private-canary",
            )


if __name__ == "__main__":
    unittest.main()

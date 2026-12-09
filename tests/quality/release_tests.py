"""Offline release-gate fixtures, independent of a GitHub token."""

import copy
import unittest

from release import protected_tag, trusted_run


class ReleaseTests(unittest.TestCase):
    def test_tag_ruleset_enforcement(self):
        valid = {
            "target": "tag",
            "enforcement": "active",
            "conditions": {"ref_name": {"include": ["refs/tags/v*"], "exclude": []}},
            "rules": [{"type": "update"}, {"type": "deletion"}],
        }
        self.assertTrue(protected_tag("v0.1.0", [valid]))
        self.assertFalse(protected_tag("v0.1.0", []))
        for mutation in (
            "disabled",
            "evaluate",
            "wrong-target",
            "excluded",
            "wrong-ref",
            "missing-rule",
        ):
            invalid = copy.deepcopy(valid)
            if mutation in ("disabled", "evaluate"):
                invalid["enforcement"] = mutation
            elif mutation == "wrong-target":
                invalid["target"] = "branch"
            elif mutation == "excluded":
                invalid["conditions"]["ref_name"]["exclude"] = ["refs/tags/v0.*"]
            elif mutation == "wrong-ref":
                invalid["conditions"]["ref_name"]["include"] = ["refs/tags/stable*"]
            else:
                invalid["rules"].pop()
            self.assertFalse(protected_tag("v0.1.0", [invalid]))

    def test_ci_source_identity(self):
        valid = {
            "head_sha": "a" * 40,
            "head_branch": "main",
            "event": "push",
            "conclusion": "success",
            "head_repository": {"full_name": "deavgprime/afterstate"},
        }
        self.assertTrue(trusted_run(valid, "a" * 40, "deavgprime/afterstate"))
        for field, value in (
            ("head_sha", "b" * 40),
            ("event", "pull_request"),
            ("head_branch", "feature"),
            ("conclusion", "skipped"),
            ("head_repository", {"full_name": "someone/fork"}),
        ):
            invalid = dict(valid)
            invalid[field] = value
            self.assertFalse(trusted_run(invalid, "a" * 40, "deavgprime/afterstate"))


if __name__ == "__main__":
    unittest.main()

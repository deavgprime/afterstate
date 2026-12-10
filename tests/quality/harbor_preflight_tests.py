"""Unsupported Harbor options fail before local allocation starts."""

import tempfile
import unittest
from pathlib import Path

from afterstate._harbor_preflight import preflight
from afterstate._runtime import RuntimeFailure
from harbor.models.trial.config import TaskConfig, TrialConfig

IMAGE = "python@sha256:" + "1" * 64


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "environment").mkdir()
        (self.root / "tests").mkdir()
        (self.root / "tests/test.sh").write_text("#!/bin/sh\nexit 0\n")
        (self.root / "instruction.md").write_text("synthetic")
        self.definition = (
            'schema_version="1.4"\n[environment]\ndocker_image="'
            + IMAGE
            + '"\nnetwork_mode="no-network"\n'
        )
        (self.root / "task.toml").write_text(self.definition)
        self.config = TrialConfig(task=TaskConfig(path=self.root))

    def tearDown(self):
        self.temp.cleanup()

    def test_copies_config_and_uses_owned_provider(self):
        original = self.config.model_dump()
        configured, steps = preflight([self.config], IMAGE)[0]
        self.assertEqual(
            configured.environment.import_path, "afterstate._harbor_provider:OwnedEnvironment"
        )
        self.assertEqual(steps, ())
        self.assertEqual(self.config.model_dump(), original)

    def test_trial_options_are_rejected(self):
        cases = [
            ("environment", "import_path", "synthetic:Environment"),
            ("environment", "force_build", True),
            ("environment", "delete", False),
            ("environment", "stream", True),
            ("environment", "record", True),
            ("environment", "override_memory_mb", 512),
            ("environment", "override_cpus", 2),
            ("environment", "override_storage_mb", 1),
            ("environment", "override_gpus", 1),
            ("environment", "kwargs", {"auto_mounting": True}),
            ("environment", "extra_docker_compose", [self.root / "compose.yaml"]),
            ("environment", "extra_allowed_hosts", ["example.invalid"]),
            ("agent", "skills", ["remote-skill"]),
            ("agent", "resume_trajectory", True),
            ("agent", "load_trajectory", "trajectory"),
            ("verifier", "import_path", "synthetic:Verifier"),
            ("verifier", "kwargs", {"option": True}),
            ("task", "git_url", "https://example.invalid/task"),
            ("task", "source", "remote"),
        ]
        for section, key, value in cases:
            with self.subTest(section=section, key=key):
                config = self.config.model_copy(deep=True)
                setattr(getattr(config, section), key, value)
                with self.assertRaises(RuntimeFailure):
                    preflight([config], IMAGE)

    def test_task_options_are_rejected(self):
        cases = [
            self.definition.replace('"no-network"', '"public"'),
            self.definition + "memory_mb=512\n",
            self.definition + "cpus=2\n",
            self.definition + "storage_mb=1\n",
            self.definition + '[verifier]\nenvironment_mode="separate"\n',
            self.definition + '[agent]\nnetwork_mode="public"\n',
            self.definition + '[verifier]\nnetwork_mode="public"\n',
        ]
        for definition in cases:
            with self.subTest(definition=definition):
                (self.root / "task.toml").write_text(definition)
                with self.assertRaises(RuntimeFailure):
                    preflight([self.config], IMAGE)

    def test_builds_and_unsafe_or_duplicate_names_are_rejected(self):
        for name in ("../outside", "nested/path", "."):
            config = self.config.model_copy(update={"trial_name": name})
            with self.subTest(name=name), self.assertRaises(RuntimeFailure):
                preflight([config], IMAGE)
        config = self.config.model_copy(update={"trial_name": "same"})
        with self.assertRaises(RuntimeFailure):
            preflight([config, config], IMAGE)
        (self.root / "environment/Dockerfile").touch()
        with self.assertRaises(RuntimeFailure):
            preflight([self.config], IMAGE)

    def test_implicit_task_trajectory_is_rejected(self):
        (self.root / "trajectory.json").write_text("{}")
        with self.assertRaises(RuntimeFailure):
            preflight([self.config], IMAGE)

    def test_later_unsupported_task_prevents_whole_run(self):
        bad = self.config.model_copy(deep=True)
        bad.environment.force_build = True
        with self.assertRaises(RuntimeFailure):
            preflight([self.config, bad], IMAGE)


if __name__ == "__main__":
    unittest.main()

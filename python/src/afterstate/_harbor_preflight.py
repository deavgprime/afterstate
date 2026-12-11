"""Preflight the supported local Harbor subset before any allocation."""

import importlib.metadata
import re

from harbor.models.task.task import Task
from harbor.models.task.verifier_mode import task_has_any_separate_verifier
from harbor.models.trial.config import TrialConfig

from ._runtime import RuntimeFailure


def preflight(configs, image):
    if importlib.metadata.version("harbor") != "0.28.0":
        raise RuntimeFailure("harbor_version_unsupported")
    if not isinstance(configs, (list, tuple)) or not 1 <= len(configs) <= 1000:
        raise RuntimeFailure("harbor_configuration_unsupported")
    result = []
    names = set()
    for ordinal, original in enumerate(configs, 1):
        if not isinstance(original, TrialConfig):
            raise RuntimeFailure("harbor_configuration_unsupported")
        config = original.model_copy(deep=True)
        env, agent, verifier, source = (
            config.environment,
            config.agent,
            config.verifier,
            config.task,
        )
        if (
            source.path is None
            or source.git_url
            or source.git_commit_id
            or source.name
            or source.ref
            or source.download_dir
            or source.source
            or source.overwrite
            or config.source_trial
            or config.user_agent
            or config.install_only
            or agent.skills
            or agent.resume_trajectory
            or agent.load_trajectory
            or agent.mcp_servers
            or agent.extra_allowed_hosts
            or env.import_path
            or (env.type is not None and env.type.value != "docker")
            or env.cpu_enforcement_policy.value not in {"auto", "limit"}
            or env.memory_enforcement_policy.value not in {"auto", "limit"}
            or env.force_build
            or not env.delete
            or env.stream
            or env.record
            or env.mounts
            or env.extra_docker_compose
            or env.extra_allowed_hosts
            or env.kwargs
            or env.override_storage_mb is not None
            or env.override_tpu
            or env.override_cpus not in (None, 1)
            or env.override_memory_mb not in (None, 256)
            or env.override_gpus not in (None, 0)
            or verifier.import_path
            or verifier.kwargs
            or verifier.extra_allowed_hosts
        ):
            raise RuntimeFailure("harbor_configuration_unsupported")
        name = config.trial_name or f"trial-{ordinal}"
        if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name) is None or name in names:
            raise RuntimeFailure("harbor_configuration_unsupported")
        names.add(name)
        config.trial_name = name
        config.task.path = source.path.resolve(strict=True)
        task = Task(
            config.task.path,
            extra_instruction_paths=config.extra_instruction_paths,
            extra_instructions=config.extra_instructions,
            disable_verification=verifier.disable,
        )
        definition = task.config
        resources = definition.environment
        if (
            resources.docker_image != image
            or resources.os.value != "linux"
            or resources.network_mode.value != "no-network"
            or resources.allowed_hosts
            or resources.cpus not in (None, 1)
            or resources.memory_mb not in (None, 256)
            or resources.storage_mb is not None
            or resources.gpus not in (None, 0)
            or resources.tpu
            or resources.gpu_types
            or resources.mcp_servers
            or resources.skills_dir
            or task_has_any_separate_verifier(definition)
            or task.paths.trajectory_path.exists()
            or any(
                task.paths.step_trajectory_path(step.name).exists()
                for step in definition.steps or []
            )
            or any(
                (task.paths.environment_dir / item).exists()
                for item in (
                    "Dockerfile",
                    "docker-compose.yaml",
                    "docker-compose.yml",
                    "compose.yaml",
                    "compose.yml",
                )
            )
        ):
            raise RuntimeFailure("harbor_configuration_unsupported")
        phases = [definition.agent, definition.verifier]
        artifacts = list(config.artifacts) + list(definition.artifacts)
        for step in definition.steps or []:
            phases.extend([step.agent, step.verifier])
            artifacts.extend(step.artifacts)
            # Early stopping is not accepted as complete planned step coverage.
            if step.min_reward is not None:
                raise RuntimeFailure("harbor_configuration_unsupported")
        for phase in phases:
            if (
                phase.network_mode is not None and phase.network_mode.value != "no-network"
            ) or phase.allowed_hosts:
                raise RuntimeFailure("harbor_configuration_unsupported")
            if any(item.service not in ("main",) for item in getattr(phase, "collect", [])):
                raise RuntimeFailure("harbor_configuration_unsupported")
        if any(
            not isinstance(item, str) and item.service not in (None, "main") for item in artifacts
        ):
            raise RuntimeFailure("harbor_configuration_unsupported")
        config.environment.type = None
        config.environment.import_path = "afterstate._harbor_provider:OwnedEnvironment"
        result.append((config, tuple(step.name for step in definition.steps or [])))
    return result

"""Harbor provider for fresh, exclusively owned offline Docker allocations."""

import asyncio
import contextvars
import shlex
import tempfile
from pathlib import Path, PurePosixPath

from harbor.environments.base import BaseEnvironment, ExecResult
from harbor.environments.capabilities import (
    EnvironmentCapabilities,
    EnvironmentResourceCapabilities,
)
from harbor.environments.options import EnvironmentOptions
from harbor.models.task.config import NetworkMode
from harbor.utils.path_filter import filter_paths_by_patterns

from ._harbor_transfer import LIMIT, pack, unpack
from ._process import capture
from ._runtime import (
    ENDPOINT,
    OWNER_LABEL,
    SAMPLE_LABEL,
    RuntimeFailure,
    _bounded_finalizer,
    _command,
)

_BINDING = contextvars.ContextVar("afterstate_harbor_binding", default=None)


class OwnedEnvironment(BaseEnvironment):
    """Selected only by the serial trial wrapper, never an ambient provider."""

    options_model = EnvironmentOptions

    @staticmethod
    def type():
        return "afterstate-owned"

    @property
    def capabilities(self):
        return EnvironmentCapabilities(disable_internet=True)

    @classmethod
    def resource_capabilities(cls):
        return EnvironmentResourceCapabilities(cpu_limit=True, memory_limit=True)

    def __init__(self, *args, **kwargs):
        binding = _BINDING.get()
        if binding is None or binding.environment is not None:
            raise RuntimeFailure("harbor_binding_invalid")
        self._binding = binding
        self._identifier = None
        self._start_task = None
        self._stop_task = None
        self.disposal = None
        super().__init__(*args, **kwargs)
        binding.environment = self

    def _validate_definition(self):
        task = self.task_env_config
        if (
            self._cpu_resource_mode.value not in {"auto", "limit"}
            or self._memory_resource_mode.value not in {"auto", "limit"}
            or task.docker_image != self._binding.runtime._identity["image"]
            or task.cpus not in (None, 1)
            or task.memory_mb not in (None, 256)
            or task.storage_mb is not None
            or task.gpus not in (None, 0)
            or task.gpu_types
            or task.tpu
            or task.mcp_servers
            or self._host_mounts
            or self.auto_mounting
            or self.extra_docker_compose_paths
            or self.network_policy.network_mode != NetworkMode.NO_NETWORK
            or any(p.network_mode != NetworkMode.NO_NETWORK for p in self._phase_network_policies)
            or any(
                (self.environment_dir / name).exists()
                for name in (
                    "Dockerfile",
                    "docker-compose.yaml",
                    "docker-compose.yml",
                    "compose.yaml",
                    "compose.yml",
                )
            )
        ):
            raise RuntimeFailure("harbor_configuration_unsupported")

    async def _identity(self):
        runtime = self._binding.runtime
        if (
            self.context_id is None
            or self.context_id.hex != runtime._plan(self._binding.permit.ordinal)["sample_id"]
        ):
            raise RuntimeFailure("harbor_binding_invalid")
        await runtime.recheck()
        if self._identifier is not None:
            value = await runtime._inspect(self._identifier)
            runtime._verify(value, runtime._plan(self._binding.permit.ordinal))
            if value["Id"] != self._identifier:
                raise RuntimeFailure("harbor_binding_invalid")

    async def start(self, force_build=False):
        if force_build or self._start_task is not None:
            raise RuntimeFailure("harbor_configuration_unsupported")
        self._start_task = asyncio.create_task(self._start())
        try:
            await _bounded_finalizer(lambda: self._start_task)
        except BaseException:
            await self._binding.gate.hold("interrupted")
            raise

    async def _start(self):
        runtime, permit = self._binding.runtime, self._binding.permit
        await self._identity()
        plan = runtime._plan(permit.ordinal)
        self._binding.gate._check(permit, "reserved")
        runtime.intent(permit.ordinal, "creating")
        try:
            startup_env = []
            for key, value in self._startup_env().items():
                startup_env += ["--env", key + "=" + value]
            output = await _command(
                runtime._identity["docker"],
                "container",
                "create",
                "--name",
                "afterstate-" + plan["token"],
                "--network",
                "none",
                "--cap-drop",
                "DAC_OVERRIDE",
                "--cap-drop",
                "DAC_READ_SEARCH",
                "--memory",
                "256m",
                "--cpus",
                "1",
                "--pids-limit",
                "128",
                "--label",
                OWNER_LABEL + "=" + runtime._identity["owner"],
                "--label",
                SAMPLE_LABEL + "=" + plan["token"],
                *startup_env,
                runtime._identity["image"],
                "sleep",
                "infinity",
                timeout=60,
            )
            identifier = output.decode("ascii").strip()
            await runtime.bind(permit.ordinal, identifier)
            self._identifier = identifier
        except BaseException:
            if runtime.state["intents"][permit.ordinal - 1] == "creating":
                runtime.intent(permit.ordinal, "unknown")
            await self._binding.gate.hold("allocation_invalid")
            raise
        await self._binding.gate.activate(permit, identifier)
        await self._binding.gate.call(
            permit, lambda: _command(runtime._identity["docker"], "container", "start", identifier)
        )
        directories = await self.ensure_dirs(self._mount_targets())
        if directories is not None and directories.return_code:
            raise RuntimeFailure("harbor_setup_failed")
        await self._upload_environment_dir_after_start()

    async def _call(self, args, *, timeout=30, payload=b"", output_limit=1048576):
        async def operation():
            await self._identity()
            result = await capture(
                [
                    self._binding.runtime._identity["docker"]["executable"],
                    "--host",
                    ENDPOINT,
                    *args,
                ],
                payload,
                timeout=timeout,
                output_limit=output_limit,
            )
            return result

        return await self._binding.gate.call(self._binding.permit, operation)

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        return await self._binding.gate.call(
            self._binding.permit, lambda: self._exec(command, cwd, env, timeout_sec, user)
        )

    async def _exec(self, command, cwd, env, timeout_sec, user):
        args = ["exec"]
        user = self._resolve_user(user)
        if user is not None:
            args += ["--user", str(user)]
        directory = cwd if cwd is not None else self.task_env_config.workdir
        if directory is not None:
            args += ["--workdir", directory]
        for key, value in (self._merge_env(env) or {}).items():
            args += ["--env", key + "=" + value]
        code, out, err = await self._call(
            args + [self._identifier, "sh", "-lc", command], timeout=timeout_sec or 60
        )
        result = ExecResult(
            return_code=code,
            stdout=out.decode("utf-8", errors="replace"),
            stderr=err.decode("utf-8", errors="replace"),
        )
        callback = self._output_callback()
        if callback:
            for value, stream in ((result.stdout, "stdout"), (result.stderr, "stderr")):
                if value:
                    await callback(value, stream)
        return result

    async def stop(self, delete=True):
        if delete is not True:
            raise RuntimeFailure("harbor_configuration_unsupported")
        if self._stop_task is None:
            self._stop_task = asyncio.create_task(self._stop())
        await _bounded_finalizer(lambda: self._stop_task)

    async def _stop(self):
        runtime, gate, permit = self._binding.runtime, self._binding.gate, self._binding.permit
        if self._start_task is not None and not self._start_task.done():
            try:
                await asyncio.shield(self._start_task)
            except BaseException:
                pass
        if gate.state["phase"] == "active":
            await gate.begin_disposal(permit)
        try:
            await runtime.recheck()
            if self._identifier is not None:
                ids = await runtime._ids("id=" + self._identifier)
                if ids:
                    await self._identity()
                    await _command(
                        runtime._identity["docker"], "container", "rm", "-f", self._identifier
                    )

            async def verify_absence():
                survivors = await runtime._survivors()
                return None if runtime.uncertain else not survivors

            observed = await gate.verify(verify_absence)
            self.disposal = observed is True
            if not self.disposal:
                await gate.disposed(permit, absent=observed)
        except BaseException:
            self.disposal = False
            await gate.hold("disposal_unknown")
            raise

    async def _upload(self, source, target, *, directory):
        path = PurePosixPath(target)
        if not path.is_absolute() or ".." in path.parts:
            raise RuntimeFailure("transfer_target_invalid")
        if not directory and (target.endswith("/") or await self.is_dir(str(path))):
            path = path / Path(source).name
        destination = path if directory else path.parent
        data = pack(source, directory=directory, name=path.name)
        result = await self.exec("mkdir -p -- " + shlex.quote(str(destination)), user="0")
        if result.return_code:
            raise RuntimeFailure("transfer_unavailable")
        code, _, _ = await self._call(
            ["cp", "-", self._identifier + ":" + str(destination)], payload=data
        )
        if code:
            await self._binding.gate.hold("operation_uncertain")
            raise RuntimeFailure("transfer_unavailable")

    async def _download(self, source, target, *, directory):
        path = PurePosixPath(source)
        if not path.is_absolute() or ".." in path.parts:
            raise RuntimeFailure("transfer_source_invalid")
        source = str(path) + ("/." if directory else "")
        code, data, _ = await self._call(
            ["cp", self._identifier + ":" + source, "-"], output_limit=LIMIT
        )
        if code:
            raise FileNotFoundError("owned guest path unavailable")
        unpack(data, target, directory=directory)

    async def upload_file(self, source_path, target_path):
        await self._binding.gate.call(
            self._binding.permit, lambda: self._upload(source_path, target_path, directory=False)
        )

    async def upload_dir(self, source_dir, target_dir):
        await self._binding.gate.call(
            self._binding.permit, lambda: self._upload(source_dir, target_dir, directory=True)
        )

    async def download_file(self, source_path, target_path):
        await self._binding.gate.call(
            self._binding.permit, lambda: self._download(source_path, target_path, directory=False)
        )

    async def download_dir(self, source_dir, target_dir):
        await self._binding.gate.call(
            self._binding.permit, lambda: self._download(source_dir, target_dir, directory=True)
        )

    async def _download_dir_with_exclusions_impl(self, *, source_dir, target_dir, exclude, service):
        if not self.is_main_service(service):
            raise RuntimeFailure("harbor_configuration_unsupported")

        async def operation():
            path = PurePosixPath(source_dir)
            if not path.is_absolute() or ".." in path.parts:
                raise RuntimeFailure("transfer_source_invalid")
            args = ["exec", "--user", "0", self._identifier, "tar", "-cf", "-"]
            args += ["--exclude=" + pattern for pattern in exclude]
            args += ["-C", str(path), "."]
            code, data, _ = await self._call(args, output_limit=LIMIT)
            if code:
                raise RuntimeFailure("transfer_unavailable")
            unpack(data, target_dir, directory=True)

        await self._binding.gate.call(self._binding.permit, operation)

    async def download_dir_filtered(
        self, *, source_dir, target_dir, include=None, exclude=None, protect=None
    ):
        async def operation():
            with tempfile.TemporaryDirectory() as temporary:
                staged = Path(temporary)
                await self._download(source_dir, staged, directory=True)
                paths = [
                    path.relative_to(staged).as_posix()
                    for path in staged.rglob("*")
                    if path.is_file()
                ]
                selected = set(filter_paths_by_patterns(paths, include=include, exclude=exclude))
                selected.update(path for path in paths if path in (protect or ()))
                for name in paths:
                    if name not in selected:
                        (staged / name).unlink()
                for path in sorted(staged.rglob("*"), reverse=True):
                    if path.is_dir() and not any(path.iterdir()):
                        path.rmdir()
                unpack(pack(staged, directory=True), target_dir, directory=True)

        await self._binding.gate.call(self._binding.permit, operation)

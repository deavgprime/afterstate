"""Pinned Inspect provider hooks for serial verified disposal and replacement."""

import asyncio

from inspect_ai.util import SandboxConnection, SandboxEnvironment, sandboxenv
from inspect_ai.util._sandbox.docker.docker import DockerSandboxEnvironment

from ._admission import Gate, Held
from ._runtime import OWNER_LABEL, SAMPLE_LABEL

_PROVIDERS = {}
NAME = "afterstate_disposal"


class Controller:
    def __init__(self, runtime):
        self.runtime = runtime
        identity = runtime._identity
        self.gate = Gate.create(
            runtime._journal.path / "admission",
            owner=identity["owner"],
            daemon=identity["daemon"],
            contract="afterstate/disposal/v1",
        )
        self.records = {}
        self._configs = [str(runtime.config(i)) for i in range(1, len(identity["samples"]) + 1)]
        for ordinal, config in enumerate(self._configs, 1):
            _PROVIDERS[config] = (self, ordinal)

    async def verify_absence(self, ordinal, identifier):
        await self.runtime.recheck()
        plan = self.runtime._plan(ordinal)
        if await self.runtime._ids(f"id={identifier}"):
            return False
        # Also catch a second allocation or recreated name under the old sample token.
        if await self.runtime._ids(
            f"label={OWNER_LABEL}={self.runtime._identity['owner']}",
            f"label={SAMPLE_LABEL}={plan['token']}",
        ):
            return False
        return True

    def summary(self):
        state = self.gate.state
        return {
            "version": "afterstate/disposal/v1",
            "mode": "enforce",
            "phase": state["phase"],
            "reason": state["reason"],
            "completed": sum(record["disposed"] for record in self.records.values()),
        }

    def close(self):
        for config in self._configs:
            _PROVIDERS.pop(config, None)
        self.gate.close()


class _Fenced(SandboxEnvironment):
    def __init__(self, original, controller, permit, identifier):
        super().__init__()
        self._original = original
        self._controller = controller
        self._permit = permit
        self._identifier = identifier

    async def _call(self, operation):
        async def checked():
            runtime = self._controller.runtime
            await runtime.recheck()
            value = await runtime._inspect(self._identifier)
            runtime._verify(value, runtime._plan(self._permit.ordinal))
            if value["Id"] != self._identifier:
                raise Held("admission_held")
            return await operation()

        return await self._controller.gate.call(self._permit, checked)

    async def exec(
        self,
        cmd,
        input=None,
        cwd=None,
        env=None,
        user=None,
        timeout=None,
        timeout_retry=True,
        concurrency=True,
    ):
        return await self._call(
            lambda: self._original.exec(
                cmd,
                input=input,
                cwd=cwd,
                env=env,
                user=user,
                timeout=timeout,
                timeout_retry=timeout_retry,
                concurrency=concurrency,
            )
        )

    async def _file_call(self, operation):
        async def completed():
            try:
                return await operation(), None
            except (
                FileNotFoundError,
                PermissionError,
                IsADirectoryError,
                UnicodeDecodeError,
            ) as error:
                return None, error

        value, error = await self._call(completed)
        if error is not None:
            raise error
        return value

    async def write_file(self, file, contents, *, user=None):
        return await self._file_call(lambda: self._original.write_file(file, contents, user=user))

    async def read_file(self, file, text=True, *, user=None):
        return await self._file_call(lambda: self._original.read_file(file, text=text, user=user))

    async def connection(self, *, user=None):
        async def connection():
            # A saved mutable name could resolve to a successor. Expose only the
            # immutable ID; interactive shell and editor escape routes are unsupported.
            return SandboxConnection(type="docker", container=self._identifier, command="")

        if user is not None:
            raise NotImplementedError("interactive connections are unsupported")
        return await self._call(connection)

    async def exec_remote(self, *args, **kwargs):
        raise NotImplementedError("streaming execution is unsupported by disposal admission")

    @classmethod
    async def sample_init(cls, task_name, config, metadata):
        raise NotImplementedError

    @classmethod
    async def sample_cleanup(cls, task_name, config, environments, interrupted):
        raise NotImplementedError


@sandboxenv(NAME)
class GatedDocker(DockerSandboxEnvironment):
    @classmethod
    async def sample_init(cls, task_name, config, metadata):
        controller, ordinal = _PROVIDERS[str(config)]
        permit = await controller.gate.reserve(ordinal)
        environments = None
        try:
            await controller.runtime.recheck()
            environments = await super().sample_init(task_name, config, metadata)
            if set(environments) != {"default"}:
                raise Held("admission_held")
            original = environments["default"]
            connection = await original.connection()
            value = await controller.runtime._inspect(connection.container)
            controller.runtime._verify(value, controller.runtime._plan(ordinal))
            identifier = value["Id"]
            plan = controller.runtime._plan(ordinal)
            attempt = await controller.runtime.bind(
                ordinal,
                sample_uuid="admission-" + plan["token"],
                epoch=1,
                container_name=identifier,
            )
            controller.records[ordinal] = {
                "attempt": attempt,
                "permit": permit,
                "identifier": identifier,
                "environments": environments,
                "disposed": False,
            }
            await controller.gate.activate(permit, identifier)
            return {"default": _Fenced(original, controller, permit, identifier)}
        except BaseException:
            try:
                await controller.gate.hold("allocation_invalid")
            except BaseException:
                pass
            if environments is not None:
                # Inspect cannot clean allocations if sample_init never returned.
                try:
                    async with asyncio.timeout(60):
                        await super().sample_cleanup(task_name, config, environments, False)
                except BaseException:
                    pass
            raise

    @classmethod
    async def sample_cleanup(cls, task_name, config, environments, interrupted):
        controller, ordinal = _PROVIDERS[str(config)]
        record = controller.records[ordinal]
        primary = None
        try:
            await controller.gate.begin_disposal(record["permit"])
            if interrupted:
                await controller.gate.hold("interrupted")
        except BaseException as error:
            primary = error
        try:
            await super().sample_cleanup(task_name, config, record["environments"], interrupted)
            absent = await controller.gate.verify(
                lambda: controller.verify_absence(ordinal, record["identifier"])
            )
            if primary is None and not interrupted:
                await controller.gate.disposed(record["permit"], absent=absent)
                record["disposed"] = True
        except BaseException as error:
            primary = primary or error
        if primary is not None or interrupted:
            try:
                await controller.gate.hold("disposal_unknown")
            except BaseException:
                pass
            if primary is not None:
                raise primary

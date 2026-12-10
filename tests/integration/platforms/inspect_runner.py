"""Exercise Inspect AI's actual Docker environment lifecycle and transport APIs."""

import json
import sys

from common import Session, configuration, main


class InspectSession(Session):
    async def start(self):
        from inspect_ai.util._sandbox.docker.docker import DockerSandboxEnvironment

        self.backend = DockerSandboxEnvironment
        self.name = "afterstate-" + self.token
        self.config = str(self.root / "compose.yaml")
        with open(self.config, "w") as output:
            json.dump(configuration("default", self.token), output)
        self.environments = {}
        await self.backend.task_init(self.name, self.config)
        self.environments = await self.backend.sample_init(self.name, self.config, {})
        self.environment = self.environments["default"]

    async def execute(self, argv):
        result = await self.environment.exec(argv, timeout=45, user="root")
        return result.returncode, result.stdout

    async def write(self, path, data):
        await self.environment.write_file(path, data)

    async def read(self, path):
        return await self.environment.read_file(path, text=False)

    async def stop(self):
        if self.environments:
            await self.backend.sample_cleanup(self.name, self.config, self.environments, False)
            self.environments = {}

    @classmethod
    async def finalize(cls):
        from inspect_ai.util._sandbox.docker.docker import DockerSandboxEnvironment

        await DockerSandboxEnvironment.task_cleanup("afterstate", None, True)


if __name__ == "__main__":
    sys.exit(main(InspectSession, "inspect", "inspect-ai", "0.3.297"))

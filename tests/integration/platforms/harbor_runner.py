"""Exercise Harbor's actual Docker environment lifecycle and transport APIs."""

import json
import shlex
import sys
import uuid

from common import IMAGE, Session, configuration, main


class HarborSession(Session):
    async def start(self):
        from harbor.environments.docker.docker import DockerEnvironment
        from harbor.models.task.config import EnvironmentConfig
        from harbor.models.trial.paths import TrialPaths

        config = self.root / "compose.yaml"
        config.write_text(json.dumps(configuration("main", self.token)))
        paths = TrialPaths(self.root / "trial")
        paths.mkdir()
        self.environment = DockerEnvironment(
            environment_dir=self.root / "environment",
            environment_name="afterstate",
            session_id="afterstate-" + self.token,
            trial_paths=paths,
            task_env_config=EnvironmentConfig(docker_image=IMAGE, cpus=1, memory_mb=256),
            extra_docker_compose=[config],
            enable_environment_dir_upload=False,
        )
        await self.environment.start(force_build=False)

    async def execute(self, argv):
        result = await self.environment.exec(shlex.join(argv), timeout_sec=45, user="root")
        return result.return_code, result.stdout or ""

    async def write(self, path, data):
        source = self.root / ("upload-" + uuid.uuid4().hex)
        source.write_bytes(data)
        await self.environment.upload_file(source, path)
        await self.normalize(path)

    async def normalize(self, path):
        # Compose transfers preserve host ownership, unlike a guest byte write.
        await self.checked(["chown", "0:0", path])
        await self.checked(["chmod", "600", path])

    async def install(self, binary, owner, manifest=None):
        # A different owner makes this control independent of the host login UID.
        path = "/tmp/afterstate-transfer-" + self.token
        source = self.root / "transfer-control"
        source.write_bytes(b"#!/bin/sh\nprintf transfer-ok")
        await self.environment.upload_file(source, path)
        try:
            await self.checked(["chmod", "700", path])
            await self.checked(["chown", "65534:65534", path])
            code, _ = await self.execute([path])
            if code != 126:
                raise AssertionError("transfer control did not reproduce inaccessible ownership")
            await self.normalize(path)
            await self.checked(["chmod", "700", path])
            if await self.checked([path]) != "transfer-ok":
                raise AssertionError("normalized transfer did not execute")
        finally:
            await self.checked(["rm", "-f", path])
        await super().install(binary, owner, manifest)

    async def read(self, path):
        destination = self.root / ("download-" + uuid.uuid4().hex)
        await self.environment.download_file(path, destination)
        return destination.read_bytes()

    async def stop(self):
        await self.environment.stop(delete=True)


if __name__ == "__main__":
    sys.exit(main(HarborSession, "harbor", "harbor", "0.28.0"))

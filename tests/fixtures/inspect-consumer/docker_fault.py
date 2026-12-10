#!/usr/bin/env python3
"""External Docker transport faults scoped to one disposable acceptance run."""

import json
import os
import subprocess
import sys
from pathlib import Path


def event(settings, kind, **checks):
    data = json.dumps({"fault": kind, **checks}, sort_keys=True) + "\n"
    descriptor = os.open(settings["events"], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(descriptor, data.encode())
    finally:
        os.close(descriptor)


def main():
    settings = json.loads(Path(os.environ["AFTERSTATE_ACCEPTANCE_CONTROL"]).read_text())
    real, args = settings["docker"], sys.argv[1:]
    mode = settings.get("mode", "off")
    explicit = args[:2] == ["--host", "unix:///var/run/docker.sock"]
    command = args[2:] if explicit else args
    if mode != "off":
        down = False
        if not explicit and command and command[0] == "compose" and "down" in command:
            files = [command[i + 1] for i, item in enumerate(command[:-1]) if item == "-f"]
            down = any(Path(name).absolute().parent == Path(settings["work"]) for name in files)
        if down:
            present = subprocess.run(
                [
                    real,
                    "--host",
                    "unix:///var/run/docker.sock",
                    "container",
                    "inspect",
                    settings["container"],
                ],
                capture_output=True,
                timeout=20,
                check=False,
            )
            event(settings, "framework_disposal", survivor_confirmed=present.returncode == 0)
            return 73
        if (
            explicit
            and mode == "discovery"
            and command[:2] == ["container", "ls"]
            and "label=io.afterstate.runtime-owner=" + settings["owner"] in command
        ):
            event(settings, "independent_discovery")
            return 74
        if (
            explicit
            and command[:3] == ["container", "rm", "-f"]
            and command[3:] == [settings["container"]]
        ):
            journal = json.loads((Path(settings["work"]) / "journal.json").read_text())
            event(
                settings,
                "emergency_removal",
                failed_disposal_durable=journal["state"]["cleanup_status"] == "error",
                blocked=mode == "removal",
            )
            if mode == "removal":
                return 75
    os.execv(real, [real, *args])


if __name__ == "__main__":
    raise SystemExit(main())

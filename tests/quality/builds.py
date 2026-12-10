"""Cross-build targets and compare independent clean Linux binary rebuilds."""

import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def build(go, source, output, target, cache=None):
    environment = os.environ.copy()
    environment.update(
        {
            "CGO_ENABLED": "0",
            "GOTOOLCHAIN": "local",
            "GOOS": target[0],
            "GOARCH": target[1],
            "GOAMD64": "v1",
            "GOARM64": "v8.0",
        }
    )
    if cache:
        environment["GOCACHE"] = str(cache)
    subprocess.run(
        [go, "build", "-trimpath", "-buildvcs=false", "-o", str(output), "./cmd/afterstate"],
        cwd=source,
        env=environment,
        check=True,
        timeout=180,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--go", default="go")
    parser.add_argument("--cross", action="store_true")
    parser.add_argument("--reproducible", action="store_true")
    args = parser.parse_args()
    go = shutil.which(args.go) or args.go
    with tempfile.TemporaryDirectory(prefix="afterstate-build-") as directory:
        root = Path(directory)
        if args.cross:
            for operating_system in ("linux", "darwin", "windows"):
                for architecture in ("amd64", "arm64"):
                    build(
                        go,
                        ROOT,
                        root / (operating_system + "-" + architecture),
                        (operating_system, architecture),
                    )
            print("Six targets compiled. This is not native execution evidence.")
        if args.reproducible:
            hashes = []
            for index in range(2):
                source = root / ("clean-source-" + str(index))
                shutil.copytree(
                    ROOT,
                    source,
                    ignore=shutil.ignore_patterns(
                        ".git", "dist", "__pycache__", ".venv", ".ruff_cache"
                    ),
                )
                output = root / ("afterstate-" + str(index))
                build(go, source, output, ("linux", "amd64"), root / ("cache-" + str(index)))
                content = output.read_bytes()
                hashes.append(hashlib.sha256(content).hexdigest())
                headers = subprocess.run(
                    ["readelf", "-l", str(output)], capture_output=True, check=True, timeout=10
                ).stdout
                if b"INTERP" in headers or str(source).encode() in content:
                    raise AssertionError("binary has a dynamic interpreter or source path")
                dynamic = subprocess.run(
                    ["readelf", "-d", str(output)], capture_output=True, check=True, timeout=10
                ).stdout
                if b"NEEDED" in dynamic:
                    raise AssertionError("binary has dynamic dependencies")
            if hashes[0] != hashes[1]:
                raise AssertionError("independent binary rebuilds differ")
            print("Independent clean binary rebuilds match and ELF linkage checks passed.")


if __name__ == "__main__":
    main()

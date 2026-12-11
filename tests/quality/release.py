"""Build release assets from a clean revision, with optional GitHub release gates."""

import argparse
import fnmatch
import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from builds import build

ROOT = Path(__file__).resolve().parents[2]
TARGETS = [
    (system, arch) for system in ("linux", "darwin", "windows") for arch in ("amd64", "arm64")
]
REQUIRED = {
    "Public content",
    "Unit (ubuntu-24.04)",
    "Unit (ubuntu-24.04-arm)",
    "Unit (macos-15)",
    "Unit (windows-2025)",
    "Quality",
    "Docker (ubuntu-24.04)",
    "Docker (ubuntu-24.04-arm)",
    "Process clone",
    "Framework (inspect)",
    "Framework (harbor)",
    "Python consumer (3.11)",
    "Python consumer (3.12)",
    "Inspect consumer (3.11)",
    "Inspect consumer (3.12)",
    "Harbor consumer (3.12)",
    "Admission crash (inspect, 3.12)",
    "Admission crash (harbor, 3.12)",
    "Required checks",
}


def command(*args):
    return (
        subprocess.run(args, cwd=ROOT, capture_output=True, check=True, timeout=60)
        .stdout.decode()
        .strip()
    )


def api(path):
    return json.loads(command("gh", "api", path))


def protected_tag(tag, rulesets):
    reference = "refs/tags/" + tag
    rules = set()
    for ruleset in rulesets:
        if ruleset.get("target") != "tag" or ruleset.get("enforcement") != "active":
            continue
        condition = ruleset.get("conditions", {}).get("ref_name", {})
        # Accept explicit refs and the documented project rule, conservatively.
        includes = condition.get("include", [])
        if not any(pattern in ("~ALL", reference, "refs/tags/v*") for pattern in includes):
            continue
        if any(
            pattern == "~ALL" or fnmatch.fnmatchcase(reference, pattern)
            for pattern in condition.get("exclude", [])
        ):
            continue
        rules.update(rule["type"] for rule in ruleset.get("rules", []))
    return {"deletion", "update"} <= rules


def trusted_run(run, revision, repository):
    return (
        run.get("head_sha") == revision
        and run.get("head_branch") == "main"
        and run.get("event") == "push"
        and run.get("conclusion") == "success"
        and run.get("head_repository", {}).get("full_name") == repository
    )


def verify(tag, revision):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?", tag):
        raise RuntimeError("invalid release tag")
    repository = os.environ.get("GITHUB_REPOSITORY")
    if (
        repository != "haawklabs/afterstate"
        or os.environ.get("GITHUB_REF") != "refs/heads/main"
        or os.environ.get("GITHUB_SHA") != revision
    ):
        raise RuntimeError("release requires the trusted main revision")
    branch = api(f"repos/{repository}/branches/main")
    if not branch["protected"]:
        raise RuntimeError("source branch protection required")
    if branch["commit"]["sha"] != revision:
        raise RuntimeError("release requires the current main revision")
    if command("git", "rev-parse", f"refs/tags/{tag}^{{commit}}") != revision:
        raise RuntimeError("tag and trusted source differ")
    summaries = api(f"repos/{repository}/rulesets?includes_parents=true&per_page=100")
    rulesets = [api(f"repos/{repository}/rulesets/{item['id']}") for item in summaries]
    if not protected_tag(tag, rulesets):
        raise RuntimeError("release tag protection required")
    runs = api(
        f"repos/{repository}/actions/workflows/ci.yml/runs?head_sha={revision}&branch=main&event=push&status=success"
    )["workflow_runs"]
    if not runs or not trusted_run(runs[0], revision, repository):
        raise RuntimeError("required push CI has not passed for this revision")
    jobs = api(f"repos/{repository}/actions/runs/{runs[0]['id']}/jobs?per_page=100")["jobs"]
    successful = {
        job["name"]
        for job in jobs
        if job["status"] == "completed" and job["conclusion"] == "success"
    }
    if not REQUIRED <= successful:
        raise RuntimeError("required CI scenario manifest incomplete")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify-tag")
    args = parser.parse_args()
    revision = command("git", "rev-parse", "HEAD")
    if command("git", "status", "--porcelain"):
        raise RuntimeError("release source must be clean")
    if args.verify_tag:
        verify(args.verify_tag, revision)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    for target in TARGETS:
        name = "afterstate-" + "-".join(target) + (".exe" if target[0] == "windows" else "")
        build("go", ROOT, output / name, target)
    version = command(str(output / "afterstate-linux-amd64"), "version")
    if args.verify_tag and version != "afterstate " + args.verify_tag[1:]:
        raise RuntimeError("binary version and tag differ")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    subprocess.run(
        [
            sys.executable,
            "-m",
            "build",
            "--no-isolation",
            "--wheel",
            "--sdist",
            "--outdir",
            str(output),
        ],
        cwd=ROOT,
        check=True,
        timeout=180,
    )
    package_stem = project["name"].replace("-", "_") + "-" + project["version"]
    wheel = output / (package_stem + "-py3-none-any.whl")
    sdist = output / (package_stem + ".tar.gz")
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "tests/quality/python_package_tests.py"),
            "--binary",
            str(output / "afterstate-linux-amd64"),
            "--wheel",
            str(wheel),
            "--sdist",
            str(sdist),
            "--evidence",
            str(ROOT / "examples/evidence/reset-clean.json"),
        ],
        cwd=ROOT,
        check=True,
        timeout=600,
    )
    (output / "VERSION").write_text(version + "\n")
    (output / "LICENSE").write_bytes((ROOT / "LICENSE").read_bytes())
    manifest = {
        "source_commit": revision,
        "version": version,
        "toolchain": command("go", "version"),
        "targets": TARGETS,
        "python": {
            "version": sys.version.split()[0],
            "distribution": project["name"],
            "package_version": project["version"],
            "build": importlib.metadata.version("build"),
            "hatchling": importlib.metadata.version("hatchling"),
        },
        "cgo": False,
        "goamd64": "v1",
        "goarm64": "v8.0",
        "flags": ["-trimpath", "-buildvcs=false"],
        "modules": command("go", "list", "-m", "all").splitlines(),
    }
    (output / "build-inputs.json").write_text(json.dumps(manifest, indent=2) + "\n")
    checksums = [
        hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.name
        for path in sorted(output.iterdir())
    ]
    (output / "SHA256SUMS").write_text("\n".join(checksums) + "\n")
    print("Six binaries, Python wheel and sdist, checksums and build inputs prepared.")


if __name__ == "__main__":
    main()

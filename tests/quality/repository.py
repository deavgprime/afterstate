"""Check public-tree hygiene, documentation links and reviewed runtime dependencies."""

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IGNORED = {".git", "dist", ".venv", ".ruff_cache", "__pycache__"}


def main():
    files = [
        p for p in ROOT.rglob("*") if p.is_file() and not set(p.relative_to(ROOT).parts) & IGNORED
    ]
    forbidden = (".img", ".log", ".zip", ".tar", ".gz")
    for path in files:
        if path.suffix in forbidden or path.name in {"journal.json", "AGENTS.md", "CONTINUITY.md"}:
            raise AssertionError("private or generated artifact in public tree")
        content = path.read_text()
        if "\u2014" in content:
            raise AssertionError("wording contains an em dash")
        if re.search(r"/home/(?:dev|[^/\s]+@)/", content):
            raise AssertionError("private host path in public tree")
        if path.suffix == ".md":
            for target in re.findall(r"\]\(([^)]+)\)", content):
                if target.startswith(("https://", "http://", "#")):
                    continue
                target = target.split("#", 1)[0]
                if target and not (path.parent / target).exists():
                    raise AssertionError("broken local documentation link")
    module = subprocess.run(
        ["go", "mod", "edit", "-json"], cwd=ROOT, capture_output=True, check=True, timeout=30
    )
    dependencies = json.loads(module.stdout).get("Require", [])
    if {entry["Path"] for entry in dependencies} != {"golang.org/x/sys"}:
        raise AssertionError("runtime dependency license inventory requires review")
    result = subprocess.run(
        ["go", "list", "-m", "-json", "golang.org/x/sys"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        timeout=30,
    )
    license_path = Path(json.loads(result.stdout)["Dir"]) / "LICENSE"
    if "Redistribution and use in source and binary forms" not in license_path.read_text():
        raise AssertionError("runtime dependency license changed")
    print("Public-tree hygiene, documentation links and BSD dependency license checks passed.")


if __name__ == "__main__":
    main()

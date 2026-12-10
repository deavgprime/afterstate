"""Check tracked public text for private artifacts and obvious personal data."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main():
    result = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT,
                            capture_output=True, check=True, timeout=15)
    forbidden = {"journal.json", "CONTINUITY.md", "AGENTS.md"}
    private_path = re.compile(r"/(?:home|Users)/[A-Za-z0-9_.-]+/")
    email = re.compile(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    for name in result.stdout.decode().split("\0"):
        if not name:
            continue
        path = ROOT / name
        if path.name in forbidden or path.suffix in {".img", ".log", ".zip", ".gz"}:
            raise AssertionError("private artifact in public tree")
        text = path.read_text()
        if private_path.search(text) or email.search(text) or "\u2014" in text:
            raise AssertionError("public content requires privacy or wording review")
    print("Tracked public-content checks passed.")


if __name__ == "__main__":
    main()

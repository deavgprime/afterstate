#!/bin/sh
set -eu
python - <<'PYTHON'
import json
from pathlib import Path
try:
    correct = json.loads(Path("/result.json").read_text()) == {"apple": 7, "pear": 3}
except (OSError, ValueError):
    correct = False
Path("/logs/verifier/reward.txt").write_text("1" if correct else "0")
PYTHON

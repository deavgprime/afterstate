#!/bin/sh
set -eu
python - <<'PYTHON'
import csv
import json
from collections import Counter
from pathlib import Path
counts = Counter()
with Path("/orders.csv").open() as stream:
    for row in csv.DictReader(stream):
        counts[row["product"]] += int(row["units"])
Path("/result.json").write_text(json.dumps(dict(counts), sort_keys=True))
PYTHON

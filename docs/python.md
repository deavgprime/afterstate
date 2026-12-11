# Python client

The Python package evaluates supplied OS lifecycle evidence through a separately installed Afterstate executable. It validates the report contract and returns all four outcomes as data: pass (0), contract violation (1), execution error (2), or incomplete coverage (3). The Go core interprets evidence. This client does not collect evidence or authenticate its origin.

The supported path is Linux with Python 3.11 or 3.12 and core version `0.1.0-dev`. The base package uses only the Python standard library. The optional [Inspect integration](inspect.md) supports owned local Docker evaluations. The [Harbor integration](harbor.md) supports serial offline local trials on Python 3.12 with independent disposal verification. Clone and application evidence are outside the package interface. Existing direct-file examples remain separate compatibility fixtures.

The distribution name is `haawklabs-afterstate`; the import package remains `afterstate`. The PyPI name `afterstate` belongs to an unrelated project. Use a fresh virtual environment and the local artifacts below; do not install that unrelated distribution for this project. A distribution name in this source tree does not establish package-index publication.

## Build and install

From the repository checkout, build the executable and Python artifacts:

```sh
make build
python3 -m venv dist/build-venv
dist/build-venv/bin/python -m pip install build==1.6.1 hatchling==1.33.0
dist/build-venv/bin/python -m build --no-isolation --wheel --sdist --outdir dist/python
```

Install the wheel into an ordinary consumer environment:

```sh
afterstate_checkout=$(pwd)
consumer_dir=$(mktemp -d)
python3 -m venv "$consumer_dir/venv"
"$consumer_dir/venv/bin/python" -m pip install "$afterstate_checkout/dist/python/haawklabs_afterstate-0.1.0.dev0-py3-none-any.whl"
```

These instructions use local artifacts. They do not require or imply a package-index publication. The wheel contains no Go binary or test fixture. Installing the base package does not install Inspect; the `inspect` extra adds its pinned dependency.

## GitHub release artifacts

The release workflow builds the wheel and source archive from the same clean revision as the Go binaries. It tests both Python artifacts in fresh consumer environments before generating checksums and build attestations. Development tags produce prereleases. Check the [releases page](https://github.com/haawklabs/afterstate/releases) for available releases; workflow support alone does not mean a release has been published.

For a published release, download `SHA256SUMS`, the Python wheel, and the Go binary for your platform. Verify each downloaded asset against its checksum and GitHub build attestation before installing it. The wheel does not include the core executable. Configure `Client` with the absolute path to the independently installed executable. GitHub release downloads are separate from PyPI publication.

## Evaluate evidence

```python
import json
from pathlib import Path
from afterstate import AuditError, Client

client = Client("/absolute/path/to/afterstate", timeout=15)
evidence = json.loads(Path("evidence.json").read_text())
try:
    report = client.evaluate(evidence)
except AuditError as error:
    print(error)  # Fixed diagnostic without evidence or subprocess stderr.
else:
    print(report["exit_code"])
```

Construction requires an absolute path to an executable regular file and checks its version. The client resolves the path once, never downloads a binary and never searches `PATH`. Keep the executable and its directory trusted and unchanged throughout use. Each report is checked for supported versions, exact fields, enum values, unique findings, count totals, status/reason consistency and agreement with the process exit code. A valid execution-error report can still contain passing findings when cleanup failed.

For an existing event loop, use the asynchronous interface:

```python
client = await Client.create_async("/absolute/path/to/afterstate", timeout=15)
report = await client.evaluate_async(evidence)
```

The synchronous constructor and `evaluate` reject calls inside an active event loop. Exceptions and cancellation stop and reap the direct child before returning. This transport assumes the trusted executable does not spawn descendants that retain its pipes; it is not a general process-tree supervisor.

Each subprocess invocation has a configurable timeout greater than zero and at most 120 seconds. Input and stdout are capped at 1 MiB each, and stderr at 64 KiB. stdout and stderr are drained concurrently; limits apply while reading. Malformed, oversized or incompatible output raises `AuditError` with a fixed message. Valid reports with exit codes 1, 2 and 3 do not raise. Inspect the outcome as evidence about its declared contract. A report is not an admission permit. Use the supported [Inspect](inspect.md#require-disposal-before-the-next-sample) or [Harbor](harbor.md) enforcing wrapper for disposal admission.

Evidence and local file paths are private caller data. Exceptions omit them, and successful reports use the core's closed vocabulary. Store original evidence and operational logs separately from public results.

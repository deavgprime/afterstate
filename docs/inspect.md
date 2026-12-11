# Inspect evaluations

The Python package can audit an ordinary Inspect Task's solver inside new, owned Docker containers. It returns the original Inspect logs and a separate final audit summary. A failed audit does not replace scores, outputs or metadata. An ownership or policy mismatch prevents Task.setup, the original solver and Task.cleanup from entering an unverified sandbox.

Initial support is Inspect 0.3.297, Linux, a local Docker engine, and one finite task with one epoch. Each sample receives a generated disposable container. The original solver is the declared same-container reset or resume operation. Existing sandboxes, mounts, additional services, dynamic sample sources, retries, checkpoint resume and cross-container operations are outside this interface.

## Install and run

Build the executable and wheel from the same repository revision. Install the wheel and its pinned Inspect extra in a new virtual environment. There is no package-index release or bundled executable in this workflow.

```sh
make build
python3 -m venv dist/build-venv
dist/build-venv/bin/python -m pip install build==1.6.1 hatchling==1.33.0
dist/build-venv/bin/python -m build --no-isolation --wheel --outdir dist/python
consumer_dir=$(mktemp -d)
python3 -m venv "$consumer_dir/venv"
"$consumer_dir/venv/bin/python" -m pip install 'dist/python/afterstate-0.1.0.dev0-py3-none-any.whl[inspect]'
```

Copy [the ordinary example](../examples/inspect/local_task.py) into another project. It doubles two integers in Docker, scores their answers and checks that its owned file markers survive the solver. It uses Inspect's mock model without model or cloud API calls. Pull the pinned image before execution:

```sh
export DOCKER_HOST=unix:///var/run/docker.sock
docker pull python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7
"$consumer_dir/venv/bin/python" local_task.py \
  --binary /absolute/path/to/afterstate \
  --work-dir "$consumer_dir/run"
```

Use a new private work directory for every run. `DOCKER_CONTEXT` and Docker TLS overrides must be unset. Both Inspect's Docker selection and the independently addressed engine must identify the same local Linux daemon. The library does not change Docker environment settings. The selected image must already be available and support the Linux guest binary and its probes.

## Public interface

```python
from afterstate.inspect import OwnedDocker, evaluate_async

result = await evaluate_async(
    task,
    binary="/absolute/path/to/afterstate",
    work_dir="/private/new-run-directory",
    contract={
        "version": "afterstate/v1",
        "operation": "resume",
        "rules": [{"probe": "tmp_visible", "expectation": "retain"}],
    },
    docker=OwnedDocker(image="python@sha256:<image-digest>"),
    model="mockllm/model",
    max_samples=2,
)
```

`contract` accepts a contract dictionary or a JSON file path. `binary` must select a trusted absolute executable path with core version `0.1.0-dev`. `OwnedDocker` requires an image digest. `max_samples` is explicit concurrency, from 1 through 256. The task requires a nonempty `MemoryDataset` of at most 256 samples. Missing sample identifiers are assigned on copied samples; duplicate or ambiguously normalized identifiers are rejected. Task and sample checkpoint settings, existing sandboxes, and files targeting `/afterstate` are rejected before allocation. The original task and samples remain unchanged.

`result.logs` is the original list of Inspect logs. These logs and the work directory contain private operational data, including commands and identities. They are not sanitized publication artifacts.

`result.summary` returns a copy of the normalized result. Its `status` is `complete` or `error`. Each ordered entry contains `ordinal`, `lifecycle`, `cleanup`, `eligible`, and `report`. `report` is a Go audit report or `None` when no valid report was available. `result.reports` returns copied entries as a tuple. No raw sample identifiers, paths, commands or exceptions appear in these entries.

`result.usable` is true only for a nonempty complete evaluation in which every planned sample has a matching final log, completed boundary, successful cleanup and passing report. A limit, early completion that skips the solver, missing attempt, task error, callback error, unavailable observation or malformed report prevents eligibility. A completed contract violation remains a normal report with exit code 1. Incomplete coverage remains visible in the Go report. Scores are a separate result and may remain valid when the audit is ineligible.

## Failure and recovery

The integration verifies sandbox ownership before running Task.setup. Inspect may stage sample files and execute Sample.setup before this hook; failures there remain ineligible and independent cleanup still runs. After admission, auditor-only preparation or observation failures preserve ordinary solver and scorer execution. Consumer setup, solver and cleanup callbacks keep their original exceptions. Inspect may record callback exceptions in logs rather than propagate them from evaluation; the audit independently records cleanup callback failure.

Finalization runs after Inspect exits. It independently discovers owned allocations, records disposal failure before emergency removal, and verifies absence. Successful recovery does not turn a failed disposal into a passing audit. Final success must be durably recorded. Cancellation waits for bounded tracked finalization and then propagates; secondary persistence failures do not replace a primary exception. Runtime cleanup and report finalization each have a 120-second bound, in addition to bounded child-process termination.

A hard interruption can leave a pending journal. Recovery requires the same Docker configuration and daemon, but does not require Inspect or the core executable:

```python
from afterstate.inspect import recover

cleanup = await recover("/private/interrupted-run-directory")
print(cleanup.status, cleanup.recovery)
```

Recovery refuses an active run, verifies journal-owned objects, preserves peers, and records recovery separately from the original outcome. Keep the private work directory until recovery is complete.

These are trusted local diagnostics for owned fixtures. They do not authenticate evidence against a malicious root solver, prove removal outside the selected probe scope, or establish compatibility with arbitrary container images and providers.

## Validation

See [installed consumer validation](inspect-validation.md) for reproducible task, disposal and recovery controls, and [local timing measurements](inspect-overhead.md) for matched serial baseline, audit-only and enforced-disposal runs. Required CI installs the built artifacts into separate Python 3.11 and 3.12 environments without a source checkout. It retains normalized results and source revision only; operational logs remain private.

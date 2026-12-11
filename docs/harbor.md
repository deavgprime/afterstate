# Harbor disposal admission

`afterstate.harbor.evaluate_async` runs copied Harbor trial configurations serially. Each trial receives a fresh owned Docker container. Trial B cannot start until trial A has returned, its operations have completed, and independent checks confirm absence of its allocations. Failed or uncertain disposal quarantines the run even when emergency cleanup later succeeds.

## Install and run

Build the wheel as described in [Python installation](python.md). Install it into a Python 3.12 environment with its pinned optional dependency:

```sh
python -m pip install './dist/python/haawklabs_afterstate-0.1.0.dev0-py3-none-any.whl[harbor]'
```

The adapter supports Harbor 0.28.0 on Linux with a local Docker daemon. Pull the selected digest-pinned image before running. It does not require the Afterstate executable or a guest probe binary.

### Runnable offline example

Copy [the Harbor example directory](../examples/harbor/local_trials.py) and its `task` subdirectory into another project. The task aggregates product quantities from a small CSV file. Harbor's built-in oracle agent runs the supplied reference solution, and its verifier checks the computed result. This exercises actual agent execution, file transfers and verification without model credentials; it does not measure a model's ability to solve the task.

From a repository checkout after building the wheel:

```sh
consumer_dir=$(mktemp -d)
python3.12 -m venv "$consumer_dir/venv"
"$consumer_dir/venv/bin/python" -m pip install './dist/python/haawklabs_afterstate-0.1.0.dev0-py3-none-any.whl[harbor]'
cp -R examples/harbor "$consumer_dir/harbor"
export DOCKER_HOST=unix:///var/run/docker.sock
docker pull python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7
"$consumer_dir/venv/bin/python" -I "$consumer_dir/harbor/local_trials.py" \
  --work-dir "$consumer_dir/run"
```

Unset `DOCKER_CONTEXT` and Docker TLS overrides. The example runs two serial trials in fresh owned containers. Expected output includes `correct: 2`, `complete: true`, closed admission and two verified disposals, followed by fixed-label Prometheus metrics. Exit zero requires both correct task results and completed disposal admission. These remain separate decisions: a task can be wrong even when cleanup passes.

Keep framework logs and the work directory private. For real-time observation, use `afterstate.live.watch(work_dir)` from a separate process after the journal exists; see [live state and recovery](live-admission.md). A snapshot is not permission to schedule work.

If interrupted, use the same Docker configuration to verify or recover the run:

```sh
"$consumer_dir/venv/bin/python" -m afterstate.recovery verify "$consumer_dir/run"
"$consumer_dir/venv/bin/python" -m afterstate.recovery recover "$consumer_dir/run"
```

Recovery refuses an active run, preserves original task outcomes and never reopens admission. Keep the directory until recovery finishes; use a new directory for the next evaluation. The separate [installed admission controls](../tests/quality/harbor_admission_acceptance.py) deliberately retain allocations or interrupt operations to verify that subsequent trials are held. Fault injection belongs in those owned test fixtures, not application hooks.

### Configure your own trials

```python
from pathlib import Path
from afterstate.harbor import evaluate_async
from harbor.models.trial.config import TrialConfig

configs = [TrialConfig.model_validate_json(Path("trial.json").read_text())]
result = await evaluate_async(
    configs,
    image=image_digest,
    work_dir=Path("new-private-run"),
)
original_trials = result.trials
admission = result.admission
```

Use a new work directory for each run. `image_digest` must match the task's immutable Docker image reference. Original TrialResult objects, rewards, exceptions and framework logs remain private task data. `result.complete` means the supported lifecycle completed and the admission gate closed. It does not mean the task succeeded, rewards are correct, or guest state passed an OS audit. Cancellation and raised framework exceptions propagate after bounded cleanup.

An optional asynchronous `configure_trial(trial)` callback can attach trusted hooks before execution. Agent imports and hooks execute trusted host Python code. The wrapper does not isolate them from the host.

## Supported subset

| Surface | Supported behavior |
| --- | --- |
| Task source | Local task directories, one to 1,000 copied TrialConfig objects |
| Execution | Serial trials, local digest-pinned Docker image, offline network |
| Resources | One CPU, 256 MiB memory, 128 process limit |
| Verifier | Shared task environment, including supported multi-step tasks |
| Commands | Separate bounded stdout/stderr, exit status, working directory, user and environment settings |
| Transfers | Regular files and directories; bounded archive handling; include, exclude and protect filters |
| Lifecycle | Owned allocation, verified disposal, replacement, durable quarantine |
| Operations | Normalized live snapshots, fixed-label metrics, targeted verification and recovery |

Unsupported options fail before allocation: remote task sources, image builds, resume or trajectory loading, separate verifier containers, sidecars, mounts, SSH, streaming, GPUs, custom provider classes, skill or MCP injection, and early stopping by reward. The preflight also rejects implicit task trajectory files. This is a pinned compatibility subset, not support for every Harbor configuration or framework version.

Transfers reject links and special files. Archive and expanded-content limits are 16 MiB with at most 4,096 entries. Filtered downloads bound the entire source before applying filters, so a large excluded subtree can still exceed the limit. File downloads require an exact destination file path. Transfer failures retain ordinary task error semantics; uncertain execution and lifecycle failures hold admission.

## Evidence and recovery

The ownership journal records intended trial identities before allocation. A lost create response remains unknown even if a later inventory is empty. Recovery cannot prove that an unresolved remote operation will never complete, so that run is never reused. Journal write failure also prevents successful completion.

Use the same [live state and recovery APIs](live-admission.md) as Inspect. Recovery validates ownership and the original daemon, refuses a live controller, and never deletes unrelated allocations. It does not rewrite task rewards or reopen a quarantined gate. Start a new run after recovery.

The installed acceptance harness exercises real local Harbor trials and Docker without model APIs. Its controls cover clean replacement, surviving allocations, uncertain inventory, positive rewards with step errors, hook exceptions, cancellation during startup/execution/cleanup, mismatched result identity, lost allocation responses, unrelated peer preservation, repeated recovery, and execution/transfer behavior. Separate deterministic tests cover lost responses, persistence errors and unsafe archive entries. These tests establish the stated subset; they do not establish compatibility with cloud providers, arbitrary lab infrastructure, or same-container warm reuse.

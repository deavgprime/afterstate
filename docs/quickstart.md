# Quickstart

Start with the path that matches your project. You can inspect a report without Docker, or run a small framework task in new local containers. The framework examples use deterministic computation without model or cloud credentials.

## Read a lifecycle report

From a repository checkout with Go 1.27 or later:

```sh
make build
dist/afterstate evaluate --input examples/evidence/reset-clean.json
```

This evaluates committed synthetic evidence. It exercises the evaluator and output format, not a live environment or an independent verification of the supplied evidence.

| Exit | Meaning |
| --- | --- |
| 0 | All required predicates were observed and satisfied |
| 1 | A completed audit found a contract violation |
| 2 | Invalid input, execution error or incomplete cleanup |
| 3 | Required observation coverage is incomplete |

A pass applies to the declared contract. It is not an admission permit or a certificate of tenant isolation. See [how it works](design.md).

## Run an Inspect task

Follow [Inspect installation and the runnable example](inspect.md#install-and-run). Build the core and wheel from the same revision and install the wheel with its pinned Inspect extra. The example doubles two integers and scores the answers using Inspect's mock model.

Use the example's `--enforce-disposal` option for the serial admission workflow. It creates a fresh container for every sample and holds the next sample until the prior owned allocations are independently confirmed absent. A clean run has a usable audit and closed admission. Original Inspect logs and scores remain separate private task data.

The ordinary audit-only mode also creates fresh sample containers, but does not add the serial disposal gate. It is not the non-enforcing disposal observer control.

## Run Harbor trials

Follow [the runnable Harbor example](harbor.md#runnable-offline-example). Install the local wheel with its pinned Harbor extra into Python 3.12. The example's oracle agent aggregates quantities from a CSV file, and the verifier checks the output. This tests integration behavior, not model capability.

Each trial receives a fresh container. A clean two-trial example reports two correct task results and closed admission with two verified disposals. A lifecycle completion flag alone does not establish task correctness.

## Prepare the local runtime

Both framework examples require the documented Linux Docker setup, the pinned dependency versions and an already available digest-pinned image. Use the explicit local daemon configuration in the framework guide. Unset Docker context and TLS overrides. Keep a new private work directory for each run, outside the repository.

These instructions build and install local artifacts. They do not assume an available package-index release. The Python wheel does not contain the Go executable. Harbor disposal admission does not need that executable; Inspect's solver-boundary audit does.

## Observe and recover

After the admission journal exists, a separate process can read committed state:

```python
from afterstate.live import prometheus, snapshot

current = snapshot(work_dir)
metrics_text = prometheus(current)
```

`work_dir` is the private directory selected for the evaluation. Rendering metrics starts no HTTP listener. A snapshot never grants permission to schedule a task.

After an interruption, use the same installed Python environment and Docker configuration:

```sh
python -m afterstate.recovery verify "$run_dir"
python -m afterstate.recovery recover "$run_dir"
python -m afterstate.recovery verify "$run_dir"
```

Set `run_dir` to that evaluation's existing private work directory. Verification removes nothing; recovery acts only on validated owned allocations. Both refuse an active controller. Recovery preserves the original outcome and does not reopen admission. Use a new directory for a subsequent evaluation.

Read [adoption safety](adoption-safety.md) before using your own tasks, and [troubleshooting](troubleshooting.md) if the run cannot qualify.

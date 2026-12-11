# Installed Inspect consumer validation

The consumer acceptance harness exercises the installed `afterstate.inspect` interface with Inspect 0.3.297 and new owned containers on a local Linux Docker engine. It checks ordinary task results separately from audit eligibility. It uses the mock model and makes no model or cloud API calls.

This is repository acceptance evidence, not evidence of external adoption or compatibility with arbitrary images, frameworks or Docker configurations. The ordinary example remains [examples/inspect/local_task.py](../examples/inspect/local_task.py). The test harness has failure controls that do not belong in consumer applications.

## Run from an external project

Build and install a wheel containing the supported Inspect interface, following [the installation instructions](inspect.md). Use a fresh virtual environment with the pinned Inspect extra. Create a second fresh base environment and install the same wheel with `pip install --no-index --no-deps /absolute/artifacts/haawklabs_afterstate-0.1.0.dev0-py3-none-any.whl`. Do not install Inspect in that base environment. Copy these two files into a directory outside the source checkout:

- [inspect_acceptance.py](../tests/quality/inspect_acceptance.py)
- [docker_fault.py](../tests/fixtures/inspect-consumer/docker_fault.py)

Run the copied harness with isolated Python. Supply absolute paths for the installed environment, core executable, real Docker executable, copied fixture, fresh work directory and output artifact:

```sh
export DOCKER_HOST=unix:///var/run/docker.sock
/absolute/consumer-venv/bin/python -I /external/project/inspect_acceptance.py \
  --binary /absolute/artifacts/afterstate \
  --docker /usr/bin/docker \
  --base-python /absolute/base-venv/bin/python \
  --docker-fixture /external/project/docker_fault.py \
  --work-dir /external/project/new-private-run \
  --output /external/project/consumer-result.json \
  --forbid-root /absolute/source-checkout
```

The pinned Python image used by the ordinary example is the default. Pull it before running, or supply another already available compatible digest with `--image`. Docker contexts and TLS overrides must be unset. The real Docker executable must be selected before the harness adds its test transport to `PATH`.

`--suite core`, `--suite faults`, and `--suite recovery` run focused subsets. The default is `all`. Each invocation requires a new work directory. `--forbid-root` can be repeated for additional checkouts. The harness rejects execution from a forbidden checkout, editable installs, package modules outside the installed distribution's file manifest, and non-isolated Python. It verifies installed RECORD SHA256 hashes and wheel provenance, then checks both again after execution. The normalized artifact records the installed wheel and core executable SHA256 values.

The work directory is private. It contains raw Inspect logs, journals, generated Docker files, child output and transport records. Keep these files private. The JSON output contains fixed scenario names, versions, counters and outcomes. It excludes resource identities, local paths, commands, raw exceptions and task logs. After preflight, a failed invocation records only completed scenarios and a fixed failed-scenario name; a partial result is not a passing suite.

## Coverage and provenance

| Control | Mechanism | Required behavior |
| --- | --- | --- |
| Ordinary resume | Real Docker | Passing audit, score 7 and unchanged output, metadata and callbacks |
| Retained state | Real Docker | Exit 1 report without suppressing the ordinary score |
| Denied observation | Real Docker permissions | Exit 3 report without suppressing the ordinary score |
| Setup, solver, scorer and cleanup failures | Consumer callbacks | Original errors remain visible; no eligible result |
| Sample setup failure | Inspect's public Sample.setup | No successful audit admission; owned cleanup completes |
| Early completion | Public TaskState.completed | Skipped solver cannot qualify, even when scored |
| Limit | Public LimitExceededError signal | Recorded sample limit prevents eligibility while scoring remains separate |
| Unavailable executable | Removal of a private executable copy | Ordinary computation remains scored; no valid audit report |
| Repeated cancellation | Caller cancellation during solver and cleanup | Cancellation propagates after owned finalization; no durable success |
| Concurrent repeated evaluation | Same ordinary Task, two samples, two calls | Distinct container and sample identities, preserved task objects and scores |
| Default failure policy | Public Inspect baseline comparison | Default callback and scoring behavior matches ordinary Inspect evaluation |
| Framework disposal failure | External Docker transport injection | Actual owned survivor is detected; failure is durable before emergency removal |
| Independent discovery failure | External Docker transport injection | Unknown discovery cannot qualify; later recovery removes the owned survivor |
| Emergency removal failure | External Docker transport injection | Failed removal cannot qualify; later recovery preserves the failed audit outcome |
| Abandoned evaluation | Hard interruption of an owned child process | Active recovery is refused; abandoned recovery works in an isolated base environment without Inspect or the core executable, is repeatable and creates no audit result |

Error controls explicitly set `fail_on_error=False` so their completed logs can be checked. A separate single-sample baseline comparison checks the default Inspect failure policy. It requires the same error task status, callbacks, output and metadata, without depending on when other queued samples begin during cancellation.

The external Docker fixture forwards ordinary commands to the real executable. For one exact owned run it can reject Inspect's bare `docker compose down`, the independently addressed owner-discovery query, or deletion of the exact bound container ID. It does not expose a production fault-injection option or import private package code. It verifies that the framework-disposal fault leaves a real container. For emergency removal it reads the private journal to verify that disposal failure was recorded before deletion. These are injected transport failures, not claims that Docker spontaneously failed.

A concurrent peer container holds a marker throughout the suite. Recovery must preserve both the peer and its marker. The harness verifies owned absence before marking each case passed, then removes its own peer. Its final cleanup is restricted to the fixture's captured identities and new private run journals. Successful emergency cleanup does not retroactively make a failed test pass. Inspection errors require a successful daemon listing before absence can be established. Final cleanup checks captured containers, owner allocations and its peer again after removal. Bounded controls inject command responses to verify that inspection errors, listing errors and containers surviving a successful removal response fail the harness. These oracle controls are labelled separately from actual Docker evidence.

All package calls use public entry points. Tests read their own journals as private verification evidence for durable state and preservation of the original outcome; they never import package internals or source-checkout helpers. The hard-interruption child also uses isolated Python and the installed public interface. After killing it and deleting its private core executable, recovery runs twice in fresh base-only subprocesses. Each verifies installed RECORD hashes and matching wheel provenance, asserts Inspect is unavailable, and checks that no Inspect modules were imported.

Wheel and source-distribution builds, supported Python and architecture matrices, exact revision provenance, base-client protocol checks, independent documentation-following runs and overhead measurements are separate validation gates. A successful invocation of this harness does not establish those results.

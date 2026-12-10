# External platform validation

The platform suite creates actual framework-managed Docker environments and transfers the compiled Afterstate guest through the framework's file APIs. It reads real observations through the command API, disposes the environments through the lifecycle API, and evaluates the collected evidence with the Afterstate CLI. Container identities and raw observations stay in a private work directory. Public reports contain normalized findings only.

## Inspect AI

The tested integration uses Inspect AI 0.3.297 and its `DockerSandboxEnvironment` lifecycle, execution and file-transfer methods on Linux amd64. Install its dependencies in a separate Python 3.12 environment:

```sh
python3 -m venv /tmp/afterstate-inspect-venv
/tmp/afterstate-inspect-venv/bin/pip install -r tests/integration/platforms/requirements-inspect.txt
make build
/tmp/afterstate-inspect-venv/bin/python tests/integration/platforms/inspect_runner.py \
  --binary dist/afterstate --workdir /tmp/afterstate-inspect-evidence
```

## Harbor

The Harbor 0.28.0 integration uses `DockerEnvironment` lifecycle, command, upload and download methods. It executes the same eight controls on Linux amd64:

```sh
python3 -m venv /tmp/afterstate-harbor-venv
/tmp/afterstate-harbor-venv/bin/pip install -r tests/integration/platforms/requirements-harbor.txt
make build
/tmp/afterstate-harbor-venv/bin/python tests/integration/platforms/harbor_runner.py \
  --binary dist/afterstate --workdir /tmp/afterstate-harbor-evidence
```

Harbor's Compose transfer preserves host file ownership. A private executable uploaded with a different owner can be inaccessible to the guest user when DAC override capabilities are removed. The adapter sets the intended guest owner and private permissions after each upload. A mandatory live control assigns a different guest owner, requires an execution permission failure, and then verifies successful execution after normalization. This control runs for every allocated environment, including the recreation destination.

## Controls and evidence

Use a new private work directory outside the checkout. Docker must be available at the explicit local Unix socket. The runner does not use a remote Docker context. Each test creates its own labelled container with networking disabled, bounded resources and no host mounts. It does not use an existing application environment.

| Control | Required result |
| --- | --- |
| No cleanup under reset contract | All 11 markers violate removal |
| Visible-file deletion | Three visible files pass; eight remaining probes fail |
| All-file deletion, broad reset contract | Six files pass; three IPC and two live-process probes fail |
| All-file deletion, file-only contract | All six required file probes pass |
| Retained session | Successive commands preserve all 11 markers under a retention contract |
| Denied cache observation | Both cache probes are inconclusive and the CLI exits 3 |
| New environment | All 11 destination probes pass after separate allocation and source disposal |
| Interrupted command | A running command is cancelled through the framework; the audit exits 2 and disposal is verified |

File cleanup uses ordinary `find` commands through the framework, rather than Afterstate's built-in reset fixture. Denial uses actual directory permissions with DAC override capabilities removed. Cancellation waits for a guest readiness marker, so an already-exited process cannot satisfy the control. Environment generation aliases are derived from discovered container identities.

The runner checks exact per-probe outcomes and exit codes. Cleanup is complete only after the framework stops the environment and independent discovery finds no owned containers. Emergency removal of a leaked container keeps the integration result failed. Only the normalized JSON summary is uploaded by CI. Detailed framework diagnostics and operational receipts remain private.

The same required CI job also runs the [lab challenge controls](lab-challenges.md): cancelled resident work, false-success disposal, peer ownership, and 15 verdict cases derived from actual observations.

This verifies the specified local environment API, including its real container lifecycle. It does not measure model performance, run remote inference, certify every Inspect or Harbor task or test hosted providers. The retained-session control is continuity across commands, not a suspend/resume API claim. Recreation is a new environment, not a process snapshot clone. The separate CRIU suite covers actual resident-process restoration.

## Complete Inspect evaluations

The separate workflow runner executes actual Inspect `Task` evaluations, local solvers and scorers with the pinned framework. It does not call a model. Run it with the same environment and compiled binary:

```sh
python tests/integration/platforms/inspect_workflow.py \
  --binary dist/afterstate --workdir /tmp/afterstate-inspect-workflow
```

The required samples exercise retained state, sequential sample recreation under a six-file contract, file-only reset, an ineffective broad reset, a real command timeout, denied observation, setup failure, cleanup callback failure and an allocation deliberately retained by configuration. Independent discovery detects that retained allocation, removes it and preserves the failed disposal result. A separately owned peer must remain intact.

Each evidence document must match the current sample's trusted private binding. Whole-document substitution is rejected. Pre-score diagnostics keep cleanup pending; final reports require verified disposal. Unusable transition evidence prevents scoring, while a later cleanup failure preserves the original score and marks the infrastructure result unusable.

Inspect can report overall evaluation success while individual samples failed. It can also log a cleanup callback exception as a warning. This runner checks individual samples, scorer invocations and its cleanup ledger, rather than inferring success from the evaluation summary. These controlled fixtures do not establish arbitrary task correctness, full evaluation cancellation or private lab compatibility. See the [phase plan](workflow-plan.md).

The sequential recreation check retains the full probe diagnostic separately. A removed SysV identifier can remain inconclusive because its identity cannot be recovered after disposal. The six-file positive contract does not turn that uncertainty into a broad removal claim.

## Complete Harbor trials

The Harbor workflow runner executes actual two-step trials with a deterministic agent and the standard local verifier:

```sh
python tests/integration/platforms/harbor_workflow.py \
  --binary dist/afterstate --workdir /tmp/afterstate-harbor-workflow
```

Six required controls cover retention, file-only reset, an ineffective broad reset, real agent timeout followed by a second step, an observation-hook error with deliberately ineffective disposal, and a separate repeated trial. The last control rejects a swapped receipt, a complete prior document and a peer document against the active private ledger. Each trial has a distinct environment and independently verified disposal.

Every fixture step receives its deterministic verifier reward of 1.0. This is an intentional constant task reward, not a model performance measurement. The runner separately checks each step's exception and the Afterstate verdict. A timed-out step can have a reward and a successful following step while the interrupted lifecycle remains an error. Intentional retention passes its own contract.

The disposal-fault control replaces the owned environment's stop method with a no-op. Independent discovery detects and removes the survivor, keeps the cleanup failure in the report, and verifies all markers in an independently owned peer. Raw trial logs, identities and evidence remain private. Public output allows only fixed fixture names, step ordinals, expected finite rewards, exception categories and normalized findings.

The fixture disables automatic host mounts and networking, then verifies allocation identity and resource limits. Mounted-mode trials, job retries, model agents and remote providers require separate testing.

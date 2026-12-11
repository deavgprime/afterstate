# Afterstate

Check whether an execution environment satisfies its declared reset or process-clone contract.

Afterstate creates owned test markers, performs a lifecycle operation, and reports what remains. It checks visible and hidden files, shared memory, message queues, an unlinked file descriptor, and a live helper service. A separate process-clone check detects repeated aligned blocks from a resident random generator.

The result depends on the contract. Retaining state during resume is expected. Replaying a deterministic stream can also be expected. Missing evidence, denied access and failed probes never count as successful removal.

<p align="center">
  <img src="docs/media/walkthrough.svg" alt="Afterstate: task results remain separate from audits and disposal admission; failed or unknown disposal holds the next task; owned recovery preserves the original outcome" width="100%">
  <br>
  <sub>A 106-second illustrative animation, not a test recording. <a href="docs/walkthrough.md">Text walkthrough</a> · <a href="docs/media/walkthrough-static.svg">Static overview</a> · <a href="docs/media/src/README.md">Sources</a>.</sub>
</p>

## Quick start

Build with Go 1.27 or later:

```sh
go build -trimpath -o dist/afterstate ./cmd/afterstate
```

Evaluate the committed synthetic example without Docker:

```sh
dist/afterstate evaluate --input examples/evidence/reset-clean.json
```

Run a deliberately ineffective reset in a new, tool-owned Docker container:

```sh
dist/afterstate docker --disposable \
  --workdir /tmp/afterstate-run-001 \
  --mode noop --contract profiles/reset-all.json
```

This control should exit **1** and report 11 surviving markers. The fixture removes its containers after observation. Use a new private work directory for each run. The built-in runner always selects the explicit local Unix socket; it does not inherit a remote Docker context.

Try the matching resume contract:

```sh
dist/afterstate docker --disposable \
  --workdir /tmp/afterstate-run-002 \
  --mode resume --contract profiles/resume-all.json
```

## What the results mean

| Exit | Meaning |
| --- | --- |
| 0 | All required predicates were observed and satisfied |
| 1 | A completed audit found a contract violation |
| 2 | Invalid input, execution error or incomplete cleanup |
| 3 | Required observation coverage is incomplete |

Execution errors take precedence over incomplete coverage, then violations. Every finding remains in the report. A changed original object still fails object removal. A replaced or unidentifiable object is inconclusive.

JSON is the authoritative format. `--format junit` and `--format sarif` provide CI outputs. Required-but-unavailable JUnit coverage also produces an execution-error testcase. SARIF findings do not invent source-code locations.

## Integration

- Go: the `audit` package validates and evaluates supplied evidence without environment access.
- Python: [installable lifecycle client](docs/python.md) and [owned Inspect evaluations](docs/inspect.md), [serial Harbor trials](docs/harbor.md), and [live admission and recovery](docs/live-admission.md). Clone and application examples remain [separate compatibility fixtures](examples/python/client.py).
- Shell: [example preserving exit codes](examples/shell/evaluate.sh).
- Other runtimes: [executable adapter protocol](docs/adapter-protocol.md).
- Consumers: [JSON Schema](schemas/afterstate-v1.schema.json).
- Application records: [separate evidence contract and CLI](docs/application-state.md).

Stateful orchestration and probes currently require Linux amd64 or arm64. Offline evaluation and report conversion target Linux, macOS and Windows. A compiled target is not a native test result. See the [compatibility matrix](docs/compatibility.md) and [external platform validation](docs/platform-validation.md).

## Limits

Afterstate is a diagnostic tool, not a cleanup service, tenant-isolation certificate, entropy estimator or remote-attestation system. It checks owned fixtures in a specified scope. A destination-state pass does not prove disposal of every source backing object. Different random samples do not prove independent streams. Guest randomness does not establish how a separate inference service samples model responses.

Executable adapters are trusted code. Cloud-provider and framework integrations are unverified until their lifecycle operations are actually tested. Existing Docker conformance tests, Firecracker checks and checkpoint-randomness research are relevant prior art. The contribution here is a reusable, explicit contract and additional probe coverage, not a claim that the failure mechanisms are new.

See the [delivery plan](docs/delivery-plan.md) for issue scope and review order.

The [lab challenge matrix](docs/lab-challenges.md) maps reported lifecycle problems to required reproductions, expected verdicts and remaining limits.

## Documentation

- [Start here](docs/README.md): choose the integration and evidence relevant to your project.
- [Quickstart](docs/quickstart.md): evaluate a report or run the local Inspect and Harbor examples.
- [How it works](docs/design.md): task results, lifecycle audits and disposal admission.
- [Adopting safely](docs/adoption-safety.md): trust, permissions, privacy and failure behavior.
- [Recover after an interruption](docs/crash-recovery.md) and [troubleshooting](docs/troubleshooting.md).
- [Reference map](docs/reference.md), [compatibility](docs/compatibility.md), and [safety and privacy](docs/security.md).

## Development

```sh
make test
make integration
make quality
```

See [development and verification](docs/development.md), [safety and privacy](docs/security.md), [scenario coverage](docs/scenarios.md), and the [reviewed implementation plan](docs/implementation-plan.md).

Licensed under Apache-2.0.

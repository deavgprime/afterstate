# Afterstate

Check declared environment lifecycle requirements and verify disposal between supported agent tasks.

Afterstate provides a Go evaluator and owned probes for reset, resume and process-clone contracts. Its Python integrations preserve original task results while adding separate lifecycle evidence. Harbor trials and explicitly enabled serial Inspect admission hold subsequent work when disposal fails or cannot be verified. Recovery can remove validated owned resources without changing the original outcome.

**Status: initial development.** Install from source using the [quickstart](docs/quickstart.md). The Python package is marked alpha; these instructions build local artifacts and do not assume a published package or stable release. Framework support is limited to the [documented versions and local Docker configurations](docs/compatibility.md).

Start with [how it works](docs/design.md), [a runnable Inspect task](docs/inspect.md#install-and-run), or [offline Harbor trials](docs/harbor.md#runnable-offline-example). Review [adoption safety](docs/adoption-safety.md) before integrating your own workloads.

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

## Security and verification

[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/haawklabs/afterstate/badge)](https://scorecard.dev/viewer/?uri=github.com/haawklabs/afterstate)

The default Docker runner operates only on containers and volumes it creates, and Afterstate sends no telemetry ([safety and privacy](docs/security.md)). Release binaries carry build provenance attestations that can be checked with `gh attestation verify` ([RELEASING.md](https://github.com/haawklabs/afterstate/blob/main/RELEASING.md)). Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## Limits

Afterstate checks declared evidence and manages disposal only within its supported owned lifecycle. It is not a general cleanup service, tenant-isolation certificate, entropy estimator or remote-attestation system. Probe results cover owned fixtures in a specified scope. A destination-state pass does not prove disposal of every source backing object. Different random samples do not prove independent streams. Guest randomness does not establish how a separate inference service samples model responses.

Executable adapters are trusted code. Framework compatibility is limited to the tested configurations listed above; cloud-provider integrations remain unverified. Existing Docker conformance tests, Firecracker checks and checkpoint-randomness research are relevant prior art. The contribution here is a reusable, explicit contract and additional probe coverage, not a claim that the failure mechanisms are new.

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

# Afterstate documentation

Afterstate checks declared lifecycle requirements. Its Harbor wrapper and explicitly enabled serial Inspect disposal admission hold the next task until the previous task's owned environment has been disposed of and independently checked. Inspect defaults to audit-only operation. Task results, audit results and admission decisions remain separate.

[Watch the illustrative walkthrough](walkthrough.md), or use its [static overview](media/walkthrough-static.svg) and text alternative.

## Start here

1. [Quickstart](quickstart.md): choose a local example and understand its result.
2. [How it works](design.md): follow a task through execution, disposal and replacement.
3. [Adopting Afterstate safely](adoption-safety.md): review trust, permissions, data handling and failure behavior.
4. [Recover after an interruption](crash-recovery.md): preserve outcomes while removing owned resources.
5. [Troubleshooting](troubleshooting.md): resolve an unavailable observation or quarantined run.

## Integrate with your project

| Your project | Entry point | What it provides |
| --- | --- | --- |
| Inspect evaluation | [Inspect guide](inspect.md) | Original task logs, separate solver-boundary audit, optional serial disposal admission |
| Harbor evaluation | [Harbor guide](harbor.md) | Original trial results and serial disposal admission |
| Python evidence producer | [Python client](python.md) | Validated reports from a separately installed core executable |
| Go evidence producer | [Reference map](reference.md) | Offline contract evaluation and a separate scoped boundary API |
| Provider integration | [Adapter protocol](adapter-protocol.md) | Explicit ownership, lifecycle completion and reconciliation obligations |
| Operations tooling | [Live state and recovery](live-admission.md) | Read-only snapshots, fixed-label metrics, targeted verification and recovery |

Check the [compatibility matrix](compatibility.md) before integrating. The installed framework adapters cover pinned versions with owned local Docker environments. A schema-compatible caller is not automatically a tested integration.

## Understand the evidence

- [Local adoption pilot](adoption-pilot.md) reports matched task correctness, measured overhead and interruption recovery for the installed integrations.

- [Scenario coverage](scenarios.md) and [lab challenges](lab-challenges.md) explain what each control is meant to establish.
- [Installed Inspect validation](inspect-validation.md) and [platform validation](platform-validation.md) describe actual framework tests and their limitations.
- [Inspect timing methodology](inspect-overhead.md) separates baseline, audit-only and enforced disposal measurements.
- [Application-state evidence](application-state.md) describes a separate contract, including the SQLite reference collector.
- [Safety and privacy](security.md) covers probe-level restrictions and the separate CRIU fixture.
- [Development](development.md) documents repository checks. [Reference map](reference.md) locates schemas, source APIs and result semantics.

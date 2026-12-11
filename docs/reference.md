# Reference map

This page locates the authoritative contracts and interfaces. Start with the [quickstart](quickstart.md) for a runnable example or [design](design.md) for the lifecycle.

## Interfaces

| Interface | Source or contract | Usage and limits |
| --- | --- | --- |
| Go final audit | [audit package](../audit) | Supplied lifecycle evidence; final cleanup and coverage remain part of usability |
| Go boundary evaluation | [boundary implementation](../audit/boundary.go) | Expected transition binding; see [live admission](live-admission.md) |
| Offline CLI | [command implementation](../cmd/afterstate) | JSON authoritative; JUnit and SARIF presentation formats |
| Python core client | [public exports](../python/src/afterstate/__init__.py) | [Installation, reports and process limits](python.md) |
| Inspect wrapper | [public API](../python/src/afterstate/inspect.py) | [Supported tasks, return values and cleanup](inspect.md) |
| Harbor wrapper | [public API](../python/src/afterstate/harbor.py) | [Supported trials, transfers and admission](harbor.md) |
| Live snapshots and metrics | [live module](../python/src/afterstate/live.py) | [Polling and metric semantics](live-admission.md#live-state-and-metrics) |
| Verification and recovery | [recovery module](../python/src/afterstate/recovery.py) | [Ownership, guidance and recovery limits](live-admission.md#owned-recovery) |
| Recovery measurements | [measurement module](../python/src/afterstate/measurement.py) | Opt-in fixed-size operation count/sum statistics |
| Provider subprocess protocol | [adapter protocol](adapter-protocol.md) | Trusted adapters, completion, ownership and reconciliation |

The internal gate is not a public scheduler protocol. Its private implementation is not an integration API, and snapshots do not carry reusable permits.

## Contracts and results

- [Versioned schema](../schemas/afterstate-v1.schema.json) defines the machine-readable evidence and report structures.
- [Profiles](../profiles) contain explicit lifecycle expectations; [synthetic evidence](../examples/evidence) illustrates evaluator inputs.
- [Application-state contract](application-state.md) is separate from OS lifecycle evidence.
- [README result table](../README.md#what-the-results-mean) defines core audit exits. Execution error takes precedence over incomplete coverage, then contract violation; individual findings remain available.
- [Live admission](live-admission.md) defines separate verified, failed and unknown disposal outcomes and committed phase/reason values.

Do not apply the core CLI's audit exit table to every command or Python return type. Recovery verification reports its own `decision`; the framework wrappers expose task results and lifecycle summaries separately.

## Compatibility and evidence

Use the [compatibility matrix](compatibility.md) for tested platforms and dependency versions. [Installed consumer validation](inspect-validation.md), [Harbor validation](harbor.md#evidence-and-recovery), [scenario coverage](scenarios.md) and [platform validation](platform-validation.md) explain what the tests exercise.

A successful schema parse, cross-build or synthetic example is not evidence of live provider compatibility. A model-independent interface does not establish adoption by every lab or agent framework.

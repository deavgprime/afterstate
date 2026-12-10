# Live lifecycle admission

Afterstate's final audit reports require cleanup. An intermediate lifecycle check uses a separate `audit.BoundaryEvidence` and `audit.EvaluateBoundary` API. It has no cleanup receipt and cannot establish final audit usability.

The coordinator supplies a `BoundaryExpectation` from its current transition, independently of the incoming evidence. It binds session, transition attempt, normalized contract digest, source generation and destination generation. A self-consistent report from another transition is rejected. Supplied evidence is not authenticated by this API.

Boundary policies require a nonempty set of removal requirements and either reset or recreation. Retention and observation-only rules cannot authorize another independent task. Every declared requirement must pass. Confirmed surviving state produces `failed`; missing, inaccessible, unsupported or erroneous observations produce `unknown`. Both hold admission. An invalid document returns an error and must also hold admission.

A `verified` decision applies only to the declared probes at the observed boundary. It is neither an allocation permit nor proof of universal isolation. The coordinator must separately establish ownership, quiescence, freshness and exclusive handoff. Final task outcomes and disposal remain separate.

## Planned delivery

The following capabilities are not yet implemented:

1. Durable local admission control with single-use reservations, terminal quarantine and cleanup-only crash recovery.
2. Enforcement before Inspect sample files and setup commands are staged.
3. Versioned local events, bounded-label metrics and targeted recovery guidance.
4. Installed consumer acceptance tests and a separately validated Harbor adapter.

Initial enforcement will support verified disposal and replacement. Same-container warm reuse remains unsupported until the provider can establish quiescence and fence stale operations. Deleting files does not stop detached processes from writing new state after a check.

The existing supported Inspect API continues to audit each sample's solver boundary and require final disposal. It does not acquire the planned live-admission behavior automatically. Existing Harbor fixtures are integration tests, not a supported installed admission adapter.

# Live lifecycle admission

Afterstate's final audit reports require cleanup. An intermediate lifecycle check uses a separate `audit.BoundaryEvidence` and `audit.EvaluateBoundary` API. It has no cleanup receipt and cannot establish final audit usability.

The coordinator supplies a `BoundaryExpectation` from its current transition, independently of the incoming evidence. It binds session, transition attempt, normalized contract digest, source generation and destination generation. A self-consistent report from another transition is rejected. Supplied evidence is not authenticated by this API.

Boundary policies require a nonempty set of removal requirements and either reset or recreation. Retention and observation-only rules cannot authorize another independent task. Every declared requirement must pass. Confirmed surviving state produces `failed`; missing, inaccessible, unsupported or erroneous observations produce `unknown`. Both hold admission. An invalid document returns an error and must also hold admission.

A `verified` decision applies only to the declared probes at the observed boundary. It is neither an allocation permit nor proof of universal isolation. The coordinator must separately establish ownership, quiescence, freshness and exclusive handoff. Final task outcomes and disposal remain separate.

## Planned delivery

The following capabilities are not yet implemented:

1. Versioned local events, bounded-label metrics and targeted recovery guidance.
2. Installed consumer acceptance tests and a separately validated Harbor adapter.

Initial enforcement will support verified disposal and replacement. Same-container warm reuse remains unsupported until the provider can establish quiescence and fence stale operations. Deleting files does not stop detached processes from writing new state after a check.

The supported Inspect API continues to audit each sample's solver boundary and require final disposal. Set `enforce_disposal=True` and `max_samples=1` on `afterstate.inspect.evaluate_async` to additionally require independent disposal verification before the next sample is staged. This mode supports Inspect 0.3.297 with owned local Docker containers. It rejects concurrency greater than one.

The admission policy is fixed: verify absence of the prior exact container and all allocations with its owner and sample labels on the original daemon. This policy is separate from the caller's solver-boundary probe contract. A failed or unknown disposal quarantines the run, even if later emergency cleanup succeeds. `result.admission` reports this separate decision; it does not replace original scores or `result.usable`.

Execution and file methods check the current lease. Interactive shell and editor connection commands are not provided. Streaming execution is outside the supported compatibility surface; pinned Inspect proxy helpers can still route remote calls through the fenced execution method. Connection metadata contains an immutable container ID, not a reusable name. Privileged host access outside the cooperating adapter is outside the enforcement scope. Ordinary command exit codes and completed file errors retain their task semantics; uncertain provider execution holds subsequent work. Existing Harbor fixtures are integration tests, not a supported installed admission adapter.

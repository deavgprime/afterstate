# Live lifecycle admission

Afterstate's final audit reports require cleanup. An intermediate lifecycle check uses a separate `audit.BoundaryEvidence` and `audit.EvaluateBoundary` API. It has no cleanup receipt and cannot establish final audit usability.

The coordinator supplies a `BoundaryExpectation` from its current transition, independently of the incoming evidence. It binds session, transition attempt, normalized contract digest, source generation and destination generation. A self-consistent report from another transition is rejected. Supplied evidence is not authenticated by this API.

Boundary policies require a nonempty set of removal requirements and either reset or recreation. Retention and observation-only rules cannot authorize another independent task. Every declared requirement must pass. Confirmed surviving state produces `failed`; missing, inaccessible, unsupported or erroneous observations produce `unknown`. Both hold admission. An invalid document returns an error and must also hold admission.

A `verified` decision applies only to the declared probes at the observed boundary. It is neither an allocation permit nor proof of universal isolation. The coordinator must separately establish ownership, quiescence, freshness and exclusive handoff. Final task outcomes and disposal remain separate.

## Supported admission

The installed Inspect and Harbor adapters support verified disposal and replacement. Same-container warm reuse remains unsupported: checking files cannot establish quiescence or prevent detached processes from writing new state after a check.

The supported Inspect API continues to audit each sample's solver boundary and require final disposal. Set `enforce_disposal=True` and `max_samples=1` on `afterstate.inspect.evaluate_async` to additionally require independent disposal verification before the next sample is staged. This mode supports Inspect 0.3.297 with owned local Docker containers. It rejects concurrency greater than one.

The admission policy is fixed: verify absence of the prior exact container and all allocations with its owner and sample labels on the original daemon. This policy is separate from the caller's solver-boundary probe contract. A failed or unknown disposal quarantines the run, even if later emergency cleanup succeeds. `result.admission` reports this separate decision; it does not replace original scores or `result.usable`.

Execution and file methods check the current lease. Interactive shell and editor connection commands are not provided. Streaming execution is outside the supported compatibility surface; pinned Inspect proxy helpers can still route remote calls through the fenced execution method. Connection metadata contains an immutable container ID, not a reusable name. Privileged host access outside the cooperating adapter is outside the enforcement scope. Ordinary command exit codes and completed file errors retain their task semantics; uncertain provider execution holds subsequent work. The [Harbor adapter](harbor.md) supports serial local offline trials under the same disposal policy.

## Live state and metrics

`afterstate.live.snapshot(work_dir)` reads a sanitized committed snapshot without acquiring the controller's lifetime lock. `afterstate.live.watch(work_dir, after=0)` yields updated snapshots with a `skipped` count when transitions occurred between reads. This is bounded state polling, not a lossless event log. Slow or disconnected readers cannot change decisions or delay cleanup.

Snapshots distinguish verified disposal, confirmed surviving allocations and unknown observations. Disposal outcome counters are committed by the controller rather than inferred by the reader. `afterstate.live.prometheus(snapshot)` produces text exposition with fixed phase, outcome and transition-reason labels. It starts no network listener and includes no sample IDs, environment IDs, paths or task content. Counters describe one run and reset for a new run.

New journals also count each committed state transition by its fixed reason. Initial state is sequence zero and does not count as a transition. Repeated reads and no-op holds do not increment these counters. Older journals without this history omit the transition series instead of reporting invented zeros.

`ReaderMetrics(after=...)` counts transitions skipped by one watcher. Use the same starting sequence for the watcher and reader. It rejects duplicate, regressed or inconsistent records and retains only two bounded counters. Its metric is reader-local, not a global event-loss total. A new reader starts a new counter, and no resource identifiers appear as labels.

```python
from afterstate.live import ReaderMetrics, watch

reader = ReaderMetrics(after=0)
async for event in watch(work_dir, after=0):
    reader.update(event)
    gap_metrics_text = reader.prometheus()
```

The final verified idle slot is retired as `closed`. A quarantined run stays quarantined after emergency cleanup. Live state never authorizes work, establishes final audit eligibility, or replaces the original framework result.

## Owned recovery

`afterstate.recovery.guidance(work_dir)` returns the failed requirement, a fixed reason and private argument vectors for verification and recovery. Pass these vectors directly to a process API; do not interpolate them into a shell command. Guidance itself is advisory and does not authorize changes.

`python -m afterstate.recovery verify WORK_DIR` independently checks that the run's owned allocations are absent without removing anything or rewriting results. `python -m afterstate.recovery recover WORK_DIR` uses the existing ownership-validated recovery path. Both refuse an active controller and validate the original Docker endpoint and ownership. Neither needs Inspect or the Afterstate binary installed.

`afterstate.measurement.RecoveryMetrics` optionally measures the complete public recovery and verification calls, including journal validation. It returns the original results and re-raises original exceptions. After either outcome, `last` contains a frozen record with only the operation, fixed outcome and elapsed seconds. A failed verification, unknown observation, incomplete recovery, raised error and cancellation remain distinct. Legacy calls do not collect timing automatically.

```python
from afterstate.measurement import RecoveryMetrics

measurement = RecoveryMetrics()
try:
    result = await measurement.recover(work_dir)
finally:
    metrics_text = measurement.prometheus()
```

The holder retains fixed-size count/sum statistics for its lifetime and rejects concurrent use. Rendering starts no listener and performs no cleanup. Timing uses a monotonic clock; invalid timing or exhausted numeric bounds omit that sample and increment a bounded availability counter, without replacing the operation's result or exception. The summary provides counts and sums, not percentiles. Cancellation timing ends when the public call raises; it does not independently prove guest quiescence. Keep metric export outside the operation and handle any exporter failure separately.

If admission metadata is missing or corrupt, guidance and live snapshots may be unavailable. Use `python -m afterstate.recovery recover WORK_DIR` directly with the intact ownership journal. Recovery does not rebuild admission metadata or restore a permit.

Recovery never admits new work into a quarantined run. After successful cleanup, start a new run in a new work directory. The original failed or unknown outcome remains available.

## Observe a run

```python
from afterstate.live import snapshot, prometheus
from afterstate.recovery import guidance

current = snapshot(work_dir)
metrics_text = prometheus(current)
if current["phase"] == "quarantined":
    recovery = guidance(work_dir)
```

Read after the admission journal exists. Before initialization, a missing snapshot is unknown, not permission to start work. A watcher ends automatically on `closed`; cancel it explicitly when a quarantined run has finished. Keep recovery guidance private because it contains local paths and an owned environment reference. Export only normalized snapshots or fixed-label metrics.

The durable gate is an internal adapter mechanism, not a general scheduler protocol. External schedulers can use the supported wrapper as their execution boundary and inspect its result. A metrics sample or snapshot must never be converted into a reusable permit.

### Committed decision durations

New admission journals include bounded duration aggregates. The Prometheus
`afterstate_admission_duration_seconds` summary exports count and sum with fixed
`operation` (`boundary_decision` or `verification`) and `outcome` (`verified`,
`failed`, or `unknown`) labels. It does not estimate quantiles.

A boundary timer starts after the checking transition is committed and ends
immediately before the terminal decision is written. It includes disposal and
verification, but excludes initial allocation, task execution, and the final
journal write. Verification measures the adapter's absence query. Its outcome
can differ from the boundary outcome: an absence query may succeed while another
requirement prevents admission. Queries after quarantine are not part of a new
admission decision and do not add measurements.

Measurements become visible only with the committed decision. A crash during
checking leaves no completed duration, and recovery does not reconstruct one.
Repeated terminal calls do not count again. Invalid monotonic clock readings or
aggregate capacity limits increment `afterstate_admission_timing_unavailable_total`
instead of fabricating a duration. Each aggregate count and sum is bounded at
2^30, and the unavailable counter saturates at the same limit. Older journals
without timings omit these series. These measurements describe host-side calls;
they do not establish guest quiescence or end-to-end scheduling latency.

### Non-authoritative disposal observations

`afterstate.observation.observe_disposal(absent=..., pending=0)` classifies supplied
absence evidence using the same rule as the enforcing gate. It returns an
immutable observation with `outcome` and `would_hold`. Only the exact boolean
`True`, with no pending operations, is verified. Confirmed presence is failed;
other absence values produce an unknown decision. Pending operations turn an
otherwise verified observation into unknown; confirmed presence remains failed.

An observation performs no resource discovery, cleanup, journal update, or
admission. It cannot be consumed as a gate permit. Callers remain responsible for
the evidence they supply. Neither Inspect nor Harbor gains an observer scheduling
mode from this helper.

The installed `disposal_observer_acceptance.py` control uses ordinary Inspect
scheduling and deliberately retains the first container. It records would-hold
while the second sample completes staging, setup, solving, scoring, and cleanup.
It compares task outcomes with a clean run and removes its owned containers
independently afterward. This is a non-enforcing test fixture, separate from both
the enforcing integrations and the older audit-only path.

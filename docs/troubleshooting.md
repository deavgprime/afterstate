# Troubleshooting

Keep the original framework result, the normalized lifecycle result and the private work directory separate while diagnosing a run. A task can succeed while disposal fails, and a task can fail while disposal succeeds.

## The next sample or trial does not start

Read the admission snapshot if it is available. `quarantined` means the controller held subsequent work. A confirmed survivor is a failed disposal; unavailable observation or unresolved execution is unknown. Both hold the next task.

Do not force the next task into the same run. Let bounded controller cleanup finish, then use [owned recovery](live-admission.md#owned-recovery) with the original directory and daemon. Recovery does not reopen admission. Start a new run after cleanup.

## Cleanup finished, but admission still says failed or unknown

This is expected after emergency cleanup. The controller records the disposal failure or uncertainty before attempting recovery. Later removal does not erase that outcome or prove that the original handoff was valid.

Check independent verification separately. Preserve the original result when reporting the incident.

## Recovery refuses the run

An active controller holds the lifetime lock. Stop the evaluation through its normal cancellation or shutdown path and wait for bounded finalization before retrying. Do not delete locks or modify journals.

The original Docker endpoint, daemon identity and ownership evidence must still match. Restore access to the original daemon if it is unavailable. A directory from another host or daemon is not automatically recoverable against the current engine.

If admission metadata is missing or corrupt, guidance and snapshots may be unavailable. With the intact ownership journal, use:

```sh
python -m afterstate.recovery recover "$run_dir"
python -m afterstate.recovery verify "$run_dir"
```

Here `run_dir` must name the original private run directory. If ownership evidence itself is invalid, do not substitute guessed container names or broad label deletion. Preserve the evidence for diagnosis.

## The snapshot is unavailable or the watcher misses updates

Read after admission initialization. A missing or unreadable snapshot is unknown, not a signal to schedule work. Inspect audit-only evaluation does not provide the enforcing admission journal.

`watch` polls committed state. A nonzero `skipped` count means transitions occurred between reads. Use `ReaderMetrics` with the same starting sequence to track one reader's gaps. Increasing polling frequency does not make the API a lossless event log. A watcher finishes on `closed`; cancel it explicitly when a quarantined run is finished.

## The framework configuration is rejected before allocation

Check the pinned versions and supported configuration in [Inspect](inspect.md) or [Harbor](harbor.md). Inspect serial disposal requires `enforce_disposal=True` and `max_samples=1`. Harbor supports its documented serial, offline, local task subset.

Use a new directory, an already available digest-pinned image and the documented local Docker settings. Unset `DOCKER_CONTEXT`, `DOCKER_TLS`, `DOCKER_TLS_VERIFY` and `DOCKER_CERT_PATH`. Do not remove compatibility checks to make an unsupported configuration start.

## An audit reports incomplete coverage

A denied, unsupported, inaccessible or ambiguous observation is not successful removal. Read the individual normalized findings. The Linux file checks, for example, need lifetime identity metadata; matching file contents alone do not establish the original object's identity.

Review the [compatibility notes](compatibility.md) for the required probe capabilities. Do not reinterpret audit exit 3 as pass or silently remove a required predicate.

## Scores are present, but Inspect says the audit is unusable

Inspect's original scores and outputs are separate from `result.usable`. Audit eligibility also needs every planned sample to complete its required boundary, finalization and cleanup. Skipped execution, unavailable observations, task errors and incomplete finalization can prevent eligibility even when a score exists.

Likewise, Harbor's `result.complete` describes the supported lifecycle and closed admission, not correct rewards. Check the original trial results independently.

## Timing counters are missing or do not equal total runtime

Older journals omit duration series rather than inventing measurements. Interrupted checks have no completed decision duration. Invalid timing or exhausted aggregate capacity is reported through the availability counter.

Admission duration excludes initial allocation, task execution and the final decision write. Verification duration measures the absence query. Recovery timing is opt-in through `RecoveryMetrics`. These are count/sum aggregates, not percentiles or end-to-end latency. See [timing semantics](live-admission.md#committed-decision-durations).

## Preparing an issue report

Include the tested framework and Python versions, platform, repository revision or artifact version, normalized outcome, and a minimal synthetic reproduction. Identify whether the problem is task execution, observation, disposal or recovery.

Do not attach raw work directories, framework logs, container identities, prompts, credentials, private paths or checkpoint images to a public issue. Normalized results do not sanitize other files bundled with them. Follow the [security policy](../SECURITY.md) for vulnerability reports.

# Recover after an interruption

![Recovery validates ownership, removes owned resources and preserves unrelated peers](media/recovery.svg)

[Static recovery diagram](media/recovery-static.svg) · [Text walkthrough](walkthrough.md)

A controller can stop before it records successful cleanup. The framework may already have returned a score, a container may still exist, or an allocation request may not have returned. Afterstate retains private ownership evidence so a separate process can verify or recover that run.

Recovery removes validated owned resources. It does not resume an evaluation, reconstruct a missing score, reopen admission or turn the original failure into success.

## Keep the run directory

The work directory contains ownership records, daemon identity and original outcomes. Keep it private and retain it until recovery is resolved. Use the same Docker configuration and original daemon. Do not move the run to an unrelated daemon and infer that an empty inventory means its original resources are gone.

Stop the controller through its normal cancellation or shutdown mechanism when possible. Verification and recovery refuse a controller that still holds the lifetime lock. Do not remove locks to force access.

## Verify, recover, verify

With `run_dir` set to the original private work directory:

```sh
python -m afterstate.recovery verify "$run_dir"
python -m afterstate.recovery recover "$run_dir"
python -m afterstate.recovery verify "$run_dir"
```

Use an environment containing the same Afterstate base package. The recovery commands do not require Inspect, Harbor or the Go executable.

| Operation | Behavior |
| --- | --- |
| `verify` | Independently checks owned absence without removing resources or rewriting results |
| `recover` | Validates ownership and attempts bounded cleanup, recording recovery separately |
| A later `verify` | Checks the resulting state; does not authorize a new task |

A verified absence result applies to the journal-owned allocations at that check. An unresolved allocation response can remain unknown even when the inventory is empty. An unavailable daemon can delay cleanup. Preserve the directory and resolve access or uncertainty; do not manufacture a passing result.

## When guidance is unavailable

`afterstate.recovery.guidance(work_dir)` provides private argument vectors and a fixed reason. Pass vectors directly to a process API. They are advisory instructions, not authority to bypass ownership checks.

Guidance and live state need valid admission metadata. If that metadata is missing or corrupt but the ownership journal is intact, use the direct `recover` command above. It does not rebuild the admission journal or recover an old permit. If ownership evidence is invalid, retain it for diagnosis rather than guessing resource identities.

## Start the next evaluation

After cleanup is verified, keep the prior task result and lifecycle outcome for diagnosis. Start subsequent evaluation with a new private work directory. A quarantined run stays quarantined after recovery.

For optional operation timings, see [RecoveryMetrics](live-admission.md#owned-recovery). For the ownership and trust assumptions, read [adoption safety](adoption-safety.md). The installed [Inspect controls](inspect-validation.md) and [Harbor controls](harbor.md#evidence-and-recovery) exercise interruption and repeated recovery against owned local Docker resources.

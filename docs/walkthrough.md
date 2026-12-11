# Afterstate walkthrough

This illustrative animation explains lifecycle checks and the supported disposal gate. It is not a recording of a test run or evidence of compatibility beyond the documented scope.

![Afterstate component walkthrough: separate outcomes, verified disposal, read-only observation and owned recovery.](media/walkthrough.svg)

[Static walkthrough](media/walkthrough-static.svg) · [Reproducible sources](media/src/README.md) · [Compatibility](compatibility.md)

## 0–7 seconds: purpose

Afterstate verifies declared lifecycle requirements between tasks while preserving original task outcomes. The supported runtime path uses owned local environments and explicit evidence.

## 7–19 seconds: a finished task is not cleanup

Task A may return a correct answer while its environment survives. Confirmed presence is failed disposal; unavailable evidence is unknown. Neither proves successful removal. The enforcing wrapper holds task B without rewriting A's answer.

## 19–34 seconds: architecture

A framework runs the task in an owned environment. Afterstate records ownership and lifecycle evidence and, in the enforcing mode, commits a separate disposal decision. The original task result, scoped audit and admission result answer different questions.

Inspect defaults to audit-only. Its solver audit is separate from disposal admission. Harbor admission does not perform the Inspect guest audit. See the [static architecture](media/how-it-works-static.svg).

## 34–43 seconds: adoption

Inspect disposal admission requires `enforce_disposal=True` and `max_samples=1`. Harbor's supported adapter runs serial owned trials with independent disposal verification. Use a new private run directory and the pinned integration configuration. The illustrated settings are not a complete runnable program; follow the [Inspect](inspect.md) or [Harbor](harbor.md) guide.

## 43–58 seconds: disposal before replacement

The animation shows two alternative outcomes. In the clean case, tracked operations finish, the prior owned allocation is disposed of, independent absence is verified and the decision is committed before fresh B starts. In the failed or unknown case, B is held and admission stays quarantined.

A public report or snapshot is not a reusable permit. The scene does not depict concurrent clean and failed tasks. See the [static disposal diagram](media/disposal-admission-static.svg).

## 58–74 seconds: owned recovery

An interrupted controller leaves private ownership evidence. Recovery refuses an active controller, validates the original daemon and ownership, removes owned allocations and verifies absence. Unrelated peers remain intact.

Recovery records its own outcome and does not rewrite the original result or reopen quarantine. Subsequent evaluation uses a new private directory. See the [static recovery diagram](media/recovery-static.svg) and [recovery guide](crash-recovery.md).

## 74–87 seconds: live observation

The controller commits the journal; a read-only watcher polls its normalized projection. A reader can observe sequence 1 and then sequence 4, reporting two skipped transitions. Metrics contain fixed labels, not task identities. No metrics listener starts automatically.

Polling is not a lossless event log, and observation grants no authority. See the [static observation diagram](media/live-observation-static.svg).

## 87–99 seconds: scope

The supported scope is pinned local Docker integrations, trusted controller code and owned resources. Missing evidence holds work. Journals and original framework logs remain private. Recovery requires a new run afterward; same-container warm reuse is unsupported.

This is not a universal isolation certificate or remote-attestation system. Arbitrary cloud providers and framework configurations are not established by these examples.

## 99–106 seconds: next step

Start with the [quickstart](quickstart.md), review [adoption safety](adoption-safety.md), and check the compatibility matrix before using a different workload.

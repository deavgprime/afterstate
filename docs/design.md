# How Afterstate works

A framework can finish a task while its environment remains allocated. It can also report cleanup success when a request timed out or an observation was unavailable. Afterstate keeps the task result separate from evidence about that lifecycle boundary.

For example, trial A computes the right answer, but its container survives cleanup. A's answer remains available. In the supported disposal-admission workflow, trial B does not start. The run is quarantined, and recovery can remove A's owned container without converting the failed disposal into success.

## Three separate decisions

| Decision | Question | Authority |
| --- | --- | --- |
| Task result | Did the task produce the expected answer? | Original framework result, solver and verifier |
| Lifecycle audit | Did the declared state predicates hold? | Evaluator report, within its declared evidence scope |
| Disposal admission | May the supported wrapper start its next task? | Internal controller with ownership, operation tracking and durable gate state |

Inspect exposes all three when serial disposal enforcement is enabled. Harbor exposes original trial results and disposal admission; its wrapper does not perform the Inspect solver-boundary guest audit.

## Supported framework lifecycle

```mermaid
flowchart TD
    A[New private run directory] --> B[Record ownership and allocation intent]
    B --> C[Allocate and bind a fresh owned container]
    C --> D[Run task through the cooperating adapter]
    D --> E[Finish tracked operations and dispose]
    E --> F{Independent absence check}
    F -->|Verified and decision committed| G{More tasks?}
    G -->|Yes| B
    G -->|No| H[Close admission]
    F -->|Survivor or uncertainty| I[Quarantine and hold subsequent work]
    I --> J[Owned recovery, original outcome preserved]
```

This diagram shows the ordinary path. Allocation, callback, operation or journal failures can also prevent progress before disposal. A lost allocation response is uncertain even if a later inventory is empty: an unresolved operation is not proof of completed removal.

The controller records intent before allocation, binds concrete ownership, and checks the current lease around supported operations. It revokes admission while disposal is checked. A required journal write failure prevents successful completion. An interrupted controller cannot resume an old permit.

After a failed or unknown disposal, emergency cleanup can remove surviving resources. The gate stays quarantined. Recovery is a separate operation, followed by a new evaluation in a new directory.

## What the evaluator does

The Go evaluator applies explicit expectations to supplied evidence. Reset can require removal; resume can require retention. Missing observations and denied access cannot become successful removal. Final audit usability also requires completion and cleanup evidence.

The separate boundary API binds evidence to the coordinator's expected session, transition, contract and generations. The expectation comes from the coordinator's current transition, independently of the incoming evidence. Matching these fields rejects evidence from a different transition; it does not authenticate a dishonest evidence producer.

A verified boundary report covers only its declared requirements. It does not prove ownership, exclusive handoff, quiescence or freshness by itself. The API does not issue an allocation permit. See [live admission](live-admission.md) and the [boundary implementation](../audit/boundary.go).

## Observation does not control execution

```mermaid
flowchart LR
    C[Controller] --> J[Private committed journals]
    J --> R[Read-only snapshot reader]
    R --> M[Normalized state and fixed-label metrics]
    J --> V[Ownership-validated verification or recovery]
```

Live readers cannot authorize operations or hold the controller's lifetime lock. They poll current committed state. Sequence gaps identify missed transitions; they do not reconstruct a lossless history. Metrics describe one run, and reader gap metrics describe one reader.

Recovery takes its authority from validated ownership evidence and the original Docker endpoint, not from a metrics sample or a snapshot. It refuses a live controller and preserves original task results and admission history.

## Why replacement is the supported boundary

The adapters use disposal and fresh allocation. They do not support same-container warm reuse. A file check alone cannot establish that detached work is quiescent or prevent a process from writing new state after the check. A passing resume contract is useful lifecycle evidence, but it does not authorize an unrelated task to reuse that environment.

Afterstate is trusted local diagnostic and orchestration code. It is not a defense against a malicious host, a guest escape, or an adapter that fabricates evidence. [Adoption safety](adoption-safety.md) explains these boundaries; [compatibility](compatibility.md) lists the tested platform subset.

# Workflow and application-state validation plan

The next phase exercises complete evaluation workflows, then checks one scoped application record. Local infrastructure and GitHub CI are the test targets. Deterministic fixture agents require no model API calls. Hosted services and private lab systems remain unverified.

## Delivery sequence

| Stage | Scope | Required evidence |
| --- | --- | --- |
| Inspect workflows | Actual Task, solver and scorer execution | Sample recreation, retention, file-only and broad reset contracts, command timeout, denied observation and cleanup callback failure |
| Harbor workflows | Actual multi-step Trial, agent and verifier execution | Retention, file-only reset, incomplete broad reset, timeout continuation, observation failure and separate trial identities |
| Application evidence | Closed contract for one owned database record | Strict identity binding, preparation, store continuity, state and error truth tables |
| Application interfaces | CLI, schema and report formats | JSON/JUnit/SARIF parity, malformed-input rejection and public-output privacy |
| SQLite reference collector | Actual logical record observations | Persistent state across workspace recreation, fresh transactions, wrong/replaced store detection and owned cleanup |

Each stage has a focused issue and pull request. Local tests precede publication. Independent review and required checks on the current revision precede sequential merge. Dependencies do not inherit a predecessor's passing CI result.

## Framework correctness

Task rewards and infrastructure verdicts are separate outputs. A successful evaluation summary or nonzero reward cannot establish that every sample, step or cleanup operation succeeded. Inspect sample errors and Harbor step errors must be checked individually.

Evidence must match a trusted workflow ledger containing the expected session, attempt, contract and environment generations. A self-consistent document from a different attempt is invalid for the current workflow. Negative controls include swapping the complete document, not only corrupting an individual receipt.

Observations gathered before scoring are provisional. Cleanup remains pending until the actual framework lifecycle finishes and independent discovery confirms disposal. A callback exception, missing hook or emergency cleanup must not silently turn a failed lifecycle into success. The original task score remains available without being rewritten as a model-quality failure.

Positive in-place reset controls use the file-only contract. Broad reset controls deliberately leave non-file state and require the corresponding failures. Fresh sample environments are recreation controls, not snapshot restores. Command timeouts and full evaluation cancellation are different boundaries.

## Application scope

The first application check concerns logical visibility of one owned synthetic database record. It does not establish physical erasure of database pages, logs, replicas or backups. Browser storage, arbitrary backend APIs and other database engines require separate collectors and tests.

Store continuity is independent of record contents and workspace identity. A fresh workspace does not prove that an external store reset. The SQLite collector must verify the original file and a private store guard, use a fresh read transaction, and open only an existing database. A wrong, copied or replaced database must not produce a removal pass from an empty query result.

Missing or denied observations remain inconclusive. Query and lifecycle errors remain errors. Cleanup operates only on registered owned fixtures, while a separate peer remains intact. The offline evaluator checks supplied evidence and does not authenticate the collector.

## Publication and completion

Only fixed-vocabulary findings, fixture ordinals and bounded expected reward fields are public artifacts. Operational identifiers, database keys and values, paths, native logs and exception messages remain private.

Completion requires exact case manifests locally and in CI, independent review, no remaining owned resources, and documentation that distinguishes measured compatibility from extension targets. OpenEnv/verifiers integrations and upgrade comparisons remain follow-up work.

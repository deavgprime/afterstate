# Delivery plan

The implementation is delivered through one issue and one focused pull request per stage. Each stage defines its technical scope, acceptance criteria and validation. The architecture is described in [the implementation plan](implementation-plan.md).

## Review sequence

| Stage | Change | Scope |
| --- | --- | --- |
| 01 | Document staged delivery and publication policy | Architecture and delivery plan, contribution and privacy rules, issue/PR templates, and a documentation-only CI gate. |
| 02 | Validate and evaluate reset lifecycle evidence | Closed evidence types, strict JSON decoding, reset/resume/recreate truth tables, report invariants, and adversarial core tests. |
| 03 | Export validated reset reports | JSON, JUnit and SARIF encoders with public-field allowlists and synthetic reset evidence. |
| 04 | Evaluate aligned process-clone evidence | Clone provenance and sequence validation, aligned comparison, report encoders, and synthetic clone evidence. |
| 05 | Anchor private file access and file probes | Symlink-resistant private reads/writes, bounded regular-file access, owned marker types and file observation probes. |
| 06 | Observe owned IPC and process resources | SysV and POSIX queue probes, process identity, unlinked descriptor and socket inspection, and fault regressions. |
| 07 | Manage owned guest probe lifecycles | Guest preparation, manifest handling, helper startup, lifecycle observation and limited fixture reset. |
| 08 | Contain adapter commands and persist recovery intent | Bounded subprocess execution, process-group cleanup and private durable journals with exclusive session locking. |
| 09 | Run recoverable executable adapters | Versioned request/response protocol, required-capability negotiation, ownership reconciliation and phase-failure controls. |
| 10 | Orchestrate owned local Docker environments | Explicit local-engine selection, owned container/volume operations, reset/resume/recreate orchestration and reconciliation. |
| 11 | Expose evaluation and lifecycle commands | CLI entry point, native operational routing, profiles, offline examples and CLI error/privacy tests. |
| 12 | Publish schemas and client examples | Versioned JSON Schema, standard-library Python and shell clients, and format/schema compatibility checks. |
| 13 | Exercise actual resident-process restoration | Pinned CRIU fixture, warm-state provenance, actual restore/fresh/reseeded/seeded controls and fixture regressions. |
| 14 | Require lifecycle and interruption controls in CI | Native Docker scenarios, real clone interruption/recovery scenarios and required CI integration manifests. |
| 15 | Enforce repository and build quality gates | Pinned lint/security tooling, schema/fuzz/coverage checks, cross-build and reproducibility checks, dependency automation and final usage documentation. |
| 16 | Gate releases on protected tested source | Release asset rehearsal, protected source/tag verification, exact-revision CI checks and provenance verification. |

## Branch and review rules

Each pull request targets the preceding stage's branch, except the first, which targets main. This keeps its diff scoped to one issue while its checks exercise the complete prerequisite tree. Dependent pull requests remain drafts until their prerequisite is merged and their branch is rebased onto main. Do not merge a child into an unmerged feature branch.

After a prerequisite merges, restack its descendants, retarget the next pull request to main, and rerun checks on the resulting revision. Squash merging changes commit ancestry, so a green check on the earlier stack is not sufficient for a restacked revision. Preserve the original validated source branch for comparison until the replacement series is complete.

Tests accompany their behavior. Workflow gates expand as capabilities become available; a documentation-only stage does not claim runtime coverage. Native integration checks become mandatory with the integration-control stage. The final stage must retain the complete supported scenario manifest and quality checks.

Aim for one reviewable behavior per pull request. Report handwritten code separately from declarative schemas and synthetic fixture data when their size is substantial. Do not minimize line counts through compressed formatting, omit tests to make a diff smaller, or put unrelated changes together.

## Public content

Issues and pull requests contain the problem, scope, acceptance criteria, dependencies and sanitized validation results. Exclude personal information, private paths, hostnames, account or runtime identifiers, credentials, raw operational logs, private review notes and conversation history. Use repository-relative paths and synthetic examples. Inspect the complete proposed body and diff before publishing.

Public schemas and reports carry only their specified safe fields. Private recovery journals and checkpoint images stay outside the repository and CI artifacts. Public Git author metadata uses the repository account's GitHub noreply identity.

## Completion

Every stage has a linked issue, a focused pull request, local validation and applicable hosted checks. The final cumulative tree is compared with the previously validated implementation and reruns its complete tests. No provider compatibility, release attestation or production certification is inferred from source compilation alone.

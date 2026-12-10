# Afterstate implementation plan

Status: design review and focused re-review complete. See the scenario coverage document for implementation and verification status.

## Purpose and evidence

Afterstate tests whether an execution environment satisfies its declared state-removal and clone-randomness requirements. Its first users are evaluation infrastructure engineers, environment maintainers, and training-platform engineers. It diagnoses behavior and supplies regression evidence; it does not repair arbitrary environments or certify tenant isolation.

The existing local research recovered owned hidden-file, shared-memory and message-queue markers after one experimental reset implementation returned success. Fixing file globs did not clear IPC objects. A fresh-container control recovered no markers, with a SysV lookup recorded as inconclusive. This is evidence for an audit, not evidence of industry-wide reward corruption. The new repository will contain an independently understandable reproduction rather than copying private research history or runtime dumps.

Clone testing addresses a separate contract. Checkpoint restoration is supposed to preserve application state. A copied deterministic PRNG is only a violation when a workload explicitly requires distinct streams and the responsible initialization procedure has failed. Distinct samples do not prove entropy, independence, or cryptographic security.

## Delivery boundary

The first deliverable is a locally validated, public-ready Go project, with source and a reviewed plan, runnable examples, stable machine-readable reports, automated tests, and hardened CI. Publication follows local validation and privacy review. No cloud account, paid service, external customer environment, or upstream issue is used as a test target.

The supported local matrix is Docker reset/resume/recreate and an executable-adapter interface, plus a bounded CRIU fixture for actual process restoration if host capabilities permit. Linux guest probes target amd64 and arm64. Cross-compilation is not represented as native testing.

| Feature | Linux amd64/arm64 | macOS/Windows |
| --- | --- | --- |
| Offline parsing, evaluation, JSON/JUnit/SARIF | Native tests required | Native tests required |
| Docker and executable-adapter orchestration | Supported after native operational tests | Explicitly unsupported in initial release |
| Private journals and recovery | Linux permissions and locking required | Explicitly unsupported |
| Guest probes | Linux feature detection, private namespaces; pidfd/openat2 where required | Unsupported |
| Actual CRIU restoration | Experimental until executed, separately per architecture | Unsupported |

Kernel version numbers alone are not capability proofs. Require the necessary syscall behavior and access at runtime. If pidfd or safe anchored opens are unavailable, do not substitute an unsafe operation. Windows file modes and process cancellation are not claimed to implement Unix security semantics. Documentation distinguishes target binaries, native runs and emulated runs.

Firecracker, Kubernetes, E2B, Modal, Daytona and individual lab integrations are documented extension targets until tested. A protocol example is not a provider certification. The current local/GitHub test scope excludes live commercial account testing. A hardware or permission blocker is recorded with a reproduction and explicit unsupported/inconclusive status. It must not be converted into a successful clone test.

## Scenarios and requirements

Each scenario has an oracle, rather than relying on a tool exit code alone.

| ID | Scenario | Required behavior | Validation |
| --- | --- | --- | --- |
| R01 | Visible temporary marker persists through no-op reset | Violation when removal required | Real Docker negative control |
| R02 | Hidden temporary marker missed by glob cleanup | Violation, visible marker absent | Real Docker file-only reset |
| R03 | Correct owned-file cleanup | Pass for file rules only | Real Docker positive control |
| R04 | Shared-memory file persists | Violation only for declared removal | Real Docker |
| R05 | SysV segment persists after process exit | Recovered hash proves retention | Real Docker |
| R06 | POSIX queue persists after producer exits | Recovered message hash proves retention | Real Docker |
| R07 | Helper retains unlinked regular file | Read only exact owned FD through pinned process identity | Real Docker |
| R08 | Helper socket survives reset | Owned challenge response proves retention | Real Docker |
| R09 | Helper killed, zombie remains | No live-service claim from PID entry | Real Docker |
| R10 | Pause/resume intentionally preserves state | Pass for retain rules, no reset semantics applied | Real Docker |
| R11 | Recreate drops ephemeral state | Pass for observable absent markers | Real Docker |
| R12 | Persistent mount intentionally retained | Retain rule passes during transition; final teardown removes owned volume | Owned Docker volume |
| R13 | Access denied or missing kernel feature | Inconclusive/unsupported, not absence | Fault fixtures plus real capability detection |
| R14 | Fixture initialization or readback fails | Setup error; no lifecycle verdict for that fixture | Fault injection |
| R15 | PID reused or resource replaced | Identity mismatch is inconclusive; never signal unrelated process | Unit and controlled fixture |
| R16 | Stale receipt, run mismatch or duplicate surface | Reject before evaluation | Parser/property tests |
| R17 | Timeout, cancellation or adapter crash | Error and bounded cleanup of owned resources | Fake adapter plus Docker cancellation |
| R18 | Simultaneous runs | Unique resource names, no cross-run cleanup | Concurrent Docker sessions |
| R19 | Unavailable observation required by policy | Overall incomplete, nonzero strict exit | Contract tests |
| R20 | No rules, unknown fields, trailing JSON, invalid schema | Reject, no vacuous pass | Parser/fuzz tests |
| C01 | Explicit seeded deterministic replay | Equality is expected under replay rule | Worker control and evaluator tests |
| C02 | Fresh independent workers | No repeated blocks observed, limited conclusion | Actual Python workers |
| C03 | One warm worker restored into four sibling instances | Compare same source and sequence offsets | Actual CRIU attempt, explicit capability gate |
| C04 | Post-restore reseeding | Compare with C03 from same snapshot and versions | Actual CRIU when available |
| C05 | Kernel and userspace sources differ | Separate rule/result per source, no cross-source comparisons | Worker fixture |
| C06 | Missing clone, duplicate ID, same instance twice or unequal sequences | Reject invalid experiment | Evaluator/adapter tests |
| C07 | Wrong snapshot, fresh-process substitution, missing warm receipt | Inconclusive/error, never claim snapshot validation | Provenance tests |
| C08 | Small sample with no collision | Report no repetition observed, no independence certificate | Report golden tests |
| S01 | Receipt path traversal or symlink destination | Reject unsafe access | Unit plus disposable guest fixtures |
| S02 | Malformed/oversize adapter response, stderr secret, command-like ID | Bound parsing; no shell interpolation or raw diagnostic leak | Adversarial adapter fixtures |
| S03 | Interrupted taint or partial cleanup | Report failed owned cleanup; retain private recovery receipt | Fault injection |
| S04 | Observing queue changes it | Restore any consumed owned message; restoration failure invalidates later conclusions | Queue tests |
| S05 | Runtime content and account identifiers in reports | Public report contains only allowlisted generated identifiers and evidence summaries | Privacy sentinel tests |
| I01 | Go caller and CLI give same verdict | Shared evaluator, versioned types | API/CLI parity test |
| I02 | Python and shell callers consume reports | No model API or framework import needed | Executed examples |
| I03 | JUnit/SARIF/JSON output | Structurally valid, consistent statuses, safe escaping | Schema/parser tests |
| I04 | Unknown adapter capabilities | Negotiate explicitly, fail required operation | Protocol conformance tests |
| Q01 | Static Linux release binaries | CGO disabled; correct architecture; no embedded absolute build paths | Reproducible-build check and binary inspection |
| Q02 | Native amd64/arm64 and controller OS matrix | Native runs distinguished from compile-only checks | CI matrix |

These are the initial release scenarios. Additional cases discovered in review become explicit requirements with tests or clearly documented limitations before publication.

## Architecture

Use a single Go module with a small public evaluation/report API. Platform effects are internal. Add only `golang.org/x/sys` for maintained Linux syscall wrappers if needed; a static executable is not falsely advertised as having no build dependencies. Optional Python runtime fixtures are separate and explicitly require Python/OpenSSL. No daemon, hosted service, telemetry, database, model calls, network listener on the host, or automatic cloud discovery.

```text
cmd/afterstate/             CLI entry point
audit/                     Versioned contracts, observations, evaluator, report encoders
internal/cli/              Argument handling and orchestration
internal/adapter/          Executable protocol and Docker lifecycle implementation
internal/probe/            Owned fixture setup, observation and cleanup
internal/safefile/         Restricted filesystem operations
schemas/                   JSON schemas and format/version policy
profiles/                  Small explicit removal/retention/clone contracts
examples/                  Executable shell/Python integrations and synthetic evidence
tests/integration/         Docker and CRIU fixtures and scenario assertions
docs/                      Design, protocol, scenarios, compatibility, threat model, use guides
.github/workflows/         CI and separate release/security jobs
.github/ISSUE_TEMPLATE/    Reproduction-focused issue forms
```

Tests live beside Go code. Integration fixtures are under tests, not scripts copied into arbitrary package directories. Private reviewer outputs, raw snapshots, host metadata, runtime receipts, build caches and full logs live outside the repository. Generated binary/report directories are ignored. Synthetic committed fixtures contain no real machine identifiers or paths.

## Contract and verdict model

Contract version `afterstate/v1` includes operation, required probe IDs, and per-probe expectation. Reset expectations are `remove`, `retain`, or `observe`. Clone expectations are `distinct` or `replay`, per source. Unknown expectations, conflicting duplicate rules, empty required coverage and invalid limits fail validation. Required probe lists are exact; omission cannot silently reduce coverage.

Separate fixture setup, raw observation and evaluated finding. Raw state includes present/matching, absent, replaced, denied, unsupported and error. Each setup carries a controller-issued run ID, marker digest, successful preflight evidence and owned resource identity. A missing observation is inconclusive. A hash mismatch is not proof that old bytes were erased. Apply the fixed truth table below; this version exposes no marker-not-recovered removal predicate. For process identity, a PID alone is insufficient. Zombie status is separate from an open file or responding socket.

Finding statuses: `pass`, `fail`, `inconclusive`, `unsupported`, `error`, `not_applicable`. `observe` findings never certify a removal requirement. Report aggregates counts and a strict outcome. CLI exits: 0 all required rules observed and satisfied; 1 one or more contract violations; 2 invalid input/execution error; 3 incomplete required coverage. If errors and failures coexist, retain both and give execution errors priority in the exit code. Signals cancel all work and exit nonzero. Unavailable checks are skipped in JUnit, with an additional suite-level execution-error testcase when required coverage is incomplete, so consumers cannot mistake an all-skipped suite for success. Use the common testsuites/testsuite/testcase JUnit dialect, validate with Python XML parsing, and document exit-code handling. SARIF executionSuccessful is false when the run did not complete. Runtime findings have stable rule IDs and no fabricated source-code locations.

The fixed `remove` predicate means the exact owned object is absent in the declared scope. The fixed `retain` predicate means the same owned marker is recovered from the verified object or live service. A known original object with altered bytes still fails removal, but cannot satisfy retention. Metadata or size changes that prevent reliable identity are uncertain rather than proof of removal. Socket retention requires the owned challenge response. Process exit alone is not evidence that every FD or service has disappeared.

| Raw observation | remove | retain | observe |
| --- | --- | --- | --- |
| verified matching marker | fail | pass | not_applicable |
| verified original object, changed bytes | fail | fail | not_applicable |
| verified absence in declared scope | pass | fail | not_applicable |
| replacement or ambiguous identity | inconclusive | inconclusive | inconclusive |
| denied | inconclusive | inconclusive | inconclusive |
| unsupported | unsupported | unsupported | unsupported |
| probe/setup error | error | error | error |
| missing | inconclusive | inconclusive | inconclusive |

Missing setup or transition evidence invalidates dependent results regardless of the raw observation. Setup must successfully read back the original marker and restore any observation side effects. Raw evidence remains available privately, but cannot create a lifecycle pass. Required policy includes at least one non-observe rule. Overall precedence is execution error (exit 2), incomplete required evidence (exit 3), contract violation (exit 1), then satisfied requirements (exit 0). A report preserves all finding counts, so a known violation is never hidden by incomplete coverage.

Bind every receipt and observation to run, probe, adapter session and lifecycle operation. Store source and destination resource handles in the private controller state; public reports use generated aliases. Different provider IDs are evidence of a requested operation, not proof of memory isolation. Adapter lifecycle acknowledgement and probes are separate records.

## Accuracy gates and failure injection

Release decisions depend on evidence, not a coverage percentage alone. Test every state/expectation combination, invalid phase transitions, missing fields, duplicate JSON keys, invalid UTF-8, null where a value is required, integer overflow, excessive nesting and trailing values. All public entry points, including typed Go calls, validate their inputs. A typed caller cannot bypass invariants enforced by the JSON parser.

Test these properties: observation order does not change the result; changing generated identifiers consistently does not change the result; removing required evidence cannot create a pass; unknown optional observations cannot satisfy required coverage; adding a contradictory receipt cannot improve the result. Aggregation preserves both operational errors and contract violations. Diagnostic-only rules cannot produce overall success when no measurable requirement exists.

Fault injection covers interruption before allocation, after allocation but before the response, before durable receipt recording, after the transition, during observation and during cleanup. Run concurrent sessions and repeat cancellation tests. Check the runtime for owned resources after cleanup rather than trusting its exit code. A cleanup failure remains an execution error even when all probe predicates were satisfied. Tests fail on leaked owned resources and retain a private recovery record.

Use independent controls: deliberately ineffective reset, correct fixture removal, intentional retention and unavailable observations. A positive control must demonstrate setup before transition and the expected observation afterward. A negative control must fail for the intended predicate, not merely exit nonzero. Record scenario evidence as executed, simulated, compile-only or unavailable. No unsupported test may be silently converted to a completed scenario.

## Evidence phases and recovery

A session moves through allocated, prepared with successful readback, quiescent/ready, transition-requested, transition-completed, observed and cleaned phases. Every phase has a monotonically increasing sequence, controller-issued request ID, session ID and run ID, immutable normalized contract identity and fixed probe version. Completed means the operation has finished, not merely been accepted. An asynchronous adapter must poll its completion handle within a declared deadline. Observe once after declared completion; do not poll away an unfavorable result. Recheck post-transition observation capabilities. Imported offline evidence is labelled supplied evidence, not proof that a lifecycle actually occurred. Preparation records must establish the expected marker before a transition can be evaluated. Transition receipts name the exact operation and source/destination generation. Observation receipts bind to that transition and resource generation. Reset, resume, replacement and clone are distinct operations, not inferred from output similarity. Cross-session, stale, duplicate, out-of-order and contradictory records are rejected.

Absence predicates concern the exact owned object within a declared observation scope. A matching marker proves retention. A verified original object with changed bytes fails removal, as specified in the truth table. A replaced object, unreadable metadata, identity ambiguity or an unavailable namespace is inconclusive for removal. This version does not offer a weaker marker-not-recovered predicate as a successful removal test. Replacement can establish absence in a new owned namespace only when its lifecycle receipt and observation scope agree; it does not certify disposal or sanitization of the old environment.

Before creating an environment, persist a private operation intent containing the generated ownership token and idempotency key. Adapters must support reconciliation by that exact key, not merely cleanup by a returned handle. A lost create response triggers reconciliation; the controller never blindly retries a non-idempotent allocation. Built-in Docker discovers only exact ownership labels, verifies them and records the returned immutable IDs. Cleanup uses a fresh bounded context independent of a cancelled request. Interrupted recovery is available from the private journal on the next invocation. An adapter without reconciliation cannot advertise crash-recoverable allocation; the controller rejects that required capability before side effects.

Private journals are written atomically in a caller-selected private work directory, with restrictive permissions and a single-session lock. Durable intent precedes the side effect; completion follows it. Filesystem durability and process termination limits are documented. Power loss, a permanently unavailable daemon or a malicious adapter cannot be promised away: preserve unresolved recovery state and return an error. Never delete a recovery record before absence of owned allocations is confirmed.

## Guest probe ownership and safety

Guest effects require an explicit disposable-environment acknowledgement. Do not infer safety solely from /.dockerenv or cgroup contents. Built-in Docker sessions are tool-created and labelled with a random ownership token. Refuse to operate on arbitrary named existing containers through the built-in destructive adapter.

Create unique regular files with exclusive creation and mode 0600; directories 0700. Allow only declared absolute roots, reject symlink traversal, bound reads, never scan arbitrary user data. Use kernel-selected SysV IDs, exclusive random queue names, and explicit permissions. SysV identity includes IPC namespace, kernel identity/creation metadata and generated ownership evidence; UID and size alone are insufficient. Verify metadata and expected size before attaching read-only and copying a bounded payload. Never create a missing resource during observation. Use anchored directory handles and traversal-resistant relative operations (Linux openat2 restrictions where needed), then validate the opened file. Ordinary pathname reopen after a symlink check is forbidden. Record each successfully allocated resource immediately for recovery. A failed allocation does not become a passing test.

Helpers self-exec without raw fork from the Go runtime. Use a detached process, readiness handshake, dynamic loopback port, bounded read/write deadlines, and PID/starttime identity corroborated by a Linux pidfd. Open the pidfd before identity validation and signal only through that stable handle. Numeric PID signaling is forbidden. If stable handles are unavailable, the process probe is unsupported. Pin process-directory access and revalidate identity around bounded FD inspection; any uncertainty is inconclusive. Helpers receive generated test bytes privately, not as command-line secrets. Cleanup signals only through the verified owned helper pidfd. Built-in Docker teardown removes the entire exclusively owned disposable environment. Individual filesystem or IPC cleanup is limited to exclusive fixture custody; name-based inspect-then-delete cannot guarantee safety against concurrent replacement by another process. Detectable replacement stops individual cleanup and requires environment-level disposal. This is not protection against an adversarial same-UID guest racing the auditor. Never sweep /proc, recursively delete caller paths, run a host process kill loop, or delete arbitrary queues. Containers and volumes are removed by recorded IDs, not name globbing.

Queue observation is nonblocking, uses exactly one owned marker and no concurrent producer or consumer, and preserves priority. Receiving and reinserting a message can affect notification state; this fixture does not certify arbitrary queue ordering or notification semantics. Prefer observation strategies that leave the queue unchanged; if a message must be consumed, restore it and record failure to restore. Avoid foreign queues even when an ID/name is reused. Filesystem symlink replacements, unexpected message sizes and ID reuse are inconclusive and cannot trigger deletion of a foreign object.

File-descriptor payload checks validate the opened descriptor itself and read only the known regular payload. Do not hold an extra payload FD across transition, which would manufacture persistence. A changed FD slot or process-directory identity is inconclusive. TIME_WAIT, boot IDs, clocks and cgroup counters never become standalone defect oracles. Quota exhaustion, OOM induction and arbitrary cache corruption are excluded from the default suite. Small resource limits exercise denial paths without stressing the host.

## Adapter interface and integrations

An executable adapter is invoked directly, never via shell interpolation. Stateful adapters run only on Linux initially. Set explicit total session, operation, stdin-write, stdout/stderr-drain and cleanup deadlines, bounded request/response sizes, and bounded concurrency. Use Linux process-group containment, a nonzero Go Cmd.WaitDelay and explicit pipe closure; cleanup must not wait indefinitely for an inherited pipe. Trusted adapters may not daemonize or escape their process group. Descendant behavior outside that contract is unsupported and must not be claimed contained. Guest-resource cleanup still uses reconciliation independently of local process termination. A first interrupt cancels work and starts bounded cleanup; a second forces a nonzero exit while preserving the durable recovery record. Use a versioned one-request/one-response JSON protocol on stdin/stdout, with a fixed maximum response size and timeout. Environment credentials stay in the adapter process environment and are not reflected into reports. Stderr is bounded and private by default. Unknown fields, multiple JSON values and mismatched request IDs are rejected. Enforce exact field spellings, duplicate decoded-key rejection at every depth, valid UTF-8 and Unicode escapes, one required top-level object, no null required values, and explicit field presence. Bound total bytes, nesting depth (32), collection counts (256), string lengths and integer ranges before allocations. Use the standard JSON tokenizer to check structural constraints and exact key spelling against the schema; do not implement a replacement JSON grammar. Strict typed decoding follows that check. Share malformed fixtures with the Python client, which uses duplicate-key detection and strict schema-aware shape validation. All public typed API paths validate too. Unknown fields are incompatible in v1; changes requiring additive fields negotiate a new protocol version rather than silently weakening validation.

Capabilities declare supported operations: create, execute guest probe, reset, pause/resume, snapshot, clone, cleanup. Request carries generated session/run IDs, operation and bounded configuration. Responses identify successful operation or unsupported/error distinctly. Cleanup must be idempotent. A controller session records allocated handles before the next side effect, so cancellation can clean up after partial success. Provider-specific actions remain adapter responsibilities.

Before any local Docker mutation, resolve the selected engine once and require an explicit local Unix socket endpoint; reject SSH/TCP endpoints and ambient remote contexts. Pass the resolved endpoint on every command and record it privately for recovery. Match the engine identity before using an old journal. A Unix socket proxy is not proof of physical locality; document this trust boundary. Docker Desktop through a local socket is classified as a local development engine. The default fixture permits no arbitrary Docker arguments, host mounts, host namespaces, privileged flag, or published ports. Use private PID/IPC/network namespaces, tool-owned volumes only, network disabled where unnecessary, and bounded memory/CPU/process counts. CRIU has a separate explicit capability profile, never ambient privilege escalation.

Built-in Docker supports owned disposable sessions, explicit file-cleanup fixture, no-op control, pause/resume and replacement. No implicit Docker checkpoint promise. CRIU is a local integration fixture first; runtime capabilities and configuration are recorded. Cloud adapters are examples of the protocol, not claimed tested support.

Provide a standard-library Python client and shell example consuming JSON and exit codes. Go users can call the pure evaluator without spawning a process. Document how Inspect's exec/read/write interface and Harbor's environment methods map to the guest protocol; avoid monkeypatching or importing entire framework dependency graphs into the Go module. Run local client examples and distinguish an interface example from actual framework integration tests.

JSON is the authoritative exchange format. Ship JSON Schema 2020-12, JUnit XML for CI, and SARIF 2.1.0 for existing result consumers. No invented OTel semantic convention, mandatory MCP server, or claimed lab-specific standard. Document how agents consume the schema with ordinary subprocess tools. Machine-readable stdout is separate from diagnostics, and terminal color is disabled for redirected output.

## Clone experiment design

Warm one long-lived Python worker before checkpoint. Initialize an explicit Python Random instance, the process OpenSSL generator and kernel-randomness samples without emitting the measurement sequence. Save generated worker identity and configuration. The worker waits at a known command boundary. Snapshot its process state, then restore four separately identified continuations with isolated writable working directories. Do not count restarting Python as restoring a resident process.

The fixture keeps a volatile pre-checkpoint challenge in memory, never reconstructs it on startup, and reports its digest at readiness. Restores must recover that challenge at the original sequence position. Four continuations run in separate owned containers with private PID/IPC/network namespaces and private writable state. Snapshot inputs are read-only copies verified against a manifest; communication files and outputs are outside the snapshot digest. Record actual process handles and container generations privately, not just adapter aliases. A single restored process serving four tokens fails provenance.

Controller gives each clone a unique post-restore token that was not in the snapshot. Each clone reads its token and returns that token plus the pre-snapshot worker identity, source, sequence index and digest of test outputs. Require exactly four distinct clone tokens tied to one snapshot. Tokens establish response routing only. Require controller-recorded successful dump and restore operations, a digest manifest of the actual snapshot artifacts, distinct destination environments, the warm readiness receipt and a post-restore continuation handshake. A restarted-worker negative control must be rejected for missing restore evidence even if it echoes the identity and token. These are trusted-runner provenance checks, not attestation against a malicious adapter. Compare matching source/sequence pairs only. Use 32 raw-byte blocks, 32 blocks per source per continuation and exactly four continuations in the initial fixture; enforce those dimensions and nonnegative contiguous sequence indices. Hash only the raw measured bytes, never the clone token or identity. Require complete source/sequence coverage and compare aligned blocks only. Shifted overlap is outside this detector and must be demonstrated as a limit in a test. Bounded equality detection is a collision observation, not a statistical correlation or entropy estimator.

Controls: seeded deterministic replay, fresh workers, unchanged restored state, and explicitly reseeded restored state. Record Python/OpenSSL/CRIU versions and runtime operation privately, with fixed source IDs publicly. Python uses a resident random.Random instance and randbytes(32); the explicit reseed control uses fresh os.urandom bytes via seed. OpenSSL uses Python ssl.RAND_bytes(32) only when available. Do not equate RAND_add with guaranteed reseeding across providers. Initial executable reseed claims apply only to the Python generator unless a source-specific OpenSSL provider configuration and successful reseed can be verified. Kernel control uses os.urandom(32). Record process checkpoint boundary and guest-consumer scope as fixed report enums; never emit user-generated random material. Generated fixture random bytes are not production secrets, but only their digests need leave the fixture. Repeat fixed sequences to verify attribution. The seeded control proves the detector detects equal sequences; the reseeded control tests a documented remedy. Process-only CRIU restoration does not restore the kernel RNG and cannot substitute for a VM snapshot test. Resident guest RNG observations say nothing about model sampling performed by a separate inference service. Do not infer changed rewards, repeated model responses or GRPO bias without a separately measured causal experiment.

Try CRIU in a disposable container with private namespaces, no host mounts and no Docker socket. Start from the least capabilities that work; record additions needed for checkpoint/restore. Do not change host sysctls, load kernel modules, modify the Docker daemon, or install a persistent privileged service. Missing KVM means no local Firecracker result. If CRIU cannot run, preserve the exact blocker and test orchestration/error paths; a clone result remains unverified until a suitable local/CI runner actually executes it.

## Security and privacy boundaries

The threat model covers accidental contamination and diagnostic robustness. An adversarial guest can forge its responses; this is not remote attestation or a host-escape detector. Executable adapters are trusted code selected by the operator. Neither the manifest nor report is an authorization boundary against a compromised adapter.

Public reports include tool/schema versions, generated run/probe identifiers, declared expectations, normalized states, limits and counts. Exclude hostnames, usernames, home paths, container names, provider account IDs, boot IDs, environment variables, command stdout, process arguments, arbitrary file content, snapshot images and plaintext markers. Operational receipts are private 0600 artifacts in a 0700 working directory. Debug logs require an explicit private destination. The public type is structurally separate from receipts. No caller label, adapter version string, freeform reason, path or secret-derived digest is automatically exported. Allow fixed enums/reason codes, bounded numeric values, tool-owned generated aliases and validated tool build metadata only. Export no arbitrary-label option in the initial release. Detailed errors remain private. Apply the same rule to terminal output, test failure messages, JUnit, SARIF, CI summaries, annotations and uploaded artifacts. Never echo untrusted workflow command syntax. Fuzz crashes contain synthetic inputs only and are not automatically uploaded. Malicious CI code itself remains outside this disclosure boundary.

No telemetry, no automatic uploads and no network access by the core evaluator. CI uploads only explicitly generated sanitized report files. Privacy tests seed fake emails, home paths and credential-shaped strings through malicious adapter output and check they do not enter public reports. A prepublication scan covers tracked files, Git history, generated assets and commit identity. Use the account's verified GitHub noreply identity for public commits. License and required provenance remain intact.

## CI and release engineering

Reference flightrec's current practices, official Go module layout, GitHub secure-use guidance and mature Go projects. Reuse mechanisms rather than copying irrelevant modules. All commands used by CI are runnable locally through Makefile targets.

Required CI: formatting, vet and static analysis, unit tests with race/shuffle on supported OS/Go versions, Linux probe integration, adapter conformance, schemas and report-format tests, Python client tests, fuzz smoke tests for each untrusted decoder, module tidy, vulnerability scanning, license/dependency checks, documentation internal links, secret/privacy scan, workflow lint and static release build checks. Keep coverage requirements on decision/parser code separate from capability-dependent OS effects; target at least 85% for the pure core without gaming coverage exclusions. Each integration job has an expected scenario manifest; zero executed tests, missing required IDs or skipped baseline Docker checks fail that job. Record actual runtime architecture and distinguish QEMU from native execution. CRIU is experimental/non-gating only if unavailable is visibly reported and no clone validation is claimed. Pure-core tests cover every truth-table cell and aggregation precedence, beyond the coverage percentage. Longer fuzzing and benchmarks are scheduled; shared-runner timing is not a flaky PR gate.

Pin actions to verified full commit SHAs, declare read-only default token permissions, use persist-credentials:false, set job timeouts and cancel superseded PR runs. No pull_request_target checkout of untrusted code. Fork PRs receive no secrets or write token. Elevated CRIU jobs are isolated on ephemeral GitHub-hosted runners, with no production credentials. Never run untrusted PR code on a persistent self-hosted privileged machine. Main/release jobs alone may request narrowly scoped attestation/release permissions. Release jobs rebuild the protected reviewed source revision and protected tag, never execute PR-produced artifacts or caches, and do not use workflow_run to bridge untrusted events into publishing. CRIU jobs never receive write or OIDC authority. Local release rehearsal validates the source identity, required check manifest and artifact origins; actual attestation verification is a separate post-publication check.

Pin Go versions and container digests; maintain them through Dependabot and explicit updates. Cross-build static guest binaries for Linux amd64/arm64 and controller binaries for supported operating systems. Use trimpath, buildvcs=false, GOTOOLCHAIN=local, fixed version metadata, CGO_ENABLED=0 and explicit architecture tuning. Compare builds in two clean source directories with different absolute paths and independent caches. Inspect ELF headers for architecture, interpreter and dynamic dependencies. Claim reproducible binaries only initially; do not claim reproducible archives without normalized entry order, ownership and timestamps. Store the exact build-input manifest and artifact hashes. Release assets include SHA256 checksums, license, version output and build provenance. A release/tag is created only after local checks and the published commit's required CI pass. No first-release claim depends on an unavailable provider test.

Repository settings after local validation: public under deavgprime, squash merges, delete merged branches, no wiki, issue forms, private vulnerability reporting if supported, read-only workflow defaults, secret scanning/push protection where available, required CI checks and no force pushes on main. Do not lock the sole maintainer out with an impossible approval requirement. Capture unsupported GitHub settings explicitly.

## Plan review gate and implementation order

1. Finish scenario inventory, compatibility boundaries, protocol and privacy plan.
2. Independent adversarial design review. Reviewer receives this plan and the relevant source evidence, without instructions to agree. Request severity-ranked correctness, scientific-validity, security, portability, maintenance, integration and CI findings.
3. Resolve every actionable finding in a traceable disposition log outside the public tree; update this plan. Re-review substantive design changes before implementation.
4. Implement pure contract model, strict parsers, evaluator and output encoders with negative tests.
5. Implement owned Linux probes and cleanup, then Docker fixture orchestration. Test against retained, removed, intentionally retained and unavailable observations.
6. Implement adapter protocol, CLI, Python client and examples. Exercise cancellation, malformed output, partial initialization and concurrency.
7. Implement the resident-randomness worker and bounded CRIU experiment with controls. Record environmental blockers honestly and keep generic parser/orchestration tests separate.
8. Add schema, documentation, quality tooling and release workflows. Run local full suite, race/fuzz checks, privacy scan, reproducible build and mandatory local review of every product file, test, workflow, public fixture and wording. Record the checked content identity and rerun affected checks after changes. An additional independent implementation review can supplement this gate.
9. Publish only locally validated source and sanitized evidence. Open focused issues/PRs for remaining actionable findings only after reproduction and local review. Observe CI, fix failures and rerun affected checks.

## Completion and claim policy

Completion means the implemented supported scenarios have explicit evidence, required local/CI checks pass, failures found in review are resolved, cleanup succeeds, docs match actual commands, and the repository contains no private runtime artifacts. Missing infrastructure or provider authorization is a reported limitation, not a reason to fabricate compatibility. Claims such as all major labs, all agents, zero false positives, exhaustive isolation, proven randomness independence and unique worldwide are prohibited without corresponding evidence.

The quality bar is a useful, maintainable tool with reproducible boundaries. A portable combination of checks may be useful despite prior art; publication novelty is a separate research question.

## Primary references

- Go module organization: https://go.dev/doc/modules/layout
- GitHub Actions secure use: https://docs.github.com/en/actions/reference/security/secure-use
- GitHub build attestations: https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations
- GitHub runner capabilities: https://docs.github.com/en/actions/reference/runners/github-hosted-runners
- Docker Kit TCK contract: https://github.com/docker/sandbox-kit-spec/blob/ef96daf4ddccfc39014a379e749336c8190eb22e/docs/spec/conformance.md
- Firecracker clone randomness: https://github.com/firecracker-microvm/firecracker/blob/cc139d86ca393bedd57760e34ee97fa281a5ecae/docs/snapshotting/random-for-clones.md
- Reported userspace repetition: https://github.com/nodejs/node/issues/66880 (reported evidence, not our reproduction)
- CRIU command reference: https://github.com/checkpoint-restore/criu/blob/3ce556b7e8291c1bfdca974962f6282d7802b69f/Documentation/criu.txt
- Inspect sandbox extension interface: https://inspect.aisi.org.uk/extensions-sandboxes.html
- Harbor environment interface: https://github.com/harbor-framework/harbor/blob/main/src/harbor/environments/base.py
- Groundhog sequential isolation: https://groundhog.mpi-sws.org/
- Go Linux syscall wrappers: https://pkg.go.dev/golang.org/x/sys/unix

Related issue reports are evidence of a particular configuration, not proof of affected vendor populations. Pin exact source/tool versions in test evidence and keep a clear distinction between inspected, simulated, executed and unavailable checks.

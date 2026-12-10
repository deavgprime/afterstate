# Lab lifecycle challenges and validation

Afterstate addresses a specific part of evaluation and reinforcement-learning infrastructure: checking declared state transitions and refusing unsupported conclusions. It does not solve every problem faced by a lab. This matrix separates reported workflow problems, mechanism tests, and limits. A historical issue motivates a test; it is not proof that every current platform release has the same defect.

## Reported problems

| Challenge and affected workflow | Source | Relevant check and limit |
| --- | --- | --- |
| Reusing environments reduces provisioning work but requires explicit cleanup between trials | [Harbor reuse proposal](https://github.com/harbor-framework/harbor/issues/571) | Visible-only and all-file deletion are tested against broad and file-only contracts. These fixtures do not certify an arbitrary warm pool. |
| An invocation times out while detached work continues into another step | [Harbor timeout survivor report](https://github.com/harbor-framework/harbor/issues/3967) | Cancel an actual framework command that created resident helpers, then observe the surviving owned state. Removal fails and intentional retention passes. This tests cancellation semantics, not a complete multi-step trial. |
| Interrupted teardown leaves resources behind despite a reassuring lifecycle message | [Harbor teardown report](https://github.com/harbor-framework/harbor/issues/4658) | Inject a successful stop response without stopping the real container. Independent discovery must reject it, remove only that owner and leave a peer intact. This is a controlled fault, not a reproduction of the reported bridge leak. |
| A slow model command and an unavailable environment can receive similar error treatment | [Inspect timeout-classification issue](https://github.com/UKGovernmentBEIS/inspect_ai/issues/5894) | Incomplete observations, operation errors and cleanup errors must not yield a pass. Afterstate does not assign model rewards or diagnose every timeout cause. The linked issue is historical and closed. |
| Branching or regrading requires a defined starting state, preservation policy and lifecycle evidence | [Harbor snapshot proposal](https://github.com/harbor-framework/harbor/issues/4526) | Reset, retained-state, new-environment and process-clone contracts are separate. Local recreation tests are not VM snapshot tests. |
| A snapshot can copy userspace random-generator state | [Firecracker clone-randomness guidance](https://github.com/firecracker-microvm/firecracker/blob/main/docs/snapshotting/random-for-clones.md) | Actual CRIU-restored resident workers, reseeded controls, fresh workers and explicit replay controls test aligned block repetition. Distinct samples do not establish cryptographic independence. |

## Required mechanism controls

| Risk | Reproduction and oracle | Executable evidence |
| --- | --- | --- |
| Hidden files survive a superficial reset | Delete visible files only. Require each hidden file and remaining IPC probe to fail removal. | Native Docker suite and both framework suites |
| File deletion leaves non-file state | Delete all owned files. Require shared memory, queues and live helper state to fail the broad reset contract. | Both framework suites; native Docker separately terminates its helper |
| Intentional state retention is called a bug | Evaluate retained state under a retention contract and file cleanup under a file-only contract. Both must pass. | Native Docker and both framework suites |
| Denied access is treated as absence | Remove directory access and DAC override capabilities. Both cache probes must be inconclusive with exit 3. | Both framework suites |
| Cancelled work is assumed dead | Start resident helpers inside the cancelled invocation. Confirm all 11 markers before and after cancellation. Removal has 11 failures; retention has 11 passes. | Both framework challenge suites |
| Cleanup success is trusted without checking resources | Replace only the test session's stop method with a no-op. Disposal must raise, emergency cleanup must remove that owner, and the peer must remain reachable. | Both framework challenge suites |
| Concurrent sessions interfere | Keep two actual environments alive, dispose one and verify every marker in the other. Reject a receipt spliced from the peer. | Framework challenge suites and native concurrent Docker controls |
| Retry or destination identities are mixed | Change the attempt or generation of a receipt from an actual run. Require invalid-input exit 2 and no fabricated findings. | Framework challenge suites and Go binding tests |
| Transport loses or corrupts evidence | Remove a required observation, introduce duplicate JSON keys, or truncate an actual evidence record. Missing coverage exits 3; malformed records exit 2. | Framework challenge suites, parser tests and fuzz targets |
| An unavailable probe or failed operation becomes a pass | Inject unavailable and denied observations, unknown and failed transitions, and unknown and failed cleanup. Assert exact per-probe status, counts and exit precedence. | Framework challenge suites and complete evaluator truth tables |
| A different object is confused with the original | Mutate and replace files, test symlinks, reused identity and changed namespaces. Replacement or unobservable identity must remain inconclusive. | Native file, process, descriptor and namespace regression tests |
| The diagnostic changes the queue it inspects | Verify empty messages, payload and priority after inspection; force restoration failure. Failure cannot pass. | Native queue tests and real Docker queue retention |
| Uploaded evidence or executables are inaccessible | Force mismatched guest ownership on a private executable. Require permission failure, normalize ownership and require successful execution. | Harbor live transfer regression in every allocation |
| Cancellation loses ownership or recovery intent | Interrupt allocation and restoration dispatch, lose an allocation response and repeat recovery. Require acknowledged interruption and no remaining owned resources. | Native Docker, executable-adapter failure matrix and CRIU recovery suite |
| A clone result has invalid provenance | Supply repeated handles, wrong snapshots, missing warm state or sample sequences. Reject invalid geometry and provenance. | Clone evaluator tests and actual CRIU controls |
| Reports leak diagnostics or mislead CI consumers | Validate fixed-vocabulary JSON, JUnit and SARIF, private native-output capture and hostile-input sentinels. | Format, privacy and platform-output regressions |

The challenge runner emits 15 verdict cases per framework. The first three use measured resident state; the remaining cases deliberately corrupt or remove parts of that evidence. The live disposal fault and peer-ownership checks must succeed before any summary is emitted. They are mandatory even though a failed-disposal exception is not itself an audit report. The runner checks exact findings, counts and execution status, not merely a nonzero exit code.

For the cancelled-resident removal control, the evidence deliberately represents a caller asserting that cancellation completed a reset. The measured surviving markers must refute that assertion. A separate transition-error control represents an interrupted operation honestly and requires execution-error exit 2. Neither control treats the timeout as a model-quality score.

## Run the challenge controls

Install the pinned framework requirements as described in [platform validation](platform-validation.md), build the binary, and run:

```sh
python tests/integration/platforms/challenges.py --platform inspect \
  --binary dist/afterstate --workdir /tmp/afterstate-inspect-challenges
python tests/integration/platforms/challenges.py --platform harbor \
  --binary dist/afterstate --workdir /tmp/afterstate-harbor-challenges
```

Use the Python environment that contains the selected framework. Each work directory must be new and outside the checkout. Raw framework output, object identities and evidence remain private. Required CI uploads only normalized reports. A missing prerequisite, skipped control, leaked allocation or unexpected verdict fails the job.

## Boundaries that remain unverified

Hosted providers, Kubernetes warm pools and Firecracker VM restores require separate live integrations. These tests do not certify those systems. Arbitrary application memory, GPU state, inference-server caches, remote model sampling, network-policy enforcement, tenant isolation and benchmark reward contamination are outside the current detection claim. The process probes check owned fixtures, not every process an agent might start. Shifted random-stream overlap is also outside the aligned-block detector.

Resource exhaustion, dataset errors, reward design, model-rate limits and scheduling throughput matter to labs, but Afterstate is not a solution for them. A pass means that all required observed predicates in the selected contract held, within the tested scope. It is not proof that an environment is universally clean or that a model result is scientifically valid.

## Full workflows and external application state

The [complete framework suites](platform-validation.md#complete-inspect-evaluations) additionally exercise actual Inspect evaluations and Harbor multi-step trials. They keep deterministic task rewards separate from transition and cleanup verdicts, including per-sample and per-step failures that an overall summary can obscure.

The [SQLite reference suite](application-state.md#sqlite-reference-collector) covers a separate boundary: a workspace reset can pass while an external logical record survives. Its 27 controls distinguish live database operations, injected failures and evidence-binding rejection. This is one owned SQLite record, not arbitrary application memory, browser state or a private lab backend.

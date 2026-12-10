# Scenario coverage

The [implementation plan](implementation-plan.md) defines R01-R20, C01-C08, S01-S05, I01-I04 and Q01-Q02. Each case requires an oracle. A nonzero process exit alone does not prove a detector found its intended failure.

The [lab challenge matrix](lab-challenges.md) connects reported infrastructure problems to required live and fault-injection controls, with explicit limits.

| Area | Executable checks |
| --- | --- |
| Visible/hidden files, shared memory, queues, unlinked FD and helper service | `tests/integration/docker.py`: no-op, visible-only and all-file controls |
| Correct file removal | File-only contract after fixture cleanup |
| Intentional retention | Pause/resume and persistent-volume contract |
| New destination state | Replacement-container contract |
| Zombie versus live helper | File reset kills the helper; FD/service checks must become absent |
| Concurrent runs | Two simultaneous owned sessions, independently reconciled |
| Cancellation | SIGTERM after allocation, at restoration dispatch, and repeated termination during cleanup; acknowledged interruption, expected exit status and repeated recovery |
| Lost allocation response | Executable adapter creates then exits before responding; phase-failure matrix and repeated recovery |
| Stale/invalid evidence | Go truth tables, malformed corpus, phase binding and fuzz targets |
| Ownership ambiguity | File mutation, replacement, symlinks, unlinked FD identity and process identity tests |
| Reused or unavailable identity | File lifetime metadata, stale process identity and IPC/network namespace changes remain inconclusive |
| Queue inspection | Empty messages, payload and priority survive inspection; failed restoration cannot pass |
| Blocking and malformed inputs | FIFO journals and executable inputs rejected, duplicate Docker observation fields rejected, offline input waits terminate on the first signal |
| Clone provenance | Duplicate handles, wrong snapshots, missing warm state and missing sequences rejected |
| Actual copied resident state | Pinned CRIU dump and four restored continuations |
| Reseeding and fresh-worker controls | Python reseeding, unchanged OpenSSL and kernel controls, four fresh workers |
| Report interoperability | JSON Schema, common JUnit dialect and official SARIF schema validation |
| Privacy | Fixed-vocabulary report types and sentinel rejection paths |

The Docker integration runner requires its complete nine-case manifest and checks each probe's expected status. It cannot succeed by skipping every test or substituting the wrong passing probes. Interruption checks reject already-exited children and require a recorded cancellation acknowledgment. The restoration test targets the dispatch boundary; it does not establish that the signal arrived inside the kernel restore operation. The CRIU fixture returns a nonzero result when restoration is unavailable or an experiment fails; this cannot satisfy the clone coverage claim.

Core verdict tests cover every observation/expectation cell. Metamorphic tests verify order and generated-identity invariance, and that removing required evidence cannot create a pass. Coverage percentages supplement these checks; they do not prove exhaustive corner-case coverage.

Known scope limits include shifted PRNG stream overlap, kernel RNG restoration, remote model sampling, arbitrary queue concurrency, same-privilege adversarial replacement, power-loss cleanup without later recovery, and live cloud-provider behavior. These are not passing checks.

## Scenario crosswalk

| Plan IDs | Evidence and scope |
| --- | --- |
| R01-R12 | Real Docker controls with expected per-probe outcomes and counts, including resume, replacement, persistent volume and surviving IPC |
| R13-R15 | State truth tables, safe-file and process-identity regressions; runtime access checks remain authoritative |
| R16, R19-R20 | Strict parser corpus, phase binding, invalid/duplicate observations, missing required evidence and fuzzing |
| R17-R18 | Adapter phase-failure matrix, lost create response, real cancellation and concurrent Docker runs |
| C01 | Actual Python workers reset to the same explicit seed and compared, plus replay-contract evaluator tests |
| C02-C05 | Four fresh workers, eight actual restored continuations, Python reseeding, separate Python/OpenSSL/kernel observations |
| C06-C08 | Provenance/geometry rejection, shifted-overlap limitation, aligned-pair truth tables and constrained report reasons |
| S01-S03 | Anchored reads/writes, hostile command output, bounded execution, cancelled cleanup, retained recovery intent |
| S04 | Real queue retention controls and injected restoration failure/priority-preservation regression |
| S05, I01-I04 | Fixed public schema, privacy rejection, CLI/API parity, executed clients, JUnit/SARIF parsing and required-capability rejection |
| Q01 | Six compiled targets, independent clean binary rebuild comparison and ELF linkage inspection |
| Q02 | Required native CI jobs. Their execution results must be checked separately from local compilation |

The fixtures do not enumerate every possible kernel, runtime, cloud or concurrent application state. An unsupported environment needs its own adapter and measured coverage before compatibility is claimed.

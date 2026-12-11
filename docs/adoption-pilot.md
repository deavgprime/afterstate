# Local framework adoption pilot

This pilot checked ordinary deterministic tasks through installed Inspect and Harbor integrations, keeping task correctness separate from lifecycle results. All 108 Inspect sample executions and 36 Harbor oracle trials completed correctly. The clean runs left no tracked owned containers, preserved an unrelated peer and produced no unexpected admission holds.

These are results from one local Linux amd64 Docker environment and pinned framework versions. They are not model evaluations, cloud compatibility results or evidence of universal isolation. Interruption controls are reported separately below.

## Workloads and checks

Inspect 0.3.297 ran a CSV aggregation task with exact expected output, score and metadata checks. Three repetitions each compared 12 serial samples in a native baseline, audit-only integration and enforced serial disposal integration. The order rotated between repetitions. All serialized task outcomes matched across modes and repetitions. Each mode used fresh containers; enforced mode additionally required closed admission and 12 verified disposals per repetition.

Harbor 0.28.0 ran three batches of 12 serial CSV aggregation trials with its built-in oracle agent and verifier. All 36 returned the expected reward without trial exceptions. Each batch ended with closed admission, 12 verified disposals, no failed or unknown disposals, and independent owned-absence verification. Repeated recovery checks after the clean batches also completed. No native Harbor baseline was measured.

The drivers validated installed wheel provenance and used isolated consumer environments. The tasks needed no model credentials or cloud accounts. A correct answer alone was insufficient to pass the lifecycle checks.

## Inspect timing

Each value below is elapsed time for a batch of 12 serial samples. Inspect timing includes the evaluation call and immediate mode-specific result/admission assertions. It excludes the subsequent independent absence checks and peer assertions, so it is not a complete test-harness duration or pure framework API latency.

| Repetition | Native baseline | Audit-only | Enforced disposal | Audit increment over matched baseline | Enforced increment over matched baseline |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 65.99 s | 106.35 s | 155.19 s | +40.36 s (+61.2%) | +89.20 s (+135.2%) |
| 2 | 57.61 s | 107.63 s | 193.66 s | +50.01 s (+86.8%) | +136.05 s (+236.1%) |
| 3 | 56.33 s | 108.81 s | 157.85 s | +52.49 s (+93.2%) | +101.52 s (+180.2%) |

The median batch times were 57.61 s, 107.63 s and 157.85 s respectively. The median matched increments were 50.01 s for audit-only and 101.52 s for enforced disposal. The added cost is substantial for this small deterministic task. These three repetitions do not establish a population estimate, a performance guarantee or overhead for longer model-driven evaluations.

Harbor's three enforced batches took 90.84 s, 99.25 s and 119.10 s, with a median of 99.25 s. Those measurements cover the wrapper evaluation call. Without a matched baseline, they do not quantify Harbor integration overhead.

An earlier Inspect attempt was deliberately interrupted when unrelated media rendering overlapped the timing window. It is excluded from the counts, parity result and timings above. Completed timing batches ran separately from media rendering.

## Interruption controls

All four controlled interruption cases passed: Inspect and Harbor, each interrupted during a guest command before output and after output existed. Before interruption, public verification refused the active controller. Each forced interruption left one owned allocation, making recovery necessary.

| Framework | Checkpoint | Owned before recovery | Owned after recovery | Recovery/verification cycles | Next task entered |
| --- | --- | ---: | ---: | ---: | --- |
| Inspect | Processing, output absent | 1 | 0 | 2 | No |
| Inspect | Output produced | 1 | 0 | 2 | No |
| Harbor | Processing, output absent | 1 | 0 | 2 | No |
| Harbor | Output produced | 1 | 0 | 2 | No |

Every case preserved the unrelated peer and its marker. Recovery ran through the public interface from a base-only environment containing neither framework. The installed package source and wheel identity matched the framework environments. Both recovery calls completed, and independent verification confirmed absence after each call. The original status/result and admission bytes remained unchanged, with exactly one workload entered.

In all four cases, the durable original status was still `pending` and its result was null. These controls establish preservation of a pending original outcome, not preservation of an already committed score. Recovery did not invent that missing result or reopen admission. The checkpoints were deliberate fixture pauses, not naturally occurring production crashes.

## Provenance

The tested development artifacts were associated with source revision `608d59d78511383d2bde690c061743156637a9cc`, not an unqualified claim about later main-branch revisions. Afterstate was `0.1.0.dev0`; the core was built with Go 1.27.5 for Linux amd64. The artifact manifest records verification of 21 wheel source files. Both clean-run results and the interruption result carry the same source, binary and wheel identity. All recorded driver/helper/task fixture hashes were checked again during report preparation.

| Artifact | SHA-256 |
| --- | --- |
| Core binary | `7b3201c984ceddcdb17f277a563e023ee95390d72dff30b7c0af2e3e865d0f9f` |
| Python wheel | `12d71fb40aafa69554648d2f4dffb70c64a89b9cf4fea3714260c3d374fc2aea` |
| Inspect pilot driver | `bb1abfb4f700bce2f7bdc6eee9661827b2af48f3dbfbc7fc88d206b842947897` |
| Inspect helper | `f81430c131015dcd672abbc6e620e081cdcef7ce912145649db791ff73594b58` |
| Harbor pilot driver | `f227041ae31e09be3e269b09d0daf7539d63460f9b494bccba89eda679af5b37` |
| Harbor helper | `927769afa86c745b1ea14951b0f14c7ed6dcd46fdb4c31d72d36335d3a08c61a` |
| Interruption driver | `663540c7384e8b52e081047d7b26826522cc6987f8972434cef49026f2bf5a66` |

Hashes identify the tested artifacts; they do not replace a published reproduction bundle. The standard [Inspect example](inspect.md#install-and-run) and [Harbor example](harbor.md#runnable-offline-example) explain the supported integration path. Raw framework logs, ownership journals, host paths and runtime identities remain private.

The pilot establishes correct task outcomes and declared lifecycle behavior for these fixtures. It does not establish arbitrary framework compatibility, long-running production reliability, same-container warm reuse, distributed admission, model quality or an acceptable overhead budget for every adopter.

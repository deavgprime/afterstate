# Adopting Afterstate safely

Afterstate is designed to make missing lifecycle evidence visible and to hold subsequent work when the supported disposal requirement cannot be established. Its guarantees depend on a trusted controller, the documented local runtime, and intact private ownership journals.

## What an adopter can rely on

| Situation | Supported behavior | Limit |
| --- | --- | --- |
| Prior owned container survives disposal | Hold the next task and record failure | This covers owned allocations on the original daemon |
| Observation is unavailable or an operation is uncertain | Hold subsequent work | Unknown is not evidence that resources are absent |
| Required journal update fails | Do not qualify successful completion | Preserve the directory for diagnosis and recovery |
| Controller is interrupted | Recover validated owned resources independently | Recovery can be delayed by an unavailable engine or unresolved operation |
| Task fails or scores incorrectly | Keep its original result or exception semantics | Cleanup success does not correct task output |
| Emergency cleanup succeeds | Record cleanup separately | Original failed or unknown admission remains unchanged |
| Monitoring reader falls behind | Report a sequence gap | Polling does not preserve every intermediate event |

These behaviors are exercised by the installed consumer and crash-recovery controls. They establish behavior for the tested configurations, not universal absence of defects or compatibility with arbitrary infrastructure. See [validation](inspect-validation.md), [Harbor controls](harbor.md#evidence-and-recovery), and [compatibility](compatibility.md).

## Trust and permissions

Run the controller and its Python environment as trusted application code. Framework hooks, agent imports and executable provider adapters can execute host code. The wrapper does not isolate that code from your machine. Keep the selected core executable, Docker client and installed dependencies trusted.

The framework adapters create disposable owned containers under their documented restrictions. They do not retrofit safety onto an arbitrary existing container or accept every framework configuration. Unsupported mounts, services or execution features must be rejected rather than silently bypassing the wrapper. Review the specific [Inspect](inspect.md) or [Harbor](harbor.md#supported-subset) limits before adoption.

Docker access carries host-level operational authority. An explicitly addressed Unix socket constrains configuration, but a socket can be a proxy and does not prove physical locality. Afterstate does not protect against a compromised Docker daemon, malicious root code, guest escapes or privileged host access outside the cooperating adapter.

## Keep recovery evidence private

Create a new private directory outside the repository for each evaluation. Retain it until cleanup is verified. It contains operational identities, ownership receipts, framework logs and local paths. Do not commit it, upload it as a public CI artifact, or mount it into an untrusted workload.

| Data | Handling |
| --- | --- |
| Original Inspect logs and Harbor results | Private task data; may contain prompts, commands, paths and outputs |
| Ownership and admission journals | Private recovery evidence; preserve during interruption handling |
| Recovery guidance and argument vectors | Private operational instructions containing local paths |
| Validated normalized reports and live snapshots | Fixed-vocabulary projections; review your surrounding export pipeline |
| Fixed-label Prometheus output | No task or environment identifiers in labels; export through your own monitoring service |

Afterstate starts no telemetry upload or metrics listener. This does not sanitize arbitrary framework output or your own callbacks. Do not treat the entire process stdout stream as a public metrics endpoint.

## Admission remains inside the wrapper

Call the supported wrapper as the execution boundary. Do not turn a `verified` report, metrics sample or `ready` snapshot into an external scheduling permit. These observations can become stale and do not represent exclusive authority over an environment.

A quarantined run cannot be reopened by recovery. Keep the original outcome, verify disposal, and create a new run. Do not edit a journal to reset a gate or delete the directory to evade an active-controller refusal.

If a deployment needs warm reuse of the same container, cloud providers, multiple controllers or a distributed scheduler protocol, that deployment is outside the supported admission interface. It needs separate implementation and validation.

## Recover within the ownership boundary

Verification checks absence without removal. Recovery validates the original daemon and ownership and targets only that run's owned allocations. Both refuse an active controller. They do not require Inspect, Harbor or the Go executable, but they do require the installed base package and usable ownership evidence.

Use returned recovery argument vectors directly with a process API. Do not interpolate them into a shell command. If admission metadata is damaged but the ownership journal is intact, the direct recovery command remains the documented fallback. Recovery does not rebuild admission metadata or mint a new permit.

The detailed [safety and privacy model](security.md) additionally covers probe ownership, queue restrictions, process identity and the separate CRIU fixture. CRIU's capability requirements are not requirements of the normal framework examples.

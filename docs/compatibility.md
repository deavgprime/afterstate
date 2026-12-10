# Compatibility

| Feature | Implementation boundary | Verification requirement |
| --- | --- | --- |
| Offline reset evaluation | Linux, macOS, Windows | Native Go tests in CI |
| Offline process-clone evaluation | Linux, macOS, Windows | Native Go tests in CI |
| Offline application record evaluation | Linux, macOS, Windows | Native Go tests, strict separate schema and report-format checks |
| SQLite reference collector | New owned disposable database on Linux amd64/arm64 | [Application controls](application-state.md#sqlite-reference-collector) in native Docker jobs |
| JSON, JUnit, SARIF | Same controller targets | Schema and parser checks |
| Docker orchestration and recovery | Linux amd64/arm64, local Unix engine | Native Docker scenario manifest |
| Executable adapters | Linux, trusted executable with reconciliation | Protocol and failure-injection tests |
| Guest probes | Linux amd64/arm64 | Required syscall/namespace access; explicit unavailable results |
| Actual CRIU restoration | Pinned Linux fixture, initially amd64 | Successful dump, four distinct continuations and controls |
| Firecracker or VM snapshots | Unverified | Requires a separate actual VM test |
| Cloud accounts and providers | Unverified | No live account tests in this project phase |
| Inspect AI 0.3.297 | Local Docker environment API, Linux amd64 | [Eight required framework controls](platform-validation.md) |
| Installed Inspect consumer | Python 3.11/3.12, Inspect 0.3.297, owned local Linux amd64 Docker | [Artifact-only consumer and recovery controls](inspect-validation.md) |
| Inspect AI 0.3.297 workflows | Actual local Task, solver and scorer execution, Linux amd64 | [Complete evaluation controls](platform-validation.md#complete-inspect-evaluations); no model calls |
| Harbor 0.28.0 | Local Docker environment API, Linux amd64 | [Eight framework controls and ownership regression](platform-validation.md) |
| Installed Harbor admission | Python 3.12, Harbor 0.28.0, owned offline Linux amd64 Docker | [Serial disposal, cancellation, uncertainty and recovery controls](harbor.md); no model calls |
| Harbor 0.28.0 workflows | Actual local multi-step Trial, deterministic agent and verifier, Linux amd64 | [Complete trial controls](platform-validation.md#complete-harbor-trials); no model calls |

Inspect's exec/read/write methods and Harbor's environment interface can transport the guest binary and its private receipts. An integration also needs lifecycle completion, ownership, cancellation and recovery. These requirements are not supplied by an exec wrapper alone. Output truncation must fail parsing rather than silently remove evidence.

The schema and subprocess interface are model-independent. That does not mean every model, agent framework or provider has been tested. Native and emulated execution are separate categories. The repository's CI results, not a cross-build alone, determine which target has execution evidence.

File probes require Linux `statx` birth-time metadata to confirm that an observed file is the original object. If the filesystem cannot supply this lifetime identity, an existing file remains inconclusive even when its contents match. Queue and helper-service probes also require continuity of the relevant IPC or network namespace. A changed namespace is inconclusive for reset or resume; an explicit recreation contract evaluates the declared destination instead.

Sources: [Inspect extension interface](https://inspect.aisi.org.uk/extensions-sandboxes.html), [Harbor environment interface](https://github.com/harbor-framework/harbor/blob/49eae778380cee95ce66a8e3ba70d8ae927b0a01/src/harbor/environments/base.py).

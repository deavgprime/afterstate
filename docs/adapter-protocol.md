# Executable adapter protocol

Adapters let a trusted provider integration use the same evaluator. They are invoked as executables, with one JSON request on stdin and one JSON response on stdout. No shell interpolates the request. Stateful execution is supported on Linux only.

```sh
dist/afterstate adapter --disposable --adapter /absolute/path/to/adapter \
  --workdir /tmp/afterstate-adapter-001 --contract profiles/reset-all.json
```

The schema defines `AdapterRequest` and `AdapterResponse`. Every field is required, including empty arrays. Version is `afterstate/adapter/v1`. Responses must repeat the request ID, session ID and operation exactly. A response status of `complete` means the operation has finished, not merely been accepted. Asynchronous providers must wait for completion within the request deadline.

Operations are `capabilities`, `create`, `prepare`, `reset`, `resume`, `recreate`, `observe`, `cleanup`, and `reconcile`. Capability negotiation must include creation, preparation, the requested transition, observation, cleanup and reconciliation before allocation begins. Unsupported operations return `unsupported`; other unsuccessful operations return `error` or `unknown`.

The session is the ownership and idempotency token. An adapter must use it to recover allocations whose creation response was lost. Repeated creation for that session must not allocate duplicates. `cleanup` removes only resources owned by that session. `reconcile` reports the number of remaining owned allocations. Cleanup is not complete until reconciliation reports zero. Request IDs identify individual calls; they do not independently guarantee exactly-once side effects.

The generation is a canonical lowercase 32-character hexadecimal alias for a concrete environment generation. `prepare` returns observations from successful marker readback. `observe` returns post-transition observations. Reset and resume keep the generation; recreate changes it. The adapter must bind aliases to real provider handles in its private state, not invent a fresh alias to hide a reused environment.

The built-in guest protocol assumes an exclusively owned disposable environment. A provider adapter must establish equivalent fixture ownership and readback before returning preparation evidence. It must not translate permission errors into absence. A wrapper around a framework's exec method alone does not implement these obligations.

Requests and responses are bounded to 1 MiB; each invocation has a 30-second deadline. The session has a five-minute deadline and independent bounded cleanup. Adapters must not daemonize or leave their process group. Their stdout is machine-readable only. Raw stderr is not included in public reports. Private provider diagnostics must be stored by the adapter in a private destination selected by its operator.

Recovery uses the original executable identity, contract fingerprint, session and local work directory:

```sh
dist/afterstate recover --disposable --adapter /absolute/path/to/adapter \
  --workdir /tmp/afterstate-adapter-001 --contract profiles/reset-all.json
```

Adapters are trusted integration code, not a security boundary. Afterstate can reject inconsistent receipts; it cannot attest that a dishonest adapter actually restored a process or removed an allocation. The Go API and offline CLI label their input as supplied evidence for this reason.

Unknown fields, duplicate keys, invalid Unicode, null required values and unsupported protocol versions are rejected. Additive fields require a negotiated protocol version change. Clone measurements use a separate evidence format; the initial executable lifecycle adapter does not advertise a general snapshot API.

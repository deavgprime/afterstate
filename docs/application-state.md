# Application record checks

Application evidence describes one owned synthetic database record. Its store identity is independent of the execution workspace. Recreating an agent workspace does not establish that a database row was removed.

The separate `afterstate/application/v1` contract supports `reset` with `remove`, or `resume` with `retain`. It does not extend the OS probe vocabulary. Removal means that the registered logical record is absent at its key in the same verified store. It does not mean that database pages, logs, backups or replicas were erased.

## Evaluate supplied evidence

```sh
dist/afterstate evaluate-application \
  --input examples/evidence/application-removed.json
```

The committed example is synthetic. Select `--format junit` or `--format sarif` for CI consumers. The [application schema](../schemas/afterstate-application-v1.schema.json) describes the closed JSON format. The evaluator additionally checks contract fingerprints, receipt identity, phase order and report consistency.

The [Python client](../examples/python/client.py) accepts `application=True`. It returns violations and incomplete results as reports; callers must inspect `exit_code`. Go callers can use `audit.DecodeApplicationEvidence` and `audit.EvaluateApplication`.

## Bind a check to the active attempt

The offline command evaluates supplied evidence. It does not authenticate its source or detect replay of a complete, internally consistent prior document.

An integration must register the expected session, attempt, contract fingerprint, store and record before collection. Go integrations pass that independent ledger entry to `audit.EvaluateApplicationFor`. Do not construct the expected entry from the document being checked. Other clients must enforce the equivalent comparison before invoking the CLI.

Receipt observations separate store continuity from record state. A matching preparation, completed transition, verified store and observed absent record are necessary for removal to pass. A different store, unavailable query, denied access or missing observation cannot become a successful empty result. An altered marker still fails removal; a different record incarnation at the same key remains inconclusive.

Cleanup is a separate required phase. Until cleanup completes, the report cannot establish final success, even if its individual record predicate passed. Public output contains fixed findings and counts. Store aliases, keys, markers and raw backend errors remain in private evidence.

## Collector requirements

A collector is trusted code responsible for its observations. It must verify store continuity independently of a workspace identifier, query the exact registered key before comparing record ownership, and read committed current state. A stale transaction can otherwise miss a committed change. A wrong empty store can otherwise look like successful removal.

Reset operations and cleanup must affect only owned fixtures. A separate peer should survive both. Browser storage, arbitrary backend APIs, other database engines and private lab systems require their own tested collectors. The evidence format alone is not proof of compatibility.

## SQLite reference collector

The [standard-library Python collector](../examples/python/sqlite_probe.py) creates a new private disposable database. It does not attach to an existing application database. Its `prepare()` method returns evidence and an independently registered expected binding; `observe()` reads the current marker. Call `evaluate_for()` only with the expected binding saved before the operation. Keep cleanup pending until owned fixture removal is independently verified.

Setup exclusively owns the new private directory until construction returns. The collector keeps the connection that creates and confirms the synthetic guard and record. Observations read through that private connection in a fresh transaction, so a temporary pathname replacement cannot redirect a query to an empty copy. Separate connections perform controlled mutations; each observation sees completed commits without retaining an earlier read transaction. Original directory and file checks still make a lasting replacement inconclusive. These checks do not authenticate an inode against hostile same-user changes during setup.

The fixture supports completed operations in SQLite's default rollback-journal mode. WAL mode and unfinished or unknown journal files produce errors rather than removal evidence. Close all mutation connections before cleanup. Cleanup first closes the private reader, then removes registered files through the original directory descriptor. Unknown files and symlinks are preserved, and cleanup ends observation even if ownership checks prevent removal. This disposable fixture does not establish safe concurrent renaming and writing of an arbitrary database.

Run the complete Linux fixture with a fresh private work directory and the compiled binary:

```sh
python3 tests/integration/application.py --binary dist/afterstate \
  --workdir /tmp/afterstate-application
```

The required manifest has 19 live controls, five explicitly injected faults and three binding-rejection controls. Live cases cover deletion, retention, changed markers, owner/incarnation replacement, wrong and copied stores, missing or malformed data/schema, rollback and committed changes from another connection. Every target cleanup must preserve a separate peer's identity and marker. Unknown files, symlinks and partial-construction cleanup have additional local tests.

One live control performs actual Docker workspace recreation and requires all 11 OS predicates to pass. The database remains outside that workspace, so its surviving record must separately fail removal. This demonstrates a state boundary; it does not establish that an external production application was reset.

Denied access, unavailable collection, unknown transition, missing observation and false-success cleanup are injected controls, not claims of platform defects. Native Docker jobs require this suite on Linux amd64 and arm64. Raw records, paths, recovery journals and SQL errors stay private; only normalized reports are uploaded.

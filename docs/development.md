# Development and verification

The module requires Go 1.27. CI pins the exact toolchain to 1.27.5. Python tooling uses Python 3.12 and the versions in `tests/quality/requirements.txt`. Production binaries have no Python requirement; only clients and integration fixtures use Python.

Install development tools using the pinned versions in the workflows. Add the Go toolchain and tool binaries to PATH. The principal local targets are:

| Target | Purpose | Requirements |
| --- | --- | --- |
| `make test` | Race-enabled unit and adversarial tests | Go, Linux tests also use Python and a shell |
| `make coverage` | At least 85% statement coverage in `audit` | Go |
| `make integration` | Required real Docker control manifest | Local Docker, Python |
| `make clone` | Build pinned CRIU and run restored/fresh/reseeded controls | Local Linux Docker with fixture capabilities |
| `make schemas` | Examples and JSON/JUnit/SARIF validation | Python jsonschema, access to pinned official schema |
| `make python` | Python lint, formatting and fixture/release regressions | Ruff |
| `make python-package` | Wheel and source-distribution installation in isolated consumer environments | Pinned build tools from the quality requirements |
| `make python-inspect` | Inspect task composition and lifecycle contract tests | Inspect 0.3.297 |
| `make workflows` | Workflow syntax and security analysis | actionlint, zizmor |
| `make quality` | Formatting, vet, lint, tests, coverage, dependencies, schemas, fuzzing, builds | All listed language tools |

`make quality` intentionally does not hide Docker or elevated clone work inside a generic unit-test command. Run the integration and clone targets explicitly. Required CI jobs enforce their scenario manifests. A missing capability or zero executed scenarios cannot satisfy required integration coverage.

Fuzzing targets strict decoding and clone evidence validity. Reproducibility checks rebuild in two different clean directories with independent caches, a fixed local toolchain, fixed architecture tuning, disabled VCS stamping and no C toolchain. The current claim concerns binaries, not archive byte identity. ELF inspection verifies the Linux binary has no dynamic interpreter or dependencies.

Private journals, container metadata, snapshots and detailed fixture logs belong outside the repository. Public evidence consists of normalized statuses and counts. Review code, tests, workflow permissions, documentation and artifact contents before publication. After changing code or fixtures, rerun the affected checks.

The first release workflow is a trusted-source rebuild. It must not consume executable artifacts or caches from an untrusted pull request. Release tags and the source branch must be protected before publishing release assets. CI alone is not an approval to publish a release.

## Clone evidence and recovery

Select a private evidence directory outside the checkout. The fixture retains its checkpoint images, exact runtime versions, image identity, operation receipts and results after removing its containers:

```sh
python3 tests/integration/criu/run.py --binary dist/afterstate \
  --workdir /tmp/afterstate-clone-001
python3 tests/integration/criu/run.py --recover \
  --workdir /tmp/afterstate-clone-001
```

Recovery verifies the original local engine and ownership token, including allocations whose creation response was lost. The first termination signal starts or completes bounded cleanup and returns nonzero. A second signal can terminate cleanup; rerun recovery afterward. Delete private evidence only after confirming cleanup and deciding that the evidence is no longer needed. Never upload checkpoint images or journals as CI artifacts.

## Release rehearsal

From a clean committed checkout, run `python3 tests/quality/release.py --output dist/release-rehearsal`. It builds six binaries and records source identity, versions, build flags and checksums. This local command does not publish or create an attestation.

The manual Release workflow accepts an existing version tag at the current protected main revision. An active tag ruleset must restrict updates and deletions for `refs/tags/v*`. The gate requires successful push CI for that exact revision and every required native/integration job. The workflow rebuilds from source, creates provenance attestations, verifies their source revision and hosted-runner identity, and publishes checksummed assets. A successful rehearsal does not prove the remote signing/publication path has executed.

## Installed Inspect acceptance

The required Inspect consumer jobs install the same wheel in a framework environment and a base-only recovery environment. They run the [external consumer controls](inspect-validation.md) and ordinary example on Python 3.11 and 3.12. The Python 3.12 job also records [matched local overhead](inspect-overhead.md). Downloaded artifact checksums bind the binary, wheel and copied test scripts to the build. Raw task logs and ownership journals are excluded from uploaded results.

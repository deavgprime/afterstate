# Releasing and verifying releases

## What a release contains

The [release workflow](.github/workflows/release.yml) is started manually with an existing tag that points at the current `main` revision. It verifies the tag and the required CI result for that revision, then rebuilds from source with `CGO_ENABLED=0`, `-trimpath` and `-buildvcs=false`:

- six `afterstate-<os>-<arch>` binaries
- `SHA256SUMS`, `VERSION`, `LICENSE`
- `build-inputs.json`: source commit, Go toolchain, targets, flags and the full module list

The workflow creates a SLSA build provenance attestation for every file listed in `SHA256SUMS` with `actions/attest`, verifies each binary against it, and only then creates the GitHub release.

The Python package (`afterstate` in `pyproject.toml`) is built and tested in CI but is not published to PyPI or attached to releases.

## Verifying a download

Requires the [GitHub CLI](https://cli.github.com/).

```sh
sha256sum --check --ignore-missing SHA256SUMS
gh attestation verify afterstate-linux-amd64 \
  --repo haawklabs/afterstate \
  --signer-workflow haawklabs/afterstate/.github/workflows/release.yml \
  --source-ref refs/heads/main \
  --deny-self-hosted-runners
```

A successful result shows that the file was built by the release workflow in this repository from `main` on a GitHub-hosted runner. Compare the reported source commit with `source_commit` in `build-inputs.json`.

Attestations name the repository that signed them. A release created before a repository move must be verified with the owner that existed at the time.

## Cutting a release

1. Confirm the required checks passed on the `main` revision to release.
2. Create and push a protected tag `vX.Y.Z` at that revision.
3. Run the Release workflow from `main` with that tag.
4. Check the published assets with the commands above.

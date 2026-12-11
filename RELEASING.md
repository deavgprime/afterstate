# Releasing and verifying releases

## What a release contains

The [release workflow](.github/workflows/release.yml) is started manually with an existing tag that points at the current `main` revision. It verifies the tag and the required CI result for that revision, then rebuilds from the clean source revision:

- Six `afterstate-<os>-<arch>` binaries, built with `CGO_ENABLED=0`, `-trimpath` and `-buildvcs=false`.
- The `haawklabs-afterstate` Python wheel and source archive. The import package is `afterstate`.
- `SHA256SUMS`, `VERSION` and `LICENSE`.
- `build-inputs.json`, recording the source commit, Go toolchain, targets, flags, module list and Python build inputs.

Both Python artifacts pass installed-consumer tests before checksums are generated. The workflow creates build provenance attestations for every file listed in `SHA256SUMS`, verifies each listed asset against its attestation, and then creates the GitHub release. Development tags produce prereleases.

GitHub release downloads are separate from PyPI publication. The workflow does not publish to PyPI. The wheel does not bundle the core executable. See [Python installation](docs/python.md) and the [compatibility matrix](docs/compatibility.md).

Illustrative walkthrough media may be attached separately after verification against the reviewed exports and tagged SVG. Their `MEDIA-SHA256SUMS` manifest is separate from software checksums and build attestations.

## Verifying a download

Requires the [GitHub CLI](https://cli.github.com/) and `sha256sum`. Obtain the expected source commit from the protected release tag before verification. Substitute that full commit for `EXPECTED_SOURCE_COMMIT` below. Download the binary, wheel and `SHA256SUMS` from the same release into a fresh directory.

```sh
set -eu
sha256sum --check --ignore-missing SHA256SUMS
for asset in afterstate-linux-amd64 haawklabs_afterstate-0.1.0.dev0-py3-none-any.whl; do
  gh attestation verify "$asset" \
    --repo haawklabs/afterstate \
    --signer-workflow haawklabs/afterstate/.github/workflows/release.yml \
    --source-digest EXPECTED_SOURCE_COMMIT \
    --source-ref refs/heads/main \
    --deny-self-hosted-runners
done
```

The explicit asset names ensure that both intended downloads are verified even if the checksum file omits an entry. Adapt the filenames for a different release or platform. Only install or execute assets after all verification commands succeed. A successful attestation check binds the asset to the specified source commit and release workflow on a GitHub-hosted runner; it does not establish runtime compatibility.

Attestations name the repository that signed them. A release created before a repository move must be verified with the owner that existed at the time.

## Cutting a release

1. Confirm every required check passed on the exact `main` revision to release.
2. Create and push a protected tag matching `VERSION` at that revision.
3. Run the Release workflow from `main` with that tag. Do not advance `main` during publication preparation.
4. Download all published software assets. Verify the complete checksum manifest and each attestation against the expected source commit.
5. Test the downloaded wheel and source archive with the downloaded Linux core in fresh consumer environments.
6. Publish release notes describing the verified scope and any remaining limitations. Treat optional media publication and PyPI publishing as separate operations.

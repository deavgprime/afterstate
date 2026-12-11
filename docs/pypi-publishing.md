# PyPI publishing

GitHub release downloads and PyPI publication are separate. The `Publish Python package` workflow prepares the existing `v0.1.0-dev` wheel and source archive for `haawklabs-afterstate`; it does not rebuild or rename them. Future versions require a reviewed workflow update. The import package remains `afterstate`.

## One-time account setup

A project owner must configure a pending publisher through [PyPI account publishing](https://pypi.org/manage/account/publishing/), or add a publisher to an existing project they control:

| Field | Value |
| --- | --- |
| PyPI project | `haawklabs-afterstate` |
| GitHub owner | `haawklabs` |
| Repository | `afterstate` |
| Workflow filename | `pypi.yml` |
| Environment | `pypi` |

This account operation cannot be performed using the repository's GitHub token. Do not put PyPI credentials in issues, pull requests or workflow inputs. A pending publisher does not reserve the project name. See [PyPI's setup documentation](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/).

Configure the GitHub `pypi` environment to permit deployments only from `main` before enabling publication.

## Validation and publication

Run `Publish Python package` from `main` with `publish` left false first. It checks the public prerelease, verifies that its source is an ancestor of the workflow revision, downloads the two Python distributions, and verifies their checksums and source-bound GitHub attestations. Only verified distributions are transferred to the publishing job using the artifact ID produced by that run.

After account setup and a successful preparation run, dispatch the workflow with `publish` true. Only the separate publishing job receives an identity token. It uses PyPI trusted publishing and produces PyPI attestations. Existing versions are not silently skipped; inspect a partial or duplicate publication before retrying.

After publication, compare PyPI's file hashes with the verified GitHub release files and install the exact version into a fresh environment. A merged workflow or successful preparation run alone does not establish PyPI publication.

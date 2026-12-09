# Contributing

Keep changes focused and describe the observable behavior they change. Include a failing control for verdict or lifecycle changes. A missing observation must not become a pass.

Run the affected local checks before opening a pull request. See [development](docs/development.md). Use only disposable environments you own. Do not include raw journals, provider IDs, credentials, checkpoint images or private logs in issues or test fixtures.

Changes to schema fields, verdict semantics, adapter obligations or supported platforms require matching documentation and compatibility tests. Unknown fields are rejected in v1, so protocol additions need explicit versioning. Keep public examples synthetic unless a sanitized measured result is clearly identified as such.

Use concise commit titles and plain language. Preserve license and source attribution. Report security-sensitive issues through the repository's private vulnerability reporting when available.

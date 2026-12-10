# External platform validation

The platform suite creates actual framework-managed Docker environments and transfers the compiled Afterstate guest through the framework's file APIs. It reads real observations through the command API, disposes the environments through the lifecycle API, and evaluates the collected evidence with the Afterstate CLI. Container identities and raw observations stay in a private work directory. Public reports contain normalized findings only.

## Inspect AI

The tested integration uses Inspect AI 0.3.297 and its `DockerSandboxEnvironment` lifecycle, execution and file-transfer methods on Linux amd64. Install its dependencies in a separate Python 3.12 environment:

```sh
python3 -m venv /tmp/afterstate-inspect-venv
/tmp/afterstate-inspect-venv/bin/pip install -r tests/integration/platforms/requirements-inspect.txt
make build
/tmp/afterstate-inspect-venv/bin/python tests/integration/platforms/inspect_runner.py \
  --binary dist/afterstate --workdir /tmp/afterstate-inspect-evidence
```

Use a new private work directory outside the checkout. Docker must be available at the explicit local Unix socket. The runner does not use a remote Docker context. Each test creates its own labelled container with networking disabled, bounded resources and no host mounts. It does not use an existing application environment.

| Control | Required result |
| --- | --- |
| No cleanup under reset contract | All 11 markers violate removal |
| Visible-file deletion | Three visible files pass; eight remaining probes fail |
| All-file deletion, broad reset contract | Six files pass; three IPC and two live-process probes fail |
| All-file deletion, file-only contract | All six required file probes pass |
| Retained session | Successive commands preserve all 11 markers under a retention contract |
| Denied cache observation | Both cache probes are inconclusive and the CLI exits 3 |
| New environment | All 11 destination probes pass after separate allocation and source disposal |
| Interrupted command | A running command is cancelled through the framework; the audit exits 2 and disposal is verified |

File cleanup uses ordinary `find` commands through the framework, rather than Afterstate's built-in reset fixture. Denial uses actual directory permissions with DAC override capabilities removed. Cancellation waits for a guest readiness marker, so an already-exited process cannot satisfy the control. Environment generation aliases are derived from discovered container identities.

The runner checks exact per-probe outcomes and exit codes. Cleanup is complete only after the framework stops the environment and independent discovery finds no owned containers. Emergency removal of a leaked container keeps the integration result failed. Only the normalized JSON summary is uploaded by CI. Detailed framework diagnostics and operational receipts remain private.

This verifies the specified local environment API, including its real container lifecycle. It does not measure model performance, run remote inference, certify every Inspect task or test hosted providers. The retained-session control is continuity across commands, not a suspend/resume API claim. Recreation is a new environment, not a process snapshot clone. The separate CRIU suite covers actual resident-process restoration.

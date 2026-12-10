# Local Inspect timing check

`tests/quality/inspect_overhead.py` measures the complete baseline Inspect call and the complete public `afterstate.inspect.evaluate_async` call. The audited time includes compatibility and ownership checks, guest preparation and observation, independent disposal verification, core evaluation, and durable result finalization. Independent verification by the measurement script runs outside both timers. Baseline Compose files are written before its timer; the audited API creates its own files within its timer.

Both modes run the same deterministic task: two samples double integers and receive scores of 7 for exact answers. They use Inspect's mock model without model API calls. Each sample gets a fresh container with the same digest-pinned image, one CPU, 256 MiB memory, 128-process limit, dropped `DAC_OVERRIDE` and `DAC_READ_SEARCH` capabilities, and no network or mounts. A shared setup callback verifies container policy and waits for both distinct containers to be running. Deterministic message identifiers allow comparison of complete output and score objects, as well as sample metadata.

The script warms up each mode once, then measures three pairs in baseline/audited, audited/baseline, baseline/audited order. It reports each pair, minimum, median and maximum times, paired added time, and paired ratios. It requires successful audited results and verifies that all observed containers are gone. Baseline recovery is restricted to its own random owner label; audited recovery uses the public recovery API. Raw logs, bindings and recovery files stay in the private work directory.

## Run

Build the binary and wheel as described in [Inspect evaluations](inspect.md). Install the local wheel with its pinned Inspect extra into a fresh virtual environment, then copy the measurement script to an unrelated directory. Do not set `PYTHONPATH` to a source checkout. The script checks distribution import paths, installed files against wheel records, and the local wheel's recorded SHA256.

```sh
export DOCKER_HOST=unix:///var/run/docker.sock
unset DOCKER_CONTEXT DOCKER_TLS DOCKER_TLS_VERIFY DOCKER_CERT_PATH
consumer_dir=$(mktemp -d)
python3 -m venv "$consumer_dir/venv"
"$consumer_dir/venv/bin/python" -m pip install '/absolute/path/to/afterstate-0.1.0.dev0-py3-none-any.whl[inspect]'
cp tests/quality/inspect_overhead.py "$consumer_dir/measure.py"
"$consumer_dir/venv/bin/python" -I "$consumer_dir/measure.py" \
  --binary /absolute/path/to/afterstate \
  --work-dir "$consumer_dir/private-run" \
  --output "$consumer_dir/timings.json" \
  --image python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7
```

The image must already be available locally. Work and output paths must be new. The normalized JSON contains timing values, checks, tested platform and dependency versions, and hashes for the binary, wheel, installed Python files and measurement script. It contains no raw logs, private paths, container identifiers or owner tokens. A failed check returns nonzero and does not write a passing timing artifact.

These measurements describe a small local deterministic workload. They include fixed startup costs and the local Docker engine's scheduling and filesystem behavior. They do not estimate production model evaluation overhead or establish a general performance ratio.

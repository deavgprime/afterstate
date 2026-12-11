# Local Inspect timing check

`tests/quality/inspect_overhead.py` compares three complete serial evaluation calls: baseline Inspect, Afterstate audit-only, and Afterstate with `enforce_disposal=True`. Audit-only includes compatibility and ownership checks, guest preparation and observation, core evaluation, and durable finalization. Enforcement additionally verifies disposal before admitting the next sample. Independent checks by the measurement script run outside these timers, except for the identical setup callback in each mode. Baseline Compose files are written before its timer; Afterstate creates its files within the timed API call.

All modes run the same deterministic task: two samples double integers and receive scores of 7 for exact answers. They use Inspect's mock model without model API calls and run one sample at a time. Each sample gets a fresh container with the same digest-pinned image, one CPU, 256 MiB memory, 128-process limit, dropped `DAC_OVERRIDE` and `DAC_READ_SEARCH` capabilities, and no network or mounts. The shared setup callback verifies container policy and checks that the previous sample's container is absent. Deterministic message identifiers allow comparison of complete output and score objects, as well as sample metadata.

The script warms up each mode once, then measures three rounds, rotating mode order so each appears first, second and third. It reports individual durations, minimum, median and maximum times, and added time relative to baseline. Both Afterstate modes must return usable results; enforcement must also commit two verified disposals and a closed gate. The script independently verifies observed containers are gone. Baseline recovery is restricted to its own random owner label; Afterstate recovery uses the public recovery API. Raw logs, bindings and recovery files stay in the private work directory.

The admission timing artifact uses `afterstate-inspect-admission-overhead/v1`. Older `afterstate-inspect-overhead/v1` artifacts measured two concurrent samples in baseline and audited modes; they do not measure serial admission. Audit-only is not a disposal observer and does not emit would-hold decisions.

## Run

Build the binary and wheel as described in [Inspect evaluations](inspect.md). Install the local wheel with its pinned Inspect extra into a fresh virtual environment, then copy the measurement script to an unrelated directory. Do not set `PYTHONPATH` to a source checkout. The script checks distribution import paths, installed files against wheel records, and the local wheel's recorded SHA256.

```sh
export DOCKER_HOST=unix:///var/run/docker.sock
unset DOCKER_CONTEXT DOCKER_TLS DOCKER_TLS_VERIFY DOCKER_CERT_PATH
consumer_dir=$(mktemp -d)
python3 -m venv "$consumer_dir/venv"
"$consumer_dir/venv/bin/python" -m pip install '/absolute/path/to/haawklabs_afterstate-0.1.0.dev0-py3-none-any.whl[inspect]'
cp tests/quality/inspect_overhead.py "$consumer_dir/measure.py"
"$consumer_dir/venv/bin/python" -I "$consumer_dir/measure.py" \
  --binary /absolute/path/to/afterstate \
  --work-dir "$consumer_dir/private-run" \
  --output "$consumer_dir/timings.json" \
  --image python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7
```

The image must already be available locally. Work and output paths must be new. The normalized JSON contains timing values, checks, tested platform and dependency versions, and hashes for the binary, wheel, installed Python files and measurement script. It contains no raw logs, private paths, container identifiers or owner tokens. A failed check returns nonzero and does not write a passing timing artifact.

These measurements describe a small local deterministic workload. They include fixed startup costs and the local Docker engine's scheduling and filesystem behavior. They do not estimate production model evaluation overhead or establish a general performance ratio.

"""Run an ordinary local Inspect task with a separate resume diagnostic."""

import argparse
import asyncio
import json
from pathlib import Path

from afterstate.inspect import OwnedDocker, evaluate_async
from afterstate.live import prometheus, snapshot
from inspect_ai import Task
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput
from inspect_ai.scorer import Score, mean, scorer
from inspect_ai.solver import solver
from inspect_ai.util import sandbox

IMAGE = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"


@solver
def double_integer():
    async def solve(state, generate):
        result = await sandbox().exec(
            ["python", "-c", "import sys; print(int(sys.argv[1]) * 2)", state.input],
            timeout=15,
            timeout_retry=False,
        )
        if result.returncode:
            raise RuntimeError("local computation failed")
        state.output = ModelOutput.from_content("mockllm/model", result.stdout.strip())
        state.metadata["calculation"] = "double"
        return state

    return solve


@scorer(metrics=[mean()])
def correct_answer():
    async def score(state, target):
        return Score(value=7 if state.output.completion == target.text else 0)

    return score


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument(
        "--enforce-disposal",
        action="store_true",
        help="run serially and require verified disposal before staging the next sample",
    )
    args = parser.parse_args()
    task = Task(
        name="local-arithmetic",
        dataset=[
            Sample(id="first", input="5", target="10"),
            Sample(id="second", input="8", target="16"),
        ],
        solver=double_integer(),
        scorer=correct_answer(),
    )
    result = await evaluate_async(
        task,
        binary=args.binary.resolve(),
        work_dir=args.work_dir,
        contract={
            "version": "afterstate/v1",
            "operation": "resume",
            "rules": [
                {"probe": "tmp_visible", "expectation": "retain"},
                {"probe": "tmp_hidden", "expectation": "retain"},
            ],
        },
        docker=OwnedDocker(image=IMAGE),
        model="mockllm/model",
        max_samples=1 if args.enforce_disposal else 2,
        enforce_disposal=args.enforce_disposal,
    )
    print(json.dumps(result.summary, sort_keys=True))
    if args.enforce_disposal:
        print(json.dumps({"admission": result.admission}, sort_keys=True))
        print(prometheus(snapshot(args.work_dir)))
    admitted = not args.enforce_disposal or result.admission["phase"] == "closed"
    return 0 if result.usable and admitted else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

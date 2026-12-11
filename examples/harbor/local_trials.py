"""Run two offline Harbor trials with verified disposal between them."""

import argparse
import asyncio
import json
from pathlib import Path

from afterstate.harbor import evaluate_async
from afterstate.live import prometheus, snapshot
from harbor.models.trial.config import AgentConfig, TaskConfig, TrialConfig

IMAGE = "python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7"


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", required=True, type=Path)
    args = parser.parse_args()
    task = Path(__file__).resolve().parent / "task"
    configs = [
        TrialConfig(
            task=TaskConfig(path=task),
            trial_name=f"orders-{ordinal}",
            agent=AgentConfig(name="oracle"),
        )
        for ordinal in range(1, 3)
    ]
    result = await evaluate_async(configs, image=IMAGE, work_dir=args.work_dir)
    correct = sum(
        trial.exception_info is None
        and trial.verifier_result is not None
        and trial.verifier_result.rewards == {"reward": 1.0}
        for trial in result.trials
    )
    print(
        json.dumps(
            {
                "trials": len(result.trials),
                "correct": correct,
                "complete": result.complete,
                "admission": result.admission,
            },
            sort_keys=True,
        )
    )
    print(prometheus(snapshot(args.work_dir)))
    return 0 if result.complete and len(result.trials) == correct == 2 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

"""Export a looping GIF of the generated illustration with Pillow 12.0.0."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from PIL import Image


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("svg", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fps", type=int, default=6)
    parser.add_argument("--seconds", type=int)
    args = parser.parse_args()
    seconds = (
        args.seconds
        or json.loads(args.svg.with_name("timeline.json").read_text())[
            "duration_seconds"
        ]
    )
    assert 1 <= args.fps <= 12 and 1 <= seconds <= 120
    renderer = Path(__file__).with_name("render.mjs")
    with tempfile.TemporaryDirectory(prefix="afterstate-gif-") as temporary:
        prefix = Path(temporary) / "frame"
        times = [f"{i / args.fps:g}" for i in range(seconds * args.fps)]
        subprocess.run(
            [
                "node",
                str(renderer),
                str(args.svg.resolve()),
                "stills",
                str(prefix),
                *times,
            ],
            check=True,
            timeout=900,
        )
        frames = []
        for time in times:
            with Image.open(f"{prefix}-{time}.png") as source:
                frames.append(source.convert("RGB").quantize(colors=256))
        frames[0].save(
            args.output,
            save_all=True,
            append_images=frames[1:],
            duration=[
                round((i + 1) * 100 / args.fps) * 10 - round(i * 100 / args.fps) * 10
                for i in range(len(frames))
            ],
            loop=0,
            optimize=True,
            disposal=2,
        )
        with Image.open(args.output) as result:
            duration = 0
            for i in range(result.n_frames):
                result.seek(i)
                duration += result.info["duration"]
            assert duration == seconds * 1000 and result.size == (1280, 720)


if __name__ == "__main__":
    main()

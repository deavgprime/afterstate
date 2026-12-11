# Visual documentation sources

These component diagrams and the main walkthrough use the visual format of Flightrec: dark grid, light panels, colored borders, pill labels, icons, directed flows and timed moving signals. The actual Apache-2.0 Flightrec kit and scene-compositing structure are adapted with attribution in [THIRD_PARTY.md](THIRD_PARTY.md) and [LICENSE.flightrec](LICENSE.flightrec). Changed source files carry modification notices.

All depicted behavior is illustrative. The animation is not a terminal capture, test recording or benchmark result.

## Generate the SVGs

Only the Python standard library is needed:

```sh
python3 docs/media/src/diagrams.py
python3 docs/media/src/walkthrough.py
```

`diagrams.py` creates architecture, disposal admission, live observation and owned recovery SVGs. Each has a separate `-static.svg` alternative. `walkthrough.py` composes the title, problem, architecture, adoption, disposal, recovery, observation, scope and next-step scenes into a 106-second animation. It also writes `walkthrough-static.svg` and `timeline.json` with the actual timestamps and duration.

The artwork includes SVG titles and descriptions. Reduced-motion CSS freezes animations at a selected explanatory moment. The separate static assets contain resolved visibility and disabled animation, so readers can choose a static alternative independently of motion preferences. The [text walkthrough](../../walkthrough.md) provides the complete explanation. Text labels distinguish outcomes in addition to color. Support for animated SVG varies by viewer; keep the static and text links visible.

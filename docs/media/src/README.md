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

## Inspect rendering

`render.mjs` uses Node 22 or later and a trusted Chromium executable through DevTools. It writes only private render output and removes its temporary page/profile. It disables the browser sandbox for disposable local rendering, so use trusted generated SVGs only.

```sh
CHROMIUM=/trusted/path/to/chromium \
  node docs/media/src/render.mjs docs/media/walkthrough.svg stills /private/scene 4 15 30 39 54 70 83 94 103
CHROMIUM=/trusted/path/to/chromium \
  node docs/media/src/render.mjs docs/media/walkthrough.svg reduced /private/reduced.png
```

Inspect each standalone diagram at its state transitions, and inspect static outputs separately. The renderer checks text against the viewBox; a human still needs to check panel overlaps and story continuity.

## Export WebM

Set `FFMPEG` to a local executable with MJPEG decoding and VP9 encoding. The exporter accepts explicit frame rate and duration; if omitted, it uses 24 frames per second and reads `duration_seconds` from the sibling `timeline.json`.

```sh
CHROMIUM=/trusted/path/to/chromium FFMPEG=/trusted/path/to/ffmpeg \
  node docs/media/src/render.mjs docs/media/walkthrough.svg video /private/afterstate-walkthrough.webm 24 106
```

## Export GIF

Create a private build environment with Pillow 12.0.0. Pillow is not an Afterstate runtime dependency. The GIF exporter reads duration from `timeline.json`, unless `--seconds` is supplied. Its default six frames per second preserves several frames during each moving signal while reducing export size compared with the video.

```sh
python3 -m venv /private/visual-build
/private/visual-build/bin/python -m pip install Pillow==12.0.0
CHROMIUM=/trusted/path/to/chromium \
  /private/visual-build/bin/python docs/media/src/gif.py docs/media/walkthrough.svg /private/afterstate-walkthrough.gif --fps 6
```

GIF timing has ten-millisecond precision; the exporter distributes rounded frame durations and verifies the total duration. GIF does not honor reduced-motion preferences. Always supply the static and text alternatives beside it. Prefer SVG for documentation embedding.

Keep encoded media, private stills and render logs out of the repository. Attach media to an actual release only when available; never invent an asset URL. SVG generation is deterministic; encoded video/GIF bytes can vary with tools and fonts. Do not run rendering alongside workload timing experiments.

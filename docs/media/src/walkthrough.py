# SPDX-License-Identifier: Apache-2.0
# Scene composition, title treatment and progress-bar structure adapted from
# Flightrec docs/media/src/walkthrough.py at f84c12795d39b07de085cb28cc1e05416267d798.
# Modified for Afterstate: all scenes, timings, captions, API examples and scope.
# See THIRD_PARTY.md and LICENSE.flightrec for attribution and license terms.
"""Compose the 106-second Afterstate illustration and its static alternative."""

import json
from pathlib import Path

import diagrams
from kit import (
    C,
    Doc,
    H,
    W,
    background,
    defs_common,
    icon_bolt,
    icon_file,
    icon_gear,
    icon_server,
    mover,
    panel,
    pill,
    text,
)


def scene(d, a, b, draw):
    d.offset = 0
    k = d.keyframes(
        [
            (0, "opacity:0;visibility:hidden"),
            (max(a - 0.01, 0), "opacity:0;visibility:hidden"),
            (a, "opacity:0;visibility:visible"),
            (a + 0.6, "opacity:1;visibility:visible"),
            (b - 0.6, "opacity:1;visibility:visible"),
            (b, "opacity:0;visibility:hidden"),
            (d.loop, "opacity:0;visibility:hidden"),
        ]
    )
    d.add(f'<g class="{k}">')
    d.offset = a
    draw(d, b - a)
    d.add("</g>")
    d.offset = 0


def caption(d, value, start, stop, y=635):
    k = d.show(start, stop)
    d.add(
        f'<g class="{k}"><rect x="100" y="{y - 27}" width="1080" height="47" rx="20" fill="#000" fill-opacity=".6"/>'
    )
    text(d, 640, y + 3, value, 19, "#e2e8f0", weight="600")
    d.add("</g>")


def title_card(d, duration):
    d.add(
        f'<g class="{d.pop(0.3)}"><rect x="310" y="170" width="660" height="150" rx="20" fill="none" stroke="{C["red"]}" stroke-width="4" stroke-dasharray="14 9" class="flow"/>'
    )
    text(d, 640, 270, "Afterstate", 88, "#f8fafc", weight="800")
    d.add("</g>")
    text(
        d,
        640,
        390,
        "Verify the lifecycle between tasks.",
        34,
        "#e2e8f0",
        weight="600",
        cls=d.show(1),
    )
    text(d, 640, 440, "Keep task outcomes separate.", 30, "#94a3b8", cls=d.show(1.8))
    for i, (label, color) in enumerate(
        [
            ("Owned environments", C["blue2"]),
            ("Explicit evidence", C["purple"]),
            ("Verified disposal", C["green"]),
        ]
    ):
        pill(d, 350 + i * 290, 535, label, color, cls=d.pop(2.5 + i * 0.4), size=18)
    text(
        d,
        640,
        650,
        "Illustrative animation · not a test recording",
        16,
        "#94a3b8",
        cls=d.show(3.6),
    )


def problem(d, duration):
    background(
        d,
        "A Finished Task Is Not Cleanup",
        "Task A can produce a correct answer while its environment still exists",
        bg=False,
    )
    panel(d, 80, 180, 480, 355, C["blue"], "Task A")
    icon_server(d, 195, 285, 1.25)
    icon_gear(d, 390, 282, 34, C["green"])
    icon_file(d, 220, 430, 0.65, C["blue"], cls=d.show(1))
    pill(d, 395, 422, "answer available", C["green"], cls=d.pop(1.4), size=17)
    text(d, 320, 498, "original task result stays valid", 17, C["ink"], weight="600")
    panel(d, 720, 180, 480, 355, C["red"], "Disposal check", C["red"])
    icon_server(d, 835, 285, 1.25, C["red"])
    icon_bolt(d, 950, 280, 0.95, cls=d.show(2.6))
    pill(d, 1050, 300, "still present", C["red"], cls=d.pop(3), size=16)
    text(
        d,
        960,
        401,
        "A surviving allocation is failed.",
        20,
        C["ink"],
        weight="700",
        cls=d.show(3.4),
    )
    text(
        d, 960, 442, "Unavailable evidence is unknown.", 19, C["muted"], cls=d.show(4.4)
    )
    text(
        d,
        960,
        487,
        "Neither is successful disposal.",
        18,
        C["red"],
        weight="600",
        cls=d.show(5.2),
    )
    mover(d, "M562 300 L716 300", 2, 0.8, C["orange"], label="check")
    caption(
        d,
        "The enforcing wrapper holds task B. It does not rewrite task A's answer.",
        6,
        duration - 0.8,
    )


def adopt(d, duration):
    background(
        d,
        "Choose the Enforcing Path",
        "Pinned local Docker support; ordinary Inspect integration defaults to audit-only",
        bg=False,
    )
    panel(d, 75, 180, 535, 345, C["blue"], "Inspect")
    panel(d, 670, 180, 535, 345, C["green"], "Harbor", C["green"])
    icon_server(d, 150, 255, 0.8)
    icon_server(d, 745, 255, 0.8, C["green"])
    text(d, 380, 250, "afterstate.inspect", 21, C["ink"], weight="700", mono=True)
    text(d, 965, 250, "afterstate.harbor", 21, C["ink"], weight="700", mono=True)
    for i, (code, label) in enumerate(
        [
            ("enforce_disposal=True", "opt into disposal admission"),
            ("max_samples=1", "run samples serially"),
        ]
    ):
        k = d.show(1 + i * 0.8)
        text(d, 342, 330 + i * 75, code, 23, C["blue2"], weight="700", mono=True, cls=k)
        text(d, 342, 358 + i * 75, label, 16, C["muted"], cls=k)
    text(
        d,
        940,
        333,
        "evaluate_async(configs, ...)",
        21,
        C["green"],
        weight="700",
        mono=True,
        cls=d.show(1),
    )
    text(
        d, 940, 377, "serial owned trials", 19, C["ink"], weight="600", cls=d.show(1.8)
    )
    text(
        d,
        940,
        412,
        "verified disposal before replacement",
        16,
        C["muted"],
        cls=d.show(2.6),
    )
    text(d, 342, 484, "solver audit remains separate", 15, C["muted"])
    text(d, 940, 484, "no Inspect-style guest audit", 15, C["muted"])
    caption(
        d,
        "Use a new private run directory. Retain original logs and results separately.",
        3.5,
        duration - 0.8,
    )
    text(
        d,
        640,
        683,
        "Configuration illustration, not a runnable complete program. Follow the pinned integration guide.",
        14,
        "#94a3b8",
    )


def limits(d, duration):
    background(
        d,
        "Know the Boundary",
        "A scoped result is useful because its limits stay explicit",
        bg=False,
    )
    values = [
        ("LOCAL", "Owned Docker environments", C["blue"]),
        ("PINNED", "Documented framework versions", C["purple"]),
        ("UNKNOWN", "Missing evidence holds work", C["orange"]),
        ("PRIVATE", "Journals and framework logs", C["teal"]),
        ("NEW RUN", "Recovery does not reopen gates", C["green"]),
        ("NO REUSE", "No same-container warm reuse", C["red"]),
    ]
    for i, (large, small, color) in enumerate(values):
        x = 95 + (i % 3) * 370
        y = 180 + (i // 3) * 210
        k = d.pop(0.4 + i * 0.55)
        panel(d, x, y, 350, 170, color, cls=k)
        text(d, x + 175, y + 78, large, 36, color, weight="800", cls=k)
        text(d, x + 175, y + 123, small, 16, C["ink"], weight="600", cls=k)
    text(
        d,
        640,
        650,
        "Trusted local diagnostics and orchestration, not universal isolation or remote attestation.",
        17,
        "#e2e8f0",
        cls=d.show(5),
    )
    text(
        d,
        640,
        683,
        "Cloud compatibility and arbitrary framework configurations are not established.",
        15,
        "#94a3b8",
        cls=d.show(5.6),
    )


def outro(d, duration):
    text(d, 640, 250, "Afterstate", 80, "#f8fafc", weight="800", cls=d.pop(0.3))
    text(
        d,
        640,
        346,
        "Start with an owned local example.",
        30,
        "#e2e8f0",
        weight="600",
        cls=d.show(1),
    )
    text(
        d,
        640,
        404,
        "Read the safety model. Check the compatibility matrix.",
        24,
        "#94a3b8",
        cls=d.show(1.8),
    )
    d.add(
        f'<g class="{d.show(2.4)}"><rect x="280" y="470" width="720" height="66" rx="14" fill="{C["term"]}" stroke="{C["green"]}" stroke-width="3"/>'
    )
    text(
        d,
        640,
        513,
        "github.com/deavgprime/afterstate",
        25,
        C["lime"],
        weight="700",
        mono=True,
    )
    d.add("</g>")
    text(
        d,
        640,
        620,
        "Illustrative animation · static diagrams and text alternatives available",
        16,
        "#94a3b8",
        cls=d.show(3),
    )


SCENES = [
    (7, "title", title_card),
    (12, "problem", problem),
    (15, "architecture", lambda d, t: diagrams.architecture(d=d)),
    (9, "adoption", adopt),
    (15, "disposal-admission", lambda d, t: diagrams.disposal(d=d)),
    (16, "recovery", lambda d, t: diagrams.recovery(d=d)),
    (13, "live-observation", lambda d, t: diagrams.observation(d=d)),
    (12, "scope", limits),
    (7, "next-step", outro),
]


def build(static=False):
    total = sum(duration for duration, _, _ in SCENES)
    d = (diagrams.StaticDoc if static else Doc)(
        "Afterstate lifecycle walkthrough",
        "Illustrative component animation: original task results, scoped audits, serial disposal admission, read-only observation and owned recovery. Enforcing mode is Harbor admission or Inspect with disposal enforcement enabled. No same-container reuse or universal isolation claim.",
        loop=float(total),
    )
    d.still = 30
    defs_common(d)
    background(d)
    at = 0
    timeline = []
    for duration, name, draw in SCENES:
        scene(d, at, at + duration, draw)
        timeline.append(
            {"name": name, "start_seconds": at, "end_seconds": at + duration}
        )
        at += duration
    progress = d.keyframes([(0, "transform:scaleX(0)"), (total, "transform:scaleX(1)")])
    d.css.append(f".{progress}{{transform-origin:0 0}}")
    d.add(
        f'<rect x="0" y="{H - 4}" width="{W}" height="4" fill="#1e293b"/><rect class="{progress}" x="0" y="{H - 4}" width="{W}" height="4" fill="{C["orange"]}"/>'
    )
    return d, {"duration_seconds": total, "illustrative": True, "scenes": timeline}


if __name__ == "__main__":
    output = Path(__file__).resolve().parent.parent
    normal, timeline = build()
    (output / "walkthrough.svg").write_text(normal.svg())
    (output / "walkthrough-static.svg").write_text(build(static=True)[0].svg())
    (output / "timeline.json").write_text(json.dumps(timeline, indent=2) + "\n")

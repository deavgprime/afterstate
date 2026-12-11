# SPDX-License-Identifier: Apache-2.0
# Afterstate scenes use the adapted Flightrec drawing kit and component layout.
# Modified: all lifecycle content and animations are specific to Afterstate.
# See THIRD_PARTY.md for pinned source attribution and license terms.
"""Animated component diagrams and deterministic static alternatives."""

import re
from pathlib import Path

from kit import (
    C,
    Doc,
    arrow,
    background,
    defs_common,
    icon_bolt,
    icon_db,
    icon_file,
    icon_gear,
    icon_server,
    mover,
    panel,
    pill,
    text,
)


class StaticDoc(Doc):
    """Resolve visibility keyframes at the diagram's selected explanatory moment."""

    def keyframes(self, frames):
        name = self.uid("still")
        selected = frames[0][1]
        for at, style in frames:
            if at + self.offset <= self.still:
                selected = style
        self.css.append(f".{name}{{{selected}}}")
        return name

    def svg(self):
        # Traveling particles are decorative. Fixed arrows retain the flow.
        names = re.findall(r"\.(m\d+)\{", "".join(self.css))
        self.css.append("*{animation:none!important}")
        self.css.extend(f".{name}{{display:none}}" for name in names)
        return super().svg()


def start(d, title, subtitle, desc, loop, still, static):
    if d is None:
        d = (StaticDoc if static else Doc)(title, desc, loop=loop)
        d.still = still
        defs_common(d)
        background(d, title, subtitle)
    else:
        background(d, title, subtitle, bg=False)
    text(d, 1198, 142, "ILLUSTRATION", 11, "#94a3b8", weight="700")
    return d


def scope(d, extra):
    text(d, 640, 653, extra, 16, "#e2e8f0", weight="600")
    text(
        d,
        640,
        687,
        "Local Docker: Harbor admission or Inspect with serial disposal enforcement enabled",
        14,
        "#94a3b8",
    )


def group(d, cls):
    d.add(f'<g class="{cls}">')


def end(d):
    d.add("</g>")


def architecture(loop=15.0, d=None, static=False):
    d = start(
        d,
        "How Afterstate Works",
        "Task results, lifecycle evidence and disposal admission stay separate",
        "A framework executes an owned task. Afterstate tracks ownership, scoped evidence and disposal. Original task results, audit results and admission remain separate.",
        loop,
        12,
        static,
    )
    panel(d, 60, 190, 290, 300, C["blue"], "Your framework")
    icon_server(d, 135, 280, 1.0)
    icon_gear(d, 270, 278, 28, C["green"])
    pill(d, 205, 359, "owned task A", C["blue2"], size=17)
    text(d, 205, 405, "solver / agent / verifier", 16, C["ink"], weight="600")
    text(d, 205, 437, "original outcome preserved", 15)

    panel(d, 460, 170, 360, 340, C["orange"], "Afterstate", C["orange"])
    icon_gear(d, 520, 250, 25, C["orange"])
    text(d, 660, 245, "owned lifecycle", 19, C["ink"], weight="700")
    text(d, 660, 272, "intent → bind → dispose", 15)
    d.add(
        f'<rect x="490" y="310" width="300" height="155" rx="12" fill="{C["panel2"]}" stroke="{C["blue"]}" stroke-width="2"/>'
    )
    pill(d, 640, 343, "independent absence check", C["blue2"], size=14)
    text(d, 640, 392, "verified / failed / unknown", 17, C["ink"], weight="600")
    text(d, 640, 427, "durable internal admission", 16)

    panel(d, 930, 190, 290, 300, C["blue"], "Separate results")
    for i, (label, color, detail) in enumerate(
        [
            ("Task result", C["blue"], "original score and output"),
            ("Audit", C["purple"], "declared probe predicates"),
            ("Admission", C["green"], "may this wrapper continue?"),
        ]
    ):
        y = 255 + i * 85
        icon_file(d, 975, y + 5, 0.4, color)
        pill(d, 1100, y, label, color, size=15)
        text(d, 1080, y + 34, detail, 13, C["ink"])
    arrow(d, "M352 295 L454 295")
    mover(d, "M352 295 L454 295", 1, 0.8, C["orange"], label="run")
    arrow(d, "M822 295 L924 295")
    for i in range(3):
        mover(d, "M822 295 L924 295", 7 + i * 0.6, 0.7, C["orange"], r=6)
    panel(d, 445, 555, 390, 58, C["purple"], fill=C["panel2"], sw=3)
    icon_db(d, 475, 580, 0.42)
    text(
        d,
        660,
        587,
        "private ownership + admission journals",
        14,
        C["ink"],
        weight="600",
    )
    arrow(d, "M640 512 L640 550", C["violet"], "arr")
    mover(d, "M640 510 L640 550", 3, 0.7, C["violet"], r=6)
    scope(
        d,
        "Inspect defaults to audit-only. Harbor admission does not perform the Inspect guest audit.",
    )
    return d


def disposal(loop=16.0, d=None, static=False):
    d = start(
        d,
        "Verify Before the Next Task",
        "Fresh replacement proceeds only after the required disposal decision is committed",
        "Clean disposal permits fresh replacement. Confirmed survivors or unavailable evidence quarantine the run and hold the next task. A public report is not a permit.",
        loop,
        13,
        static,
    )
    panel(d, 60, 240, 280, 285, C["blue"], "Prior container A")
    group(d, d.show(0.2, 3.2))
    icon_server(d, 200, 330, 1.2)
    pill(d, 200, 416, "task complete", C["blue2"], size=16)
    end(d)
    pill(d, 200, 345, "disposed", C["green"], cls=d.pop(3.7, 7.2), size=20)
    group(d, d.show(8.0, 15.2))
    icon_server(d, 200, 330, 1.2, C["red"])
    icon_bolt(d, 285, 275, 0.7, cls=d.show(8.3, 15.2))
    pill(d, 200, 418, "survivor or uncertainty", C["red"], size=14)
    end(d)
    text(d, 200, 482, "Original task result stays intact", 14, C["ink"])

    panel(d, 460, 220, 330, 320, C["orange"], "Disposal gate", C["orange"])
    icon_gear(d, 625, 310, 38, C["orange"])
    text(d, 625, 388, "finish tracked operations", 17, C["ink"], weight="600")
    text(d, 625, 416, "independently check absence", 16)
    pill(d, 625, 482, "verified + committed", C["green"], cls=d.pop(4.7, 7.5), size=15)
    pill(d, 625, 482, "failed / unknown: hold", C["red"], cls=d.pop(9.5, 15.5), size=15)
    arrow(d, "M342 330 L454 330")
    mover(d, "M342 330 L454 330", 3.6, 0.7, C["orange"], label="check")
    mover(d, "M342 330 L454 330", 8.5, 0.7, C["red"], label="check")

    panel(d, 930, 180, 290, 170, C["green"], "Fresh container B", C["green"])
    icon_server(d, 997, 258, 0.75, C["green"], cls=d.show(6.2, 7.8))
    pill(d, 1115, 261, "start B", C["green"], cls=d.pop(6.4, 7.8), size=16)
    text(d, 1075, 320, "clean-disposal example", 14)
    arrow(
        d, "M792 300 C850 300 850 260 925 260", C["lime"], "arrg", cls=d.show(4.8, 7.8)
    )
    mover(d, "M792 300 C850 300 850 260 925 260", 5.3, 0.8, C["lime"], label="next")
    panel(d, 930, 430, 290, 160, C["red"], "Next task held", C["red"])
    group(d, d.show(9.5, 15.5))
    icon_bolt(d, 985, 510, 0.6)
    pill(d, 1100, 500, "quarantined", C["red"], size=16)
    end(d)
    text(d, 1075, 553, "B is not allocated", 15, C["ink"], weight="600")
    arrow(d, "M792 480 L924 480", C["red"], "arrr", cls=d.show(9.5, 15.5))
    mover(d, "M792 480 L924 480", 10, 0.8, C["red"], label="hold")
    scope(
        d,
        "Two illustrated outcomes, not concurrent tasks. Reports and snapshots are not reusable permits.",
    )
    return d


def observation(loop=14.0, d=None, static=False):
    d = start(
        d,
        "Observe Without Controlling",
        "Readers see committed state; they cannot admit work or hold the controller lifetime lock",
        "The controller commits a private journal. A read-only watcher polls snapshots and reports skipped transitions. Fixed-label metrics contain no task identities. Polling is not a lossless event stream.",
        loop,
        10,
        static,
    )
    for x, label, color in [
        (220, "Controller", C["blue"]),
        (640, "Private journal", C["purple"]),
        (1060, "Read-only watcher", C["blue"]),
    ]:
        panel(d, x - 150, 180, 300, 240, color, label, color)
    icon_server(d, 220, 270, 1)
    icon_db(d, 640, 270, 1.0)
    icon_gear(d, 1060, 270, 32, C["blue"])
    text(d, 220, 345, "owns lifecycle decisions", 16, C["ink"], weight="600")
    text(d, 220, 378, "commits sequence + counters", 14)
    text(d, 640, 345, "ownership stays private", 16, C["ink"], weight="600")
    text(d, 640, 378, "normalized projection only", 14)
    text(d, 1060, 345, "poll latest committed state", 16, C["ink"], weight="600")
    pill(d, 1060, 383, "seq 1", C["blue2"], cls=d.pop(2.0, 4.4), size=14)
    pill(d, 1060, 383, "seq 4 · skipped 2", C["orange"], cls=d.pop(6.2, 13.2), size=14)
    for path in ["M372 270 L484 270", "M792 270 L904 270"]:
        arrow(d, path)
    for t in (1, 3, 4, 4.6):
        mover(d, "M372 270 L484 270", t, 0.65, C["orange"], label="commit")
    for t in (1.8, 5.4):
        mover(d, "M792 270 L904 270", t, 0.65, C["sky"], label="snapshot")
    panel(d, 340, 505, 600, 110, C["blue"], "Fixed-label metrics")
    for x, label, color in [
        (445, "phase", C["blue"]),
        (640, "outcome", C["green"]),
        (835, "timing", C["orange"]),
    ]:
        pill(d, x, 560, label, color, size=16)
    text(
        d,
        640,
        596,
        "No task identifiers · no listener starts automatically",
        15,
        C["ink"],
    )
    arrow(d, "M1060 422 C1060 530 1010 560 946 560")
    mover(
        d, "M1060 422 C1060 530 1010 560 946 560", 7, 1.0, C["orange"], label="export"
    )
    scope(
        d,
        "A skipped transition is explicit. Polling is not a lossless event log and never grants admission.",
    )
    return d


def recovery(loop=16.0, d=None, static=False):
    d = start(
        d,
        "Recover Owned Resources",
        "Cleanup is a separate outcome. Recovery never reopens a quarantined run.",
        "An interrupted controller leaves private ownership evidence. Recovery refuses a live controller, validates the original daemon and ownership, removes owned allocations and preserves original outcomes and unrelated peers.",
        loop,
        13,
        static,
    )
    fade = d.keyframes(
        [(0, "opacity:1"), (3, "opacity:1"), (3.3, "opacity:.3"), (loop, "opacity:.3")]
    )
    panel(d, 60, 190, 280, 280, C["blue"], "Controller", cls=fade)
    icon_server(d, 200, 285, 1.2, cls=fade)
    icon_bolt(d, 200, 300, 1.4, cls=d.show(3, 5.5))
    pill(d, 200, 399, "interrupted", C["red"], cls=d.pop(3.5, 15.3), size=18)
    panel(d, 440, 190, 350, 280, C["purple"], "Private ownership journal", C["purple"])
    icon_db(d, 615, 275, 1.1)
    text(d, 615, 359, "original daemon + exact ownership", 15, C["ink"], weight="600")
    text(d, 615, 394, "original outcome preserved", 16)
    arrow(d, "M342 285 L434 285", C["violet"], "arr")
    mover(d, "M342 285 L434 285", 1, 0.8, C["violet"], label="persist")
    panel(d, 900, 190, 320, 280, C["green"], "Recovery process", C["green"])
    icon_gear(d, 1060, 280, 34, C["green"], cls=d.show(5, 15.3))
    text(d, 1060, 359, "refuse active controller", 17, C["ink"], weight="600")
    text(d, 1060, 394, "validate, remove, verify", 16)
    arrow(d, "M792 285 L894 285")
    mover(d, "M792 285 L894 285", 5.2, 0.8, C["orange"], label="recover")
    panel(d, 100, 535, 360, 75, C["red"], fill=C["panel2"], sw=3)
    icon_server(d, 150, 568, 0.45, C["red"], cls=d.show(0, 8))
    pill(
        d,
        300,
        572,
        "owned allocation removed",
        C["green"],
        cls=d.pop(8.4, 15.3),
        size=14,
    )
    arrow(
        d,
        "M1060 472 L1060 500 L510 500 Q490 500 490 520 L490 550 Q490 570 465 570",
        C["orange"],
        "arr",
        cls=d.show(6.5, 9.2),
    )
    mover(
        d,
        "M1060 472 L1060 500 L510 500 Q490 500 490 520 L490 550 Q490 570 465 570",
        6.8,
        1.2,
        C["orange"],
        label="owned cleanup",
    )
    panel(d, 760, 535, 420, 75, C["blue"], fill=C["panel2"], sw=3)
    icon_server(d, 820, 568, 0.45, C["blue"])
    text(d, 1000, 581, "unrelated peer stays running", 16, C["ink"], weight="600")
    scope(
        d,
        "Verify cleanup, retain the original outcome, and use a new private directory for the next run.",
    )
    return d


DIAGRAMS = {
    "how-it-works": architecture,
    "disposal-admission": disposal,
    "live-observation": observation,
    "recovery": recovery,
}


def build(out):
    out.mkdir(parents=True, exist_ok=True)
    for name, draw in DIAGRAMS.items():
        (out / f"{name}.svg").write_text(draw().svg())
        (out / f"{name}-static.svg").write_text(draw(static=True).svg())


if __name__ == "__main__":
    build(Path(__file__).resolve().parent.parent)

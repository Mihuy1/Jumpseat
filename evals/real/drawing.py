"""Prototype: pictures drawn freely by the model, with no screen, as shapes and as SVG. See docs/research/drawing.md.

    uv run python -m evals.real.drawing sketch

`--model NAME` asks another model than the settings', `--only 3,5` only those requests (from 1), and `--out DIR` puts the results
elsewhere. Marks on the screen are part of the app, see `jumpseat.agent.drawing`; the pen is the app's.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QPainter,
    QPainterPath,
)

from jumpseat.diagnostics import redacted
from jumpseat.ui import pen

from . import service

log = logging.getLogger("evals")

OUT = Path("runs/drawing")  # not in git


def _object(**properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": [*properties], "additionalProperties": False}


SKETCHES = ["draw a cat", "draw a house with a tree next to it", "show me with a drawing how a layer mask works in Photoshop",
            "draw a right triangle and explain the Pythagorean theorem on it", "draw how the water cycle works",
            "draw a bar chart: Monday 3, Tuesday 7, Wednesday 5"]
CANVAS = "You draw for the user on an empty canvas that is 1000 wide and 700 high; 0,0 is the top left. Use few, clear shapes, \
spread over the canvas, and short texts that don't lie over each other. "


def sketch(model, only: frozenset[int] = frozenset(), out: Path = OUT) -> None:
    from PySide6.QtSvg import QSvgRenderer

    out.mkdir(parents=True, exist_ok=True)
    rows = []
    whole = {"type": "integer"}
    shape = _object(kind={"enum": ["line", "curve", "arrow", "rect", "ellipse", "text"]}, points={"type": "array", "items": whole},
                    color={"enum": ["black", "red", "blue", "green", "orange"]}, text={"type": "string"})
    shapes = _object(shapes={"type": "array", "maxItems": 40, "items": shape})
    how = {"shapes": (shapes, ("points are x,y pairs in one flat list. line and curve go through all of their points, arrow from the first to "
                              "the second, rect and ellipse have two opposite corners, text has the middle of the text. Answer as JSON:\n")),
           "svg": (_object(svg={"type": "string"}), "Answer as JSON with one SVG, viewBox 0 0 1000 700, no styles or scripts:\n")}
    for number, request in enumerate(SKETCHES, 1):
        if only and number not in only:
            continue
        for arm, (form, words) in how.items():
            image = QImage(1000, 700, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.white)
            calls, said = len(model.calls), {}
            p = QPainter(image)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            try:
                said = json.loads(model.complete([{"role": "system", "content": CANVAS + words + json.dumps(form)},
                                                  {"role": "user", "content": request}], form))
                if arm == "svg":
                    drawn = QSvgRenderer(QByteArray(said["svg"].encode()))
                    drawn.render(p, QRectF(0, 0, 1000, 700))
                    note = "" if drawn.isValid() else "not valid SVG"
                else:
                    note = f"{len(said['shapes'])} shapes, {sum(not _free(p, s) for s in said['shapes'])} not usable"
            except Exception as error:
                log.error("%s could not be drawn for %r", arm, request, exc_info=redacted(error))
                note = type(error).__name__
            p.end()
            image.save(str(out / f"sketch-{number}-{arm}.png"))
            seconds = sum(c[0] for c in model.calls[calls:])
            rows.append({"arm": arm, "request": request, "note": note, "seconds": seconds,
                         "tokens": [sum(c[i] for c in model.calls[calls:]) for i in (1, 2)], "answer": said})
            print(f"{arm:6} {seconds:4.1f}s {request!r} {note}", flush=True)
    (out / f"sketch-{time.strftime('%H%M%S')}.json").write_text(json.dumps({**model.report(), "rows": rows}, ensure_ascii=False, indent=1))


def _free(p: QPainter, s: dict) -> bool:
    at = [QPointF(x, y) for x, y in zip(s["points"][::2], s["points"][1::2], strict=False)]
    if len(at) < (1 if s["kind"] == "text" else 2):
        return False
    color = QColor(s["color"])
    if s["kind"] == "text":
        p.setPen(color)
        p.setFont(pen._hand(28))
        p.drawText(QRectF(at[0].x() - 300, at[0].y() - 60, 600, 120), Qt.AlignmentFlag.AlignCenter, s["text"])
        return True
    if s["kind"] == "rect":
        strokes = pen._sides(QRectF(at[0], at[1]).normalized())
    elif s["kind"] == "ellipse":
        box = QRectF(at[0], at[1]).normalized()
        strokes = [pen._loop(box.center(), box.width() / 2, box.height() / 2, 2)]
    elif s["kind"] == "curve" and len(at) > 2:  # smooth, through every point
        path = QPainterPath(at[0])
        for i in range(len(at) - 1):
            a, b, c, d = at[max(i - 1, 0)], at[i], at[i + 1], at[min(i + 2, len(at) - 1)]
            path.cubicTo(b + (c - a) / 6, c - (d - b) / 6, c)
        strokes = [pen.Stroke([path.pointAtPercent(i / 120) for i in range(121)])]
    else:  # each straight part is a movement of its own, so that corners stay corners
        strokes = [pen.Stroke([a, b]) for a, b in pairwise(at)]
        if s["kind"] == "arrow":
            strokes += pen._head(strokes[-1].points, 18)
    pen._ink(p, [(stroke, 1.0) for stroke in strokes], color)
    return True


def main() -> None:
    p = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    p.add_argument("--model", default="")
    p.add_argument("--only", default=frozenset(), type=lambda s: frozenset(int(n) for n in s.split(",")))
    p.add_argument("--out", default=OUT, type=Path)
    args, words = p.parse_known_args()
    if words != ["sketch"]:
        raise SystemExit(__doc__)
    from PySide6.QtWidgets import QApplication

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(sys.argv[:1])  # fonts need it
    with service.chosen(SimpleNamespace(url=None, model=args.model)) as model:
        sketch(model, args.only, args.out)
    app.shutdown()


if __name__ == "__main__":
    main()

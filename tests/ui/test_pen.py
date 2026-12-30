"""Clean, deterministic drawing overlay marks: crisp sharp boxes and smooth shapes without randomness."""
from __future__ import annotations

import ast
import inspect
import math
import sys
from itertools import pairwise
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.real import drawing as eval_drawing
from jumpseat.types import Drawing, Element, Mark, Rect
from jumpseat.ui import drawing as ui_drawing
from jumpseat.ui import pen


def _render(made: pen.Plan, size=(300, 200), t: float | None = None) -> QImage:
    image = QImage(size[0], size[1], QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    pen.paint(painter, made, t)
    painter.end()
    return image


def test_no_random_dependency_and_deterministic_points(app):
    source = Path(inspect.getsourcefile(pen)).read_text()
    tree = ast.parse(source)
    imports = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "random" not in imports

    bounds = QRectF(0, 0, 800, 600)
    marks = [
        Mark("box", Rect(40, 40, 120, 60), label="Box"),
        Mark("circle", Rect(240, 80, 100, 30), label="1"),
        Mark("underline", Rect(40, 200, 180, 20)),
        Mark("arrow", Rect(40, 40, 120, 60), Rect(300, 300, 80, 40)),
    ]
    first = pen.plan(marks, bounds)
    second = pen.plan(marks, bounds)
    for (s1, l1, st1, e1), (s2, l2, st2, e2) in zip(first, second, strict=True):
        assert l1 == l2 and st1 == st2 and e1 == e2
        assert len(s1) == len(s2)
        for a, b in zip(s1, s2, strict=True):
            assert a.points == b.points
            assert a.length == b.length
            assert a.width == b.width == pen.WIDTH


def test_box_has_exact_corners_and_sharp_miter_pixels(app):
    on = Rect(100, 100, 80, 40)
    expected = QRectF(*on).adjusted(-6, -5, 6, 5)  # (94, 95, 92, 50)
    made = pen.plan([Mark("box", on)], QRectF(0, 0, 300, 200))
    strokes, label, start, end = made[0]
    assert label is None
    assert len(strokes) == 1
    box_stroke = strokes[0]
    assert box_stroke.closed is True
    assert box_stroke.sharp is True
    assert box_stroke.points == [
        expected.topLeft(),
        expected.topRight(),
        expected.bottomRight(),
        expected.bottomLeft(),
        expected.topLeft(),
    ]

    image = _render(made, size=(300, 200), t=None)
    # With WIDTH=4.0 and MiterJoin, each outer ink corner extends 2px beyond the path corner.
    # A RoundJoin corner would miss the outer diagonal pixel (distance sqrt(1.5^2+1.5^2) = 2.12 > 2.0).
    outer_ink_pixels = [
        (int(expected.left() - 2), int(expected.top() - 2)),       # top-left (92, 93)
        (int(expected.right() + 1), int(expected.top() - 2)),      # top-right (187, 93)
        (int(expected.right() + 1), int(expected.bottom() + 1)),   # bottom-right (187, 146)
        (int(expected.left() - 2), int(expected.bottom() + 1)),    # bottom-left (92, 146)
    ]
    for x, y in outer_ink_pixels:
        color = image.pixelColor(x, y)
        assert color.red() == pen.INK.red(), (x, y, color.getRgb())
        assert color.green() == pen.INK.green(), (x, y, color.getRgb())
        assert color.blue() == pen.INK.blue(), (x, y, color.getRgb())
        assert color.alpha() == 255, (x, y, color.getRgb())

    # Center of the box remains untouched (transparent).
    assert image.pixelColor(int(expected.center().x()), int(expected.center().y())).alpha() == 0

    # Verify draw-in animation traces smoothly with sharp corner at mid-animation.
    mid = _render(made, size=(300, 200), t=(start + end) / 2)
    assert mid.pixelColor(int(expected.right() + 1), int(expected.top() - 2)) == pen.INK
    assert mid.pixelColor(int(expected.left() - 2), int(expected.bottom() + 1)).alpha() == 0


def test_circle_is_smooth_closed_symmetrical_and_respects_room(app):
    target = Rect(200, 200, 120, 24)
    made_open = pen.plan([Mark("circle", target)], QRectF(0, 0, 600, 500))
    stroke = made_open[0][0][0]
    assert stroke.closed is True
    assert stroke.sharp is False
    assert stroke.points[0] == stroke.points[-1]

    # Symmetric about target center when unrestricted.
    cx, cy = QRectF(*target).center().toTuple()
    xs = [pt.x() for pt in stroke.points]
    ys = [pt.y() for pt in stroke.points]
    assert math.isclose(min(xs) + max(xs), 2 * cx, abs_tol=1e-6)
    assert math.isclose(min(ys) + max(ys), 2 * cy, abs_tol=1e-6)

    # Neighbouring text directly above and below restricts vertical reach.
    others = [
        Element("above", "text", "Previous line", Rect(200, 178, 120, 20)),
        Element("below", "text", "Next line", Rect(200, 226, 120, 20)),
    ]
    made_tight = pen.plan([Mark("circle", target)], QRectF(0, 0, 600, 500), others)
    tight_ys = [pt.y() for pt in made_tight[0][0][0].points]
    assert max(tight_ys) - min(tight_ys) < max(ys) - min(ys)


def test_underline_is_exact_horizontal_and_supports_multiline(app):
    line1 = Rect(50, 100, 140, 20)
    line2 = Rect(50, 126, 90, 20)
    made = pen.plan([Mark("underline", line1, lines=(line1, line2))], QRectF(0, 0, 400, 300))
    strokes = made[0][0]
    assert len(strokes) == 2
    for line, stroke in zip((line1, line2), strokes, strict=True):
        expected_y = line.y + line.h + 2
        assert stroke.closed is False
        assert stroke.sharp is False
        assert stroke.points == [
            QPointF(line.x, expected_y),
            QPointF(line.x + line.w, expected_y),
        ]


def test_arrow_has_smooth_curve_and_symmetric_arrowhead(app):
    src = Rect(40, 40, 80, 40)
    dst = Rect(240, 200, 80, 40)
    made = pen.plan([Mark("arrow", src, dst)], QRectF(0, 0, 600, 500))
    strokes = made[0][0]
    assert len(strokes) == 3
    shaft, prong1, prong2 = strokes
    assert len(shaft.points) == 49
    assert shaft.closed is False and shaft.sharp is False
    assert prong1.points[-1] == shaft.points[-1]
    assert prong2.points[-1] == shaft.points[-1]
    assert math.isclose(prong1.length, prong2.length, abs_tol=1e-6)

    # Prongs form equal angles on opposite sides of the shaft tangent at the tip.
    tip, back = shaft.points[-1], shaft.points[-4]
    tangent = math.atan2(tip.y() - back.y(), tip.x() - back.x())
    a1 = math.atan2(tip.y() - prong1.points[0].y(), tip.x() - prong1.points[0].x())
    a2 = math.atan2(tip.y() - prong2.points[0].y(), tip.x() - prong2.points[0].x())
    assert math.isclose(abs(a1 - tangent), 0.52, abs_tol=1e-6)
    assert math.isclose(abs(a2 - tangent), 0.52, abs_tol=1e-6)
    assert math.isclose((a1 - tangent) + (a2 - tangent), 0.0, abs_tol=1e-6)

    # Fixed length formula: min(18.0, max(9.0, long * 0.4))
    expected_len = min(18.0, max(9.0, math.dist(shaft.points[0].toTuple(), shaft.points[-1].toTuple()) * 0.4))
    assert math.isclose(prong1.length, expected_len, abs_tol=1e-6)


@pytest.mark.parametrize("mark", [
    Mark("box", Rect(40, 40, 100, 50), label="Box"),
    Mark("circle", Rect(40, 40, 100, 30), label="1"),
    Mark("underline", Rect(40, 60, 140, 20), label="Read"),
    Mark("arrow", Rect(40, 40, 60, 30), Rect(180, 120, 60, 30), label="Move"),
])
def test_paint_lifecycle_for_all_shapes_and_labels(app, mark):
    made = pen.plan([mark], QRectF(0, 0, 300, 200))
    _, _, start, end = made[0]

    empty = _render(made, t=0.0)
    assert empty.pixelColor(90, 65).alpha() == 0

    mid = _render(made, t=(start + end) / 2)
    assert any(
        mid.pixelColor(x, y).alpha() > 0
        for x in range(0, 300, 2)
        for y in range(0, 200, 2)
    )

    done = _render(made, t=None)
    assert any(
        done.pixelColor(x, y).alpha() > 0
        for x in range(0, 300, 2)
        for y in range(0, 200, 2)
    )


@pytest.mark.parametrize("shape", [
    {"kind": "rect", "points": [20, 20, 120, 80], "color": "red"},
    {"kind": "ellipse", "points": [40, 40, 160, 100], "color": "blue"},
    {"kind": "curve", "points": [10, 80, 60, 20, 120, 90, 180, 30], "color": "green"},
    {"kind": "line", "points": [20, 100, 150, 100, 150, 150], "color": "black"},
    {"kind": "arrow", "points": [20, 20, 160, 120], "color": "orange"},
    {"kind": "text", "points": [100, 100], "color": "black", "text": "Hello"},
])
def test_evals_free_renders_all_shape_kinds(app, shape):
    image = QImage(220, 180, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    assert eval_drawing._free(painter, shape) is True
    painter.end()
    assert any(
        image.pixelColor(x, y).alpha() > 0
        for x in range(0, 220, 2)
        for y in range(0, 180, 2)
    )


def test_stroke_sample_covers_sparse_geometry_for_box_and_underline(app):
    bounds = QRectF(0, 0, 800, 600)
    underline = pen.plan([Mark("underline", Rect(100, 200, 160, 20))], bounds)[0][0][0]
    samples = underline.sample(step=10.0)
    assert samples[0] == QPointF(100, 222)
    assert samples[-1] == QPointF(260, 222)
    assert len(samples) >= 16
    assert all(
        math.dist(a.toTuple(), b.toTuple()) <= 10.0 + 1e-6
        for a, b in pairwise(samples)
    )

    box = pen.plan([Mark("box", Rect(100, 100, 120, 60))], bounds)[0][0][0]
    box_samples = box.sample(step=10.0)
    assert len(box_samples) >= 36
    # All four edges are sampled (not just two corners).
    xs = [pt.x() for pt in box_samples]
    ys = [pt.y() for pt in box_samples]
    assert any(95 < x < 225 and math.isclose(y, 95.0, abs_tol=1e-6) for x, y in zip(xs, ys, strict=True))
    assert any(95 < x < 225 and math.isclose(y, 165.0, abs_tol=1e-6) for x, y in zip(xs, ys, strict=True))
    assert any(math.isclose(x, 226.0, abs_tol=1e-6) and 96 < y < 164 for x, y in zip(xs, ys, strict=True))


def test_underline_box_is_non_empty_and_close_button_avoids_underline_stroke(app):
    bounds = QRectF(0, 0, 800, 600)
    mark = Mark("underline", Rect(650, 300, 145, 20))
    made = pen.plan([mark], bounds)
    boxes = ui_drawing._boxes(made)
    assert len(boxes) == 1
    assert not boxes[0].isEmpty()
    assert boxes[0].height() >= pen.WIDTH

    drawing = Drawing([mark], [Element(1, "text", "Right text", Rect(650, 270, 145, 25))], ("k", None, None), [])
    x_place = ui_drawing._place_for_x(made, drawing, bounds)
    # The close button must not overlap the underline ink band (y = 320..324, x = 650..795).
    underline_band = QRectF(650, 320, 145, 4)
    assert not x_place.intersects(underline_band)


@pytest.mark.parametrize("mark", [
    Mark("underline", Rect(100, 100, 0, 20)),
    Mark("box", Rect(100, 100, 0, 0)),
    Mark("circle", Rect(100, 100, 0, 0)),
    Mark("arrow", Rect(100, 100, 40, 20), Rect(100, 100, 40, 20)),
])
def test_degenerate_rects_plan_and_paint_without_error(app, mark):
    made = pen.plan([mark], QRectF(0, 0, 300, 200))
    _, _, start, end = made[0]
    _render(made, t=(start + end) / 2)
    _render(made, t=None)


def test_stroke_translated_and_shift_entry_preserve_geometry_and_timing(app):
    bounds = QRectF(0, 0, 600, 400)
    made = pen.plan([Mark("box", Rect(40, 40, 100, 40), label="1")], bounds)
    orig_strokes, orig_label, start, end = made[0]
    shifted_strokes, shifted_label, s2, e2 = pen.shift_entry(made[0], 15.0, 38.0)

    assert (s2, e2) == (start, end)
    assert shifted_label == (orig_label[0].translated(15.0, 38.0), orig_label[1])
    for orig, moved in zip(orig_strokes, shifted_strokes, strict=True):
        assert moved.points == [pt + QPointF(15.0, 38.0) for pt in orig.points]
        assert moved.along == orig.along
        assert moved.length == orig.length
        assert moved.width == orig.width
        assert moved.closed == orig.closed
        assert moved.sharp == orig.sharp


def test_replan_mark_updates_arrow_and_keeps_timing(app):
    bounds = QRectF(0, 0, 600, 400)
    other = Mark("box", Rect(40, 260, 80, 30))
    arrow = Mark("arrow", Rect(40, 40, 80, 30), Rect(300, 180, 80, 30), label="go")
    made = pen.plan([other, arrow], bounds)
    orig_start, orig_end = made[1][2:]

    moved_arrow = Mark("arrow", Rect(40, 100, 80, 30), Rect(300, 180, 80, 30), label="go")
    replanned = pen.replan_mark(moved_arrow, bounds, [], [other], [made[0]], orig_start, orig_end)
    assert replanned[2:] == (orig_start, orig_end)
    assert replanned[0][0].points[0].y() > made[1][0][0].points[0].y()
    tip = replanned[0][0].points[-1]
    to_box = QRectF(*moved_arrow.to).adjusted(-6, -5, 6, 5)
    assert to_box.left() <= tip.x() <= to_box.right() and to_box.top() <= tip.y() <= to_box.bottom()
    assert replanned[1] is not None and replanned[1][1] == "go"

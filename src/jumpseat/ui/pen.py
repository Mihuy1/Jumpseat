"""Clean, smooth marks painted over the screen, with sharp-cornered boxes. Only paints: where a mark goes is decided in `agent.drawing`."""
from __future__ import annotations

import math
from itertools import pairwise

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF

from ..types import Element, Mark, Rect

INK = QColor("#ff3b5c")
PAPER = QColor(255, 255, 255, 235)
WIDTH = 4.0
# Handwriting that ships with macOS, the first that is there; else whatever Qt calls cursive.
HANDS = ["Bradley Hand", "Noteworthy", "Marker Felt"]


def _hand(size: int) -> QFont:
    font = QFont()
    font.setFamilies(HANDS)
    font.setStyleHint(QFont.StyleHint.Cursive)
    font.setPixelSize(size)
    font.setBold(True)
    return font


class Stroke:
    """One smooth line of uniform width: points along a path, whether it closes, and whether corners stay sharp."""

    def __init__(self, path: list[QPointF], width: float = WIDTH, *,
                 closed: bool = False, sharp: bool = False) -> None:
        self.width = width
        self.closed = closed
        self.sharp = sharp
        self.points = list(path)
        if closed and self.points and self.points[0] != self.points[-1]:
            self.points.append(self.points[0])
        self.along = [0.0]
        for a, b in pairwise(self.points):
            self.along.append(self.along[-1] + math.dist(a.toTuple(), b.toTuple()))
        self.length = self.along[-1] or 1.0

    def path(self, part: float) -> QPainterPath:
        """The stroke as far as it has been drawn (0..1)."""
        p = QPainterPath()
        if part <= 0 or not self.points:
            return p
        if part >= 1.0:
            p.moveTo(self.points[0])
            for pt in self.points[1:-1] if self.closed else self.points[1:]:
                p.lineTo(pt)
            if self.closed:
                p.closeSubpath()
            return p
        target = part * self.length
        p.moveTo(self.points[0])
        for i in range(1, len(self.points)):
            a, b = self.points[i - 1], self.points[i]
            da, db = self.along[i - 1], self.along[i]
            if db <= target:
                p.lineTo(b)
            else:
                if db > da:
                    p.lineTo(a + (b - a) * ((target - da) / (db - da)))
                break
        return p

    def sample(self, step: float = 8.0) -> list[QPointF]:
        """Points spaced at most `step` apart along the stroke, for keeping labels and the x off it."""
        if len(self.points) < 2:
            return list(self.points)
        out = [self.points[0]]
        next_d = step
        for i in range(1, len(self.points)):
            a, b = self.points[i - 1], self.points[i]
            da, db = self.along[i - 1], self.along[i]
            while next_d < db:
                out.append(a + (b - a) * ((next_d - da) / (db - da)))
                next_d += step
            if i == len(self.points) - 1 or db >= next_d:
                out.append(b)
                next_d = db + step
        return out

    def translated(self, dx: float, dy: float) -> Stroke:
        """A copy shifted by `(dx, dy)` in screen points, preserving arc lengths."""
        moved = Stroke.__new__(Stroke)
        moved.width = self.width
        moved.closed = self.closed
        moved.sharp = self.sharp
        offset = QPointF(dx, dy)
        moved.points = [pt + offset for pt in self.points]
        moved.along = list(self.along)
        moved.length = self.length
        return moved


def _ink(p: QPainter, strokes: list[tuple[Stroke, float]], color: QColor) -> None:
    """A light halo under all of them, so that they show on a dark or a red page, and then the ink."""
    drawn = [(stroke, stroke.path(part)) for stroke, part in strokes if part > 0]
    for stroke, path in drawn:
        cap = Qt.PenCapStyle.FlatCap if stroke.sharp else Qt.PenCapStyle.RoundCap
        join = Qt.PenJoinStyle.MiterJoin if stroke.sharp else Qt.PenJoinStyle.RoundJoin
        p.strokePath(path, QPen(QColor(255, 255, 255, 215), stroke.width + 3.2, Qt.PenStyle.SolidLine, cap, join))
    for stroke, path in drawn:
        cap = Qt.PenCapStyle.FlatCap if stroke.sharp else Qt.PenCapStyle.RoundCap
        join = Qt.PenJoinStyle.MiterJoin if stroke.sharp else Qt.PenJoinStyle.RoundJoin
        p.strokePath(path, QPen(color, stroke.width, Qt.PenStyle.SolidLine, cap, join))


def _bent(a: QPointF, b: QPointF, bow: float, n: int = 24) -> list[QPointF]:
    """From a to b, bulging by `bow` to the left of the way there on screen (negative: to the right)."""
    way = b - a
    normal = QPointF(way.y(), -way.x()) / (math.hypot(way.x(), way.y()) or 1)
    return [a + way * t + normal * (bow * 4 * t * (1 - t)) for t in (i / n for i in range(n + 1))]


def _loop(c: QPointF, a: float, b: float, n: float = 2.0) -> Stroke:
    """A smooth closed superellipse around `c`. n is 2 for an ellipse, more for a squarer one."""
    path = []
    for i in range(120):
        turn = math.tau * i / 120
        cos, sin = math.cos(turn), math.sin(turn)
        x = math.copysign(abs(cos) ** (2 / n), cos) * a
        y = math.copysign(abs(sin) ** (2 / n), sin) * b
        path.append(c + QPointF(x, y))
    return Stroke(path, closed=True)


def _circle(target: QRectF, room: tuple[float, float]) -> Stroke:
    """A smooth closed oval around `target`: it gets squarer only when a long thing would make it run far out at the sides.
    room is how far it may reach above and below before it meets other words."""
    hw, hh = target.width() / 2, target.height() / 2
    want = min(max(7.0, hh * 0.8), 18.0)
    up, down = min(want, room[0]), min(want, room[1])
    a, b = hw + min(max(8.0, hw * 0.28), 22.0), hh + (up + down) / 2
    centre = target.center() + QPointF(0, (down - up) / 2)
    # The words reach less far up and down than their rect does.
    n = 2.0
    while n < 8 and ((hw + 3) / a) ** n + (hh * 0.75 / b) ** n > 0.88:  # the ends of the words well inside
        n += 0.2
    return _loop(centre, a, b, n)


def _sides(box: QRectF) -> list[Stroke]:
    """A crisp, closed rectangle with sharp 90° corners."""
    corners = [box.topLeft(), box.topRight(), box.bottomRight(), box.bottomLeft()]
    return [Stroke(corners, closed=True, sharp=True)]


def _head(path: list[QPointF], size: float) -> list[Stroke]:
    """Two symmetric straight prongs meeting at the tip, which is the last point of the path."""
    tip, back = path[-1], path[-4 if len(path) > 4 else 0]
    angle = math.atan2(tip.y() - back.y(), tip.x() - back.x())
    strokes = []
    for side in (-1, 1):
        turn = angle + side * 0.52
        end = tip - QPointF(math.cos(turn), math.sin(turn)) * size
        strokes.append(Stroke([end, tip]))
    return strokes


def _edge(rect: QRectF, towards: QPointF) -> QPointF:
    """Where a line from the middle leaves the rectangle, so that an arrow doesn't cover what it points at."""
    c, d = rect.center(), towards - rect.center()
    if not d.x() and not d.y():
        return c
    t = min(rect.width() / 2 / abs(d.x()) if d.x() else 9e9, rect.height() / 2 / abs(d.y()) if d.y() else 9e9, 1)
    return c + d * t


def words(e: Element) -> Rect:
    """About where the words of a one-line text are, for keeping off them: the reader gives the rect of the block, often a
    whole column. Worked out from the words and the height of the line, as if they start at the left. A taller rect stays
    whole."""
    x, y, w, h = e.rect
    if h > 26 or not e.name.strip():
        return e.rect
    font = QFont()
    font.setPixelSize(max(8, round(h * 0.875)))
    return Rect(x, y, min(w, QFontMetricsF(font).horizontalAdvance(e.name) * 1.05 + 2), h)


def wordy(e: Element) -> bool:
    """A text, or a link that is only a line of words. Buttons, fields and tall links have room of their own around them."""
    return e.role == "text" or e.role == "link" and e.rect.h <= 22


def ink_of(seen: list[Element]) -> list[QRectF]:
    """Where the other things on the page have something to read or press: what a mark or a label should not cover."""
    found = []
    for e in seen:
        x, y, w, h = e.rect
        if any(o is not e and o.rect.w < w and x <= o.rect.x and y <= o.rect.y and o.rect.x + o.rect.w <= x + w
               and o.rect.y + o.rect.h <= y + h for o in seen):
            continue  # a row or another container: what is in it counts by itself
        r = QRectF(*(words(e) if wordy(e) else e.rect))
        found.append(r.adjusted(0, r.height() * 0.18, 0, -r.height() * 0.18))  # the space between lines is free
    return found


def _room(target: QRectF, others: list[QRectF]) -> tuple[float, float]:
    """How far a loop around the target can reach above and below before it meets words."""
    up = down = 99.0
    for o in others:
        if o.left() < target.right() and o.right() > target.left() and not target.contains(o.center()):
            if o.center().y() < target.center().y():
                up = min(up, target.top() - o.bottom())
            else:
                down = min(down, o.top() - target.bottom())
    return max(3.5, up - 2.5), max(3.5, down - 2.5)  # the pen has a width, and the end drifts out


def _strokes(m: Mark, bounds: QRectF, others: list[QRectF]) -> list[Stroke]:
    box = QRectF(*m.on).adjusted(-6, -5, 6, 5)
    if m.shape == "arrow" and m.to:
        end = QRectF(*m.to).adjusted(-6, -5, 6, 5)
        a, b = _edge(box, end.center()), _edge(end, box.center())
        long = math.dist(a.toTuple(), b.toTuple())
        bow = min(long * 0.14, 46.0)
        if math.dist(_bent(a, b, bow)[12].toTuple(), bounds.center().toTuple()) > \
                math.dist(_bent(a, b, -bow)[12].toTuple(), bounds.center().toTuple()):
            bow = -bow  # bulge towards the middle of the screen, not off it
        path = _bent(a, b, bow, 48)
        return [Stroke(path), *_head(path, min(18.0, max(9.0, long * 0.4)))]
    if m.shape == "underline":
        return [Stroke([QPointF(on.x, on.y + on.h + 2), QPointF(on.x + on.w, on.y + on.h + 2)])
                for on in m.lines or (m.on,)]
    if m.shape == "box":
        return _sides(box)
    target = QRectF(*m.on)
    return [_circle(target, _room(target, others))]


def _number(words: str) -> bool:
    return words.strip(" .#)").isdigit()


def covered(spot: QRectF, things: list[QRectF]) -> float:
    return sum(i.width() * i.height() for i in (spot.intersected(t) for t in things if spot.intersects(t)))


def spot_beside(box: QRectF, w: float, h: float, bounds: QRectF, marked: list[QRectF], others: list[QRectF]) -> QRectF:
    """The place beside the mark where a label of this size covers the least; among equals, the first."""
    spots = []
    for gap in (3, 14, 30):
        for f in (0.5, 0.0, 1.0, 0.25, 0.75):  # along each side: its middle first
            x = box.left() + (box.width() - w) * f
            y = box.top() + (box.height() - h) * f
            spots += [(gap, 0, QRectF(box.right() + gap, y, w, h)), (gap, 1, QRectF(x, box.top() - h - gap, w, h)),
                      (gap, 2, QRectF(x, box.bottom() + gap, w, h)), (gap, 3, QRectF(box.left() - w - gap, y, w, h))]
    best, least = spots[0][2], math.inf
    for gap, side, spot in spots:
        spot.translate(max(0, bounds.left() - spot.left()) - max(0, spot.right() - bounds.right()),
                       max(0, bounds.top() - spot.top()) - max(0, spot.bottom() - bounds.bottom()))  # kept on screen
        cost = 4 * covered(spot, marked) + covered(spot, others) + gap * 2 + side
        if cost < least:
            best, least = spot, cost
    return best


def _label_font(words: str) -> QFont:
    return _hand(30 if _number(words) else 19)


PlanEntry = tuple[list[Stroke], tuple[QRectF, str] | None, float, float]
Plan = list[PlanEntry]


def _mark_box(mark: Mark, strokes: list[Stroke], taken: list[QRectF]) -> QRectF:
    """Bounding box for placing a label beside `mark`, adding stroke obstacles to `taken`."""
    if mark.shape == "arrow":  # a slanted line is in the way only where it goes
        taken += [QRectF(d.x() - 4, d.y() - 4, 8, 8) for s in strokes for d in s.sample()]
        return QRectF(*mark.on).adjusted(-6, -5, 6, 5)
    dots = [point for s in strokes for point in s.points]
    return QPolygonF(dots).boundingRect().adjusted(-2, -2, 2, 2)


def _place_label(words: str, box: QRectF, bounds: QRectF, taken: list[QRectF],
                 others: list[QRectF]) -> tuple[QRectF, str]:
    metrics = QFontMetricsF(_label_font(words))
    h = metrics.height() - (6 if _number(words) else -2)
    w = max(h, metrics.horizontalAdvance(words) + 14)
    return spot_beside(box, w, h, bounds, taken, others), words


def shift_entry(entry: PlanEntry, dx: float, dy: float) -> PlanEntry:
    """Shift a planned mark's strokes and label rect by `(dx, dy)` without changing its timing."""
    strokes, label, start, end = entry
    moved_strokes = [s.translated(dx, dy) for s in strokes]
    moved_label = (label[0].translated(dx, dy), label[1]) if label else None
    return moved_strokes, moved_label, start, end


def replan_mark(mark: Mark, bounds: QRectF, seen: list[Element], other_marks: list[Mark],
                other_entries: Plan, start: float, end: float) -> PlanEntry:
    """Re-plan one mark (e.g. an arrow whose ends moved differently), keeping its timing."""
    others = ink_of(seen)
    strokes = _strokes(mark, bounds, others)
    label = None
    if mark.label:
        taken: list[QRectF] = []
        for m, (ss, lbl, *_) in zip(other_marks, other_entries, strict=True):
            taken.append(_mark_box(m, ss, taken))
            if lbl:
                taken.append(lbl[0])
        box = _mark_box(mark, strokes, taken)
        taken.append(box)
        label = _place_label(mark.label, box, bounds, taken, others)
    return strokes, label, start, end


def plan(marks: list[Mark], bounds: QRectF, seen: list[Element] = ()) -> Plan:
    """For each mark its strokes, its label and where it goes, and when the pen starts and ends, in seconds.
    seen is what is in the window: loops and labels keep off it."""
    others = ink_of(list(seen))
    drawn = [_strokes(m, bounds, others) for m in marks]
    taken, boxes = [], []
    for m, strokes in zip(marks, drawn, strict=True):
        boxes.append(_mark_box(m, strokes, taken))
        taken.append(QRectF(boxes[-1]))
    out, clock = [], 0.0
    for m, strokes, box in zip(marks, drawn, boxes, strict=True):
        label = None
        if m.label:
            label = _place_label(m.label, box, bounds, taken, others)
            taken.append(label[0])
        takes = min(0.6, max(0.3, sum(s.length for s in strokes) / 1200))
        out.append((strokes, label, clock, clock + takes))
        clock += takes + (0.15 if label else 0.05)  # the pen is lifted, longer when it writes
    return out


def paint(p: QPainter, made: Plan, t: float | None = None) -> None:
    """In screen points. t is the seconds since the pen started; None is the finished drawing."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for strokes, label, start, end in made:
        if t is not None and t <= start:
            break
        done = 1.0 if t is None else min(1.0, (t - start) / (end - start))
        done = done * done * (3 - 2 * done)  # smooth ease-in and ease-out
        if done >= 1.0:
            parts = [(stroke, 1.0) for stroke in strokes]
        else:
            length, parts = done * sum(s.length for s in strokes), []
            for stroke in strokes:
                parts.append((stroke, min(1.0, max(0.0, length / stroke.length))))
                length -= stroke.length
        _ink(p, parts, INK)
        if label and (t is None or t >= end):
            spot, words = label
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(PAPER)
            p.drawRoundedRect(spot, 8, 8)
            p.setFont(_label_font(words))
            # A number is small to see: its strokes are thickened.
            p.setPen(QPen(INK.darker(115), 1))
            for shift in (0, 0.7, 1.4) if _number(words) else (0,):
                p.drawText(spot.translated(shift - 0.7 if _number(words) else 0, 0), Qt.AlignmentFlag.AlignCenter, words)

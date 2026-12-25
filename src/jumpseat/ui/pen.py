"""Marks that look drawn by hand with a pen. Only paints: where a mark goes is decided in `agent.drawing`.

The small differences come from the mark itself, so every repaint and every screen gets the same line."""
from __future__ import annotations

import math
import random
from itertools import pairwise

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF

from ..types import Element, Mark, Rect

INK = QColor("#ff3b5c")
PAPER = QColor(255, 255, 255, 235)
WIDTH = 4.0  # of the pen, in the middle of a stroke
# Handwriting that ships with macOS, the first that is there; else whatever Qt calls cursive.
HANDS = ["Bradley Hand", "Noteworthy", "Marker Felt"]


def _hand(size: int) -> QFont:
    font = QFont()
    font.setFamilies(HANDS)
    font.setStyleHint(QFont.StyleHint.Cursive)
    font.setPixelSize(size)
    font.setBold(True)
    return font


def _wave(rng: random.Random, amount: float):
    """A slow unevenness of the hand, as a function of the distance along a stroke. Never more than `amount`."""
    parts = [(rng.uniform(*long), rng.uniform(0, math.tau), share) for long, share in (((130, 210), 0.65), ((55, 90), 0.35))]
    return lambda d: amount * sum(share * math.sin(d / long * math.tau + turn) for long, turn, share in parts)


class Stroke:
    """One movement of the pen: points close together along a path, and how wide the line is at each."""

    def __init__(self, rng: random.Random, path: list[QPointF], wobble: float = 1.2, width: float = WIDTH,
                 steady: bool = False) -> None:
        """steady: a straight line drawn with care, of one width but for its very ends."""
        points = [path[0]]
        for a, b in pairwise(path):  # a point every few pixels
            n = max(1, math.ceil(math.dist(a.toTuple(), b.toTuple()) / 3))
            points += [a + (b - a) * (i / n) for i in range(1, n + 1)]
        along = [0.0]
        for a, b in pairwise(points):
            along.append(along[-1] + math.dist(a.toTuple(), b.toTuple()))
        self.length = along[-1] or 1.0
        off, press = _wave(rng, wobble), _wave(rng, 0 if steady else 0.16)
        self.points, self.widths, self.along = [], [], along
        for i, (point, d) in enumerate(zip(points, along, strict=True)):
            step = points[min(i + 1, len(points) - 1)] - points[max(i - 1, 0)]
            normal = QPointF(-step.y(), step.x()) / (math.hypot(step.x(), step.y()) or 1)
            held = min(1.0, d / 12, (self.length - d) / 12)  # the two ends stay where they were meant
            self.points.append(point + normal * off(d) * held)
            thin = min(1.0, 0.7 + d / 14, 0.65 + (self.length - d) / 14) if steady else \
                min(1.0, 0.45 + d / 22, 0.35 + (self.length - d) / 30)  # tapered ends
            self.widths.append(width * thin * (1 + press(d)))

    def shape(self, part: float) -> list[QPainterPath]:
        """The ink as far as the pen has come, in pieces to fill one by one."""
        n = sum(d <= part * self.length + 0.01 for d in self.along)
        left, right, caps = [], [], []
        for i in range(n):
            step = self.points[min(i + 1, len(self.points) - 1)] - self.points[max(i - 1, 0)]
            side = QPointF(-step.y(), step.x()) / (math.hypot(step.x(), step.y()) or 1) * (self.widths[i] / 2)
            left.append(self.points[i] + side)
            right.append(self.points[i] - side)
        body = QPainterPath()
        body.setFillRule(Qt.FillRule.WindingFill)
        body.addPolygon(QPolygonF(left + right[::-1]))
        for i in (0, n - 1):  # round ends, each its own path: in one with the body they could cut a hole in it
            cap = QPainterPath()
            cap.addEllipse(self.points[i], self.widths[i] / 2, self.widths[i] / 2)
            caps.append(cap)
        return [body, *caps]


def _ink(p: QPainter, strokes: list[tuple[Stroke, float]], color: QColor) -> None:
    """A light edge under all of them, so that they show on a dark or a red page, and then the ink."""
    shapes = [piece for stroke, part in strokes if part > 0 for piece in stroke.shape(part)]
    edge = QPen(QColor(255, 255, 255, 215), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    for shape in shapes:
        p.strokePath(shape, edge)
    for shape in shapes:
        p.fillPath(shape, color)


def _bent(a: QPointF, b: QPointF, bow: float, n: int = 24) -> list[QPointF]:
    """From a to b, bulging by `bow` to the left of the way there on screen (negative: to the right)."""
    way = b - a
    normal = QPointF(way.y(), -way.x()) / (math.hypot(way.x(), way.y()) or 1)
    return [a + way * t + normal * (bow * 4 * t * (1 - t)) for t in (i / n for i in range(n + 1))]


def _loop(rng: random.Random, c: QPointF, a: float, b: float, n: float, wobble: float) -> Stroke:
    """Once around and a bit further, the end passing outside the start. n is 2 for an ellipse, more for a squarer one."""
    start, over = math.radians(rng.uniform(195, 235)), rng.uniform(0.45, 0.75)
    tilt = rng.uniform(-1, 1) * min(math.radians(3), math.atan(min(2.5, b * 0.06) / max(a, 1)))
    sweep, out = math.tau + over, min(4.0, 0.16 * min(a, b)) + 1
    path = []
    for i in range(121):
        t = i / 120
        turn = start + sweep * t
        cos, sin = math.cos(turn), math.sin(turn)
        x = math.copysign(abs(cos) ** (2 / n), cos) * (a + out * t**3)  # only ever outwards, away from what is inside
        y = math.copysign(abs(sin) ** (2 / n), sin) * (b + min(out, b * 0.1) * t**3)
        path.append(c + QPointF(x * math.cos(tilt) - y * math.sin(tilt), x * math.sin(tilt) + y * math.cos(tilt)))
    return Stroke(rng, path, wobble)


def _circle(rng: random.Random, target: QRectF, room: tuple[float, float]) -> Stroke:
    """A loose loop, as round as it can be: it gets squarer only when a long thing would make it run far out at the sides.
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
    return _loop(rng, centre, a, b, n, 1.3 if min(up, down) >= 6 else 0.6)


def _sides(rng: random.Random, box: QRectF) -> list[Stroke]:
    """Four straight lines: at the corners each runs a little past or stops a little short, and none is quite level."""
    corners = [box.topLeft(), box.topRight(), box.bottomRight(), box.bottomLeft()]
    strokes = []
    for i, a in enumerate(corners):
        b = corners[(i + 1) % 4]
        way = (b - a) / (math.hypot((b - a).x(), (b - a).y()) or 1)
        across = QPointF(-way.y(), way.x())
        a = a - way * rng.uniform(-2, 6) + across * rng.uniform(-0.9, 0.9)
        b = b + way * rng.uniform(-2, 6) + across * rng.uniform(-0.9, 0.9)
        strokes.append(Stroke(rng, [a, b], 0, steady=True))
    return strokes


def _head(rng: random.Random, path: list[QPointF], size: float) -> list[Stroke]:
    """Two short strokes into the tip, which is the last point of the path."""
    tip, back = path[-1], path[-4 if len(path) > 4 else 0]
    angle = math.atan2(tip.y() - back.y(), tip.x() - back.x())
    strokes = []
    for side in (-1, 1):
        turn = angle + side * rng.uniform(0.45, 0.6)
        end = tip - QPointF(math.cos(turn), math.sin(turn)) * size * rng.uniform(0.9, 1.15)
        strokes.append(Stroke(rng, _bent(end, tip, side * 1.2), 0.3))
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
    # Seeded from the mark: every repaint, and every screen, gets the same hand.
    rng = random.Random(repr((m.shape, tuple(m.on), m.to and tuple(m.to))))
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
        return [Stroke(rng, path, 1.0), *_head(rng, path, min(18.0, max(9.0, long * 0.4)))]
    if m.shape == "underline":
        out = []
        for on in m.lines or (m.on,):
            y = on.y + on.h + 2
            a = QPointF(on.x - rng.uniform(1, 4), y + rng.uniform(0, 1))
            b = QPointF(on.x + on.w + rng.uniform(2, 6), y - rng.uniform(0, 1))
            out.append(Stroke(rng, _bent(a, b, -rng.uniform(0, 0.8)), 0, steady=True))
        return out
    if m.shape == "box":
        return _sides(rng, box)
    target = QRectF(*m.on)
    return [_circle(rng, target, _room(target, others))]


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


Plan = list[tuple[list[Stroke], tuple[QRectF, str] | None, float, float]]


def plan(marks: list[Mark], bounds: QRectF, seen: list[Element] = ()) -> Plan:
    """For each mark its strokes, its label and where it goes, and when the pen starts and ends, in seconds.
    seen is what is in the window: loops and labels keep off it."""
    others = ink_of(list(seen))
    drawn = [_strokes(m, bounds, others) for m in marks]
    taken, boxes = [], []
    for m, strokes in zip(marks, drawn, strict=True):
        dots = [point for s in strokes for point in s.points]
        if m.shape == "arrow":  # a slanted line is in the way only where it goes
            taken += [QRectF(d.x() - 3, d.y() - 3, 6, 6) for d in dots[::3]]
            boxes.append(QRectF(*m.on).adjusted(-6, -5, 6, 5))
        else:
            boxes.append(QPolygonF(dots).boundingRect().adjusted(-2, -2, 2, 2))
        taken.append(QRectF(boxes[-1]))
    out, clock = [], 0.0
    for m, strokes, box in zip(marks, drawn, boxes, strict=True):
        label = None
        if m.label:
            metrics = QFontMetricsF(_label_font(m.label))
            h = metrics.height() - (6 if _number(m.label) else -2)
            w = max(h, metrics.horizontalAdvance(m.label) + 14)
            spot = spot_beside(box, w, h, bounds, taken, others)
            taken.append(spot)
            label = spot, m.label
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
        done = done * done * (3 - 2 * done)  # the pen sets off and arrives slowly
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

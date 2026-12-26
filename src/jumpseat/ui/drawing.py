"""Puts a drawing over the screen, and takes it away when it no longer fits or the user is done with it.

It stays until another window is in front, the window moves, shows another page or is scrolled, a marked thing moves or
changes, or the user presses Esc or the x. Nothing is looked at while there is no drawing."""
from __future__ import annotations

import logging
import math
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ..types import DesktopError, Drawing, Element, Rect, StaleTarget
from . import native, pen, theme

log = logging.getLogger(__name__)

STAYS = 300.0  # seconds, if nothing else clears it
EVERY = 0.25  # seconds between looks; one takes about a millisecond
SHIFT = 3  # points a thing may seem to move without having moved
FADE = 0.15
SIZE = 26  # of the x
SCROLLED = 12  # points within half a second, so that a finger resting on the trackpad is none


class Watch:
    """Whether a drawing still fits. A reason counts only when two looks in a row give it."""

    def __init__(self, desktop: Any, drawing: Drawing) -> None:
        self.desktop, self.window, self.held = desktop, drawing.window, drawing.held
        self._last = ""

    def check(self) -> str:
        """Why it has to go, or ""."""
        try:
            found = self._look()
        except Exception:  # a failed reading says nothing
            log.debug("Could not look at the drawing's window", exc_info=True)
            return ""
        confirmed, self._last = found if found == self._last else "", found
        return confirmed

    def _look(self) -> str:
        now = self.desktop.look_at_window()
        if now is None:
            return self._last
        (key, rect, title), (old_key, old_rect, old_title) = now, self.window
        if key != old_key:
            return "another window"
        if rect and old_rect and _moved(rect, old_rect):
            return "window moved"
        if None not in (title, old_title) and title != old_title:
            return "another page"
        for group in self.held:
            # One counter in a large marked area may tick; more than a third of it changing is something else.
            may = len(group) // 3 if len(group) > 3 else 0
            if sum(self._differs(e, *was) for e, was in group) > may:
                return "marked thing changed"
        return ""

    def _differs(self, element: Element, rect: Rect, said: str) -> bool:
        try:
            now = self.desktop.look_at(element)
        except StaleTarget:
            return True
        except DesktopError:
            return False
        return now is not None and (_moved(now[0], rect) or now[1] != said)


def _moved(a: Rect, b: Rect) -> bool:
    return any(abs(x - y) > SHIFT for x, y in zip(a, b, strict=True))


class Scrolling:
    """Whether the user scrolled in the window with the drawing."""

    def __init__(self, window: Rect | None) -> None:
        self.window, self._since, self._far = window, -9.0, 0.0

    def moved(self, distance: float, at: tuple[float, float], now: float) -> bool:
        if self.window and not self.window.contains(*at):
            return False
        if now - self._since > 0.5:
            self._since, self._far = now, 0.0
        self._far += distance
        return self._far > SCROLLED


def _listen(scrolling: Scrolling, clear: Callable[[str], None]) -> Callable[[], None]:
    """Hears of scrolling in other apps, which get it as always. Returns what ends that. Esc comes from the input watcher."""
    if sys.platform != "darwin" or QGuiApplication.platformName() != "cocoa":
        return lambda: None
    import Quartz
    from AppKit import NSEvent, NSEventMaskScrollWheel

    from ..desktop.macos_input import is_ours

    def seen(event: Any) -> None:
        if is_ours(event.CGEvent()):  # the last of what brought the page to the marks
            return
        if event.momentumPhase():  # the glide after a scroll, perhaps from before the drawing
            return
        far = abs(event.scrollingDeltaX()) + abs(event.scrollingDeltaY())
        at = Quartz.CGEventGetLocation(event.CGEvent())
        if scrolling.moved(far if event.hasPreciseScrollingDeltas() else far * 16, (at.x, at.y), time.monotonic()):
            clear("scrolled")

    monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(NSEventMaskScrollWheel, seen)
    return lambda: NSEvent.removeMonitor_(monitor)


class _Overlay(QWidget):
    """One per display. Every click goes through it."""

    def __init__(self, drawing: Drawing, area: QRectF) -> None:
        super().__init__()
        native.prepare(self)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(area.toRect())
        self.made = pen.plan(drawing.marks, area, drawing.seen)
        self.ends = max((end for *_, end in self.made), default=0.0)
        self.whole = theme.reduced_motion()
        self.started = time.monotonic()
        self.show()
        native.float_above(self, click_through=True, below=True)
        self.started = time.monotonic()

    def go_on(self) -> None:
        """The next moment of the pen."""
        if not self.whole:
            self.whole = time.monotonic() - self.started > self.ends
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.translate(-self.geometry().topLeft())
        pen.paint(p, self.made, None if self.whole else time.monotonic() - self.started)


class _Close(QWidget):
    """The x. A window of its own, as the overlay lets clicks through. It never takes the focus."""

    pressed = Signal()

    def __init__(self, place: QRectF) -> None:
        super().__init__()
        native.prepare(self)
        self.hovered = False
        self.setAccessibleName("Remove the drawing")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setGeometry(place.toRect())
        self.show()
        native.float_above(self, below=True)

    def look_at_mouse(self) -> None:
        """Asked for: a window of an app that is not in front may get no hover events."""
        if (over := self.geometry().contains(QCursor.pos())) != self.hovered:
            self.hovered = over
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.pressed.emit()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Dark inside a white ring: one of the two stands out on any page.
        p.setPen(QPen(QColor(255, 255, 255, 235), 2))
        p.setBrush(pen.INK if self.hovered else QColor(40, 40, 44, 225))
        p.drawEllipse(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5))
        p.setPen(QPen(QColor("white"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        c, r = QRectF(self.rect()).center(), 4.5
        p.drawLine(c + QPointF(-r, -r), c + QPointF(r, r))
        p.drawLine(c + QPointF(-r, r), c + QPointF(r, -r))


class Drawings(QObject):
    """At most one drawing at a time. Lives on the Qt main thread."""

    cleared = Signal(str)  # why
    _unfit = Signal(object, str)  # from the watching thread: the event that ends its watch, and why

    def __init__(self) -> None:
        super().__init__()
        self._windows: list[QWidget] = []
        self.covers: list[QRectF] = []  # the marks, their labels and the x of the last drawing
        self._over: threading.Event | None = None  # ends the watch of the drawing that is shown
        self._unheard: Callable[[], None] = lambda: None
        self._fading = 0.0
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._tick)
        self._limit = QTimer(self, singleShot=True, interval=int(STAYS * 1000))
        self._limit.timeout.connect(lambda: self.clear("time"))
        self._unfit.connect(self._on_unfit)

    @property
    def shown(self) -> bool:
        return self._over is not None

    def show(self, drawing: Drawing, desktop: Any) -> None:
        self.clear("another drawing")
        self.close()
        around = marked(drawing)
        self.covers = []
        areas = [(s, QRectF(s.geometry())) for s in QGuiApplication.screens()]
        areas = [(s, a) for s, a in areas if a.intersects(around)]
        if not areas:
            self.cleared.emit("off the screen")
            return
        overlays = [_Overlay(drawing, area) for _, area in areas]
        main = max(range(len(areas)), key=lambda i: _size(areas[i][1].intersected(around)))
        place = _place_for_x(overlays[main].made, drawing, QRectF(areas[main][0].availableGeometry()))
        x = _Close(place)
        self.covers = [place, *(box for o in overlays for box in _boxes(o.made))]
        x.pressed.connect(lambda: self.clear("x"))
        self._windows = [*overlays, x]
        self._over = over = threading.Event()
        self._unheard = _listen(Scrolling(drawing.window[1]), self.clear)
        watch = Watch(desktop, drawing)

        def watching() -> None:
            while not over.wait(EVERY):  # one look at a time
                if why := watch.check():
                    self._unfit.emit(over, why)
                    return

        threading.Thread(target=watching, name="drawing", daemon=True).start()
        self._timer.start()
        self._limit.start()

    def _on_unfit(self, over: threading.Event, why: str) -> None:
        if over is self._over:  # not one that has been replaced since
            self.clear(why)

    def clear(self, why: str = "") -> None:
        """Fades out. Harmless when nothing is shown."""
        if self._over is None:
            return
        log.info("The drawing was cleared: %s", why)
        self._stop()
        self._fading = time.monotonic()
        self._timer.setInterval(16)
        self._timer.start()
        self.cleared.emit(why)

    def _stop(self) -> None:
        if self._over:
            self._over.set()
            self._over = None
        self._unheard()
        self._unheard = lambda: None
        self._limit.stop()

    def close(self) -> None:
        """At once."""
        self._stop()
        self._timer.stop()
        self._timer.setInterval(16)
        for window in self._windows:
            window.close()
            window.deleteLater()
        self._windows = []

    def _tick(self) -> None:
        if self._over is None:
            left = 1 - (time.monotonic() - self._fading) / FADE
            for window in self._windows:
                window.setWindowOpacity(max(0.0, left))
            if left <= 0:
                self.close()
            return
        *overlays, x = self._windows
        for overlay in overlays:
            overlay.go_on()
        x.look_at_mouse()
        if all(o.whole for o in overlays):
            self._timer.setInterval(80)  # only the mouse over the x is left to notice


def marked(drawing: Drawing) -> QRectF:
    """Around everything that is marked."""
    around = QRectF()
    for m in drawing.marks:
        for rect in filter(None, (m.on, m.to)):
            around = around.united(QRectF(*rect))
    return around


def _size(r: QRectF) -> float:
    return r.width() * r.height()


def _boxes(made: pen.Plan) -> list[QRectF]:
    """Around the strokes of each mark, and its label."""
    boxes = []
    for strokes, label, *_ in made:
        pad = max((s.width for s in strokes), default=pen.WIDTH) / 2
        boxes.append(QPolygonF([point for s in strokes for point in s.points]).boundingRect().adjusted(-pad, -pad, pad, pad))
        if label:
            boxes.append(label[0])
    return boxes


def _place_for_x(made: pen.Plan, drawing: Drawing, bounds: QRectF) -> QRectF:
    """Beside the drawing, off the marks and labels, and off other things where there is room."""
    boxes, taken = _boxes(made), [QRectF(*m.on) for m in drawing.marks]
    for strokes, label, *_ in made:
        taken += [QRectF(d.x() - 4, d.y() - 4, 8, 8) for s in strokes for d in s.sample()]
        if label:
            taken.append(label[0])
    whole = QRectF()
    for box in boxes:
        whole = whole.united(box)
    others, corner = pen.ink_of(drawing.seen), whole.topRight().toTuple()
    spots = [pen.spot_beside(box, SIZE, SIZE, bounds, taken, others) for box in (whole, *boxes)]
    return min(spots, key=lambda s: (4 * pen.covered(s, taken) + pen.covered(s, others)
                                     + math.dist(s.center().toTuple(), corner) / 4))

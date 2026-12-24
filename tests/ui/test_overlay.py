"""The drawing over the screen: what takes it away, and that nothing is left behind."""
import sys
import threading

import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QMouseEvent

from openskydive.types import Drawing, Element, Event, Mark, Outcome, Rect, StaleTarget
from openskydive.ui import drawing as module
from openskydive.ui.drawing import Drawings, Scrolling, Watch, marked

WINDOW = Rect(0, 0, 700, 500)


def thing(id, x=100, y=100):
    return Element(id, "button", f"Button {id}", Rect(x, y, 80, 24), handle=object())


class Screen:
    def __init__(self, *things):
        self.window, self.failing = ("app:1", WINDOW, "Shop"), False
        self.now = {e.id: (e.rect, e.name) for e in things}

    def look_at_window(self):
        if self.failing:
            raise RuntimeError("no answer")
        return self.window

    def look_at(self, element):
        if self.now[element.id] == "gone":
            raise StaleTarget("gone")
        return self.now[element.id]


@pytest.fixture
def shown(app, monkeypatch):
    monkeypatch.setattr(module, "EVERY", 0.01)
    things = [thing(1), thing(2, 300, 300)]
    screen, drawings = Screen(*things), Drawings()
    drawing = Drawing([Mark("circle", things[0].rect, None, "this"), Mark("arrow", things[0].rect, things[1].rect)], things,
                      screen.window, [[(e, screen.now[e.id])] for e in things])
    drawings.whys = []
    drawings.cleared.connect(drawings.whys.append)
    drawings.show(drawing, screen)
    drawings.screen, drawings.drawing = screen, drawing
    yield drawings
    drawings.close()


def settled(drawings, until):
    until(lambda: not drawings._windows and not any(t.name == "drawing" for t in threading.enumerate()))
    assert not drawings.shown and not drawings._timer.isActive() and not drawings._limit.isActive()


@pytest.mark.parametrize("change, why", [
    (lambda s: setattr(s, "window", ("app:2", WINDOW, "Shop")), "another window"),
    (lambda s: setattr(s, "window", ("app:1", Rect(40, 0, 700, 500), "Shop")), "window moved"),
    (lambda s: setattr(s, "window", ("app:1", WINDOW, "Cart")), "another page"),
    (lambda s: s.now.update({2: "gone"}), "marked thing changed"),
    (lambda s: s.now.update({1: (Rect(100, 160, 80, 24), "Button 1")}), "marked thing changed"),
    (lambda s: s.now.update({1: (Rect(100, 100, 80, 24), "Sold")}), "marked thing changed"),
])
def test_a_change_takes_it_away_once(shown, until, change, why):
    change(shown.screen)
    until(lambda: shown.whys)
    settled(shown, until)
    assert shown.whys == [why]


def test_the_x_and_the_time_limit(shown, until):
    x = shown._windows[-1]
    at = QPointF(x.rect().center())
    x.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, at, at, Qt.MouseButton.LeftButton,
                                  Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    settled(shown, until)
    shown.show(shown.drawing, shown.screen)
    shown._limit.timeout.emit()
    settled(shown, until)
    assert shown.whys == ["x", "time"]


def test_a_failed_or_single_odd_look_changes_nothing(shown):
    watch, screen = Watch(shown.screen, shown.drawing), shown.screen
    screen.failing = True
    assert not watch.check() and not watch.check()
    screen.failing, screen.now[1] = False, "gone"
    assert not watch.check()
    screen.now[1] = shown.drawing.held[0][0][1]
    assert not watch.check()
    screen.now[1] = None  # it didn't answer
    assert not watch.check() and not watch.check()


def test_a_counter_in_a_large_marked_area_may_tick():
    things = [thing(i) for i in range(1, 9)]
    screen = Screen(*things)
    watch = Watch(screen, Drawing([], things, screen.window, [[(e, screen.now[e.id]) for e in things]]))
    screen.now[3] = things[2].rect, "Button 4"
    assert not watch.check() and not watch.check()
    for i in (1, 2, 4):
        screen.now[i] = things[0].rect, "Other"
    assert not watch.check() and watch.check()


def test_scrolling_counts_only_in_the_window_and_when_it_is_meant():
    s = Scrolling(WINDOW)
    assert not s.moved(100, (900, 100), 1.0)
    assert not s.moved(8, (100, 100), 1.0) and not s.moved(8, (100, 100), 2.0)
    assert s.moved(8, (100, 100), 2.1)


def test_a_new_drawing_is_not_taken_away_by_the_old_one(shown, until):
    old = shown._over
    shown.show(shown.drawing, shown.screen)
    shown._unfit.emit(old, "late")
    assert shown.shown and shown.whys == ["another drawing"]


def test_the_x_is_on_the_screen_and_off_the_marks(shown):
    place = shown._windows[-1].geometry()
    assert shown._windows[0].geometry().contains(place)
    assert not any(place.intersects(marked(Drawing([Mark("box", m.on)], [], None, [])).toRect()) for m in shown.drawing.marks)


def test_what_the_panel_has_to_keep_off(shown):
    x = shown._windows[-1].geometry()
    assert x in [c.toRect() for c in shown.covers]
    assert all(any(c.intersects(QRectF(*m.on)) for c in shown.covers) for m in shown.drawing.marks)


def test_it_is_painted_step_by_step(shown):
    overlay = shown._windows[0]

    def ink(whole, since):
        overlay.whole, overlay.started = whole, module.time.monotonic() - since
        image = QImage(overlay.size(), QImage.Format.Format_ARGB32)
        image.fill(0)
        overlay.render(image)
        return sum(image.pixelColor(x, y).alpha() > 0 for x in range(80, 420, 3) for y in range(60, 340, 3))

    assert ink(False, 0) < ink(False, 0.35) < ink(True, 0)


def test_the_controller_shows_it_and_esc_or_a_new_request_takes_it_away(ready, until):
    drawing = Drawing([Mark("box", Rect(1, 2, 3, 4))], [], ("k", None, None), [])
    seen, gone = [], []
    ready.controller.draw.connect(seen.append)
    ready.controller.drawing_cleared.connect(gone.append)
    ready.script = lambda *a: Outcome("done", "Marked 1 thing on the screen.", drawing=drawing)
    ready.controller.request("where is it")
    until(lambda: seen)
    assert seen == [drawing] and ready.mode == "done"
    gone.clear()
    ready.watcher.takeover("esc")
    until(lambda: gone == ["Esc"])
    ready.script = lambda desktop, on_event, confirm: on_event(Event("status", "x")) or Outcome("done", "")
    ready.controller.request("next")
    until(lambda: gone == ["Esc", "new request"])


@pytest.mark.skipif(sys.platform != "darwin", reason="about macOS windows")
def test_macos_gives_our_windows_every_click_and_leaves_the_users_app_in_front(monkeypatch):
    """Qt makes windows resizable, and macOS kept every click on the small x for resizing."""
    from openskydive.ui import native

    class Window:
        mask, prevents = 14, False  # as Qt makes it

        def __getattr__(self, name):
            return lambda *a: None

        def styleMask(self):
            return self.mask

        def setStyleMask_(self, mask):
            self.mask = mask

        def respondsToSelector_(self, name):
            return True

        def _setPreventsActivation_(self, on):
            self.prevents = on

    window = Window()
    monkeypatch.setattr(native, "_window", lambda widget: window)
    native.float_above(None)
    assert not window.mask & native.RESIZABLE and window.mask & native.NONACTIVATING and window.prevents


def test_every_line_of_a_quote_gets_its_own_stroke(app):
    lines = tuple(Rect(100, y, 200, 18) for y in (100, 130, 160))
    [(strokes, *_)] = module.pen.plan([Mark("underline", Rect(100, 100, 200, 78), lines=lines)], QRectF(0, 0, 700, 500))
    assert [round(s.points[0].y() / 10) * 10 for s in strokes] == [120, 150, 180]

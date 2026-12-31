"""The drawing over the screen: what takes it away, and that nothing is left behind."""
import sys
import threading

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent

from jumpseat.types import DesktopError, Drawing, Element, Event, Mark, Outcome, Rect, StaleTarget
from jumpseat.ui import drawing as module
from jumpseat.ui.drawing import Drawings, Watch, WatchUpdate

WINDOW = Rect(0, 0, 700, 500)


def thing(id, x=100, y=100):
    return Element(id, "button", f"Button {id}", Rect(x, y, 80, 24), handle=object())


class Screen:
    def __init__(self, *things):
        self.window, self.failing = ("app:1", WINDOW, "Shop"), False
        self.now = {e.id: (e.rect, e.name) for e in things}

    def look_at_window(self):
        if self.failing:
            raise DesktopError("no answer")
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
    (lambda s: setattr(s, "window", ("app:1", WINDOW, "Cart")), "another page"),
    (lambda s: s.now.update({2: "gone"}), "marked thing changed"),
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


def test_an_unexpected_error_takes_it_away_with_a_warning(shown, until, caplog):
    private = "sk-secret"

    def broken():
        raise TypeError(private)

    shown.screen.look_at_window = broken
    until(lambda: shown.whys)
    settled(shown, until)
    assert shown.whys == ["could not look at it"]
    assert [r.levelname for r in caplog.records if "TypeError" in r.getMessage()] == ["WARNING"]
    assert "sk-secret" not in caplog.text


def test_a_new_drawing_is_not_taken_away_by_the_old_one(shown, until):
    old = shown._over
    shown.show(shown.drawing, shown.screen)
    shown._unfit.emit(old, "late")
    assert shown.shown and shown.whys == ["another drawing"]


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
    from jumpseat.ui import native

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


def _tracked_drawing(marks, screen, groups, owners):
    return Drawing(marks, [e for g in groups for e in g], screen.window,
                   [[(e, screen.now[e.id]) for e in g] for g in groups], owners)


def test_legacy_drawing_without_owners_clears_on_movement(shown, until):
    shown.screen.now[1] = (Rect(100, 138, 80, 24), "Button 1")
    until(lambda: shown.whys)
    settled(shown, until)
    assert shown.whys == ["marked thing changed"]


def test_one_time_layout_shift_reanchors_mark_without_restarting_pen(app, monkeypatch, until):
    monkeypatch.setattr(module, "EVERY", 0.01)
    el = thing(1, 100, 100)
    screen, drawings = Screen(el), Drawings()
    drawing = _tracked_drawing(
        [Mark("underline", el.rect, label="Price")],
        screen, [[el]], ((0, False),),
    )
    whys = []
    drawings.cleared.connect(whys.append)
    drawings.show(drawing, screen)
    try:
        overlay = drawings._windows[0]
        overlay.whole = True
        before_stroke = list(overlay.made[0][0][0].points)
        before_label = overlay.made[0][1][0]
        before_timing = overlay.made[0][2:]

        screen.now[1] = (Rect(100, 138, 80, 24), el.name)
        until(lambda: overlay.marks[0].on == Rect(100, 138, 80, 24))
        assert not whys and drawings.shown
        assert overlay.whole is True
        assert overlay.made[0][2:] == before_timing
        assert overlay.made[0][0][0].points == [QPointF(p.x(), p.y() + 38) for p in before_stroke]
        assert overlay.made[0][1][0] == before_label.translated(0, 38)

        # Baseline updated: subsequent polls on the same Watch are quiet.
        watch = Watch(screen, drawing)
        assert watch.poll().shifts == ((0, False, 0.0, 38.0),)
        assert watch.poll() == WatchUpdate()
    finally:
        drawings.close()


def test_multi_mark_shift_moves_only_the_shifted_listing(app, monkeypatch, until):
    monkeypatch.setattr(module, "EVERY", 0.01)
    e1, e2 = thing(1, 100, 100), thing(2, 100, 260)
    screen, drawings = Screen(e1, e2), Drawings()
    drawing = _tracked_drawing(
        [Mark("underline", e1.rect), Mark("underline", e2.rect)],
        screen, [[e1], [e2]], ((0, False), (1, False)),
    )
    whys = []
    drawings.cleared.connect(whys.append)
    drawings.show(drawing, screen)
    try:
        overlay = drawings._windows[0]
        e2_points = list(overlay.made[1][0][0].points)

        screen.now[1] = (Rect(100, 138, 80, 24), e1.name)
        until(lambda: overlay.marks[0].on == Rect(100, 138, 80, 24))
        assert not whys and drawings.shown
        assert overlay.marks[1].on == Rect(100, 260, 80, 24)
        assert overlay.made[1][0][0].points == e2_points
    finally:
        drawings.close()


def test_continuously_moving_target_is_dropped_while_stable_mark_stays(app, monkeypatch, until):
    monkeypatch.setattr(module, "EVERY", 10.0)
    e1, e2 = thing(1, 100, 100), thing(2, 300, 260)
    screen, drawings = Screen(e1, e2), Drawings()
    drawing = _tracked_drawing(
        [Mark("underline", e1.rect), Mark("underline", e2.rect)],
        screen, [[e1], [e2]], ((0, False), (1, False)),
    )
    watch = Watch(screen, drawing)
    whys = []
    drawings.cleared.connect(whys.append)
    drawings.show(drawing, screen)
    try:
        overlay = drawings._windows[0]
        # Disable background thread racing with deterministic step-by-step updates.
        over = drawings._over
        for i in range(1, module.MAX_SHIFTS + 1):
            screen.now[1] = (Rect(100, 100 + i * 10, 80, 24), e1.name)
            update = watch.poll()
            assert not update.why and not update.dropped
            assert update.shifts == ((0, False, 0.0, 10.0),)
            drawings._on_updated(over, update)
        assert len(overlay.marks) == 2

        screen.now[1] = (Rect(100, 100 + (module.MAX_SHIFTS + 1) * 10, 80, 24), e1.name)
        drop = watch.poll()
        assert not drop.why and drop.dropped == (0,) and not drop.shifts
        drawings._on_updated(over, drop)

        assert drawings.shown and not whys
        assert overlay.marks == [Mark("underline", e2.rect)]
        assert len(overlay.made) == 1
        assert drawings.covers[0] == drawings._windows[-1].geometry()
    finally:
        drawings.close()


def test_off_window_shift_drops_mark_or_clears_if_only_mark(app, monkeypatch):
    e1, e2 = thing(1, 100, 100), thing(2, 300, 260)
    screen = Screen(e1, e2)
    two = _tracked_drawing(
        [Mark("underline", e1.rect), Mark("underline", e2.rect)],
        screen, [[e1], [e2]], ((0, False), (1, False)),
    )
    watch = Watch(screen, two)
    screen.now[1] = (Rect(100, 520, 80, 24), e1.name)
    update = watch.poll()
    assert not update.why and update.dropped == (0,)

    # Dropping the remaining mark clears the drawing immediately.
    screen.now[2] = (Rect(300, -40, 80, 24), e2.name)
    cleared = watch.poll()
    assert cleared.why == "marked thing changed"

    # Single mark shifting off-window clears directly.
    screen.now[1] = (Rect(100, 100, 80, 24), e1.name)
    one = _tracked_drawing([Mark("underline", e1.rect)], screen, [[e1]], ((0, False),))
    watch_one = Watch(screen, one)
    screen.now[1] = (Rect(100, 600, 80, 24), e1.name)
    assert watch_one.poll().why == "marked thing changed"


def test_group_consensus_handles_one_tick_and_clears_on_disagreement(app):
    els = [thing(i, 100, 100 + i * 20) for i in range(1, 5)]
    screen = Screen(*els)
    drawing = _tracked_drawing([Mark("box", Rect(100, 120, 80, 84))], screen, [els], ((0, False),))
    watch = Watch(screen, drawing)
    # 3 of 4 move coherently, 1 counter ticks: re-anchors.
    for e in els[:3]:
        screen.now[e.id] = (Rect(e.rect.x, e.rect.y + 38, e.rect.w, e.rect.h), e.name)
    screen.now[els[3].id] = (Rect(els[3].rect.x, els[3].rect.y + 38, els[3].rect.w, els[3].rect.h), "Updated")
    update = watch.poll()
    assert not update.why and update.shifts == ((0, False, 0.0, 38.0),)

    # 2 move differently from the other 2: clears after 2 looks.
    for e in els[:2]:
        screen.now[e.id] = (Rect(e.rect.x, e.rect.y + 38, e.rect.w, e.rect.h), e.name)
    for e in els[2:]:
        screen.now[e.id] = (Rect(e.rect.x, e.rect.y + 90, e.rect.w, e.rect.h), e.name)
    assert watch.check() == ""
    assert watch.check() == "marked thing changed"


def test_arrow_reanchors_cleanly_when_one_or_both_ends_shift(app, monkeypatch):
    monkeypatch.setattr(module, "EVERY", 10.0)
    a, b = thing(1, 100, 100), thing(2, 300, 260)
    screen, drawings = Screen(a, b), Drawings()
    drawing = _tracked_drawing(
        [Mark("arrow", a.rect, b.rect, label="go")],
        screen, [[a], [b]], ((0, False), (0, True)),
    )
    watch = Watch(screen, drawing)
    drawings.show(drawing, screen)
    try:
        overlay = drawings._windows[0]
        over = drawings._over
        orig_timing = overlay.made[0][2:]

        # Both ends shift together -> translated directly, counts as 1 shift.
        screen.now[1] = (Rect(100, 120, 80, 24), a.name)
        screen.now[2] = (Rect(300, 280, 80, 24), b.name)
        upd = watch.poll()
        assert upd.shifts == ((0, False, 0.0, 20.0), (0, True, 0.0, 20.0))
        assert watch._shifts[0] == 1
        drawings._on_updated(over, upd)
        assert overlay.marks[0].on == Rect(100, 120, 80, 24)
        assert overlay.marks[0].to == Rect(300, 280, 80, 24)
        assert overlay.made[0][2:] == orig_timing

        # Only `on` shifts -> arrow re-plans cleanly, tip stays on `to`'s padded edge, timing unchanged.
        old_start = overlay.made[0][0][0].points[0]
        screen.now[1] = (Rect(100, 180, 80, 24), a.name)
        upd2 = watch.poll()
        assert upd2.shifts == ((0, False, 0.0, 60.0),)
        drawings._on_updated(over, upd2)
        assert overlay.marks[0].on == Rect(100, 180, 80, 24)
        assert overlay.marks[0].to == Rect(300, 280, 80, 24)
        assert overlay.made[0][0][0].points[0].y() > old_start.y()
        tip = overlay.made[0][0][0].points[-1]
        to_box = (300 - 6, 280 - 5, 300 + 80 + 6, 280 + 24 + 5)
        assert to_box[0] <= tip.x() <= to_box[2] and to_box[1] <= tip.y() <= to_box[3]
        assert overlay.made[0][2:] == orig_timing
    finally:
        drawings.close()


@pytest.mark.parametrize("change, why", [
    (lambda s: setattr(s, "window", ("app:2", WINDOW, "Shop")), "another window"),
    (lambda s: setattr(s, "window", ("app:1", Rect(10, 0, 700, 500), "Shop")), "window moved"),
    (lambda s: setattr(s, "window", ("app:1", WINDOW, "Cart")), "another page"),
    (lambda s: s.now.update({2: "gone"}), "marked thing changed"),
    (lambda s: s.now.update({1: (Rect(100, 100, 80, 24), "Sold")}), "marked thing changed"),
])
def test_tracked_drawing_still_clears_on_invalidating_changes(app, monkeypatch, until, change, why):
    monkeypatch.setattr(module, "EVERY", 0.01)
    a, b = thing(1, 100, 100), thing(2, 300, 260)
    screen, drawings = Screen(a, b), Drawings()
    drawing = _tracked_drawing(
        [Mark("underline", a.rect), Mark("underline", b.rect)],
        screen, [[a], [b]], ((0, False), (1, False)),
    )
    whys = []
    drawings.cleared.connect(whys.append)
    drawings.show(drawing, screen)
    change(screen)
    until(lambda: whys)
    settled(drawings, until)
    assert whys == [why]

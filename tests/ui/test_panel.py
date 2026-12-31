import time

import pytest
from PySide6.QtCore import QEvent, QPoint, QRectF, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from jumpseat.types import Drawing, Outcome
from jumpseat.ui import state as s
from jumpseat.ui.panel import BELOW_BAR, PILL, WIDTH, Panel
from jumpseat.ui.pointer import DIM_OPACITY, HOT_X, HOT_Y, AssistantPointer

READY = s.ready(s.PanelState())
RUN = s.started(READY, "send the report")


@pytest.fixture
def panel(app):
    p = Panel()
    yield p
    p.close()


def asking(panel):
    panel.render_state(s.confirm(RUN, "Send <b>this</b>?", time.monotonic(), 25))
    answers = []
    panel.answered.connect(answers.append)
    return answers


def unlock(panel):
    panel._confirm_since -= 5
    panel._count_down()


def test_panel_stays_visible_when_ready_and_morphs_across_states(app, until):
    p = Panel()
    p.render_state(READY)
    assert p.isVisible() and not p.content.isHidden() and p.pill.isHidden()
    assert p.close_button.isHidden() and not p.more_button.isHidden()
    assert READY.lingers is None
    p.render_state(s.show(READY, s.Mode.LISTENING))
    until(lambda: p.size() == PILL)
    assert p.isVisible() and p.size() == PILL and p.content.isHidden() and not p.pill.isHidden()
    p.render_state(RUN)
    assert p.content.isHidden()
    p.render_state(s.finished(RUN, Outcome("done", "", answer="It is 4.")))
    assert not p.content.isHidden() and p.pill.isHidden() and p.content.width() < WIDTH
    assert not p.close_button.isHidden()
    p.render_state(READY)
    assert p.isVisible() and not p.content.isHidden() and p.pill.isHidden()
    p.close()


@pytest.mark.parametrize("steps, drawing", [(7, None), (0, Drawing([], [], ("k", None, None), []))])
def test_done_shows_the_answer_without_the_action_summary(panel, steps, drawing):
    outcome = Outcome("done", "Marked 1 thing on the screen. " * 10, steps=steps,
                      answer="Mostly positive.", drawing=drawing)
    state = s.finished(RUN, outcome)
    panel.render_state(state)
    assert panel.title.text() == "Done"
    assert panel.heard.isHidden() and panel.detail.isHidden()
    assert panel.answer.isVisible() and panel.answer.text() == outcome.answer
    assert state.lingers == 6


@pytest.mark.parametrize("status, steps", [("done", 0), ("unverified", 1)])
def test_answer_keeps_limits_on_what_was_seen_or_verified(panel, status, steps):
    outcome = Outcome(status, "The window was blocked.", steps=steps, answer="Possibly.")
    panel.render_state(s.finished(RUN, outcome))
    assert panel.detail.isVisible() and panel.detail.text() == outcome.message
    assert panel.answer.isVisible()


def test_it_appears_at_the_top_whatever_was_saved_before(app, tmp_path):
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("panel/home", [400, 780, 1])  # by a version that stood at the bottom
    p = Panel(settings)
    p.render_state(RUN)
    area = p.screen().availableGeometry()
    assert p.y() == area.top() + BELOW_BAR and abs(p.geometry().center().x() - area.center().x()) <= 1
    p.move(100, 300)
    p._drag = QPoint()
    QTest.mouseRelease(p, Qt.MouseButton.LeftButton)
    p.close()
    again = Panel(settings)
    again.render_state(RUN)
    assert again.pos() == QPoint(100, 300)
    again.close()


@pytest.mark.parametrize("state", [
    s.replace(s.show(RUN, s.Mode.LOADING, "Downloading the model, only this once"), news=True)])
def test_stop_is_there_while_a_request_waits(panel, state):
    panel.render_state(state)
    assert panel.stop_button.isHidden()
    panel.render_state(s.replace(state, queued=True))
    assert not panel.stop_button.isHidden()
    assert panel.stop_button.width() >= panel.stop_button.sizeHint().width()  # not squeezed away


def test_return_allows_after_a_moment_whichever_button_has_the_focus(panel):
    answers = asking(panel)
    widgets = (panel, panel.allow_button, panel.deny_button, panel.stop_button)
    for button in (panel.allow_button, panel.deny_button):
        assert button.width() >= button.sizeHint().width()  # the hints didn't squeeze them
    QTest.mouseClick(panel.allow_button, Qt.MouseButton.LeftButton)
    for widget in widgets:
        QTest.keyClick(widget, Qt.Key.Key_Return)
    assert answers == []
    unlock(panel)
    QTest.keyClick(panel.deny_button, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    QApplication.sendEvent(panel.deny_button, QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "", True))  # autorepeat
    assert answers == []
    for widget in widgets:
        QTest.keyClick(widget, Qt.Key.Key_Return)
    assert answers == [True] * len(widgets)


def test_space_presses_the_focused_button(panel):
    answers = asking(panel)
    unlock(panel)
    QTest.keyClick(panel.deny_button, Qt.Key.Key_Space)
    QTest.keyClick(panel.allow_button, Qt.Key.Key_Space)
    assert answers == [False, True]


def test_second_question_locks_allow_again(panel):
    asking(panel)
    unlock(panel)
    panel.render_state(s.confirm(RUN, "Delete it?", time.monotonic() + 1, 25))
    assert not panel.allow_button.isEnabled()


def test_screen_text_is_shown_literally(panel):
    asking(panel)
    assert panel.detail.text() == "Send <b>this</b>?"
    assert panel.detail.textFormat() == Qt.TextFormat.PlainText


def test_typing_submits_once_and_escape_closes(panel):
    sent, closed = [], []
    panel.submitted.connect(sent.append)
    panel.close_clicked.connect(lambda: closed.append(True))
    panel.render_state(s.replace(READY, typing=True))
    QTest.keyClick(panel.field, Qt.Key.Key_Return)
    QTest.keyClicks(panel.field, " open Mail ")
    QTest.keyClick(panel.field, Qt.Key.Key_Return)
    assert sent == ["open Mail"]
    QTest.keyClick(panel, Qt.Key.Key_Escape)
    assert closed


def test_panel_refuses_focus_except_while_typing(panel):
    flag = Qt.WindowType.WindowDoesNotAcceptFocus
    panel.render_state(RUN)
    assert panel.windowHandle().flags() & flag
    panel.render_state(s.replace(READY, typing=True))
    assert not panel.windowHandle().flags() & flag
    panel.render_state(RUN)
    assert panel.windowHandle().flags() & flag


def test_panel_moves_off_the_target_and_back(panel, until):
    panel.render_state(RUN)
    home = panel.geometry()
    panel.avoid(QRectF(home))
    assert not panel.geometry().intersects(home)
    panel.go_home()
    until(lambda: panel.geometry() == home)


def test_pointer_spawns_at_target_and_ignores_the_mouse(app):
    ptr = AssistantPointer()
    ptr.point_at(QRectF(100, 100, 80, 24))
    assert ptr.isVisible()
    assert ptr.hotspot.x() == pytest.approx(140.0)
    assert ptr.hotspot.y() == pytest.approx(112.0)
    assert ptr.x() == round(140.0 - HOT_X)
    assert ptr.y() == round(112.0 - HOT_Y)
    assert ptr.windowFlags() & Qt.WindowType.WindowTransparentForInput
    ptr.clear(instant=True)
    assert not ptr.isVisible()


def test_pointer_glides_between_consecutive_actions_and_plays_all_kinds(app, until, monkeypatch):
    monkeypatch.setattr("jumpseat.ui.theme.reduced_motion", lambda: False)
    ptr = AssistantPointer()
    ptr.point_at(QRectF(100, 100, 40, 20), "click")
    until(lambda: ptr.windowOpacity() >= 0.95)
    ptr.point_at(QRectF(300, 240, 40, 20), "double_click")
    assert ptr._gliding
    until(lambda: not ptr._gliding and ptr.hotspot.x() == pytest.approx(320.0))
    for kind, direction in (("type", "down"), ("scroll", "up"), ("slide", "down")):
        ptr.point_at(QRectF(300, 240, 40, 20), kind, direction)
        ptr.repaint()
    ptr.clear(instant=True)


def test_pointer_dims_and_lingers_on_finish(app, until, monkeypatch):
    monkeypatch.setattr("jumpseat.ui.theme.reduced_motion", lambda: False)
    ptr = AssistantPointer()
    ptr.point_at(QRectF(100, 100, 40, 20))
    until(lambda: ptr.windowOpacity() >= 0.95)
    ptr.set_dimmed(True)
    assert ptr.dimmed
    until(lambda: ptr.windowOpacity() <= DIM_OPACITY + 0.05)
    ptr.set_dimmed(False)
    assert not ptr.dimmed
    until(lambda: ptr.windowOpacity() >= 0.95)
    ptr._linger.setInterval(40)
    ptr.finish()
    assert ptr.isVisible()
    until(lambda: not ptr.isVisible())


def test_pointer_snaps_with_reduced_motion(app, monkeypatch):
    monkeypatch.setattr("jumpseat.ui.theme.reduced_motion", lambda: True)
    ptr = AssistantPointer()
    ptr.point_at(QRectF(50, 50, 20, 20))
    assert ptr.windowOpacity() == pytest.approx(1.0)
    ptr.point_at(QRectF(300, 200, 20, 20))
    assert not ptr._gliding
    assert ptr.hotspot.x() == pytest.approx(310.0)
    ptr.clear()
    assert not ptr.isVisible()


def test_pointer_cancels_outgoing_fade_and_glides_during_linger(app, until, monkeypatch):
    monkeypatch.setattr("jumpseat.ui.theme.reduced_motion", lambda: False)
    ptr = AssistantPointer()
    ptr.point_at(QRectF(100, 100, 40, 20))
    until(lambda: ptr.windowOpacity() >= 0.99)
    # Immediate point_at() right after clear() must cancel the outgoing fade instead of fading to 0.
    ptr.clear()
    ptr.point_at(QRectF(260, 180, 40, 20))
    assert ptr._gliding
    until(lambda: not ptr._gliding and not ptr._fading_opacity)
    assert ptr.isVisible() and ptr.windowOpacity() == pytest.approx(1.0)

    # Back-to-back Request during linger glides from current spot instead of respawning.
    ptr.finish()
    ptr.point_at(QRectF(120, 140, 40, 20))
    assert ptr._gliding and not ptr._linger.isActive()
    until(lambda: not ptr._gliding)
    assert ptr.isVisible() and ptr.hotspot.x() == pytest.approx(140.0)
    ptr.clear(instant=True)


def test_longer_text_makes_an_open_panel_grow(panel):
    """The inner layout kept the height of the shorter text before it."""
    run = s.started(s.ready(s.PanelState()), "Open Reddit and then open the first post there is")
    for text in ("Opening Reddit", "Clicking “Mass takedown of over 2,000 repositories by somebody”",
                 "Opened Reddit, then clicked something with a long name. " * 5):
        panel.render_state(s.finished(run, Outcome("unverified", text)))
        QApplication.processEvents()
        assert panel.detail.height() >= panel.detail.heightForWidth(panel.detail.width()), text
        assert "…" not in panel.detail.text()


def test_clicking_request_field_reclaims_native_keyboard_focus(panel, monkeypatch):
    """After another window (like Settings) takes focus and closes, clicking the visible
    request field must make the non-activating panel key again."""
    from jumpseat.ui import native

    panel.render_state(s.replace(READY, typing=True))
    QApplication.processEvents()
    reclaimed: list[object] = []
    monkeypatch.setattr(native, "take_keyboard", reclaimed.append)
    QTest.mouseClick(panel.field, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert reclaimed == [panel]


def test_more_button_uses_native_popup_menu_with_qt_fallback(panel, monkeypatch):
    from PySide6.QtWidgets import QMenu

    from jumpseat.ui import native

    menu = QMenu()
    menu.addAction("Settings…")
    panel.menu = menu

    native_calls: list[tuple[object, QPoint]] = []
    qt_calls: list[QPoint] = []
    monkeypatch.setattr(menu, "popup", qt_calls.append)

    monkeypatch.setattr(
        native,
        "popup_menu",
        lambda m, pos: (native_calls.append((m, pos)), True)[1],
    )
    panel._open_menu()
    assert len(native_calls) == 1 and native_calls[0][0] is menu
    assert qt_calls == []

    monkeypatch.setattr(native, "popup_menu", lambda m, pos: False)
    panel._open_menu()
    assert len(qt_calls) == 1


def test_native_menu_builder_preserves_template_icons_state_submenus_and_shortcuts(app):
    import sys

    if sys.platform != "darwin":
        pytest.skip("macOS-only NSMenu builder")

    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import QMenu

    from jumpseat.ui import native
    from jumpseat.ui.menu import _status_icon

    menu = QMenu()
    menu.addSeparator()  # leading separator is dropped
    hidden = menu.addAction("Hidden")
    hidden.setVisible(False)
    header = menu.addAction("Recent requests")
    header.setEnabled(False)
    sub = QMenu(menu)
    fired: list[str] = []
    sub.addAction("Open log", lambda: fired.append("log"))
    sub_action = menu.insertMenu(menu.addSeparator(), sub)
    sub_action.setText("Helsinki && Espoo")
    sub_action.setIcon(_status_icon("done"))
    menu.addSeparator()  # consecutive separator is collapsed
    checked = menu.addAction("Approve some")
    checked.setCheckable(True)
    checked.setChecked(True)
    bare = menu.addAction("Bare shortcut")
    bare.setShortcut(QKeySequence("A"))
    prefs = menu.addAction("Settings…", lambda: fired.append("settings"))
    prefs.setShortcut(QKeySequence("Ctrl+,"))
    menu.addSeparator()  # trailing separator is dropped

    target = native._menu_target_class().alloc().init()
    shown: list[QMenu] = []
    ns_menu = native._build_ns_menu(menu, target, shown)
    items = [ns_menu.itemAtIndex_(i) for i in range(ns_menu.numberOfItems())]
    titles = ["---" if it.isSeparatorItem() else str(it.title()) for it in items]
    assert titles == [
        "Recent requests",
        "Helsinki & Espoo",
        "---",
        "Approve some",
        "Bare shortcut",
        "Settings…",
    ]
    assert shown == [menu, sub]
    assert not items[0].isEnabled()
    assert items[1].image() is not None and items[1].image().isTemplate()
    assert items[1].submenu() is not None and items[1].submenu().numberOfItems() == 1
    assert items[3].state() == 1
    assert str(items[4].keyEquivalent()) == "a" and items[4].keyEquivalentModifierMask() == 0
    assert str(items[5].keyEquivalent()) == "," and items[5].keyEquivalentModifierMask() != 0

    target.invoke_(items[5])
    assert target.chosen is prefs
    target.chosen.trigger()
    assert fired == ["settings"]


def test_native_popup_menu_skips_deleted_action_and_emits_about_to_hide(app, monkeypatch):
    import sys

    if sys.platform != "darwin":
        pytest.skip("macOS-only NSMenu popup")

    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QMenu
    from shiboken6 import delete

    from jumpseat.ui import native

    menu = QMenu()
    sub = QMenu(menu)
    sub_act = sub.addAction("Run again…")
    menu.addMenu(sub)

    hidden_menus: list[str] = []
    menu.aboutToHide.connect(lambda: hidden_menus.append("root"))
    sub.aboutToHide.connect(lambda: hidden_menus.append("sub"))

    class FakeMenu:
        def __init__(self, target):
            self._target = target

        def numberOfItems(self):
            return 1

        def popUpMenuPositioningItem_atLocation_inView_(self, item, loc, view):
            self._target.chosen = sub_act
            delete(sub_act)

    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "cocoa"))
    monkeypatch.setattr(
        native,
        "_build_ns_menu",
        lambda m, target, shown=None: (shown.extend([menu, sub]) if shown is not None else None, FakeMenu(target))[1],
    )
    assert native.popup_menu(menu, QPoint(10, 20)) is True
    assert hidden_menus == ["sub", "root"]


def test_panel_on_its_way_does_not_cross_the_target(panel, until, monkeypatch):
    monkeypatch.setattr("jumpseat.ui.theme.reduced_motion", lambda: False)
    panel.render_state(RUN)
    home = panel.geometry()
    panel.avoid(QRectF(home))
    away = panel.geometry()
    panel.go_home()  # starts to travel back
    half = (away.center() + home.center()) / 2
    target = QRectF(half.x() - 5, half.y() - 5, 10, 10)
    panel.avoid(target)
    seen = []

    def arrived():
        seen.append(QRectF(panel.geometry()).intersects(target))
        return panel._morph.state() != panel._morph.State.Running

    until(arrived)
    assert not any(seen)

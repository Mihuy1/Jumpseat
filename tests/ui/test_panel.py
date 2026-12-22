import time

import pytest
from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from openskydive.types import Event, Outcome
from openskydive.ui import state as s
from openskydive.ui.panel import WIDTH, Panel
from openskydive.ui.ring import Ring

READY = s.ready(s.PanelState())
RUN = s.started(READY, "send the report")


@pytest.fixture
def panel(app):
    p = Panel()
    p.show()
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


def test_pill_grows_only_when_there_is_something_to_say(panel):
    panel.render_state(READY)
    pill = panel.content.size()
    panel.render_state(RUN)
    assert panel.content.width() == WIDTH > pill.width()
    assert panel.content.height() > pill.height()


@pytest.mark.parametrize("state", [
    s.stopping(RUN), s.show(RUN, s.Mode.LOADING, "Downloading the model, only this once")])
def test_stop_is_there_while_a_request_waits(panel, state):
    panel.render_state(state)
    assert panel.stop_button.isHidden()
    panel.render_state(s.replace(state, queued=True))
    assert not panel.stop_button.isHidden()
    assert panel.stop_button.width() >= panel.stop_button.sizeHint().width()  # not squeezed away


@pytest.mark.parametrize("state", [READY, RUN, s.show(RUN, s.Mode.PAUSED, "Goes on")])
def test_approval_switch_shows_the_mode_and_fits(panel, state):
    clicks = []
    panel.approval_clicked.connect(lambda: clicks.append(True))
    for mode in ("some", "nothing"):
        panel.render_state(s.replace(state, approve=mode))
        button = panel.approve_button
        assert button.text() == f"Approve {mode}" and not button.isHidden()
        assert button.width() >= button.sizeHint().width()
        assert not panel.title.width() < panel.title.sizeHint().width()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks
    asking(panel)
    assert panel.approve_button.isHidden()


def test_allow_needs_a_moment_and_a_deliberate_press(panel):
    answers = asking(panel)
    QTest.mouseClick(panel.allow_button, Qt.MouseButton.LeftButton)
    assert answers == []
    unlock(panel)
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        QTest.keyClick(panel.allow_button, key)
        QTest.keyClick(panel, key)
    assert answers == []
    QTest.keyClick(panel.allow_button, Qt.Key.Key_Space)
    assert answers == [True]


def test_return_on_the_safe_button_declines(panel):
    answers = asking(panel)
    QTest.keyClick(panel.deny_button, Qt.Key.Key_Return)
    assert answers == [False]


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
    panel.typing_closed.connect(lambda: closed.append(True))
    panel.render_state(s.replace(READY, typing=True))
    QTest.keyClick(panel.field, Qt.Key.Key_Return)
    QTest.keyClicks(panel.field, " open Mail ")
    QTest.keyClick(panel.field, Qt.Key.Key_Return)
    assert sent == ["open Mail"]
    QTest.keyClick(panel, Qt.Key.Key_Escape)
    assert closed


def test_panel_refuses_focus_except_while_typing(panel):
    flag = Qt.WindowType.WindowDoesNotAcceptFocus
    assert panel.windowHandle().flags() & flag
    panel.render_state(s.replace(READY, typing=True))
    assert not panel.windowHandle().flags() & flag
    panel.render_state(RUN)
    assert panel.windowHandle().flags() & flag


def test_panel_moves_off_the_target_and_back(panel, until):
    panel.render_state(RUN)
    until(lambda: panel.size() == panel.content.size())
    home = panel.geometry()
    panel.avoid(QRectF(home))
    assert not panel.geometry().intersects(home)
    panel.go_home()
    until(lambda: panel.geometry() == home)


def test_stays_on_screen_when_dropped_at_the_edge(panel, until):
    panel.move(QPoint(-500, -500))
    panel._drag = QPoint()
    QTest.mouseRelease(panel, Qt.MouseButton.LeftButton)
    panel.render_state(s.finished(RUN, Outcome("failed", "long text " * 40)))
    until(lambda: panel.size() == panel.content.size())
    assert QRect(panel.screen().availableGeometry()).contains(panel.geometry())


def test_ring_surrounds_the_target_and_ignores_the_mouse(app):
    ring = Ring()
    ring.point_at(QRectF(100, 100, 80, 24))
    assert ring.geometry().contains(QRect(100, 100, 80, 24))
    assert ring.windowFlags() & Qt.WindowType.WindowTransparentForInput
    ring.clear()
    assert not ring.isVisible()


def test_longer_text_makes_an_open_panel_grow(panel):
    """The inner layout kept the height of the shorter text before it."""
    run = s.started(s.ready(s.PanelState()), "Open Reddit and then open the first post there is")
    for text in ("Opening Reddit", "Clicking “Mass takedown of over 2,000 repositories by somebody”",
                 "Opened Reddit, then clicked something with a long name. " * 5):
        panel.render_state(s.reduce(run, Event("action", text)))
        QApplication.processEvents()
        assert panel.detail.height() >= panel.detail.heightForWidth(panel.detail.width()), text
        assert "…" not in panel.detail.text()


def test_a_long_answer_fits_and_is_plain(panel):
    panel.render_state(s.finished(RUN, Outcome("done", "Clicked “Mail”.", steps=1, answer="It says\u202e hello. " * 30)))
    QApplication.processEvents()
    assert panel.answer.height() >= panel.answer.heightForWidth(panel.answer.width())
    assert panel.detail.text() == "Clicked “Mail”." and "\u202e" not in panel.answer.text()
    panel.render_state(s.started(panel._state, "next"))
    assert panel.answer.isHidden()


def test_the_title_of_an_answer_leaves_room_for_the_switch(panel):
    panel.render_state(s.replace(s.finished(RUN, Outcome("done", "", answer="4")), approve="nothing"))
    QApplication.processEvents()
    assert panel.approve_button.width() >= panel.approve_button.sizeHint().width()
    assert panel.title.width() >= panel.title.sizeHint().width()


def test_long_action_report_and_answer_keep_the_title_on_screen(panel, monkeypatch):
    area = QRect(0, 0, 1280, 720)
    monkeypatch.setattr(panel, "_screen", lambda: area)
    result = Outcome("done", "W" * 700, steps=6, answer="W" * 600)
    panel.render_state(s.finished(RUN, result))
    assert panel.content.height() <= area.height()
    assert panel.answer.height() >= panel.answer.heightForWidth(panel.answer.width())

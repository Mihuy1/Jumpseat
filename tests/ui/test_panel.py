import time

import pytest
from PySide6.QtCore import QPoint, QRect, QRectF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from openskydive.types import Outcome
from openskydive.ui import state as s
from openskydive.ui.panel import BELOW_BAR, PILL, WIDTH, Panel
from openskydive.ui.ring import Ring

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


def test_nothing_is_on_the_screen_until_there_is_something_to_show(app):
    p = Panel()
    p.render_state(READY)
    assert not p.isVisible()
    p.render_state(s.show(READY, s.Mode.LISTENING))
    assert p.isVisible() and p.size() == PILL and p.content.isHidden() and not p.pill.isHidden()
    p.render_state(RUN)
    assert p.content.isHidden()
    p.render_state(s.finished(RUN, Outcome("done", "", answer="It is 4.")))
    assert not p.content.isHidden() and p.pill.isHidden() and p.content.width() < WIDTH
    p.render_state(READY)
    assert not p.isVisible()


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


def test_a_drawing_is_not_covered(panel):
    panel.render_state(s.finished(RUN, Outcome("done", "", answer="Here.")))
    area = panel.screen().availableGeometry()
    marks = [QRectF(area.x(), area.y(), area.width(), 60), QRectF(area.x(), area.bottom() - 60, area.width(), 60)]
    panel.avoid(*marks)
    assert not any(QRectF(panel.geometry()).intersects(m) for m in marks)


@pytest.mark.parametrize("state", [
    s.replace(s.show(RUN, s.Mode.LOADING, "Downloading the model, only this once"), news=True)])
def test_stop_is_there_while_a_request_waits(panel, state):
    panel.render_state(state)
    assert panel.stop_button.isHidden()
    panel.render_state(s.replace(state, queued=True))
    assert not panel.stop_button.isHidden()
    assert panel.stop_button.width() >= panel.stop_button.sizeHint().width()  # not squeezed away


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


def test_stays_on_screen_when_dropped_at_the_edge(panel, until):
    panel.render_state(RUN)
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
        panel.render_state(s.finished(run, Outcome("unverified", text)))
        QApplication.processEvents()
        assert panel.detail.height() >= panel.detail.heightForWidth(panel.detail.width()), text
        assert "…" not in panel.detail.text()


def test_a_long_answer_fits_and_is_plain(panel):
    panel.render_state(s.finished(RUN, Outcome("done", "Clicked “Mail”.", steps=1, answer="It says\u202e hello. " * 30)))
    QApplication.processEvents()
    assert panel.answer.height() >= panel.answer.heightForWidth(panel.answer.width())
    assert panel.detail.text() == "Clicked “Mail”." and "\u202e" not in panel.answer.text()
    panel.render_state(s.started(panel._state, "next"))
    assert panel.content.isHidden()


def test_long_action_report_and_answer_keep_the_title_on_screen(panel, monkeypatch):
    area = QRect(0, 0, 1280, 720)
    monkeypatch.setattr(panel, "_screen", lambda: area)
    result = Outcome("done", "W" * 700, steps=6, answer="W" * 600)
    panel.render_state(s.finished(RUN, result))
    assert panel.content.height() <= area.height()
    assert panel.answer.height() >= panel.answer.heightForWidth(panel.answer.width())

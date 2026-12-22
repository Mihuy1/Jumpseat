"""Stopping and confirming, without Qt."""
import threading

from openskydive.types import StopToken
from openskydive.ui.confirmation import Confirmation
from openskydive.ui.takeover import (
    KEY_GRACE,
    NOTHING,
    PANEL_GRACE,
    PAUSE,
    START_GRACE,
    STOP,
    TakeoverGate,
)


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_gate():
    clock = Clock()
    gate = TakeoverGate(clock)
    assert gate.meaning("esc") == NOTHING
    gate.start()
    assert gate.meaning("esc") == STOP and gate.meaning("keyboard") == NOTHING
    clock.now += START_GRACE
    assert gate.meaning("mouse") == gate.meaning("keyboard") == PAUSE
    gate.panel_used()
    assert gate.meaning("mouse") == NOTHING and gate.meaning("esc") == STOP
    clock.now += PANEL_GRACE
    gate.wait_for_user()
    assert gate.meaning("esc") == STOP and gate.meaning("mouse") == NOTHING
    gate.answered()
    assert gate.meaning("mouse") == NOTHING
    clock.now += KEY_GRACE
    assert gate.meaning("keyboard") == PAUSE  # typing right after the answer is not about us
    clock.now += PANEL_GRACE
    assert gate.meaning("mouse") == PAUSE
    gate.finish()
    assert gate.meaning("esc") == NOTHING


def test_no_answer_means_no():
    assert Confirmation("Send?", timeout=0.05).wait(StopToken()) is False


def test_first_answer_counts():
    c = Confirmation("Send?")
    c.answer(False)
    c.answer(True)
    assert c.wait(StopToken()) is False


def test_yes_after_the_countdown_is_too_late():
    clock = Clock()
    c = Confirmation("Send?", timeout=5, clock=clock)
    clock.now = 5
    c.answer(True)
    assert c.wait(StopToken()) is False


def test_stop_overrules_yes_and_ends_the_wait():
    stop, c = StopToken(), Confirmation("Send?")
    c.answer(True)
    stop.stop()
    assert c.wait(stop) is False
    waiting = Confirmation("Send?")
    stop = StopToken()
    threading.Timer(0.02, stop.stop).start()
    assert waiting.wait(stop) is False


def test_yes_in_time():
    c = Confirmation("Send?")
    threading.Timer(0.02, c.answer, [True]).start()
    assert c.wait(StopToken()) is True

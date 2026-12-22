"""Stopping and confirming, without Qt."""
import threading

from openskydive.types import StopToken
from openskydive.ui.confirmation import Confirmation
from openskydive.ui.takeover import CONFIRM_GRACE, START_GRACE, TakeoverGate


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_gate():
    clock = Clock()
    gate = TakeoverGate(clock)
    assert not gate.should_stop("esc")
    gate.start()
    assert gate.should_stop("esc") and not gate.should_stop("keyboard")
    clock.now += START_GRACE
    assert gate.should_stop("mouse") and gate.should_stop("keyboard")
    gate.wait_for_user()
    assert gate.should_stop("esc") and not gate.should_stop("mouse")
    gate.answered()
    assert not gate.should_stop("mouse")
    clock.now += CONFIRM_GRACE
    assert gate.should_stop("mouse")
    gate.finish()
    assert not gate.should_stop("esc")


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

"""The Current window is read while the user speaks or types, and handed to the Request."""
import threading
import time

import pytest

from jumpseat.app import connect
from jumpseat.types import Outcome


def finish(world, until, goal="archive it"):
    world.controller.request(goal)
    until(lambda: not world.controller._task)


def block(desktop):
    """The next readings of the window wait until the returned event is set."""
    go_on, observe = threading.Event(), desktop.observe

    def slow():
        seen = observe()
        go_on.wait(5)
        return seen

    desktop.observe = slow
    return go_on


def test_speaking_reads_the_window_before_the_request(ready, until):
    ready.watcher.ptt(True)
    until(lambda: ready.desktop.looks == 1)
    assert ready.goals == []
    ready.now += 1
    ready.watcher.ptt(False)
    until(lambda: ready.mode == "done")
    [(captured, miss)] = ready.handed
    assert captured.observation.window == "Inbox" and not miss and ready.desktop.looks == 1


@pytest.mark.parametrize("draft", ["", "archive it"])  # with one by "Run again…"
def test_typing_reads_the_window_and_one_request_gets_it(ready, until, draft):
    ready.controller.open_typing(draft)
    until(lambda: ready.desktop.looks == 1)
    finish(ready, until)
    finish(ready, until)
    assert ready.handed[0][0] is not None and ready.handed[1] == (None, "none")
    assert ready.desktop.looks == 1


def test_a_double_tap_reads_the_window_once(ready, until):
    for _ in range(2):
        ready.watcher.ptt(True)
        until(lambda: ready.desktop.looks and ready.controller._precapture.idle)
        ready.now += 0.2
        ready.watcher.ptt(False)
        ready.now += 0.2
    until(lambda: ready.controller.state.typing)
    finish(ready, until)
    assert ready.desktop.looks == 1 and ready.handed[0][0] is not None


def test_a_later_start_reads_anew(ready, until):
    ready.controller.open_typing()
    until(lambda: ready.desktop.looks == 1)
    ready.now += 5
    ready.watcher.ptt(True)
    until(lambda: ready.desktop.looks == 2)


@pytest.mark.parametrize("seconds, reason", [(24, ""), (26, "expired")])
def test_it_lasts_25_seconds(ready, until, seconds, reason):
    ready.controller.open_typing()
    until(lambda: ready.desktop.looks == 1 and ready.controller._precapture.idle)
    ready.now += seconds
    finish(ready, until)
    assert ready.handed[0][1] == reason


def test_nothing_is_read_while_a_request_runs(ready, until):
    go_on = threading.Event()
    ready.script = lambda *_: go_on.wait(5) and Outcome("done", "")
    ready.controller.request("first")
    until(lambda: ready.goals)
    ready.watcher.ptt(True)
    until(lambda: ready.mode == "listening")
    assert ready.desktop.looks == 0
    go_on.set()
    until(lambda: not ready.controller._task)
    assert ready.desktop.looks == 0


def test_a_request_that_waits_for_the_model_gets_none(world, until):
    go_on, start = threading.Event(), world.server.start
    world.server.start = lambda: go_on.wait(5) and start()
    world.controller.load()
    until(lambda: world.controller._watcher)
    world.controller.open_typing()
    until(lambda: world.desktop.looks == 1)
    world.controller.request("archive it")
    world.controller.open_typing()  # another one is waiting
    go_on.set()
    until(lambda: world.goals)
    assert world.handed == [(None, "none")] and world.desktop.looks == 1


def test_a_request_waits_for_a_reading_that_is_still_going_on(ready, until):
    go_on = block(ready.desktop)
    ready.controller.open_typing()
    until(lambda: ready.desktop.looks == 1)
    ready.controller.request("archive it")
    time.sleep(0.05)
    assert ready.goals == []
    go_on.set()
    until(lambda: ready.mode == "done")
    assert ready.handed[0][0] is not None and ready.desktop.looks == 1


def test_esc_ends_that_wait_and_the_next_request_still_has_the_window_to_itself(ready, until):
    go_on = block(ready.desktop)
    ready.controller.open_typing()
    until(lambda: ready.desktop.looks == 1)
    ready.controller.request("first")
    ready.watcher.takeover("esc")
    until(lambda: ready.mode == "stopped" and not ready.controller._task)
    ready.controller.request("second")
    time.sleep(0.05)
    assert ready.goals == []  # the abandoned reading goes on
    go_on.set()
    until(lambda: ready.goals == ["second"])
    assert ready.handed == [(None, "none")]


def test_a_reading_that_fails_or_spans_two_tabs_is_not_used(ready, until):
    observe = ready.desktop.observe

    def fails():
        observe()
        raise RuntimeError("no")

    def switches():
        ready.desktop.title = "Sent"  # the title is read last, so it may be that of another tab than the rest
        return observe()

    for read, reason in ((fails, "incomplete"), (switches, "window_changed")):
        ready.desktop.observe = read
        ready.controller.open_typing()
        until(lambda: ready.controller._precapture.idle)
        finish(ready, until)
        ready.now += 1
        assert ready.handed[-1] == (None, reason)


def test_a_window_that_cannot_be_confirmed_is_not_read(ready, until):
    ready.desktop.front_window = lambda: None
    ready.controller.open_typing()
    until(lambda: ready.controller._precapture.idle)
    finish(ready, until)
    assert ready.desktop.looks == 0 and ready.handed == [(None, "unverified")]


OUTSIDE = (-5000.0, -5000.0)


def read_ahead(world, until):
    world.controller.open_typing()
    until(lambda: world.desktop.looks == 1 and world.controller._precapture.idle)


@pytest.mark.parametrize("discard, reason", [
    (lambda world: world.watcher.click(*OUTSIDE), "clicked"),
    (lambda world: world.controller.close(), "closed"),
    (lambda world: world.watcher.takeover("esc"), "closed"),
    (lambda world: world.controller.reload_never(), "settings_changed"),
    (lambda world: world.controller.reload_model(), "settings_changed"),
])
@pytest.mark.parametrize("in_flight", [False, True])
def test_what_makes_a_reading_worthless(ready, until, discard, reason, in_flight):
    go_on = block(ready.desktop)
    if not in_flight:
        go_on.set()
    ready.controller.open_typing()
    until(lambda: ready.desktop.looks == 1 and ready.controller._precapture.idle is not in_flight)
    discard(ready)
    until(lambda: not ready.controller._loader)
    go_on.set()
    finish(ready, until)
    assert ready.handed[0][1] == reason


@pytest.mark.parametrize("cancel", [
    lambda world: world.watcher.takeover("esc"),
    lambda world: world.watcher.takeover("keyboard"),  # the talk key with a letter types a special character
    lambda world: world.controller.stop_clicked(),
])
def test_cancelling_speech_discards_the_reading_and_the_next_start_reads_anew(ready, until, cancel):
    ready.watcher.ptt(True)
    until(lambda: ready.desktop.looks == 1 and ready.controller._precapture.idle)
    cancel(ready)
    until(lambda: ready.mode == "ready")
    ready.controller.open_typing()  # so soon that it would otherwise count as the second tap of two
    until(lambda: ready.desktop.looks == 2)
    finish(ready, until)
    assert ready.handed[0][0] is not None and ready.desktop.looks == 2


def test_an_abandoned_reading_is_let_go(ready, until):
    go_on = block(ready.desktop)
    ready.controller.open_typing()
    until(lambda: ready.desktop.looks == 1)
    ready.controller.close()
    go_on.set()
    until(lambda: ready.controller._precapture.idle)
    finish(ready, until)
    assert ready.handed == [(None, "closed")]


def test_typing_and_clicks_in_the_panel_keep_the_reading(ready, until):
    panel, pointer, drawing = connect(ready.controller)
    try:
        read_ahead(ready, until)
        box = panel.geometry()
        ready.watcher.click(box.center().x(), box.center().y())
        ready.watcher.takeover("mouse")
        ready.watcher.takeover("keyboard")
        finish(ready, until)
        assert ready.handed[0][0] is not None and not ready.handed[0][1]
        ready.now += 1
        ready.controller.open_typing()
        until(lambda: ready.desktop.looks == 2 and ready.controller._precapture.idle)
        ready.watcher.click(panel.geometry().right() + 20, panel.geometry().center().y())
        finish(ready, until)
        assert ready.handed[1][1] == "clicked"
    finally:
        panel.close()
        pointer.clear(instant=True)
        drawing.close()


def test_scrolling_and_moving_the_mouse_keep_the_reading(ready, until):
    read_ahead(ready, until)
    ready.watcher.takeover("mouse")
    finish(ready, until)
    assert ready.handed[0][0] is not None and not ready.handed[0][1]


def test_a_click_from_before_the_reading_does_not_count(ready, until):
    ready.watcher.click(*OUTSIDE)  # on "Run again…" in the menu, heard late
    ready.now += 0.1
    read_ahead(ready, until)
    finish(ready, until)
    assert ready.handed[0][0] is not None and not ready.handed[0][1]


def test_a_click_while_the_request_waits_for_the_reading_counts(ready, until):
    go_on = block(ready.desktop)
    ready.controller.open_typing()
    until(lambda: ready.desktop.looks == 1)
    ready.controller.request("archive it")
    ready.watcher.click(*OUTSIDE)
    go_on.set()
    until(lambda: ready.mode == "done")
    assert ready.handed[0][1] == "clicked"

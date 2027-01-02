"""The Current window is read while the user speaks or types, and handed to the Request."""
import threading
import time

import pytest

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

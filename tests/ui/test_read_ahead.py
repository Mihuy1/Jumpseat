"""The Current window is read while the user speaks or types, and handed to the Request."""
import threading
import time
from types import SimpleNamespace

import pytest

from jumpseat.never import Never
from jumpseat.types import Address, Column, Element, Outcome, Paused, Position, Rect, Stopped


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


# Stage 2: the text out of view and the scroll position, for a cloud planning model

BOTH = [("column", 0.25), "position"]
TEXT, PLACE = Column(Rect(0, 0, 9, 9), []), Position(Rect(0, 0, 9, 9), 10, 20)


@pytest.fixture
def cloud(world, until):
    world.server.model = SimpleNamespace(host="api.example")
    world.controller.load()
    until(lambda: world.mode == "ready" and world.controller._voice_problem == "")
    return world


def read_ahead(world, until):
    world.controller.open_typing()
    until(lambda: world.desktop.looks and world.controller._precapture.idle)


@pytest.mark.parametrize("text, place", [(TEXT, PLACE), (None, None)])
def test_for_a_cloud_model_all_that_the_first_decision_needs_is_read(cloud, until, text, place):
    cloud.desktop.text, cloud.desktop.place = text, place
    read_ahead(cloud, until)
    finish(cloud, until)
    [(captured, miss)] = cloud.handed
    assert not miss and captured.has_column and captured.has_position and cloud.rest is None
    assert (captured.observation.column, captured.observation.position) == (text, place)
    assert cloud.desktop.looks == 1 and cloud.desktop.further == BOTH


def test_for_a_local_model_only_the_window_is_read(ready, until):
    read_ahead(ready, until)
    finish(ready, until)
    [(captured, _)] = ready.handed
    assert not (captured.has_column or captured.has_position) and ready.desktop.further == []


@pytest.mark.parametrize("more, reason", [
    ({"app_id": "com.1password.1password"}, "blocked"),
    ({"url": "https://mybank.com/", "address": Address.WEBSITE}, "blocked"),
    ({"secure_input": True}, "secure"),
    ({"elements": [Element(1, "textfield", "Password", Rect(0, 0, 9, 9), focused=True, secure=True)]}, "secure"),
    ({"address": Address.UNREADABLE}, "unreadable"),
    ({"loading": True}, "loading"),
    ({"browser_loading": True}, "loading"),
])
def test_a_window_that_will_not_do_is_dropped_before_more_is_read(cloud, until, more, reason):
    cloud.never = Never(sites=("mybank.com",))
    cloud.desktop.more = more
    read_ahead(cloud, until)
    finish(cloud, until)
    assert cloud.handed == [(None, reason)] and cloud.desktop.further == []


def block_rest(desktop):
    go_on, position = threading.Event(), desktop.position

    def slow(*args):
        place = position(*args)
        go_on.wait(5)
        return place

    desktop.position = slow
    return go_on


def test_a_request_starts_with_the_window_while_the_rest_is_read(cloud, until):
    go_on = block_rest(cloud.desktop)
    cloud.controller.open_typing()
    until(lambda: cloud.desktop.further == BOTH)
    finish(cloud, until)  # as an Instant Action does, which needs no more
    [(captured, miss)] = cloud.handed
    assert captured is not None and not miss and not captured.has_column
    cloud.controller.open_typing()
    cloud.controller.request("second")
    time.sleep(0.05)
    assert cloud.goals == ["archive it"]  # only one reading at a time
    go_on.set()
    until(lambda: not cloud.controller._task)
    assert cloud.goals[1:] == ["second"] and cloud.handed[1][0] is not None and cloud.desktop.looks == 2


@pytest.mark.parametrize("end, raised", [
    (lambda world: world.desktop.stop.stop("esc"), Stopped),
    (lambda world: world.desktop.stop.pause(), Paused),
    (None, None),
])
def test_waiting_for_the_rest(cloud, until, end, raised):
    go_on, got = block_rest(cloud.desktop), []

    def script(*_):
        try:
            got.append(cloud.rest())
        except (Stopped, Paused) as error:
            got.append(type(error))
        return Outcome("done", "")

    cloud.script = script
    cloud.controller.open_typing()
    until(lambda: cloud.desktop.further == BOTH)
    cloud.controller.request("archive it")
    until(lambda: cloud.goals)
    time.sleep(0.05)
    assert got == []
    if end:
        end(cloud)
    else:
        go_on.set()
    until(lambda: got)
    go_on.set()
    if end:
        assert got == [raised]
    else:
        assert got[0].has_column and got[0].has_position


def test_the_rest_is_not_kept_when_it_may_be_of_another_tab(cloud, until):
    def switches(*_):
        cloud.desktop.title = "Sent"

    cloud.desktop.position = switches
    read_ahead(cloud, until)
    cloud.desktop.title = "Inbox"
    finish(cloud, until)
    [(captured, miss)] = cloud.handed
    assert captured is not None and not miss and not (captured.has_column or captured.has_position)

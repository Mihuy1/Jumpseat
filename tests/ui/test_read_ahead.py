"""The Current window is read while the user speaks or types, and handed to the Request."""
import threading
import time
import weakref
from dataclasses import replace
from types import SimpleNamespace

import pytest

from jumpseat.app import connect
from jumpseat.never import Never
from jumpseat.types import (
    Address,
    Column,
    Discarded,
    Element,
    Outcome,
    Paused,
    Position,
    Rect,
    Stopped,
    StopToken,
)
from jumpseat.ui.precapture import Precapture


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


def test_typing_reads_the_window_and_one_request_gets_it(ready, until):
    ready.controller.open_typing("archive it")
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
    until(lambda: ready.desktop.looks == 1)  # the user is still saying the next one
    ready.now += 1
    ready.watcher.ptt(False)
    until(lambda: len(ready.goals) == 2 and not ready.controller._task)
    assert ready.handed[1][0] is not None and ready.desktop.looks == 1


def test_connections_are_made_ready_off_the_voice_thread_and_closed_when_replaced(cloud, until):
    warmed, closed = [], []

    def warm(name):
        warmed.append((name, threading.current_thread() is cloud.controller._voice.thread))
        raise RuntimeError("no network")

    def model(name):
        return SimpleNamespace(host="api.example", warm=lambda: warm(name), close=lambda: closed.append(name))

    cloud.transcriber.warm = lambda: warm("speech")
    cloud.server.model = model("old")
    cloud.controller.reload_model()
    until(lambda: not cloud.controller._loader)
    read_ahead(cloud, until)
    until(lambda: len(warmed) == 2)
    assert sorted(warmed) == [("old", False), ("speech", False)]
    cloud.server.model = model("new")
    cloud.controller.reload_model()
    until(lambda: closed)
    finish(cloud, until)
    assert closed == ["old"]
    assert cloud.controller.shut_down() and closed == ["old", "new"]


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
    until(lambda: ready.goals == ["second"] and not ready.controller._task)
    assert ready.handed == [(None, "none")]
    ready.desktop.stop.stop("esc")  # next reading must reset a stopped token from an earlier Request
    read_ahead(ready, until)
    finish(ready, until)
    assert ready.handed[-1][0] is not None and not ready.handed[-1][1]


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
    looks = world.desktop.looks
    world.controller.open_typing()
    until(lambda: world.desktop.looks > looks and world.controller._precapture.idle)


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
    captured, miss = ready.handed[0]
    assert miss == reason and (captured is None) == (reason == "closed")


def test_first_discard_reason_is_kept(ready, until):
    read_ahead(ready, until)
    ready.watcher.click(*OUTSIDE)
    ready.controller.reload_never()
    finish(ready, until)
    assert ready.handed[0][1] == "clicked"


@pytest.mark.parametrize("cancel", [
    lambda world: world.watcher.takeover("esc"),
    lambda world: world.watcher.takeover("keyboard"),  # the talk key with a letter types a special character
    lambda world: world.controller.stop_clicked(),
    "hearing_esc",
])
def test_cancelling_speech_discards_the_reading_and_the_next_start_reads_anew(ready, until, cancel):
    go_on = threading.Event()
    if cancel == "hearing_esc":
        transcribe = ready.transcriber.transcribe
        ready.transcriber.transcribe = lambda pcm: (go_on.wait(5), transcribe(pcm))[1]
    ready.watcher.ptt(True)
    until(lambda: ready.desktop.looks == 1 and ready.controller._precapture.idle)
    if cancel == "hearing_esc":
        ready.now += 0.5
        ready.watcher.ptt(False)
        until(lambda: ready.mode == "hearing")
        ready.watcher.takeover("esc")
        go_on.set()
    else:
        cancel(ready)
    until(lambda: ready.mode == "ready")
    ready.controller.open_typing()  # so soon that it would otherwise count as the second tap of two
    until(lambda: ready.desktop.looks == 2)
    finish(ready, until)
    assert ready.handed[0][0] is not None and ready.desktop.looks == 2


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
        read_ahead(ready, until)
        ready.watcher.click(panel.geometry().right() + 20, panel.geometry().center().y())
        finish(ready, until)
        assert ready.handed[1][1] == "clicked"
        ready.now += 1
        read_ahead(ready, until)
        panel.hide()
        ready.watcher.click(box.center().x(), box.center().y())
        finish(ready, until)
        assert ready.handed[2][1] == "clicked"
    finally:
        panel.close()
        pointer.clear(instant=True)
        drawing.close()


def test_a_click_from_before_the_reading_does_not_count(ready, until):
    # Emit from a background thread like InputWatcher so Qt queues delivery until after begin() runs.
    click = threading.Thread(target=ready.watcher.click, args=OUTSIDE)
    click.start()
    click.join()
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


# Stage 2: the text out of view and the scroll position, for a cloud planning model

BOTH = [("column", 0.25), "position"]
TEXT, PLACE = Column(Rect(0, 0, 9, 9), []), Position(Rect(0, 0, 9, 9), 10, 20)


@pytest.fixture
def cloud(world, until):
    world.server.model = SimpleNamespace(host="api.example")
    world.controller.load()
    until(lambda: world.mode == "ready" and world.controller._voice_problem == "")
    return world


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


def test_reloading_a_cloud_model_does_not_read_the_second_stage(cloud, until):
    go_on, start = threading.Event(), cloud.server.start
    cloud.server.start = lambda: go_on.wait(5) and start()
    try:
        cloud.controller.reload_model()
        read_ahead(cloud, until)
        assert cloud.desktop.looks == 1 and cloud.desktop.further == []
    finally:
        go_on.set()
        until(lambda: not cloud.controller._loader)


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


# Discarding a reading in two stages

DISCARDS = [
    (lambda world: world.watcher.click(*OUTSIDE), "clicked"),
    (lambda world: world.controller.reload_never(), "settings_changed"),
    (lambda world: world.controller.close(), "closed"),
]


@pytest.mark.parametrize("discard, reason", DISCARDS)
def test_discarded_during_the_first_stage_there_is_no_second(cloud, until, discard, reason):
    go_on = block(cloud.desktop)
    cloud.controller.open_typing()
    until(lambda: cloud.desktop.looks == 1)
    discard(cloud)
    go_on.set()
    finish(cloud, until)
    assert cloud.handed[0][1] == reason and cloud.rest is None and cloud.desktop.further == []


@pytest.mark.parametrize("discard, reason", DISCARDS)
def test_discarded_during_the_second_stage_the_request_waits_for_its_end(cloud, until, discard, reason):
    go_on = block_rest(cloud.desktop)
    cloud.controller.open_typing()
    until(lambda: cloud.desktop.further == BOTH)
    discard(cloud)
    cloud.controller.request("archive it")
    time.sleep(0.05)
    assert cloud.goals == []  # only one reading at a time
    go_on.set()
    until(lambda: cloud.mode == "done")
    [(captured, miss)] = cloud.handed
    assert miss == reason and cloud.rest is None and not (captured and captured.has_column)
    assert (captured is None) == (reason == "closed")


@pytest.mark.parametrize("discard, reason", DISCARDS)
def test_a_request_that_waits_for_the_rest_does_not_get_a_discarded_one(cloud, until, discard, reason):
    go_on, got = block_rest(cloud.desktop), []

    def script(*_):
        try:
            got.append(cloud.rest())
        except Discarded as discarded:
            got.append(discarded.why)
        return Outcome("done", "")

    cloud.script = script
    cloud.controller.open_typing()
    until(lambda: cloud.desktop.further == BOTH)
    cloud.controller.request("archive it")
    until(lambda: cloud.goals)
    discard(cloud)
    until(lambda: cloud.controller._precapture._latest().discarded)
    go_on.set()
    until(lambda: got)
    assert got == [reason] and cloud.handed[0][1] == ""


@pytest.mark.parametrize("discard, reason", [(DISCARDS[0][0], "secure"), (DISCARDS[1][0], "secure"), (DISCARDS[2][0], "closed")])
@pytest.mark.parametrize("in_flight", [False, True])
def test_a_password_is_still_told_of_unless_the_user_gave_up(cloud, until, discard, reason, in_flight):
    cloud.desktop.more = {"secure_input": True}
    go_on = block(cloud.desktop)
    if not in_flight:
        go_on.set()
    cloud.controller.open_typing()
    until(lambda: cloud.desktop.looks == 1 and cloud.controller._precapture.idle is not in_flight)
    discard(cloud)
    go_on.set()
    finish(cloud, until)
    assert cloud.handed == [(None, reason)]


def test_rules_loaded_anew_hold_for_the_next_reading(cloud, until):
    cloud.desktop.more = {"url": "https://mybank.com/", "address": Address.WEBSITE}
    read_ahead(cloud, until)
    assert cloud.desktop.further == BOTH
    cloud.never = Never(sites=("mybank.com",))
    cloud.controller.reload_never()
    read_ahead(cloud, until)
    finish(cloud, until)
    assert cloud.handed == [(None, "blocked")] and cloud.desktop.further == BOTH


class Elements(list):
    """A list that can be referred to weakly."""


@pytest.mark.parametrize("give_up", [lambda ahead: ahead.take(), lambda ahead: ahead.abandon("closed")])
def test_what_was_on_the_screen_is_not_kept_once_nobody_needs_it(world, until, give_up):
    seen, observe = [], world.desktop.observe

    def observes():
        obs = observe()
        elements = Elements(obs.elements)
        seen.append(weakref.ref(elements))
        return replace(obs, elements=elements)

    world.desktop.observe = observes
    ahead = Precapture(time.monotonic, Never)
    try:
        ahead.begin(world.desktop, 0.0, True)
        ahead.collect(None, StopToken())
        give_up(ahead)
        until(lambda: seen[0]() is None)
    finally:
        ahead.finish()


def test_expired_during_the_second_stage_the_request_waits_for_its_end(cloud, until):
    go_on = block_rest(cloud.desktop)
    cloud.controller.open_typing()
    until(lambda: cloud.desktop.further == BOTH)
    cloud.now += 26
    cloud.controller.request("archive it")
    time.sleep(0.05)
    assert cloud.goals == []  # Stage 2 must finish before the agent observes fresh
    cloud.watcher.takeover("esc")
    until(lambda: cloud.mode == "stopped" and not cloud.controller._task)  # Esc still interrupts the wait
    go_on.set()
    until(lambda: cloud.controller._precapture.idle)
    # Without Esc, the Request waits for Stage 2 and gets the expired miss.
    cloud.now += 1
    go_on = block_rest(cloud.desktop)
    cloud.controller.open_typing()
    until(lambda: len(cloud.desktop.further) == 4)
    cloud.now += 26
    cloud.controller.request("archive it")
    time.sleep(0.05)
    assert cloud.goals == []
    go_on.set()
    until(lambda: cloud.mode == "done")
    [(captured, miss)] = cloud.handed
    assert miss == "expired" and cloud.rest is None and captured is not None


def test_silence_or_voice_error_abandons_the_reading(ready, until):
    ready.transcriber.text = ""
    ready.watcher.ptt(True)
    until(lambda: ready.desktop.looks == 1 and ready.controller._precapture.idle)
    ready.now += 0.5
    ready.watcher.ptt(False)
    until(lambda: ready.mode == "failed")
    finish(ready, until)
    assert ready.handed == [(None, "cancelled")]

"""No Action starts before the panel is clear of its target, however late the UI thread is."""
import time

import pytest
from PySide6.QtCore import QRectF

from jumpseat.types import Event, Outcome, Paused
from jumpseat.ui import state as states
from jumpseat.ui.panel import Panel

HELD = 0.5  # seconds the UI thread is busy: longer than either pause


@pytest.fixture
def panel(ready):
    p = Panel()
    ready.controller.state_changed.connect(p.render_state)
    ready.controller.highlight.connect(p.avoid)
    p.render_state(ready.controller.state)
    yield p
    p.close()


def busy(seconds=HELD):
    """What the agent sends to the UI thread waits: nothing is handled meanwhile."""
    time.sleep(seconds)


def acts_on(world, target, done, checked=None, **data):
    """One Action on `target`, a rectangle. `done` gets when it started, `checked` when its target could be checked."""

    def script(desktop, on_event, confirm):
        on_event(Event("highlight", data={"rect": target.getRect(), **data}))
        desktop.stop.check()
        if checked is not None:
            checked.append(time.monotonic())
        desktop.stop.wait(max(0.0, world.agent.pointer_left()))
        done.append(time.monotonic())
        return Outcome("done", "")

    return script


def pill_place(world, panel):
    """Where the small panel is while a Request runs, which is at the top, in the middle."""
    now = world.controller.state
    panel.render_state(states.started(now, "go"))
    place = QRectF(panel._goal)
    panel.render_state(now)
    return place


@pytest.mark.parametrize("data, shown", [({}, 0.25), ({"instant": True}, 0.05), ({"brief": True}, 0.05)])
def test_a_late_ui_moves_the_panel_before_the_action(ready, until, panel, data, shown):
    target = pill_place(ready, panel)
    done, checked, covered, pointed = [], [], [], []
    act = acts_on(ready, target, done, checked, **data)

    def script(desktop, on_event, confirm):
        outcome = act(desktop, on_event, confirm)
        covered.append(QRectF(panel.geometry()).intersects(target))
        return outcome

    ready.script = script
    ready.controller.pointer_moved.connect(lambda *_: pointed.append(time.monotonic()))
    ready.controller.request("click there")
    busy()
    assert not done, "it acted before the UI had made room"
    until(lambda: done)
    assert covered == [False]
    # The Assistant pointer is seen for as long as before, counted from when it appeared.
    assert done[0] - pointed[0] >= shown
    assert done[0] - checked[0] > shown / 2  # most of that time is there to check the target again


def test_a_target_clear_of_the_panel_needs_no_move(ready, until, panel):
    done = []
    ready.script = acts_on(ready, pill_place(ready, panel).translated(0, 300), done, instant=True)
    began = time.monotonic()
    ready.controller.request("click there")
    until(lambda: done)
    assert panel._refuge is None
    assert done[0] - began < 1.0  # an Instant Action stays quick


def test_without_the_ui_nothing_is_done_and_the_request_says_why(ready, until, monkeypatch):
    monkeypatch.setattr("jumpseat.ui.controller.CLEAR_TIMEOUT", 0.2)
    done = []
    ready.script = acts_on(ready, QRectF(10, 10, 40, 20), done)
    ready.controller.request("click there")
    task = ready.controller._task
    task.join(2)
    assert not task.is_alive() and not done
    until(lambda: ready.mode == "check")
    assert "panel" in ready.controller.state.detail


@pytest.mark.parametrize("how", ["stop", "pause"])
def test_stop_and_pause_do_not_wait_for_the_ui(ready, until, how):
    done, ended = [], []
    act = acts_on(ready, QRectF(10, 10, 40, 20), done)

    def script(desktop, on_event, confirm):
        try:
            return act(desktop, on_event, confirm)
        except Paused:
            ended.append("pause")
            return Outcome("stopped", "")

    ready.script = script
    ready.controller.request("click there")
    task = ready.controller._task
    busy(0.1)
    ready.desktop.stop.stop("esc") if how == "stop" else ready.desktop.stop.pause()
    task.join(1)
    assert not task.is_alive() and not done
    assert ended == (["pause"] if how == "pause" else [])


def test_a_late_acknowledgement_does_not_release_the_next_action(ready, until):
    """The first wait is cut off by a Pause. The UI then handles that highlight, and is held up before the next."""
    done, early, aiming = [], [], []

    def script(desktop, on_event, confirm):
        try:
            on_event(Event("highlight", data={"rect": (10, 10, 40, 20)}))
            desktop.stop.check()
        except Paused:
            desktop.stop.wait_for_quiet()
        on_event(Event("status", "Looking again"))
        aiming.append(True)
        on_event(Event("highlight", data={"rect": (300, 300, 40, 20)}))
        desktop.stop.check()
        done.append(True)
        return Outcome("done", "")

    def held_up(state):
        if state.detail == "Looking again":
            busy()
            early.extend(done)

    ready.script = script
    ready.controller.state_changed.connect(held_up)
    ready.controller.request("click twice")
    busy(0.1)
    ready.desktop.stop.pause(0.05)
    deadline = time.monotonic() + 2
    while not aiming:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    busy(0.05)
    until(lambda: done)
    assert early == []

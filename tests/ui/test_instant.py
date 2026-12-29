"""Instant Actions from the panel's side: typed and spoken, also without a planning model, the lightning bolt
and recent Requests. The agent is the real one on a pretend desktop."""
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "agent"))
from fake import FakeDesktop, el, screen

from jumpseat.agent.loop import Agent
from jumpseat.types import AppRef
from jumpseat.ui.menu import Menu
from jumpseat.ui.panel import Panel


@pytest.fixture
def offline(world):
    """A controller that can do Instant Actions, on a desktop with one app."""
    opened = screen(app="Chrome", app_id="test.chrome", window="New tab")
    world.desktop = FakeDesktop(screen(el(1, "text", "Hello")), {("open", "Chrome"): opened},
                                apps=[AppRef("Chrome", "test.chrome")])

    def instant(desktop, on_event, confirm, mode):
        return Agent(desktop, None, on_event=on_event, confirm=confirm, mode=mode)

    world.controller.parts = replace(world.controller.parts, instant=instant)
    world.states = []
    world.controller.state_changed.connect(world.states.append)
    return world


def broken(world, until):
    world.server.error = RuntimeError("No key yet.")
    world.controller.load()
    until(lambda: world.mode == "failed" and world.controller._voice_problem == "")


def finished(world, until):
    until(lambda: world.mode == "done" and not world.controller._task)


def test_typed_without_the_planning_model(offline, until):
    broken(offline, until)
    offline.controller.request("Öö, tota, avaa Chrome.")
    finished(offline, until)
    assert offline.desktop.sent == [("open", "Chrome")] and offline.goals == []
    assert offline.controller.state.instant
    # No thinking animation: the sign stands still, then it is the bolt.
    modes = [(s.mode.value, s.instant) for s in offline.states if s.mode.value in ("starting", "thinking", "acting", "done")]
    assert modes[0] == ("starting", False) and ("acting", True) in modes and modes[-1] == ("done", True)
    assert not any(mode == "thinking" for mode, _ in modes)


def test_spoken_without_the_planning_model(offline, until):
    broken(offline, until)
    offline.transcriber.text = "Öö, tota, avaa Chrome"
    offline.watcher.ptt(True)
    until(lambda: offline.mode == "listening")
    offline.now += 1
    offline.watcher.ptt(False)
    finished(offline, until)
    assert offline.desktop.sent == [("open", "Chrome")] and offline.goals == []


def test_what_needs_the_planning_model_says_so_and_does_nothing(offline, until):
    broken(offline, until)
    offline.controller.request("Open Chrome and close Safari")
    until(lambda: offline.mode == "failed" and "planning model" in offline.controller.state.detail)
    assert offline.desktop.sent == [] and offline.goals == [] and "No key yet." in offline.controller.state.detail
    assert offline.controller.state.can_retry and offline.controller.state.heard == "Open Chrome and close Safari"


def test_while_the_model_loads_instant_actions_run_and_the_rest_waits(offline, until):
    go_on = threading.Event()
    start = offline.server.start
    offline.server.start = lambda: go_on.wait(5) and start()
    offline.controller.load()
    until(lambda: offline.controller._watcher and offline.controller._voice_problem == "")
    offline.controller.request("avaa Chrome")
    finished(offline, until)
    assert offline.desktop.sent == [("open", "Chrome")]
    offline.controller.request("Scroll to the comments, please.")
    until(lambda: offline.mode == "loading" and not offline.controller._task)
    assert offline.goals == [] and offline.controller.state.heard == "Scroll to the comments, please."
    offline.controller.set_screen_list("plain")
    go_on.set()
    until(lambda: offline.goals == ["Scroll to the comments, please."])
    assert offline.agent.screen_list == "grouped"
    assert offline.desktop.sent == [("open", "Chrome")]


def test_the_bolt_and_recent_requests(offline, until, app):
    broken(offline, until)
    panel = Panel()
    offline.controller.state_changed.connect(panel.render_state)
    panel.typing_requested.connect(offline.controller.open_typing)
    panel.render_state(offline.controller.state)
    assert not panel.type_button.isHidden()
    panel.type_button.click()
    assert offline.controller.state.typing
    offline.controller.request("open Chrome")
    finished(offline, until)
    assert panel.pill.accessibleName() == "Instant Action: Done" and panel.pill._instant
    assert not panel.pill._timer.isActive()
    offline.controller.request("do something clever")  # only looked at: not a Request that ran
    until(lambda: offline.mode == "failed" and "planning model" in offline.controller.state.detail)
    menu = Menu(offline.controller, lambda: None)
    assert [a.text() for a in menu.recent_actions] == ["open Chrome"]
    header = menu.recent_actions[0].menu().actions()[0].text()
    assert header.startswith("Instant Action · Done")
    panel.deleteLater()

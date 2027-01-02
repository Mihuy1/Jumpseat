import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from jumpseat.never import Never
from jumpseat.types import Area, Element, Observation, Outcome, Rect, StopToken
from jumpseat.ui.controller import Controller, Parts


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def until(app):
    """Runs the Qt loop until something is true."""

    def wait(condition, seconds=3.0):
        end = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < end, "did not happen in time"
            app.processEvents()
            time.sleep(0.002)

    return wait


class FakeServer:
    def __init__(self):
        self.started = self.stopped = 0
        self.error = None
        self.model = "http://fake"

    def start(self):
        self.started += 1
        if self.error:
            raise self.error
        return self.model

    def stop(self):
        self.stopped += 1


class FakeRecorder:
    def __init__(self):
        self.calls = []
        self.error = None

    def start(self):
        self.calls.append("start")
        if self.error:
            raise self.error

    def stop(self):
        self.calls.append("stop")
        return "sound"

    def cancel(self):
        self.calls.append("cancel")


class FakeTranscriber:
    text = "open Safari"

    def load(self):
        pass

    def transcribe(self, pcm):
        assert pcm == "sound"
        return self.text


class FakeWatcher:
    asking = False  # whether Return would be looked at

    def ask(self, open_):
        self.asking = open_

    def start(self):
        pass

    def stop(self):
        self.stopped = True


class FakeScreen:
    """A desktop that only counts how often its window is read. `more`: what else the window is."""

    def __init__(self):
        self.stop = StopToken()
        self.looks, self.title, self.more = 0, "Inbox", {}
        self.further = []  # what was read beyond the window itself
        self.text, self.place = None, None

    def observe(self):
        self.stop.check()
        self.looks += 1
        text = Element(1, "text", "Hello", Rect(0, 0, 9, 9), page=True)
        return replace(Observation("Mail", "test.mail", self.title, [text], window_key="1:1",
                                   areas=(Area("main content", (1,)),)), **self.more)

    def column(self, element, seconds=0.25):
        self.further.append(("column", seconds))
        return self.text

    def position(self, element, main=True):
        self.further.append("position")
        return self.place

    def front_window(self):
        return "1:1", self.title


class World:
    """A controller with fakes, and a clock the test moves."""

    def __init__(self):
        self.now = 100.0
        self.goals, self.answers, self.modes = [], [], []
        self.handed = []  # (precaptured, why it can't be used), for each Request
        self.rest = None  # of the last Request: gives all that is read ahead, once it is there
        self.never = Never()
        self.script = lambda desktop, on_event, confirm: Outcome("done", "Finished")
        self.desktop = FakeScreen()
        self.server, self.recorder = FakeServer(), FakeRecorder()
        self.transcriber, self.watcher = FakeTranscriber(), FakeWatcher()
        self.permission = ""
        self.controller = Controller(
            Parts(lambda: self.desktop, lambda: self.server, self._agent,
                  lambda speech: self.transcriber, lambda on_level, on_full: self.recorder, self._watch,
                  permission_problem=lambda: self.permission, never=lambda: self.never),
            clock=lambda: self.now)

    def _agent(self, desktop, model, on_event, confirm, mode):
        self.model = model
        self.modes.append(mode)

        def run(goal, *, instant_actions=True, precaptured=None, precapture_wait=0.0, precapture_miss="",
                precapture_rest=None):
            self.rest = precapture_rest
            self.goals.append(goal)
            self.handed.append((precaptured, precapture_miss))
            return self.script(desktop, on_event, confirm)

        self.agent = SimpleNamespace(run=run, mode=mode)
        return self.agent

    def _watch(self, on_ptt, on_takeover, on_return, on_click):
        self.watcher.ptt, self.watcher.takeover = on_ptt, on_takeover
        self.watcher.press_return, self.watcher.click = on_return, on_click
        return self.watcher

    @property
    def mode(self):
        return self.controller.state.mode


@pytest.fixture(autouse=True)
def runs(tmp_path, monkeypatch):
    """Traces of UI tests never touch the user's own Application Support folder."""
    folder = tmp_path / "runs"
    monkeypatch.setenv("JUMPSEAT_RUNS", str(folder))
    return folder


@pytest.fixture
def world(until):
    w = World()
    yield w
    assert w.controller.shut_down()


@pytest.fixture
def ready(world, until):
    world.controller.load()
    until(lambda: world.mode == "ready" and world.controller._voice_problem == "")
    return world

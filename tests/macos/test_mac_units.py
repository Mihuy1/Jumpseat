"""Logic that needs the macOS modules to import, but no permissions and no input."""
from __future__ import annotations

import sys
import threading
import time

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

import Quartz as Q

from jumpseat.desktop import macos_ax
from jumpseat.desktop.hotkeys_macos import (
    MOVE_THRESHOLD,
    RIGHT_OPTION,
    InputWatcher,
    Interpreter,
)
from jumpseat.desktop.macos_input import TAG, _source, is_ours
from jumpseat.desktop.macos_screen import _wait, pick_region
from jumpseat.types import Capture, DesktopError, Rect


def test_region_on_a_display_left_of_the_main_one():
    screens = {1: Rect(0, 0, 1728, 1117), 2: Rect(-1920, -200, 1920, 1080)}
    assert pick_region(Rect(-1000, 100, 500, 400), screens, 1) == (2, Rect(-1000, 100, 500, 400))
    # Mostly on display 1: only the part there is captured.
    assert pick_region(Rect(-100, 0, 500, 400), screens, 1) == (1, Rect(0, 0, 400, 400))
    assert pick_region(None, screens, 1) == (1, screens[1])
    assert pick_region(Rect(9000, 0, 10, 10), screens, 1) == (1, screens[1])


def test_retina_pixels_map_back_to_points():
    from PIL import Image

    shot = Capture(Image.new("RGB", (1000, 800)), (-1000, 100), 2)
    assert shot.to_screen(500, 400) == (-750, 300)
    assert shot.from_model(1000, 1000) == (-500, 500)


def test_a_missing_screen_recording_permission_is_told_in_plain_words():
    from types import SimpleNamespace

    declined = SimpleNamespace(code=lambda: -3801, localizedDescription=lambda: "The user declined TCCs")
    with pytest.raises(DesktopError, match="Screen Recording permission is missing"):
        _wait(lambda done: done(None, declined))


class Heard:
    def __init__(self):
        self.ptt, self.takeover = [], []
        self.it = Interpreter(self.ptt.append, self.takeover.append)


def key(code, down=True, source=None, flags=0):
    event = Q.CGEventCreateKeyboardEvent(source, code, down)
    Q.CGEventSetFlags(event, flags)
    return event


def moved(dx, dy=0):
    event = Q.CGEventCreateMouseEvent(None, Q.kCGEventMouseMoved, (5, 5), 0)
    Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventDeltaX, dx)
    Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventDeltaY, dy)
    return event


def test_push_to_talk_is_the_right_option_key_only():
    h = Heard()
    left, right = 0x80020, 0x80040
    h.it.handle(Q.kCGEventFlagsChanged, key(58, flags=left), 0)
    assert h.ptt == []
    h.it.handle(Q.kCGEventFlagsChanged, key(RIGHT_OPTION, flags=right), 0)
    h.it.handle(Q.kCGEventFlagsChanged, key(RIGHT_OPTION, flags=right), 0)
    h.it.handle(Q.kCGEventFlagsChanged, key(RIGHT_OPTION, flags=0), 1)
    assert h.ptt == [True, False] and h.takeover == []


def test_takeovers():
    h = Heard()
    h.it.handle(Q.kCGEventKeyDown, key(53), 0)
    h.it.handle(Q.kCGEventKeyDown, key(0), 0)
    h.it.handle(Q.kCGEventLeftMouseDown, moved(0), 0)
    assert h.takeover == ["esc", "keyboard", "mouse"]


def test_small_or_slow_mouse_movement_is_not_a_takeover():
    h = Heard()
    for i in range(20):
        h.it.handle(Q.kCGEventMouseMoved, moved(2), i * 0.5)
    h.it.handle(Q.kCGEventMouseMoved, moved(MOVE_THRESHOLD - 1), 20)
    assert h.takeover == []
    h.it.handle(Q.kCGEventMouseMoved, moved(5), 20.1)
    assert h.takeover == ["mouse"]


def test_our_own_events_are_ignored():
    h = Heard()
    ours = key(0, source=_source)
    assert is_ours(ours) and Q.CGEventGetIntegerValueField(ours, Q.kCGEventSourceUserData) == TAG
    h.it.handle(Q.kCGEventKeyDown, ours, 0)
    assert h.takeover == []


@pytest.fixture
def silent_tap(monkeypatch):
    """A real run loop around a port that never receives anything, instead of an event tap."""
    monkeypatch.setattr(
        Q, "CGEventTapCreate", lambda *a: Q.CFMachPortCreate(None, lambda *b: None, None, None)[0]
    )
    monkeypatch.setattr(Q, "CGEventTapEnable", lambda tap, on: None)
    monkeypatch.setattr(macos_ax, "secure_input", lambda: False)


def test_watcher_stopped_before_its_loop_runs_still_ends(silent_tap, monkeypatch):
    stopped, stop_loop = threading.Event(), Q.CFRunLoopStop

    def stop(loop):
        stop_loop(loop)
        stopped.set()

    class Ready(threading.Event):
        def set(self):
            super().set()
            stopped.wait(2)  # holds the watcher's thread just before its loop starts

    monkeypatch.setattr(Q, "CFRunLoopStop", stop)
    watcher = InputWatcher(lambda down: None, lambda what: None)
    watcher._ready = Ready()
    watcher.start()
    thread = watcher._thread
    watcher.stop()
    assert not thread.is_alive()


def test_push_to_talk_ends_when_secure_input_hides_the_key_up(silent_tap, monkeypatch):
    heard = []
    watcher = InputWatcher(heard.append, lambda what: None)
    watcher.start()
    try:
        watcher._interpreter.set_talking(True)
        time.sleep(0.5)
        assert heard == [True]
        monkeypatch.setattr(macos_ax, "secure_input", lambda: True)
        time.sleep(0.5)
        assert heard == [True, False]
    finally:
        watcher.stop()

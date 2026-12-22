"""Push-to-talk on the right Option key, and noticing when the user takes over."""
from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from typing import Any

import Quartz as Q

from . import macos_ax as ax
from .macos_input import is_ours

RIGHT_OPTION = 61
RIGHT_OPTION_DOWN = 0x40  # device-dependent flag bit; the general one covers both Option keys
ESCAPE = 53
MOVE_THRESHOLD = 15  # points within MOVE_WINDOW, so a nudged desk does not stop a task
MOVE_WINDOW = 0.4
CHECK_EVERY = 0.2  # seconds between looks at what no event tells us

_PRESSES = {
    Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown,
    Q.kCGEventScrollWheel,
}
_DRAGS = {
    Q.kCGEventLeftMouseDragged, Q.kCGEventRightMouseDragged, Q.kCGEventOtherMouseDragged,
}
_MOVES = {Q.kCGEventMouseMoved}
_KEYS = {Q.kCGEventKeyDown, Q.kCGEventFlagsChanged}


class Interpreter:
    """Decides what an event means. Separate from the event tap so it can be tested."""

    def __init__(self, on_ptt: Callable[[bool], None], on_takeover: Callable[[str], None]) -> None:
        self.on_ptt, self.on_takeover = on_ptt, on_takeover
        self.talking = False
        self._dx = self._dy = 0.0
        self._since = 0.0

    def set_talking(self, down: bool) -> None:
        if down != self.talking:
            self.talking = down
            self.on_ptt(down)

    def handle(self, kind: int, event: Any, now: float) -> None:
        if is_ours(event):
            return
        if kind == Q.kCGEventFlagsChanged:
            if Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode) == RIGHT_OPTION:
                self.set_talking(bool(Q.CGEventGetFlags(event) & RIGHT_OPTION_DOWN))
        elif kind == Q.kCGEventKeyDown:
            code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            self.on_takeover("esc" if code == ESCAPE else "keyboard")
        elif kind in _PRESSES | _DRAGS:  # however slow a drag is, the button is held
            self.on_takeover("mouse")
        elif kind in _MOVES:
            if now - self._since > MOVE_WINDOW:
                self._since, self._dx, self._dy = now, 0.0, 0.0
            self._dx += Q.CGEventGetIntegerValueField(event, Q.kCGMouseEventDeltaX)
            self._dy += Q.CGEventGetIntegerValueField(event, Q.kCGMouseEventDeltaY)
            if math.hypot(self._dx, self._dy) > MOVE_THRESHOLD:
                self._dx = self._dy = 0.0
                self.on_takeover("mouse")


class InputWatcher:
    """Callbacks run on the watcher's own thread and must return quickly: macOS switches off an
    event tap that is slow to answer."""

    def __init__(self, on_ptt: Callable[[bool], None], on_takeover: Callable[[str], None]) -> None:
        self._interpreter = Interpreter(on_ptt, on_takeover)
        self._thread: threading.Thread | None = None
        self._loop: Any = None
        self._tap: Any = None
        self._ready = threading.Event()

    def start(self) -> None:
        """RuntimeError when macOS refuses, which means a permission is missing."""
        if self._thread:
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="input-watcher", daemon=True)
        self._thread.start()
        self._ready.wait(3)
        if self._tap is None:
            self._thread = None
            raise RuntimeError("cannot watch the keyboard: allow Accessibility for this app")

    def stop(self) -> None:
        thread, self._thread = self._thread, None
        if self._loop is not None:
            Q.CFRunLoopStop(self._loop)
        if thread and thread is not threading.current_thread():
            thread.join(2)

    def _run(self) -> None:
        mask = sum(Q.CGEventMaskBit(kind) for kind in _PRESSES | _DRAGS | _MOVES | _KEYS)
        self._tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly,
            mask, self._callback, None,
        )
        if self._tap is None:
            self._ready.set()
            return
        self._loop = Q.CFRunLoopGetCurrent()
        source = Q.CFMachPortCreateRunLoopSource(None, self._tap, 0)
        Q.CFRunLoopAddSource(self._loop, source, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(self._tap, True)
        self._ready.set()
        # In short turns: a stop that comes before the loop runs would otherwise be lost.
        while self._thread is threading.current_thread():
            if Q.CFRunLoopRunInMode(
                Q.kCFRunLoopDefaultMode, CHECK_EVERY, False
            ) == Q.kCFRunLoopRunFinished:
                break  # the tap is gone
            # Secure input hides the keyboard from us, including the key being let go.
            if self._interpreter.talking and ax.secure_input():
                self._interpreter.set_talking(False)
        Q.CGEventTapEnable(self._tap, False)
        Q.CFMachPortInvalidate(self._tap)
        self._tap = self._loop = None
        self._interpreter.set_talking(False)

    def _callback(self, _proxy: Any, kind: int, event: Any, _info: Any) -> Any:
        if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
            Q.CGEventTapEnable(self._tap, True)
            # The key may have been let go while we were not listening.
            if not Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, RIGHT_OPTION):
                self._interpreter.set_talking(False)
        else:
            self._interpreter.handle(kind, event, time.monotonic())
        return event

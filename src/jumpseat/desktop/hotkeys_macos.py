"""Push-to-talk on the right Option key, noticing when the user takes over, and Return on a question."""
from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from typing import Any

import Quartz as Q

from . import macos_ax as ax
from .macos_input import is_ours

log = logging.getLogger(__name__)

RIGHT_OPTION = 61
RIGHT_OPTION_DOWN = 0x40  # device-dependent flag bit; the general one covers both Option keys
ESCAPE = 53
RETURN_KEYS = {36, 76}  # Return, and Enter on the keypad
RETURN_GUARD = 0.6  # seconds after a question appeared in which Return is not about it
TYPING_QUIET = 1.0  # seconds without another key; less, and the user is typing somewhere else
MOVE_THRESHOLD = 15  # points within MOVE_WINDOW, so a nudged desk does not stop a task
MOVE_WINDOW = 0.4
CHECK_EVERY = 0.2  # seconds between looks at what no event tells us

_CLICKS = {Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown}
_PRESSES = _CLICKS | {Q.kCGEventScrollWheel}
_DRAGS = {
    Q.kCGEventLeftMouseDragged, Q.kCGEventRightMouseDragged, Q.kCGEventOtherMouseDragged,
}
_MOVES = {Q.kCGEventMouseMoved}
_KEYS = {Q.kCGEventKeyDown, Q.kCGEventFlagsChanged}
_DISABLED = (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput)
_MODIFIERS = (Q.kCGEventFlagMaskCommand | Q.kCGEventFlagMaskShift
              | Q.kCGEventFlagMaskAlternate | Q.kCGEventFlagMaskControl)


class Interpreter:
    """Decides what an event means. Separate from the event tap so it can be tested."""

    def __init__(self, on_ptt: Callable[[bool], None], on_takeover: Callable[[str], None],
                 on_click: Callable[[float, float], None] | None = None) -> None:
        self.on_ptt, self.on_takeover, self.on_click = on_ptt, on_takeover, on_click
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
            if kind in _CLICKS and self.on_click is not None:
                self.on_click(*Q.CGEventGetLocation(event))
            self.on_takeover("mouse")
        elif kind in _MOVES:
            if now - self._since > MOVE_WINDOW:
                self._since, self._dx, self._dy = now, 0.0, 0.0
            self._dx += Q.CGEventGetIntegerValueField(event, Q.kCGMouseEventDeltaX)
            self._dy += Q.CGEventGetIntegerValueField(event, Q.kCGMouseEventDeltaY)
            if math.hypot(self._dx, self._dy) > MOVE_THRESHOLD:
                self._dx = self._dy = 0.0
                self.on_takeover("mouse")


class ReturnKey:
    """Decides which Return answers an open question with yes, and is kept from the app in front.
    Separate from the event taps so it can be tested."""

    def __init__(self, on_return: Callable[[], bool]) -> None:
        self.on_return = on_return
        self.held: int | None = None  # the key that was kept back, while it may still repeat
        self._since: float | None = None  # when the question appeared; None: there is none
        self._typed = -math.inf  # the last key that went on to the app

    @property
    def asking(self) -> bool:
        return self._since is not None

    @property
    def wanted(self) -> bool:
        """Whether keys have to be looked at before the app gets them."""
        return self.asking or self.held is not None

    def ask(self, open_: bool, now: float) -> None:
        self._since = now if open_ else None

    def typed(self, kind: int, event: Any, now: float) -> None:
        """A key that only went by, also from before there was a question."""
        if kind == Q.kCGEventKeyDown and not is_ours(event):
            self._typed = now

    def takes(self, event: Any, now: float) -> bool:
        """For a key-down before the app gets it. True: keep it from the app."""
        if is_ours(event):
            return False
        code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
        repeat = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat)
        if repeat and code == self.held:
            return True
        self.held = None
        since = self._since
        if (code in RETURN_KEYS and since is not None and not repeat
                and not Q.CGEventGetFlags(event) & _MODIFIERS
                and now - since >= RETURN_GUARD and now - self._typed >= TYPING_QUIET):
            self.held = code  # first: the answer can close the question before on_return is back
            if self.on_return():
                return True
            self.held = None
        self._typed = now
        return False


class InputWatcher:
    """Callbacks run on the watcher's own thread and must return quickly: macOS switches off an
    event tap that is slow to answer.

    With `on_return`, a second tap can keep a Return from the app in front. It is off unless
    `ask(True)` was called; `on_return` says whether the Return answered something.

    `on_click` gets the place of every press of a mouse button, in points from the top left of the main display. That is a
    takeover as well, like moving and scrolling."""

    def __init__(self, on_ptt: Callable[[bool], None], on_takeover: Callable[[str], None],
                 on_return: Callable[[], bool] | None = None,
                 on_click: Callable[[float, float], None] | None = None) -> None:
        self._interpreter = Interpreter(on_ptt, on_takeover, on_click)
        self._return = ReturnKey(on_return) if on_return else None
        self._return_tap: Any = None
        self._lock = threading.Lock()  # for the second tap, which any thread may switch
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

    def ask(self, open_: bool) -> None:
        """A question appeared or is gone. Any thread, also before `start` and after `stop`."""
        if self._return is None:
            return
        with self._lock:
            self._return.ask(open_, time.monotonic())
            if self._return_tap is not None:
                Q.CGEventTapEnable(self._return_tap, self._return.wanted)

    def stop(self) -> None:
        self.ask(False)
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
        self._add_return_tap()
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
            self._let_go_of_return()
        self._remove_return_tap()
        Q.CGEventTapEnable(self._tap, False)
        Q.CFMachPortInvalidate(self._tap)
        self._tap = self._loop = None
        self._interpreter.set_talking(False)

    def _add_return_tap(self) -> None:
        """Made after the listening tap and also at the head, so it sees a key first: what it keeps
        back never reaches the other one, which is left as it is and never slows input."""
        if self._return is None:
            return
        tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionDefault,
            Q.CGEventMaskBit(Q.kCGEventKeyDown), self._return_callback, None,
        )
        if tap is None:
            log.warning("Return can't answer questions: macOS refused the event tap; clicking works")
            return
        with self._lock:
            Q.CGEventTapEnable(tap, self._return.wanted)  # a new tap is on
            self._return_tap = tap
        source = Q.CFMachPortCreateRunLoopSource(None, tap, 0)
        Q.CFRunLoopAddSource(self._loop, source, Q.kCFRunLoopCommonModes)

    def _let_go_of_return(self) -> None:
        """Once the key that was kept back is up again, its repeats can't come any more."""
        answer = self._return
        if answer is None or answer.held is None or Q.CGEventSourceKeyState(
            Q.kCGEventSourceStateHIDSystemState, answer.held
        ):
            return
        with self._lock:
            answer.held = None
            if self._return_tap is not None:
                Q.CGEventTapEnable(self._return_tap, answer.wanted)

    def _remove_return_tap(self) -> None:
        with self._lock:
            tap, self._return_tap = self._return_tap, None
            if self._return is not None:
                self._return.held = None
        if tap is not None:
            Q.CGEventTapEnable(tap, False)
            Q.CFMachPortInvalidate(tap)

    def _return_callback(self, _proxy: Any, kind: int, event: Any, _info: Any) -> Any:
        if kind in _DISABLED:
            with self._lock:
                if self._return_tap is not None and self._return.wanted:
                    Q.CGEventTapEnable(self._return_tap, True)
            return event
        taken = self._return.takes(event, time.monotonic())
        if not taken:
            with self._lock:
                if self._return_tap is not None and not self._return.wanted:
                    Q.CGEventTapEnable(self._return_tap, False)
        return None if taken else event

    def _callback(self, _proxy: Any, kind: int, event: Any, _info: Any) -> Any:
        if kind in _DISABLED:
            Q.CGEventTapEnable(self._tap, True)
            # The key may have been let go while we were not listening.
            if not Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, RIGHT_OPTION):
                self._interpreter.set_talking(False)
        else:
            now = time.monotonic()
            if self._return is not None:
                self._return.typed(kind, event, now)
            self._interpreter.handle(kind, event, now)
        return event

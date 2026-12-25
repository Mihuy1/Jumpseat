"""Decides what it means when the user touches the mouse or keyboard."""
from __future__ import annotations

import time
from collections.abc import Callable

START_GRACE = 0.7  # the Return that sent a typed request, the hand leaving the talk key
PANEL_GRACE = 1.2  # the mouse is still on its way from a button of ours
KEY_GRACE = 0.3  # the key that pressed it is still going up

STOP, PAUSE, NOTHING = "stop", "pause", ""


class TakeoverGate:
    """Esc always stops a running request. Mouse and keyboard pause it, except while it is waiting for
    the user anyway, or just after they had to use them. Read from the watcher thread, so that nothing
    waits for the UI."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._running = False
        self._waiting = False
        self._mouse_from = self._keys_from = 0.0  # before then, input is still about us

    def start(self) -> None:
        self._mouse_from = self._keys_from = self._clock() + START_GRACE
        self._waiting, self._running = False, True

    def finish(self) -> None:
        self._running = self._waiting = False

    def wait_for_user(self) -> None:
        self._waiting = True

    def answered(self) -> None:
        self.panel_used()
        self._waiting = False

    def panel_used(self) -> None:
        """That click was for us."""
        self._mouse_from = self._clock() + PANEL_GRACE
        self._keys_from = self._clock() + KEY_GRACE

    def meaning(self, source: str) -> str:
        """STOP, PAUSE or NOTHING."""
        if not self._running:
            return NOTHING
        if source == "esc":
            return STOP
        since = self._mouse_from if source == "mouse" else self._keys_from
        return NOTHING if self._waiting or self._clock() < since else PAUSE

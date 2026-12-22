"""Decides whether the user touching the mouse or keyboard means "stop"."""
from __future__ import annotations

import time
from collections.abc import Callable

START_GRACE = 0.7  # the Return that sent a typed request, the hand leaving the talk key
CONFIRM_GRACE = 1.2  # the mouse is still on its way from the Allow button


class TakeoverGate:
    """Esc always stops. Mouse and keyboard stop a running task, except while it is waiting for
    the user anyway, or just after they had to use them. Read from the watcher thread, so a stop
    doesn't wait for the UI."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._running = False
        self._waiting = False
        self._quiet_until = 0.0

    def start(self) -> None:
        self._quiet_until = self._clock() + START_GRACE
        self._waiting, self._running = False, True

    def finish(self) -> None:
        self._running = self._waiting = False

    def wait_for_user(self) -> None:
        self._waiting = True

    def answered(self) -> None:
        self._quiet_until = self._clock() + CONFIRM_GRACE
        self._waiting = False

    def should_stop(self, source: str) -> bool:
        if not self._running:
            return False
        if source == "esc":
            return True
        return not self._waiting and self._clock() >= self._quiet_until

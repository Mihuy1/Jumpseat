"""One yes/no question from the agent thread to the user."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from ..types import StopToken

TIMEOUT = 25.0


class Confirmation:
    """The first answer counts. No answer, a stop, or shutting down all mean no."""

    def __init__(
        self, question: str, timeout: float = TIMEOUT, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.question, self.timeout = question, timeout
        self._clock = clock
        self.deadline = clock() + timeout
        self._lock = threading.Lock()
        self._answered = threading.Event()
        self._allowed = False

    def answer(self, allowed: bool) -> None:
        with self._lock:
            if not self._answered.is_set():
                # A click that arrives after the countdown ended is too late.
                self._allowed = allowed and self._clock() < self.deadline
                self._answered.set()

    def wait(self, stop: StopToken) -> bool:
        while not self._answered.wait(0.05):
            if stop.stopped or self._clock() >= self.deadline:
                self.answer(False)
        return self._allowed and not stop.stopped

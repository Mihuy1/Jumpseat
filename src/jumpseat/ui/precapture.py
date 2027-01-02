"""Reads the Current window while the user speaks or types, so that the Request doesn't have to wait for it."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from ..diagnostics import redacted
from ..types import Paused, Precaptured, Stopped, StopToken
from .worker import Worker

log = logging.getLogger(__name__)


class Reading:
    """One reading of the window. The worker fills it in before it sets `done`."""

    def __init__(self, began: float) -> None:
        self.began = began
        self.done = threading.Event()
        self.captured: Precaptured | None = None
        self.miss = "incomplete"  # a fixed code for why there is nothing to use, "" when there is
        self.discarded = ""  # a fixed code for what made it worthless since it began. Only the UI thread sets it
        self.abandoned = False  # nobody needs what was read, not even to tell whether a password was involved


class Precapture:
    """`begin` and `take` are for the UI thread while no Request runs, `discard` and `abandon` for it at any time, and
    `collect` for the thread of the Request."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._worker = Worker("precapture")
        self._kept: Reading | None = None  # for the next Request
        self._latest: Reading | None = None  # the last one begun, also when nobody wants it any more

    @property
    def thread(self) -> threading.Thread:
        return self._worker.thread

    @property
    def idle(self) -> bool:
        return self._latest is None or self._latest.done.is_set()

    def begin(self, desktop: Any, gesture: float) -> None:
        """`gesture`: seconds within which another start belongs to the same one, such as the second tap of two."""
        now = self._clock()
        if self._kept is not None and not self._kept.discarded and now - self._kept.began < gesture:
            return
        desktop.stop = StopToken()  # that of the Request before this one may be stopped
        reading = self._kept = self._latest = Reading(now)
        self._worker.do(lambda: self._read(reading, desktop))

    def discard(self, why: str, since: float | None = None) -> None:
        """The window may have changed, so no Request may use what was read, nor what is being read, also if it waits for
        that already. `since`: when that happened; a reading begun later stays."""
        reading = self._latest
        if reading is not None and not reading.discarded and (since is None or reading.began <= since):
            reading.discarded = why

    def abandon(self, why: str) -> None:
        """The user gave up the Request the reading was for, so what was on the screen is let go as well."""
        self.discard(why)
        if (reading := self._latest) is not None:
            reading.abandoned = True  # first: `_look` sets them in the other order, so one of the two lets go
            reading.captured = None

    def take(self) -> Reading | None:
        """What the next Request gets. Later ones don't."""
        reading, self._kept = self._kept, None
        return reading

    def collect(self, reading: Reading | None, stop: StopToken) -> tuple[Precaptured | None, float, str]:
        """What was read, the seconds waited for it, and why it can't be used or "". Waits for any reading that still goes
        on, also an unwanted one, as two at a time would slow each other and the app down. Raises Stopped."""
        since = self._clock()
        latest = self._latest
        while latest is not None and not latest.done.wait(0.02):
            if stop.stopped:
                stop.check()  # a pause doesn't end the wait: the agent sees to it
        self._latest = None  # it holds what was on the screen
        now = self._clock()
        if reading is None:
            return None, now - since, "none"
        captured, miss = reading.captured, reading.discarded or reading.miss
        if not miss and captured is not None and captured.expired(now):
            miss = "expired"
        return captured, now - since, miss

    def finish(self) -> None:
        self._kept = None
        self._worker.finish()

    def _read(self, reading: Reading, desktop: Any) -> None:
        try:
            if reading is self._latest and not reading.discarded:  # else a newer one waits behind it, or nobody does
                self._look(reading, desktop)
        except (Stopped, Paused):
            log.debug("Reading the window ahead was interrupted")
        except Exception as error:
            log.warning("The window could not be read ahead", exc_info=redacted(error))
        finally:
            reading.done.set()

    def _look(self, reading: Reading, desktop: Any) -> None:
        front_window = getattr(desktop, "front_window", None)
        before = front_window() if front_window else None
        if before is None:  # the Request could not tell either whether it is still the same window
            reading.miss = "unverified"
            return
        seen = desktop.observe()
        # The title is read after what is in the window, so it may already be that of the tab the user went to meanwhile.
        if before != (seen.window_key, seen.window):
            reading.miss = "window_changed"
            return
        reading.captured, reading.miss = Precaptured(seen, self._clock()), ""
        if reading.abandoned:
            reading.captured = None

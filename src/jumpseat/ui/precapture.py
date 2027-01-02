"""Reads the Current window while the user speaks or types, so that the Request doesn't have to wait for it."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any, NamedTuple

from ..agent import ahead
from ..diagnostics import redacted
from ..never import Never
from ..types import DesktopError, Paused, Precaptured, Stopped, StopToken
from .worker import Worker

log = logging.getLogger(__name__)


class Reading:
    """One reading, in two stages: the window, and for a cloud model what else it is told. The worker fills in `captured`
    before it sets `looked`, and may replace it by a fuller one before it sets `done`."""

    def __init__(self, began: float, cloud: bool) -> None:
        self.began, self.cloud = began, cloud
        self.looked, self.done = threading.Event(), threading.Event()
        self.captured: Precaptured | None = None
        self.miss = "incomplete"  # a fixed code for why there is nothing to use, "" when there is


class Collected(NamedTuple):
    """What a Request gets."""

    captured: Precaptured | None
    waited: float  # seconds
    miss: str  # why it can't be used, or ""
    rest: Callable[[], Precaptured] | None = None  # while more is still being read: waits for it. Raises Stopped or Paused


class Precapture:
    """`begin` and `take` are for the UI thread while no Request runs, `collect` for the thread of the Request."""

    def __init__(self, clock: Callable[[], float], never: Callable[[], Never]) -> None:
        """`never`: gives what the user blocked, as it is now."""
        self._clock, self._never = clock, never
        self._worker = Worker("precapture")
        self._kept: Reading | None = None  # for the next Request
        self._latest = threading.Event()  # set once the last one begun has ended, also when nobody wants it any more
        self._latest.set()

    @property
    def thread(self) -> threading.Thread:
        return self._worker.thread

    @property
    def idle(self) -> bool:
        return self._latest.is_set()

    def begin(self, desktop: Any, gesture: float, cloud: bool) -> None:
        """`gesture`: seconds within which another start belongs to the same one, such as the second tap of two.
        `cloud`: a cloud model plans."""
        now = self._clock()
        if self._kept is not None and now - self._kept.began < gesture:
            return
        desktop.stop = StopToken()  # that of the Request before this one may be stopped
        reading = self._kept = Reading(now, cloud)
        self._latest = reading.done
        self._worker.do(lambda: self._read(reading, desktop))

    def take(self) -> Reading | None:
        """What the next Request gets. Later ones don't."""
        reading, self._kept = self._kept, None
        return reading

    def collect(self, reading: Reading | None, stop: StopToken) -> Collected:
        """Waits for the window, but not for the rest. Of an unwanted reading it awaits the end, as two at a time would
        slow each other and the app down. Raises Stopped."""
        since = self._clock()
        wanted = self._latest if reading is None else reading.looked  # the worker ends any earlier one first
        while not wanted.wait(0.02):
            if stop.stopped:
                stop.check()  # a pause doesn't end the wait: the agent sees to it
        now = self._clock()
        if reading is None:
            return Collected(None, now - since, "none")
        going_on = not reading.done.is_set()  # asked first: once it has ended, `captured` stays as it is
        captured, miss = reading.captured, reading.miss
        if captured is None:
            return Collected(None, now - since, miss)
        if captured.expired(now):
            miss = "expired"

        def rest() -> Precaptured:
            while not reading.done.wait(0.02):
                stop.check()
            return reading.captured or captured

        return Collected(captured, now - since, miss, rest if going_on else None)

    def finish(self) -> None:
        self._kept = None
        self._worker.finish()

    def _read(self, reading: Reading, desktop: Any) -> None:
        try:
            if self._wanted(reading):
                self._look(reading, desktop)
                reading.looked.set()
                if reading.captured is not None and reading.cloud and self._wanted(reading):
                    self._read_rest(reading, desktop, reading.captured)
        except (Stopped, Paused):
            log.debug("Reading the window ahead was interrupted")
        except Exception as error:
            log.warning("The window could not be read ahead", exc_info=redacted(error))
        finally:
            reading.looked.set()
            reading.done.set()

    def _wanted(self, reading: Reading) -> bool:
        return reading.done is self._latest  # else a newer one waits behind it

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
        reading.miss = ahead.unfit(seen, self._never())
        if not reading.miss:
            reading.captured = Precaptured(seen, self._clock())

    def _read_rest(self, reading: Reading, desktop: Any, captured: Precaptured) -> None:
        seen = captured.observation
        try:
            full = ahead.with_rest(desktop, captured, self._never())
        except DesktopError as error:  # such as another window in front; the first Decision reads it itself then
            log.debug("Only the window itself was read ahead: %s", type(error).__name__)
            return
        if desktop.front_window() == (seen.window_key, seen.window):  # else it may be of another tab
            reading.captured = full

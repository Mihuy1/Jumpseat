"""Reads the Current window while the user speaks or types, so that the Request doesn't have to wait for it."""
from __future__ import annotations

import logging
import threading
import weakref
from collections.abc import Callable
from typing import Any, NamedTuple

from ..agent import ahead
from ..diagnostics import redacted
from ..never import Never
from ..types import DesktopError, Discarded, Paused, Precaptured, Stopped, StopToken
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
        self.discarded = ""  # a fixed code for what made it worthless since it began. Only the UI thread sets it
        self.abandoned = False  # nobody needs what was read, not even to tell whether a password was involved

    @property
    def unusable(self) -> str:
        """Why no Request may use it, or "". A password goes first, as the trace is concealed for it."""
        if self.miss == "secure" and not self.abandoned:
            return self.miss
        return self.discarded or self.miss

    def give(self, captured: Precaptured) -> None:
        """For the worker."""
        self.captured = captured
        if self.abandoned:  # `abandon` sets them in the other order, so one of the two lets go
            self.captured = None


class Collected(NamedTuple):
    """What a Request gets."""

    captured: Precaptured | None
    waited: float  # seconds
    miss: str  # why it can't be used, or ""
    rest: Callable[[], Precaptured] | None = None  # while more is still being read: waits for it. Raises Stopped, Paused or Discarded


class Precapture:
    """`begin` and `take` are for the UI thread while no Request runs, `discard` and `abandon` for it at any time, and
    `collect` for the thread of the Request."""

    def __init__(self, clock: Callable[[], float], never: Callable[[], Never]) -> None:
        """`never`: gives what the user blocked, as it is now."""
        self._clock, self._never = clock, never
        self._worker = Worker("precapture")
        self._kept: Reading | None = None  # for the next Request
        # The last one begun, also when a Request has it. Weak, as it holds what was on the screen.
        self._latest: weakref.ref[Reading] | None = None
        self._ended = threading.Event()  # set once that one has ended, also when nobody wants it any more
        self._ended.set()

    @property
    def thread(self) -> threading.Thread:
        return self._worker.thread

    @property
    def idle(self) -> bool:
        return self._ended.is_set()

    def begin(self, desktop: Any, gesture: float, cloud: bool) -> None:
        """`gesture`: seconds within which another start belongs to the same one, such as the second tap of two.
        `cloud`: a cloud model plans."""
        now = self._clock()
        if self._kept is not None and not self._kept.discarded and now - self._kept.began < gesture:
            return
        desktop.stop = StopToken()  # that of the Request before this one may be stopped
        reading = self._kept = Reading(now, cloud)
        self._latest, self._ended = weakref.ref(reading), reading.done
        self._worker.do(lambda: self._read(reading, desktop))

    def discard(self, why: str, since: float | None = None) -> None:
        """The window may have changed, so no Request may use what was read, nor what is being read, also if it waits for
        that already. `since`: when that happened; a reading begun later stays."""
        reading = self._latest() if self._latest else None
        if reading is not None and not reading.discarded and (since is None or reading.began <= since):
            reading.discarded = why

    def abandon(self, why: str) -> None:
        """The user gave up the Request the reading was for, so what was on the screen is let go as well."""
        self.discard(why)
        if self._latest and (reading := self._latest()) is not None:
            reading.abandoned = True  # first, see `give`
            reading.captured = None

    def take(self) -> Reading | None:
        """What the next Request gets. Later ones don't."""
        reading, self._kept = self._kept, None
        return reading

    def collect(self, reading: Reading | None, stop: StopToken) -> Collected:
        """Waits for the window, but not for the rest. Of an unwanted reading, also one discarded meanwhile, it awaits
        the end, as two at a time would slow each other and the app down. Raises Stopped."""
        since = self._clock()
        # The worker ends any earlier one first.
        while not (self._ended if reading is None or reading.discarded else reading.looked).wait(0.02):
            if stop.stopped:
                stop.check()  # a pause doesn't end the wait: the agent sees to it
        now = self._clock()
        if reading is None:
            return Collected(None, now - since, "none")
        going_on = not reading.done.is_set()  # asked first: once it has ended, `captured` stays as it is
        captured = reading.captured  # before why not, as `abandon` sets them in the other order
        miss = reading.unusable
        if not miss and captured is not None and captured.expired(now):
            miss = "expired"
        if miss and going_on:
            # Discarded or expired right after Stage 1: wait for Stage 2 so the agent doesn't read concurrently.
            while not reading.done.wait(0.02):
                if stop.stopped:
                    stop.check()
            now = self._clock()
            captured = reading.captured
            miss = reading.unusable or miss
            going_on = False

        def rest() -> Precaptured:
            while not reading.done.wait(0.02):
                stop.check()
            captured = reading.captured
            if (why := reading.unusable) or captured is None:
                raise Discarded(why)
            return captured

        return Collected(captured, now - since, miss, rest if going_on and not miss else None)

    def finish(self) -> None:
        self._kept = None
        self._worker.finish()

    def _read(self, reading: Reading, desktop: Any) -> None:
        try:
            if self._wanted(reading):
                self._look(reading, desktop)
                reading.looked.set()
                captured = reading.captured  # once, as `abandon` may take it away at any time
                if captured is not None and reading.cloud and self._wanted(reading):
                    self._read_rest(reading, desktop, captured)
        except (Stopped, Paused):
            log.debug("Reading the window ahead was interrupted")
        except Exception as error:
            log.warning("The window could not be read ahead", exc_info=redacted(error))
        finally:
            reading.looked.set()
            reading.done.set()

    def _wanted(self, reading: Reading) -> bool:
        return reading.done is self._ended and not reading.discarded  # else a newer one waits behind it, or nobody does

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
            reading.give(Precaptured(seen, self._clock()))

    def _read_rest(self, reading: Reading, desktop: Any, captured: Precaptured) -> None:
        seen = captured.observation
        try:
            full = ahead.with_rest(desktop, captured, self._never())
        except DesktopError as error:  # such as another window in front; the first Decision reads it itself then
            log.debug("Only the window itself was read ahead: %s", type(error).__name__)
            return
        # Else it may be of another tab, or of what the window was before a click.
        if desktop.front_window() == (seen.window_key, seen.window) and not reading.discarded:
            reading.give(full)

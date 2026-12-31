"""A cancellable Speech model download that Settings, Onboarding and the controller can share."""
from __future__ import annotations

import logging
from collections.abc import Callable
from threading import Condition, Event

from ..diagnostics import disk_full, redacted
from .audio import VoiceError

log = logging.getLogger(__name__)
NO_SPACE = "There is not enough disk space for the Speech model. Free some space and try again."


class SpeechDownload:
    def __init__(self, model: str) -> None:
        self.model = model
        self.cancel = Event()
        self._changed = Condition()
        self._progress = (0, 0)
        self._result: str | None = None  # None until done, empty on success

    @property
    def finished(self) -> bool:
        return self._result is not None

    @property
    def failed(self) -> bool:
        return self.cancel.is_set() or bool(self._result)

    def run(
        self, download: Callable[[str, Callable[[int, int], None], Event], None],
        on_progress: Callable[[int, int], None],
    ) -> str:
        def report(done: int, total: int) -> None:
            with self._changed:
                self._progress = (done, total)
                self._changed.notify_all()
            on_progress(done, total)

        message = ""
        try:
            download(self.model, report, self.cancel)
        except VoiceError as error:
            message = str(error)
        except Exception as error:  # unexpected failures still release the controls
            log.warning("Downloading the Speech model failed: %s", type(error).__name__,
                        exc_info=redacted(error))
            message = NO_SPACE if disk_full(error) else (
                f"Could not download the Speech model ({type(error).__name__}). Try again.")

        with self._changed:
            self._result = message
            self._changed.notify_all()
        return message

    def wait(self, on_progress: Callable[[int, int], None]) -> bool:
        """Follow this transfer on a worker thread. Return false if it was cancelled."""
        previous = None
        while True:
            with self._changed:
                self._changed.wait_for(
                    lambda previous=previous: self._result is not None or self._progress != previous
                )
                progress, result = self._progress, self._result
            if result is not None:
                if self.cancel.is_set():
                    return False
                if result:
                    raise VoiceError(result)
                return True
            on_progress(*progress)
            previous = progress

"""Records the microphone while the talk key is held."""
from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from typing import Any

import numpy as np

from .audio import RATE, VoiceError, empty, resample
from .vad import SpeechTrimmer

MAX_SECONDS = 60.0


class MicError(VoiceError):
    """The microphone can't be used. The message says why and what to do."""


def permission() -> str:
    """granted, denied or unknown (macOS hasn't asked yet). Never shows a dialog."""
    if sys.platform != "darwin":
        return "granted"
    import AVFoundation as av

    status = av.AVCaptureDevice.authorizationStatusForMediaType_(av.AVMediaTypeAudio)
    return {0: "unknown", 3: "granted"}.get(status, "denied")


def request_permission() -> None:
    """Makes macOS show its dialog. Only called when the user presses the talk key."""
    import AVFoundation as av

    av.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
        av.AVMediaTypeAudio, lambda granted: None
    )


def _check_permission() -> None:
    state = permission()
    if state == "unknown":
        request_permission()
        raise MicError("macOS is asking about the microphone. Choose Allow, then try again.")
    if state == "denied":
        raise MicError(
            "The microphone is blocked. Turn it on in System Settings > Privacy & Security > "
            "Microphone, then restart OpenSkydive."
        )


class Recorder:
    """`start` and `stop` may be called from any one thread at a time. `on_level` (0 to 1) and
    `on_full` are called on the audio thread and must return quickly."""

    def __init__(
        self,
        trimmer: SpeechTrimmer | None = None,
        *,
        on_level: Callable[[float], None] = lambda level: None,
        on_full: Callable[[], None] = lambda: None,
        max_seconds: float = MAX_SECONDS,
        audio: Any = None,
        check_permission: Callable[[], None] = _check_permission,
    ) -> None:
        self._trimmer = trimmer or SpeechTrimmer()
        self._on_level, self._on_full = on_level, on_full
        self._max_seconds = max_seconds
        self._audio, self._check_permission = audio, check_permission
        self._lock = threading.Lock()
        self._stream: Any = None
        self._blocks: list[np.ndarray] = []
        self._frames = 0
        self._rate = RATE

    def start(self) -> None:
        self.cancel()
        self._check_permission()
        if self._audio is None:
            try:
                import sounddevice
            except OSError as error:
                raise MicError(f"The audio system could not be opened ({error}).") from error
            self._audio = sounddevice
        self._blocks, self._frames = [], 0
        try:
            self._stream = self._open(RATE)
        except self._audio.PortAudioError:
            # Some devices refuse 16 kHz: record at their own rate and convert afterwards.
            try:
                own = int(self._audio.query_devices(kind="input")["default_samplerate"])
                self._stream = self._open(own)
            except (self._audio.PortAudioError, ValueError) as error:
                raise MicError(
                    "No working microphone was found. Connect one, or choose one in "
                    "System Settings > Sound > Input."
                ) from error

    def _open(self, rate: int) -> Any:
        self._rate = rate
        stream = self._audio.InputStream(
            samplerate=rate, channels=1, dtype="float32", callback=self._receive
        )
        try:
            stream.start()
        except self._audio.PortAudioError:
            stream.close()
            raise
        return stream

    def _receive(self, block: np.ndarray, frames: int, time: Any, status: Any) -> None:
        limit = int(self._max_seconds * self._rate)
        with self._lock:
            if self._frames >= limit:
                return
            self._blocks.append(block[:, 0].copy())
            self._frames += frames
            full = self._frames >= limit
        # Speech sits around 0.01 to 0.1 RMS; the root spreads that over the meter.
        self._on_level(min(1.0, float(np.sqrt(np.square(block).mean())) ** 0.5 * 2.2))
        if full:
            self._on_full()

    def _close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            for step in (stream.stop, stream.close):
                try:
                    step()
                except self._audio.PortAudioError:
                    pass  # unplugged mid-recording: what was recorded is still good

    def cancel(self) -> None:
        """Stop and throw away what was recorded."""
        self._close()
        self._blocks = []

    def stop(self) -> np.ndarray:
        """What was said, with silence cut. Empty when nobody spoke."""
        self._close()
        with self._lock:
            blocks, self._blocks = self._blocks, []
        if not blocks:
            return empty()
        pcm = resample(np.concatenate(blocks), self._rate)[: int(self._max_seconds * RATE)]
        return self._trimmer.trim(pcm)

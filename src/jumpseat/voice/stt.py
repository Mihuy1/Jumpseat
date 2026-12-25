"""Speech to text with Parakeet Unified, on this machine."""
from __future__ import annotations

import threading

import numpy as np

from . import native
from .audio import RATE, VoiceError

MIN_SAMPLES = RATE // 10
CHUNK = 60 * RATE  # memory grows with clip length, so long files go through in pieces


class Transcriber:
    def __init__(self) -> None:
        self._session = None
        self._lock = threading.Lock()

    def load(self) -> None:
        """Slow the first time. Runs once on silence so the first command isn't slowed by it."""
        with self._lock:
            if self._session is None:
                session = native.load(native.SPEECH).session()
                session.run(np.zeros(RATE, np.float32))
                self._session = session

    def transcribe(self, pcm: np.ndarray) -> str:
        """float32 mono 16 kHz in, text out. "" when there is nothing to hear."""
        pcm = np.asarray(pcm, np.float32).reshape(-1)
        if len(pcm) < MIN_SAMPLES or not np.abs(pcm).max() > 1e-4:
            return ""
        self.load()
        tc = native.library()
        with self._lock:
            try:
                texts = [self._session.run(part).text.strip() for part in split(pcm)]
            except tc.TranscribeError as error:
                raise VoiceError(f"That could not be transcribed ({error}).") from error
        return " ".join(t for t in texts if t)


def split(pcm: np.ndarray, size: int = CHUNK) -> list[np.ndarray]:
    """Pieces of at most `size`, each cut at the quietest moment in its last quarter."""
    parts, window = [], RATE // 10
    while len(pcm) > size:
        tail = pcm[size * 3 // 4 : size]
        frames = tail[: len(tail) // window * window].reshape(-1, window)
        cut = size * 3 // 4 + int(np.square(frames).mean(axis=1).argmin()) * window + window // 2
        parts.append(pcm[:cut])
        pcm = pcm[cut:]
    return [*parts, pcm] if len(pcm) >= MIN_SAMPLES or not parts else parts




def as_command(text: str) -> str:
    """Speech models end everything with a full stop, which must not end up in a typed field."""
    text = text.strip()
    return text[:-1] if text.endswith(".") and not text.endswith("..") else text

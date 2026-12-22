"""Finds where someone is speaking, to cut silence before the speech model sees it."""
from __future__ import annotations

import threading

import numpy as np

from . import native
from .audio import RATE, empty

PAD = RATE // 5  # kept around speech, so soft first and last consonants survive
MIN_SPEECH_MS = 120  # "yes" and "stop" are short


class SpeechTrimmer:
    def __init__(self) -> None:
        self._model = None
        self._lock = threading.Lock()

    def load(self) -> None:
        with self._lock:
            if self._model is None:
                self._model = native.load(native.VAD, backend="cpu")

    def segments(self, pcm: np.ndarray) -> list[tuple[int, int]]:
        if len(pcm) < 512:
            return []
        self.load()
        with self._model.vad_session() as vad:
            found = vad.run(pcm, min_speech_ms=MIN_SPEECH_MS).segments
        return [(s.start_sample, s.end_sample) for s in found]

    def trim(self, pcm: np.ndarray) -> np.ndarray:
        """First to last speech, pauses in between kept. Empty when nobody spoke."""
        found = self.segments(pcm)
        if not found:
            return empty()
        return pcm[max(0, found[0][0] - PAD) : found[-1][1] + PAD]

"""Selects the Speech model and runs local inference."""
from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import ExitStack
from typing import TYPE_CHECKING, Any

import numpy as np

from ..settings import Speech
from . import native
from .audio import MIN_SAMPLES, RATE, VoiceError
from .catalog import DEFAULT_SPEECH_MODEL, local_speech_model
from .languages import infer_languages

if TYPE_CHECKING:
    from .gemini import GeminiSpeechModel

CHUNK = 60 * RATE  # memory grows with clip length, so long files go through in pieces


def open_speech_model(
    speech: Speech, *, inferred_languages: tuple[str, ...] | None = None,
) -> LocalSpeechModel | GeminiSpeechModel:
    if speech.use == "cloud":
        from .gemini import GeminiSpeechModel

        return GeminiSpeechModel(speech, inferred_languages=inferred_languages)
    return LocalSpeechModel(speech, inferred_languages=inferred_languages)


class LocalSpeechModel:
    def __init__(
        self, speech: Speech | None = None, *,
        inferred_languages: tuple[str, ...] | None = None,
        loader: Callable[[tuple[str, str]], Any] | None = None,
    ) -> None:
        speech = speech or Speech()
        if speech.use != "local":
            raise VoiceError('A local Speech model requires [speech] use = "local".')
        self.spec = local_speech_model(speech.model)
        languages = speech.languages
        if languages is None:
            languages = infer_languages() if inferred_languages is None else inferred_languages
        self._hint = self.spec.language_hint(languages)
        self._loader = loader or native.load
        self._session: Any = None
        self._resources = ExitStack()
        self._lock = threading.Lock()

    def load(self) -> None:
        """Load the selected Speech model and prepare its session."""
        with self._lock:
            self._load()

    def _load(self) -> None:
        if self._session is not None:
            return
        with ExitStack() as pending:
            model = self._loader(self.spec.files)
            pending.callback(native.release, model)
            session = model.session()
            pending.callback(session.close)
            # Keep the original warm-up for Parakeet Unified. Some other models can
            # generate long transcripts on silence, so their first decode uses real audio.
            if self.spec.id == DEFAULT_SPEECH_MODEL:
                session.run(np.zeros(RATE, np.float32), language=self._hint)
            self._resources = pending.pop_all()
            self._session = session

    def close(self) -> None:
        """Release native memory after any transcription in progress."""
        with self._lock:
            self._session = None
            self._resources.close()

    def transcribe(self, pcm: np.ndarray) -> str:
        """float32 mono 16 kHz in, text out. "" when there is nothing to hear."""
        pcm = np.asarray(pcm, np.float32).reshape(-1)
        if len(pcm) < MIN_SAMPLES or not np.abs(pcm).max() > 1e-4:
            return ""
        with self._lock:
            self._load()
            try:
                texts = [
                    self._session.run(part, language=self._hint).text.strip() for part in split(pcm)
                ]
            except Exception as error:
                if not native.is_runtime_error(error):
                    raise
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

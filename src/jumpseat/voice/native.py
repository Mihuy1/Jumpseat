"""Loads transcribe-cpp and its model files without the noise it prints."""
from __future__ import annotations

import atexit
import contextlib
import os
import sys
import threading
from pathlib import Path
from typing import Any

from .audio import VoiceError

SPEECH = ("handy-computer/parakeet-unified-en-0.6b-gguf", "parakeet-unified-en-0.6b-Q8_0.gguf")
VAD = ("handy-computer/silero-vad-v6.2-gguf", "silero-vad-v6.2-F32.gguf")

_import_lock = threading.Lock()


@contextlib.contextmanager
def _stderr_muted():
    """Mutes file descriptor 2, which C code writes to directly, bypassing sys.stderr."""
    sys.stderr.flush()
    saved, null = os.dup(2), os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(null, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(null)


def library() -> Any:
    """The transcribe_cpp module. ggml logs while it is being imported, before a log callback
    can be installed, so only that moment needs muting."""
    with _import_lock:
        if "transcribe_cpp" not in sys.modules:
            with _stderr_muted():
                import transcribe_cpp
            transcribe_cpp.set_log_callback(None)
        return sys.modules["transcribe_cpp"]


def cached(model: tuple[str, str]) -> Path | None:
    from huggingface_hub import try_to_load_from_cache

    path = try_to_load_from_cache(*model)
    return Path(path) if isinstance(path, str) else None


def fetch(model: tuple[str, str]) -> Path:
    """The file on disk, downloaded the first time."""
    if path := cached(model):
        return path
    from huggingface_hub import hf_hub_download

    try:
        return Path(hf_hub_download(*model))
    except Exception as error:
        raise VoiceError(
            f"The speech model could not be downloaded ({type(error).__name__}). "
            "It is needed once; check the internet connection and start again."
        ) from error


def load(model: tuple[str, str], **options: Any) -> Any:
    path, tc = fetch(model), library()
    try:
        model = tc.Model(path, **options)
        # Metal aborts the process at exit if a model still holds memory by then.
        atexit.register(model.close)
        return model
    except tc.OutOfMemory as error:
        raise VoiceError("There is not enough free memory for the speech model. "
                         "Close some apps and start again.") from error
    except tc.TranscribeError as error:
        raise VoiceError(f"The speech model file could not be opened ({error}). "
                         f"Delete {path} and start again to download it afresh.") from error

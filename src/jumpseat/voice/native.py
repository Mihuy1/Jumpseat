"""Loads transcribe-cpp and its model files without the noise it prints."""
from __future__ import annotations

import atexit
import contextlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .audio import VoiceError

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


def is_runtime_error(error: Exception) -> bool:
    module = sys.modules.get("transcribe_cpp")
    return module is not None and isinstance(error, module.TranscribeError)


def cached(model: tuple[str, str]) -> Path | None:
    from huggingface_hub import try_to_load_from_cache

    path = try_to_load_from_cache(*model)
    return Path(path) if isinstance(path, str) and Path(path).is_file() else None


def fetch(model: tuple[str, str]) -> Path:
    """The file on disk, downloaded the first time."""
    if path := cached(model):
        return path
    from huggingface_hub import hf_hub_download

    token = os.environ.get("HF_TOKEN", "").strip() or False
    for attempt in range(3):
        try:
            return Path(hf_hub_download(*model, token=token))
        except Exception as error:
            status, transient = _download_failure(error)
            if transient and attempt < 2:
                time.sleep(0.5 * 2**attempt)
                continue
            if status == 429:
                raise VoiceError(
                    "Hugging Face rate-limited the Speech model download (429). "
                    "Try again later or set HF_TOKEN and restart Jumpseat."
                ) from error
            reason = f"HTTP {status}" if status is not None else type(error).__name__
            raise VoiceError(
                f"The Speech model could not be downloaded ({reason}). "
                "Check the internet connection and try again."
            ) from error


def _download_failure(error: Exception) -> tuple[int | None, bool]:
    # The Hub can wrap network errors in LocalEntryNotFoundError when its cache is empty.
    # Its transport changed across supported versions (requests, httpx, or httpx2).
    transport_errors = (ConnectionError, TimeoutError)
    for name in ("httpx", "httpx2"):
        if module := sys.modules.get(name):
            transport_errors += (module.TransportError,)
    if requests := sys.modules.get("requests"):
        transport_errors += (requests.exceptions.ConnectionError, requests.exceptions.Timeout)
    transient = False
    current: BaseException | None = error
    while current is not None:
        status = getattr(getattr(current, "response", None), "status_code", None)
        if status is not None:
            return status, status in (408, 429, 500, 502, 503, 504)
        transient |= isinstance(current, transport_errors)
        current = current.__cause__
    return None, transient


def load(model: tuple[str, str], **options: Any) -> Any:
    path, tc = fetch(model), library()
    try:
        loaded = tc.Model(path, **options)
        # Metal aborts the process at exit if a model still holds memory by then.
        atexit.register(loaded.close)
        return loaded
    except tc.OutOfMemory as error:
        raise VoiceError("There is not enough free memory for the Speech model. "
                         "Close some apps and start again.") from error
    except tc.TranscribeError as error:
        raise VoiceError(f"The Speech model file could not be opened ({error}). "
                         f"Delete {path} and start again to download it afresh.") from error


def release(model: Any) -> None:
    model.close()
    atexit.unregister(model.close)

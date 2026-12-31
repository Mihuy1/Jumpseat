"""Loads transcribe-cpp and its model files without the noise it prints."""
from __future__ import annotations

import atexit
import contextlib
import logging
import multiprocessing
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from ..diagnostics import disk_full, redact_hub_logs, redacted
from .audio import VoiceError
from .download import NO_SPACE

log = logging.getLogger(__name__)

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


def fetch(
    model: tuple[str, str], *, on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """The file on disk, downloaded the first time."""
    if path := cached(model):
        return path
    from huggingface_hub import hf_hub_download

    redact_hub_logs()
    token = os.environ.get("HF_TOKEN", "").strip() or False
    options: dict[str, Any] = {"token": token}
    if on_progress is not None:
        on_progress(0, 0)
        options["tqdm_class"] = _progress_bar(on_progress)
    for attempt in range(3):
        try:
            return Path(hf_hub_download(*model, **options))
        except Exception as error:
            full = disk_full(error)
            status, transient = _download_failure(error)
            if transient and not full and attempt < 2:
                time.sleep(0.5 * 2**attempt)
                continue
            reason = f"HTTP {status}" if status is not None else type(error).__name__
            log.warning("Downloading the Speech model failed: %s", reason,
                        exc_info=redacted(error))
            # The error can name a signed download address, so it goes no further.
            if full:
                raise VoiceError(NO_SPACE) from None
            if status == 429:
                raise VoiceError(
                    "Hugging Face rate-limited the Speech model download (429). "
                    "Try again later or set HF_TOKEN and restart Jumpseat."
                ) from None
            raise VoiceError(
                f"The Speech model could not be downloaded ({reason}). "
                "Check the internet connection and try again."
            ) from None


def _progress_bar(report: Callable[[int, int], None]) -> type:
    """Estimate file progress from the Hub’s transfer and reconstruction counters."""
    class Progress:
        def __init__(self, *args, total=None, initial=0, **kwargs):
            self.total = total or 0
            self.n = initial or 0
            self.transferred = self.n
            self.reported = self.n
            report(self.n, self.total)

        def _report(self) -> None:
            # Xet receives bytes continuously but reconstructs in large batches. HTTP
            # counts the same bytes twice. Never add the streams or let compressed
            # transfer estimates alone show 100% before reconstruction finishes.
            estimate = self.transferred
            if self.total:
                estimate = min(estimate, self.total * 99 // 100)
            done = max(self.n, estimate)
            if done != self.reported:
                self.reported = done
                report(done, self.total)

        def update(self, n: int = 1) -> None:
            self.n += n
            self._report()

        def update_transfer(self, n: int) -> None:
            self.transferred += n
            self._report()

        def set_postfix_str(self, *args, **kwargs) -> None:
            pass

        set_transfer_postfix_str = set_postfix_str

        def close(self) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            self.close()

    return Progress


def download(
    model: tuple[str, str], on_progress: Callable[[int, int], None], cancel: threading.Event,
) -> None:
    """Run a cancellable download without interrupting other Hugging Face transfers."""
    if cancel.is_set():
        raise VoiceError("Download cancelled.")
    if cached(model):
        return
    # Xet ignores exceptions from progress callbacks and can only interrupt its process-wide
    # session. Isolate each cancellable transfer so the Hub can clean up on SIGINT.
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=_download_worker, args=(model, send), daemon=True)
    with receive, send:
        process.start()
        send.close()
        try:
            while not cancel.is_set():
                if not receive.poll(0.05):
                    continue
                result = receive.recv()
                if isinstance(result, tuple):
                    on_progress(*result)
                elif result is None:
                    return
                else:
                    raise VoiceError(result)
            if sys.platform != "win32":
                with contextlib.suppress(ProcessLookupError):
                    os.kill(process.pid, signal.SIGINT)
            raise VoiceError("Download cancelled.")
        except EOFError:
            raise VoiceError("The Speech model download ended unexpectedly. Try again.") from None
        finally:
            process.join(1)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()


def _download_worker(model: tuple[str, str], send: Connection) -> None:
    def report(done: int, total: int) -> None:
        if done or total:  # Settings says "Preparing download…" until there is something to show
            send.send((done, total))

    # A parent started in the background can pass on an ignored SIGINT, which is how `download` cancels.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    with send:
        try:
            from huggingface_hub import constants

            # HTTP emits one update per chunk (10 MiB by default). This setting
            # is local to the spawned worker and leaves Xet parallelism intact.
            constants.DOWNLOAD_CHUNK_SIZE = min(constants.DOWNLOAD_CHUNK_SIZE, 1024 * 1024)
            fetch(model, on_progress=report)
        except KeyboardInterrupt:
            return
        except VoiceError as error:
            send.send(str(error))
        except Exception as error:  # its traceback on stderr could show a signed address
            log.warning("Downloading the Speech model failed: %s", type(error).__name__,
                        exc_info=redacted(error))
            send.send(NO_SPACE if disk_full(error) else
                      f"Could not download the Speech model ({type(error).__name__}). Try again.")
        else:
            send.send(None)


def remove_cached(model: tuple[str, str]) -> None:
    """Evict the exact catalog file, keeping other files and any referenced blobs."""
    from huggingface_hub import scan_cache_dir

    if cached(model) is None:
        return
    repo_id, filename = model
    cache = scan_cache_dir()
    files = [
        file
        for repo in cache.repos if repo.repo_type == "model" and repo.repo_id == repo_id
        for revision in repo.revisions
        for file in revision.files if file.file_path == revision.snapshot_path / filename
    ]
    cache.delete_files(*files).execute()
    if cached(model) is not None:
        raise VoiceError("Could not remove the cached Speech model.")


def _download_failure(error: Exception) -> tuple[int | None, bool]:
    # The Hub can wrap network errors in LocalEntryNotFoundError when its cache is empty.
    # It uses httpx2 now. Earlier versions used requests or httpx.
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

"""Owns one llama-server process on a free loopback port, with a random API key.

A server that is already running is used only when asked for, by `url` or JUMPSEAT_SERVER_URL.
It gets screenshots, so it has to be one you trust.

Settings (constructor arguments win over the environment):

    JUMPSEAT_MODEL         "4b" (default) or "9b"
    JUMPSEAT_MODEL_REPO    any other Hugging Face GGUF repository, with
    JUMPSEAT_MODEL_FILE    its model file and
    JUMPSEAT_MMPROJ_FILE   its vision file
    JUMPSEAT_PORT          first port to try (default: any free one)
    JUMPSEAT_SERVER_URL    use this running server instead of starting one, with
    JUMPSEAT_API_KEY       its key, if it wants one
    JUMPSEAT_LLAMA_SERVER  path of a llama-server to use instead of the pinned build
"""

from __future__ import annotations

import atexit
import hashlib
import logging
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import download_process
from ..diagnostics import disk_full, redact_hub_logs, redacted
from .client import KEYS, ModelError, local_client

log = logging.getLogger(__name__)

BUILD = "b13584"
RELEASES = f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/"
MIN_CONTEXT = 8192

# (file, sha256). The Windows CUDA build needs its runtime libraries next to it.
ASSETS = {
    ("darwin", "arm64"): [
        (
            f"llama-{BUILD}-bin-macos-arm64.tar.gz",
            "2318a254774bdb4b77aa3aca1f2f0382175371b8fed78a5f2dee7ca9e158ada8",
        ),
    ],
    ("win32", "amd64"): [
        (
            f"llama-{BUILD}-bin-win-cuda-12.4-x64.zip",
            "922db537f07f4b24088c2476643cc88988b12f27df6b7c2315a02a9d6e0685ea",
        ),
        (
            "cudart-llama-bin-win-cuda-12.4-x64.zip",
            "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
        ),
    ],
}


@dataclass(frozen=True, slots=True)
class ModelFiles:
    repo: str
    model: str
    mmproj: str


class DownloadCancelled(ModelError):
    """The user cancelled a local model download."""


@dataclass(frozen=True, slots=True)
class DownloadProgress:
    file: str
    index: int
    count: int
    done_bytes: int
    total_bytes: int

    @property
    def fraction(self) -> float | None:
        if self.total_bytes <= 0:
            return None
        return min(1.0, max(0.0, self.done_bytes / self.total_bytes))


PRESETS = {
    size: ModelFiles(
        f"mradermacher/Holo-3.1-{size.upper()}-GGUF",
        f"Holo-3.1-{size.upper()}.Q4_K_M.gguf",
        f"Holo-3.1-{size.upper()}.mmproj-f16.gguf",
    )
    for size in ("4b", "9b")
}


def model_files(name: str | None = None) -> ModelFiles:
    env = os.environ
    if name is None and (repo := env.get("JUMPSEAT_MODEL_REPO")):
        try:
            return ModelFiles(repo, env["JUMPSEAT_MODEL_FILE"], env["JUMPSEAT_MMPROJ_FILE"])
        except KeyError as e:
            raise ModelError(f"JUMPSEAT_MODEL_REPO is set, so {e.args[0]} is needed too.") from e
    name = (name or env.get("JUMPSEAT_MODEL", "4b")).lower()
    if name not in PRESETS:
        raise ModelError(f"Unknown model {name!r}. Choose one of: {', '.join(PRESETS)}.")
    return PRESETS[name]


def configured_model_files(config_model: str | None = None) -> ModelFiles:
    """Resolves model files with JUMPSEAT_MODEL* env overrides beating config.toml [local]."""
    env = os.environ
    if env.get("JUMPSEAT_MODEL_REPO") or env.get("JUMPSEAT_MODEL"):
        return model_files()
    return model_files(config_model)


def download_model_files(
    files: ModelFiles,
    *,
    on_progress: Callable[[DownloadProgress], None] | None = None,
    cancel: threading.Event | None = None,
) -> tuple[str, str]:
    """Downloads missing model and vision files, with byte progress. With `cancel`, each transfer
    runs in a process of its own, which setting it stops."""
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    def check_cancelled() -> None:
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Download cancelled.")

    names = (files.model, files.mmproj)
    count = len(names)
    paths: list[str] = []
    for index, name in enumerate(names, start=1):
        check_cancelled()
        try:
            cached = hf_hub_download(files.repo, name, local_files_only=True)
        except LocalEntryNotFoundError:
            pass
        else:
            if on_progress is not None:
                try:
                    size = Path(cached).stat().st_size
                except OSError:
                    size = 0
                on_progress(DownloadProgress(name, index, count, size, size))
            paths.append(cached)
            continue

        def report(progress: tuple[int, int], name: str = name, index: int = index) -> None:
            if on_progress is not None:
                on_progress(DownloadProgress(name, index, count, *progress))

        if cancel is None:
            path, problem = _download_worker(report, files.repo, name)
        else:
            try:
                path, problem = download_process.run(
                    _download_worker, files.repo, name, cancel=cancel, on_progress=report
                )
            except download_process.Cancelled:
                raise DownloadCancelled("Download cancelled.") from None
            except download_process.Ended:
                raise ModelError(f"The download of {name} ended unexpectedly. Try again.") from None
        if problem:
            check_cancelled()
            raise ModelError(problem) from None
        paths.append(path)
    check_cancelled()
    return paths[0], paths[1]


def _download_worker(
    report: Callable[[tuple[int, int]], None], repo: str, name: str
) -> tuple[str, str]:
    """The path of the downloaded file and "", or "" and what went wrong."""
    from huggingface_hub import hf_hub_download

    redact_hub_logs()

    class _ProgressBar:
        def __init__(self, *args, total: int | None = None, initial: int = 0, **kwargs):
            self.total = int(total) if isinstance(total, int) and total > 0 else 0
            self._done = max(0, int(initial or 0))
            self._emit()

        def _emit(self) -> None:
            report((self._done, self.total))

        def update(self, n: int = 1) -> None:
            self._done = max(0, self._done + int(n or 0))
            self._emit()

        # Xet tracks both compressed transfer and reconstructed file bytes.
        # Only the latter should advance the file progress indicator.
        def update_transfer(self, n: int) -> None:
            pass

        def set_postfix_str(self, *args, **kwargs) -> None:
            pass

        set_transfer_postfix_str = set_postfix_str

        def close(self) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()
            return False

    try:
        return hf_hub_download(repo, name, tqdm_class=_ProgressBar), ""
    except Exception as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        reason = f"HTTP {status}" if status is not None else type(error).__name__
        log.warning("Downloading %s failed: %s", name, reason, exc_info=redacted(error))
        # Transport errors can contain signed download URLs.
        if disk_full(error):
            return "", _no_space(name)
        return "", f"Could not download {name} from huggingface.co ({reason}). Try again."


def _no_space(what: str) -> str:
    return f"There is not enough disk space to download {what}. Free some space and try again."


def cache_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library/Caches"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "jumpseat"


class ModelServer:
    def __init__(
        self,
        model: str | None = None,
        port: int | None = None,
        start_timeout: float = 120,
        url: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self.files = model_files(model)
        self.port = port or int(os.environ.get("JUMPSEAT_PORT") or 0)  # 0: any free one
        self.external_url = (url or os.environ.get("JUMPSEAT_SERVER_URL", "")).rstrip("/")
        external_key = api_key or os.environ.get("JUMPSEAT_API_KEY", "")
        self.api_key = external_key if self.external_url else ""  # our own gets one at launch
        self.start_timeout = start_timeout
        self.log_path = cache_dir() / "llama-server.log"
        self._process: subprocess.Popen | None = None
        self._url = ""
        self._stopped = threading.Event()
        self._starting = threading.Lock()  # one start() at a time
        self._owning = threading.RLock()  # guards _process and _url; reentrant for atexit

    def start(self) -> str:
        """Base URL of a server running the wanted model. Downloads what is missing.

        Model(url) finds the key by itself; it is also in `api_key`."""
        with self._starting:
            self._check_stopped()
            if self._url and self._serves_model(self._url, self.api_key):
                return self._url
            self._discard()
            if self.external_url:
                if not self._serves_model(self.external_url, self.api_key):
                    raise ModelError(
                        f"{self.external_url} does not serve {self.files.model} with image "
                        "support and enough context."
                    )
                return self._ready(self.external_url)
            binary = find_binary()
            model, mmproj = self._download_model()
            try:
                port = free_port(self.port)
                self._launch(binary, model, mmproj, port)
                return self._wait_until_ready(f"http://127.0.0.1:{port}")
            except BaseException:
                self._discard()
                raise

    def stop(self) -> None:
        """Final, from any thread and at any time: a start() that is under way gives up, and a
        later one refuses. Only a server this object started is stopped."""
        self._stopped.set()
        self._discard()

    def _check_stopped(self) -> None:
        if self._stopped.is_set():
            raise ModelError("The model server was stopped.")

    def _ready(self, url: str) -> str:
        with self._owning:
            self._check_stopped()
            self._url = url
            if self.api_key:
                KEYS[url] = self.api_key
        return url

    def _discard(self) -> None:
        """Ends the process, if there is one, and returns only when it is gone."""
        with self._owning:
            if self.api_key and KEYS.get(self._url) == self.api_key:
                del KEYS[self._url]
            process, self._process, self._url = self._process, None, ""
            if process is None:
                return
            atexit.unregister(self.stop)
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

    def _serves_model(self, url: str, api_key: str = "") -> bool:
        try:
            with local_client(api_key, timeout=2) as http:
                if http.get(f"{url}/health").status_code != 200:
                    return False
                props = http.get(f"{url}/props").json()
            path = props["model_path"]
            context = props["default_generation_settings"]["n_ctx"]
            vision = props["modalities"]["vision"]
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError):
            return False
        return (
            isinstance(path, str)
            and path.replace("\\", "/").endswith("/" + self.files.model)
            and vision is True
            and type(context) is int
            and context >= MIN_CONTEXT
        )

    def _download_model(self) -> tuple[str, str]:
        return download_model_files(self.files, cancel=self._stopped)

    def _launch(self, binary: Path, model: str, mmproj: str, port: int) -> None:
        command = [
            str(binary),
            "-m",
            model,
            "--mmproj",
            mmproj,
            "-ngl",
            "999",
            "-c",
            "16384",
            "-np",
            "1",
            "-ub",
            "2048",
            "--jinja",
            "--image-min-tokens",
            "1024",
            "--image-max-tokens",
            "2048",
            "--cache-ram",
            "512",
            "--ctx-checkpoints",
            "4",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--cors-origins",
            "localhost",  # web pages must not be able to use the model
        ]
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        with self._owning, open(self.log_path, "wb") as log:
            self._check_stopped()  # under the lock, so stop() can't slip in before the launch
            # In the environment, because arguments show in the process list. Settings meant for
            # some other llama-server must not reach this one.
            self.api_key = secrets.token_urlsafe(32)
            env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_ARG_")}
            env["LLAMA_API_KEY"] = self.api_key
            try:
                self._process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=flags,
                    env=env,
                )
            except OSError as e:
                raise ModelError(f"Could not start {binary}: {e}") from e
            atexit.register(self.stop)

    def _wait_until_ready(self, url: str) -> str:
        with self._owning:
            process = self._process  # stop() may clear the attribute at any moment
        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline:
            self._check_stopped()
            if process.poll() is not None:
                self._check_stopped()
                raise ModelError(
                    f"llama-server exited with code {process.returncode} while loading "
                    f"{self.files.model}.\n{self._log_tail()}"
                )
            # Still running after the answer: something else on the port would have made it exit.
            if self._serves_model(url, self.api_key) and process.poll() is None:
                return self._ready(url)
            self._stopped.wait(0.2)
        raise ModelError(
            f"llama-server did not become ready in {self.start_timeout:.0f} s.\n{self._log_tail()}"
        )

    def _log_tail(self) -> str:
        lines = self.log_path.read_text(errors="replace").splitlines()[-8:]
        return "\n".join(lines) + f"\nFull log: {self.log_path}"


def free_port(first: int = 0) -> int:
    """A free loopback port: the first of 20 from `first`, or any when `first` is 0."""
    for port in range(first, first + 20) if first else [0]:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise ModelError(f"No free port between {first} and {first + 19}. Set JUMPSEAT_PORT.")


def find_binary() -> Path:
    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    if custom := os.environ.get("JUMPSEAT_LLAMA_SERVER"):
        if not Path(custom).is_file():
            raise ModelError(f"JUMPSEAT_LLAMA_SERVER points to {custom}, which does not exist.")
        return Path(custom)
    vendored = Path(__file__).parents[3] / "vendor/llama.cpp" / name
    if vendored.is_file():
        return vendored
    if on_path := shutil.which("llama-server"):
        return Path(on_path)
    return download_binary(name)


def download_binary(name: str) -> Path:
    target = cache_dir() / f"llama.cpp-{BUILD}"
    if found := next(target.rglob(name), None):
        return found
    system = (sys.platform, platform.machine().lower())
    if system not in ASSETS:
        raise ModelError(
            f"There is no pinned llama.cpp build for {system[0]} {system[1]}. "
            f"Install llama.cpp {BUILD} and put llama-server on PATH."
        )
    try:
        _unpack(name, system, target)
    except OSError as error:
        if not disk_full(error):
            raise
        raise ModelError(_no_space("llama.cpp")) from None
    return next(target.rglob(name))


def _unpack(name: str, system: tuple[str, str], target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    # Unpacked next to its final place and renamed, so a half-finished download is never used.
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        unpacked = Path(tmp) / "unpacked"
        for asset, sha256 in ASSETS[system]:
            archive = Path(tmp) / asset
            _download(RELEASES + asset, archive, sha256)
            if asset.endswith(".zip"):
                with zipfile.ZipFile(archive) as z:
                    z.extractall(unpacked)
            else:
                with tarfile.open(archive) as t:
                    t.extractall(unpacked, filter="data")
        binary = next(unpacked.rglob(name), None)
        if binary is None:
            raise ModelError(f"The llama.cpp download did not contain {name}.")
        if sys.platform == "win32":  # DLLs are only found next to the program
            for dll in unpacked.rglob("*.dll"):
                if dll.parent != binary.parent:
                    shutil.move(dll, binary.parent / dll.name)
        shutil.rmtree(target, ignore_errors=True)
        shutil.move(unpacked, target)


def _download(url: str, path: Path, sha256: str) -> None:
    digest = hashlib.sha256()
    try:
        with (
            httpx.stream("GET", url, follow_redirects=True, timeout=60, trust_env=False) as r,
            open(path, "wb") as f,
        ):
            r.raise_for_status()
            for chunk in r.iter_bytes(1 << 20):
                digest.update(chunk)
                f.write(chunk)
    except (httpx.HTTPError, OSError) as error:
        # The message of an HTTP error names where the release redirected to, signature and all.
        status = getattr(getattr(error, "response", None), "status_code", None)
        reason = f"HTTP {status}" if status is not None else type(error).__name__
        log.warning("Downloading %s failed: %s", path.name, reason, exc_info=redacted(error))
        if disk_full(error):
            raise ModelError(_no_space(path.name)) from None
        raise ModelError(f"Could not download {url} ({reason}).") from None
    if digest.hexdigest() != sha256:
        raise ModelError(f"{url} does not match its pinned checksum, so it was not used.")

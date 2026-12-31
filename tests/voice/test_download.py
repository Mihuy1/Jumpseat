import contextlib
import errno
import itertools
import multiprocessing
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from huggingface_hub import constants

from jumpseat.voice import native
from jumpseat.voice.audio import VoiceError
from jumpseat.voice.download import SpeechDownload

FILES = ("handy-computer/model-gguf", "model-Q8_0.gguf")


def response_error(status):
    response = httpx.Response(status, request=httpx.Request("HEAD", "https://huggingface.co/"))
    return httpx.HTTPStatusError("download failed", request=response.request, response=response)


@pytest.fixture
def miss_cache(monkeypatch):
    monkeypatch.setattr(native, "cached", lambda _: None)
    monkeypatch.setattr(native.time, "sleep", lambda _: None)


def test_anonymous_download_retries_transient_errors(miss_cache, monkeypatch, tmp_path):
    tokens = []
    cached_file = tmp_path / FILES[1]

    def download(repo, filename, *, token=None):
        assert (repo, filename) == FILES
        tokens.append(token)
        if len(tokens) == 1:
            raise httpx.ReadTimeout("timed out")
        if len(tokens) == 2:
            raise response_error(503)
        return str(cached_file)

    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    assert native.fetch(FILES) == cached_file
    assert tokens == [False, False, False]


@pytest.mark.parametrize("status", [404, 429, 503])
def test_only_rate_limit_errors_get_the_token_hint(miss_cache, monkeypatch, status):
    calls = []

    def download(*files, **kwargs):
        from huggingface_hub.errors import LocalEntryNotFoundError

        calls.append(files)
        raise LocalEntryNotFoundError("no cached file") from response_error(status)

    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    with pytest.raises(VoiceError) as found:
        native.fetch(FILES)
    assert ("HF_TOKEN" in str(found.value)) == (status == 429)
    assert len(calls) == {404: 1, 429: 3, 503: 3}[status]


def test_an_explicit_environment_token_is_supported(miss_cache, monkeypatch, tmp_path):
    cached_file = tmp_path / FILES[1]

    def download(*files, token):
        assert token == "explicit-token"
        return str(cached_file)

    monkeypatch.setenv("HF_TOKEN", "explicit-token")
    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    assert native.fetch(FILES) == cached_file


class Hub(BaseHTTPRequestHandler):
    """Serves half of a file, and the rest once `finish` is set."""

    chunk = b"x" * constants.DOWNLOAD_CHUNK_SIZE
    status = 200

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.send_response(self.status)
        self.send_header("Content-Length", str(2 * len(self.chunk)) if self.status == 200 else "0")
        self.send_header("ETag", '"cached-blob"')
        self.send_header("X-Repo-Commit", "a" * 40)
        self.end_headers()

    def do_GET(self):
        self.do_HEAD()
        with contextlib.suppress(OSError):
            self.wfile.write(self.chunk)
            if self.server.finish.wait(5):
                self.wfile.write(self.chunk)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    with ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        server.finish = threading.Event()
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        monkeypatch.setenv("HF_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
        monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
        monkeypatch.delenv("HF_TOKEN", raising=False)
        yield server
        server.finish.set()
        server.shutdown()
        thread.join()


def test_cancel_stalled_download_and_retry_in_the_same_cache(hub, tmp_path):
    size = len(Hub.chunk)
    cancel = threading.Event()
    updates = []

    def progress(done, total):
        updates.append((done, total))
        if done == size:
            cancel.set()

    # As when started in the background with `&`. The download process inherits it.
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with pytest.raises(VoiceError, match="Download cancelled"):
            native.download(FILES, progress, cancel)
    finally:
        signal.signal(signal.SIGINT, before)
    assert updates[0] == (0, 2 * size)
    assert updates[-1] == (size, 2 * size)
    assert len(updates) > 2
    assert all(a < b for a, b in itertools.pairwise(updates))
    assert native.cached(FILES) is None
    assert not list(tmp_path.rglob("*.incomplete*"))

    hub.finish.set()
    native.download(FILES, lambda done, total: None, threading.Event())
    assert native.cached(FILES).read_bytes() == Hub.chunk * 2


def test_failures_in_the_download_process_reach_the_caller(hub, monkeypatch):
    def killed(done, total):
        for process in multiprocessing.active_children():
            process.kill()

    with pytest.raises(VoiceError, match="ended unexpectedly"):
        native.download(FILES, killed, threading.Event())
    monkeypatch.setattr(Hub, "status", 404)
    with pytest.raises(VoiceError, match="HTTP 404"):
        native.download(FILES, lambda done, total: None, threading.Event())


def test_a_cached_file_is_used_without_contacting_the_hub(monkeypatch, tmp_path):
    def unexpected(*args, **kwargs):
        pytest.fail("A cached Speech model was downloaded again")

    monkeypatch.setattr(native, "cached", lambda _: tmp_path / FILES[1])
    monkeypatch.setattr("huggingface_hub.hf_hub_download", unexpected)
    monkeypatch.setattr(native.multiprocessing, "get_context", unexpected)
    assert native.fetch(FILES) == tmp_path / FILES[1]
    native.download(FILES, unexpected, threading.Event())


def test_a_download_cancelled_before_it_starts_starts_no_process(miss_cache, monkeypatch):
    monkeypatch.setattr(native.multiprocessing, "get_context",
                        lambda _: pytest.fail("A download process was started"))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(VoiceError, match="Download cancelled"):
        native.download(FILES, lambda done, total: None, cancel)


@pytest.mark.parametrize("outcome, cancelled, message", [
    (None, False, None),
    (None, True, None),
    (VoiceError("No space left."), False, "No space left."),
    (OSError("/private/cache/path"), False, "Could not download the Speech model"),
    (OSError(errno.ENOSPC, "No space left on device", "/private/cache"), False, "not enough disk space"),
])
def test_following_a_download_tells_success_cancel_and_failure_apart(outcome, cancelled, message):
    def transfer(model, report, cancel):
        report(5, 10)
        if cancelled:
            cancel.set()
        if outcome is not None:
            raise outcome

    job = SpeechDownload("parakeet-ultra")
    seen = []
    result = job.run(transfer, lambda done, total: seen.append((done, total)))
    assert seen == [(5, 10)]
    if message is None:
        assert result == ""
        assert job.wait(lambda *_: None) is not cancelled
    else:
        assert message in result and "/private" not in result
        with pytest.raises(VoiceError, match=message):
            job.wait(lambda *_: None)


def test_a_full_disk_in_the_hub_has_its_own_message_and_is_not_retried(miss_cache, monkeypatch, caplog):
    tries = []
    message = "https://cdn.example/?sig=sk-secret: No space left on device (os error 28)"

    def download(repo, filename, **_):
        tries.append(filename)
        raise RuntimeError(message)

    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    with pytest.raises(VoiceError, match="not enough disk space") as caught:
        native.fetch(FILES)
    assert len(tries) == 1 and caught.value.__suppress_context__
    assert "RuntimeError" in caplog.text and "sk-secret" not in caplog.text


def test_removing_cached_speech_model_preserves_other_files_and_shared_blobs(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    # The scanner keeps its own copy of the path from when it was first imported.
    monkeypatch.setattr("huggingface_hub.utils._cache_manager.HF_HUB_CACHE", str(tmp_path))
    repo = tmp_path / "models--handy-computer--model-gguf"
    (repo / "refs").mkdir(parents=True)
    (repo / "refs" / "main").write_text("a" * 40)
    (repo / "blobs").mkdir()
    selected, shared = (repo / "blobs" / name for name in ("selected", "shared"))
    selected.write_bytes(b"selected")
    shared.write_bytes(b"shared")
    current = repo / "snapshots" / ("a" * 40)
    older = repo / "snapshots" / ("b" * 40)
    for revision in (current, older):
        revision.mkdir(parents=True)
    (current / FILES[1]).symlink_to(selected)
    (older / FILES[1]).symlink_to(shared)
    (older / "another.gguf").symlink_to(shared)

    native.remove_cached(FILES)
    assert native.cached(FILES) is None
    assert not (older / FILES[1]).is_symlink()
    assert not selected.exists()
    assert (older / "another.gguf").read_bytes() == b"shared"
    assert (repo / "refs" / "main").read_text() == "a" * 40


def test_download_tracks_resumed_transfer_without_double_counting_reconstruction(
    miss_cache, monkeypatch, tmp_path,
):
    updates = []
    model_file = tmp_path / FILES[1]

    def download(repo, filename, *, token, tqdm_class):
        with tqdm_class(total=100, initial=25) as progress:
            progress.update_transfer(15)
            progress.update(45)
            progress.update(30)
        return str(model_file)

    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    assert native.fetch(FILES, on_progress=lambda done, total: updates.append((done, total))) == model_file
    assert updates == [(0, 0), (25, 100), (40, 100), (70, 100), (100, 100)]


def test_xet_transfer_advances_between_buffered_writes():
    updates = []
    progress = native._progress_bar(lambda done, total: updates.append((done, total)))(total=300)
    for _ in range(5):
        progress.update_transfer(25)
    assert updates == [(done, 300) for done in range(0, 126, 25)]

    progress.update(100)  # A delayed write must not move the bar backwards.
    progress.update_transfer(25)
    progress.update(100)
    progress.update_transfer(180)  # Network bytes can exceed the reconstructed size.
    progress.update(100)
    assert updates[6:] == [(150, 300), (200, 300), (297, 300), (300, 300)]


def test_http_progress_resets_when_server_ignores_range_on_retry():
    updates = []
    progress = native._progress_bar(lambda done, total: updates.append(done))(total=100, initial=30)
    for increment in (10, -40, 50, 50):
        progress.update(increment)
        progress.update_transfer(increment)
    assert updates == [30, 40, 0, 50, 100]

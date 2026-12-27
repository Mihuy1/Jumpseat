import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from jumpseat.voice import native
from jumpseat.voice.audio import VoiceError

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


def test_cancel_stalled_download_and_retry_in_the_same_cache(tmp_path, monkeypatch):
    from huggingface_hub import constants

    chunk = b"x" * constants.DOWNLOAD_CHUNK_SIZE
    finish = threading.Event()
    cancel = threading.Event()
    updates = []

    class Hub(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(2 * len(chunk)))
            self.send_header("ETag", '"cached-blob"')
            self.send_header("X-Repo-Commit", "a" * 40)
            self.end_headers()

        def do_GET(self):
            self.do_HEAD()
            try:
                self.wfile.write(chunk)
                if finish.wait(5):
                    self.wfile.write(chunk)
            except OSError:
                pass

    def progress(done, total):
        updates.append((done, total))
        if done == len(chunk):
            cancel.set()

    with ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            monkeypatch.setenv("HF_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
            monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
            monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
            monkeypatch.delenv("HF_TOKEN", raising=False)
            with pytest.raises(VoiceError, match="Download cancelled"):
                native.download(FILES, progress, cancel)
            assert updates == [(0, 2 * len(chunk)), (len(chunk), 2 * len(chunk))]
            assert native.cached(FILES) is None
            assert not list(tmp_path.rglob("*.incomplete*"))

            finish.set()
            native.download(FILES, lambda done, total: None, threading.Event())
            assert native.cached(FILES).read_bytes() == chunk * 2
        finally:
            finish.set()
            server.shutdown()
            thread.join()


def test_removing_cached_speech_model_preserves_other_files_and_shared_blobs(tmp_path, monkeypatch):
    from huggingface_hub import constants

    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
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


def test_download_reports_resumed_file_bytes_without_counting_compressed_transfer(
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
    assert updates == [(0, 0), (25, 100), (70, 100), (100, 100)]

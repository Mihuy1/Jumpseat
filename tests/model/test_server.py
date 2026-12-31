"""Server and client behaviour against a tiny local HTTP server. No model needed."""

import errno
import json
import logging
import multiprocessing
import os
import signal
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest
from PIL import Image

from jumpseat.model import server
from jumpseat.model.client import Model, ModelError
from jumpseat.model.server import ModelServer
from jumpseat.types import Capture

PROPS = {
    "model_path": "/x/Holo-3.1-4B.Q4_K_M.gguf",
    "modalities": {"vision": True},
    "default_generation_settings": {"n_ctx": 16384},
}


@pytest.fixture
def fake():
    state = {"props": PROPS, "answer": "ok", "finish": "stop", "requests": [], "keys": []}

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.reply(state["props"] if self.path == "/props" else {"status": "ok"})

        def do_POST(self):
            state["keys"].append(self.headers.get("Authorization"))
            size = int(self.headers["Content-Length"])
            state["requests"].append(json.loads(self.rfile.read(size)))
            if state.get("slow"):  # like the real server: watch whether the caller is still there
                self.connection.settimeout(10)
                state["hung_up"] = self.connection.recv(1) == b""
                return
            self.reply(
                {
                    "choices": [
                        {"message": {"content": state["answer"]}, "finish_reason": state["finish"]}
                    ]
                }
            )

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
    state["port"] = httpd.server_port
    state["url"] = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    httpd.shutdown()


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in list(os.environ):
        if name.startswith("JUMPSEAT_") and name != "JUMPSEAT_CONFIG":
            monkeypatch.delenv(name)


def missing():
    raise ModelError("no binary")


def test_reuses_an_external_server_when_asked_and_leaves_it_running(fake):
    s = ModelServer("4b", url=fake["url"])
    assert s.start() == fake["url"]
    s.stop()
    assert ModelServer("4b", url=fake["url"]).start() == fake["url"]


def test_the_environment_can_ask_for_an_external_server_with_its_key(fake, monkeypatch):
    monkeypatch.setenv("JUMPSEAT_SERVER_URL", fake["url"] + "/")
    monkeypatch.setenv("JUMPSEAT_API_KEY", "theirs")
    url = ModelServer("4b").start()
    assert Model(url).complete([], {}) == "ok"
    assert fake["keys"][-1] == "Bearer theirs"


def test_a_server_that_is_already_listening_is_not_used_unasked(fake, monkeypatch):
    monkeypatch.setenv("JUMPSEAT_PORT", str(fake["port"]))
    monkeypatch.setattr(server, "find_binary", missing)
    with pytest.raises(ModelError, match="no binary"):
        ModelServer("4b").start()
    with pytest.raises(ModelError, match="no binary"):
        ModelServer("4b", port=fake["port"]).start()


@pytest.mark.parametrize(
    "wrong",
    [
        {"model_path": "/x/other.gguf"},
        {"model_path": None},
        {"model_path": 5},
        {"modalities": {"vision": False}},
        {"modalities": {"vision": "false"}},
        {"modalities": []},
        {"default_generation_settings": {"n_ctx": "16384"}},
        {"default_generation_settings": {"n_ctx": None}},
    ],
)
def test_does_not_reuse_another_model(fake, wrong):
    fake["props"] = {**PROPS, **wrong}
    with pytest.raises(ModelError, match="does not serve"):
        ModelServer("4b", url=fake["url"]).start()


def test_a_crash_is_reported_with_the_log(tmp_path, monkeypatch):
    program = tmp_path / "llama-server"
    program.write_text("#!/bin/sh\necho out of memory\nexit 3\n")
    program.chmod(0o755)
    monkeypatch.setenv("JUMPSEAT_LLAMA_SERVER", str(program))
    monkeypatch.setattr(ModelServer, "_download_model", lambda self: ("m", "p"))
    s = ModelServer("4b", port=18231)
    s.log_path = tmp_path / "log"
    with pytest.raises(ModelError, match="(?s)code 3.*out of memory"):
        s.start()


@pytest.mark.parametrize("answer, finish", [(None, "stop"), (5, "stop"), (["a"], "stop"), ("a", 1)])
def test_an_answer_of_the_wrong_type_is_an_error(fake, answer, finish):
    fake["answer"], fake["finish"] = answer, finish
    with pytest.raises(ModelError, match="could not be read"):
        Model(fake["url"]).complete([], {})


@pytest.mark.parametrize(
    "answer", ['{"x": "1", "y": 2}', '{"x": true, "y": 2}', '{"x": 5000, "y": 2}',
               '{"x": NaN, "y": 2}', "[1, 2]"]
)
def test_a_position_of_the_wrong_type_is_an_error(fake, answer):
    fake["answer"] = answer
    with pytest.raises(ModelError, match="no usable position"):
        Model(fake["url"]).point(Capture(Image.new("RGB", (10, 10)), (0, 0), 1), "x")


def test_proxy_settings_are_ignored(fake, monkeypatch):
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    assert Model(fake["url"]).complete([], {}) == "ok"
    assert ModelServer("4b")._serves_model(fake["url"])
    with pytest.raises(ModelError, match="checksum"):
        server._download(fake["url"] + "/health", Path(os.devnull), "0" * 64)


# A stand-in for llama-server: notes its arguments and process id, and asks for the key.
PROGRAM = """#!{python}
import json, os, socketserver, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

with open({seen!r}, "w") as f:
    json.dump({{"argv": sys.argv, "pid": os.getpid(), "key": os.environ.get("LLAMA_API_KEY")}}, f)

class FastHTTPServer(HTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.socket.getsockname()[:2]

class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        if self.headers.get("Authorization") == "Bearer " + os.environ["LLAMA_API_KEY"]:
            return True
        self.reply(401, {{}})
        return False

    def do_GET(self):
        if self.path == "/health":
            self.reply({status}, {{}})
        elif self.allowed():
            self.reply(200, {props!r})

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.allowed():
            choice = {{"message": {{"content": "mine"}}, "finish_reason": "stop"}}
            self.reply(200, {{"choices": [choice]}})

    def log_message(self, *args):
        pass

FastHTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Handler).serve_forever()
"""


@pytest.fixture
def own(tmp_path, monkeypatch):
    """Makes a ModelServer that launches the stand-in. `status` 503 means never ready."""
    seen = tmp_path / "seen.json"
    made = []

    def make(status=200):
        program = tmp_path / "llama-server"
        program.write_text(
            PROGRAM.format(python=sys.executable, seen=str(seen), status=status, props=PROPS)
        )
        program.chmod(0o755)
        monkeypatch.setenv("JUMPSEAT_LLAMA_SERVER", str(program))
        monkeypatch.setattr(ModelServer, "_download_model", lambda self: ("m", "p"))
        s = ModelServer("4b", start_timeout=20)
        s.log_path = tmp_path / "log"
        made.append(s)
        return s

    make.seen = seen
    yield make
    for s in made:
        s.stop()
    if seen.exists():  # never leave one behind, even when a test fails
        try:
            os.kill(json.loads(seen.read_text())["pid"], 9)
        except (OSError, ValueError):
            pass


def running(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def wait_for(condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def starting(s):
    """start() on a thread, and what came out of it."""
    result = []

    def run():
        try:
            result.append(s.start())
        except BaseException as e:  # noqa: BLE001
            result.append(e)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


def test_its_own_server_has_a_private_key_that_is_not_an_argument(own):
    s = own()
    url = s.start()
    seen = json.loads(own.seen.read_text())
    assert len(seen["key"]) >= 32 and seen["key"] not in " ".join(seen["argv"])
    assert url.startswith("http://127.0.0.1:") and Model(url).complete([], {}) == "mine"
    assert Model(url, seen["key"]).complete([], {}) == "mine"
    with pytest.raises(ModelError, match="401"):
        Model(url, "guess").complete([], {})
    s.stop()
    assert not running(seen["pid"])


def test_stop_while_waiting_for_the_server_to_be_ready(own):
    s = own(status=503)
    thread, result = starting(s)
    wait_for(lambda: own.seen.exists() and own.seen.read_text().endswith("}"))
    time.sleep(0.3)
    s.stop()
    thread.join(10)
    assert isinstance(result[0], ModelError) and "stopped" in str(result[0])
    assert not running(json.loads(own.seen.read_text())["pid"])


def test_stop_during_the_download_means_no_launch(own, monkeypatch):
    s = own()
    downloading, go_on = threading.Event(), threading.Event()

    def download(self):
        downloading.set()
        go_on.wait(10)
        return "m", "p"

    monkeypatch.setattr(ModelServer, "_download_model", download)
    thread, result = starting(s)
    assert downloading.wait(10)
    s.stop()
    go_on.set()
    thread.join(10)
    time.sleep(0.5)
    assert isinstance(result[0], ModelError) and not own.seen.exists()


def test_start_after_stop_launches_nothing(own):
    s = own()
    s.stop()
    with pytest.raises(ModelError, match="stopped"):
        s.start()
    assert not own.seen.exists()


def test_an_interrupted_start_leaves_no_server(own, monkeypatch):
    s = own()

    def interrupt(self, *args):
        wait_for(lambda: own.seen.exists() and own.seen.read_text().endswith("}"))
        raise KeyboardInterrupt

    monkeypatch.setattr(ModelServer, "_serves_model", interrupt)
    with pytest.raises(KeyboardInterrupt):
        s.start()
    assert not running(json.loads(own.seen.read_text())["pid"])


def test_configured_model_files_respects_env_overrides(monkeypatch):
    assert server.configured_model_files(None) == server.PRESETS["4b"]
    assert server.configured_model_files("9b") == server.PRESETS["9b"]

    monkeypatch.setenv("JUMPSEAT_MODEL", "4b")
    assert server.configured_model_files("9b") == server.PRESETS["4b"]

    monkeypatch.setenv("JUMPSEAT_MODEL_REPO", "org/custom-gguf")
    monkeypatch.setenv("JUMPSEAT_MODEL_FILE", "custom.gguf")
    monkeypatch.setenv("JUMPSEAT_MMPROJ_FILE", "custom-mmproj.gguf")
    assert server.configured_model_files("9b") == server.ModelFiles(
        "org/custom-gguf", "custom.gguf", "custom-mmproj.gguf"
    )


def test_download_model_files_reports_progress_and_handles_cached(tmp_path, monkeypatch):
    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError

    files = server.PRESETS["4b"]
    cached_mmproj = tmp_path / files.mmproj
    cached_mmproj.write_bytes(b"x" * 12)
    downloaded_model = tmp_path / files.model

    def fake_hf_download(repo, filename, *, local_files_only=False, tqdm_class=None):
        if filename == files.mmproj:
            return str(cached_mmproj)
        if local_files_only:
            raise LocalEntryNotFoundError("not cached")
        assert tqdm_class is not None
        bar = tqdm_class(total=100, initial=0, desc=filename, unit="B", unit_scale=True)
        with bar:
            bar.update(40)
            bar.update(-40)  # server ignored Range header rollback
            bar.update(50)
            bar.update(50)
        downloaded_model.write_bytes(b"y" * 100)
        return str(downloaded_model)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake_hf_download)
    seen = []
    paths = server.download_model_files(files, on_progress=seen.append)
    assert paths == (str(downloaded_model), str(cached_mmproj))
    model_events = [e for e in seen if e.file == files.model]
    assert [e.done_bytes for e in model_events] == [0, 40, 0, 50, 100]
    assert model_events[-1].fraction == pytest.approx(1.0)
    assert model_events[-1].index == 1 and model_events[-1].count == 2
    mmproj_events = [e for e in seen if e.file == files.mmproj]
    assert mmproj_events[-1].done_bytes == 12 and mmproj_events[-1].total_bytes == 12
    assert mmproj_events[-1].index == 2 and mmproj_events[-1].count == 2


@pytest.mark.parametrize("deaf", [False, True], ids=["interruptible", "ignores-interrupt"])
def test_cancel_stops_a_transfer_that_ignores_its_progress_callbacks(stuck_hub, deaf):
    files, cancel = server.PRESETS["9b"], threading.Event()
    if deaf:
        (stuck_hub.folder / "deaf").touch()

    def progress(info):
        if info.done_bytes:
            cancel.set()

    # As when started in the background with `&`. A download process inherits it.
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with pytest.raises(server.DownloadCancelled):
            server.download_model_files(files, on_progress=progress, cancel=cancel)
    finally:
        signal.signal(signal.SIGINT, before)
    assert not stuck_hub.completed(files.model)
    assert stuck_hub.started() == [files.model]
    assert not multiprocessing.active_children()
    if not deaf and sys.platform != "win32":  # interrupted, so that the Hub could clean up
        assert (stuck_hub.folder / "left").exists()

    (stuck_hub.folder / "finish").touch()
    paths = server.download_model_files(files, cancel=threading.Event())
    assert [Path(path).name for path in paths] == [files.model, files.mmproj]
    assert all(Path(path).exists() for path in paths)


def test_stop_cuts_off_a_stuck_download_and_launches_nothing(own, stuck_hub, monkeypatch):
    download = ModelServer._download_model
    s = own()
    monkeypatch.setattr(ModelServer, "_download_model", download)
    thread, result = starting(s)
    wait_for(stuck_hub.started)
    s.stop()
    thread.join(10)
    assert isinstance(result[0], server.DownloadCancelled)
    assert not stuck_hub.completed(s.files.model)
    assert stuck_hub.started() == [s.files.model]
    assert not multiprocessing.active_children()
    assert not own.seen.exists()


def test_xet_download_reports_reconstructed_bytes_only(monkeypatch):
    from types import SimpleNamespace

    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError
    from huggingface_hub.utils._xet_progress_reporting import XetDownloadProgressReporter

    def download(repo, filename, *, local_files_only=False, tqdm_class=None):
        if local_files_only:
            raise LocalEntryNotFoundError("missing")
        with XetDownloadProgressReporter(reconstruction_desc=filename, total=100,
                                        log_level=20, tqdm_class=tqdm_class) as progress:
            progress.update_progress(SimpleNamespace(
                total_bytes_completed=40, total_transfer_bytes_completed=70,
                total_bytes_completion_rate=10, total_transfer_bytes_completion_rate=15,
                total_bytes=100,
            ))
        return filename

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    seen = []
    server.download_model_files(server.PRESETS["4b"], on_progress=seen.append)
    assert [event.done_bytes for event in seen] == [0, 40, 0, 40]


def test_download_never_exposes_signed_urls(monkeypatch):
    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError

    def download(repo, filename, *, local_files_only=False, **kwargs):
        if local_files_only:
            raise LocalEntryNotFoundError("missing")
        raise RuntimeError("https://cdn.example/?token=secret")

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    with pytest.raises(ModelError) as err:
        server.download_model_files(server.PRESETS["4b"])
    assert "secret" not in str(err.value)
    assert err.value.__suppress_context__


SIGNED = "https://cdn.example/file?X-Amz-Signature=sk-secret"


@pytest.mark.parametrize("error, said", [
    (OSError(errno.ENOSPC, "No space left on device"), "not enough disk space"),
    (RuntimeError(f"{SIGNED}: I/O error: No space left on device (os error 28)"), "not enough disk space"),
    (RuntimeError(SIGNED), "(RuntimeError)"),
])
def test_a_failed_model_download_says_why(monkeypatch, caplog, error, said):
    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError

    def download(repo, filename, *, local_files_only=False, **kwargs):
        if local_files_only:
            raise LocalEntryNotFoundError("missing")
        # The Hub itself logs the address it is retrying, signature and all.
        logging.getLogger("huggingface_hub.utils._http").warning("HTTP Error 503 thrown while requesting GET %s", SIGNED)
        raise error

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    with pytest.raises(ModelError) as caught:
        server.download_model_files(server.PRESETS["4b"])
    assert said in str(caught.value)
    assert type(error).__name__ in caplog.text
    assert "sk-secret" not in caplog.text + str(caught.value)


def test_a_download_process_reports_a_failure_without_its_signed_address(stuck_hub, capfd):
    (stuck_hub.folder / "full-disk").touch()
    with pytest.raises(ModelError, match="not enough disk space") as caught:
        server.download_model_files(server.PRESETS["4b"], cancel=threading.Event())
    logged = capfd.readouterr().err  # where the process logs
    assert "Retrying GET" in logged and "RuntimeError" in logged
    assert "sk-secret" not in logged + str(caught.value)


@pytest.mark.parametrize("failure, said", [
    (httpx.Response(403), "HTTP 403"),
    (OSError(errno.ENOSPC, "No space left on device"), "not enough disk space"),
])
def test_a_failed_llama_server_download_says_why(monkeypatch, tmp_path, failure, said):
    @contextmanager
    def stream(*_, **__):
        if isinstance(failure, OSError):
            raise failure
        failure.request = httpx.Request("GET", SIGNED)  # where the release redirected to
        yield failure

    monkeypatch.setattr(httpx, "stream", stream)
    with pytest.raises(ModelError) as caught:
        server._download("https://example.com/llama.tar.gz", tmp_path / "llama.tar.gz", "0" * 64)
    assert said in str(caught.value) and "sk-secret" not in str(caught.value)
    assert caught.value.__suppress_context__

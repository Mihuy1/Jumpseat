"""Server and client behaviour against a tiny local HTTP server. No model needed."""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from PIL import Image

from openskydive.model import server
from openskydive.model.client import Model, ModelError
from openskydive.model.server import ModelServer, model_files
from openskydive.types import Capture, Stopped, StopToken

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
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state["port"] = httpd.server_port
    state["url"] = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    httpd.shutdown()


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in list(os.environ):
        if name.startswith("OPENSKYDIVE_") and name != "OPENSKYDIVE_CONFIG":
            monkeypatch.delenv(name)


def missing():
    raise ModelError("no binary")


def test_reuses_an_external_server_when_asked_and_leaves_it_running(fake):
    s = ModelServer("4b", url=fake["url"])
    assert s.start() == fake["url"]
    s.stop()
    assert ModelServer("4b", url=fake["url"]).start() == fake["url"]


def test_the_environment_can_ask_for_an_external_server_with_its_key(fake, monkeypatch):
    monkeypatch.setenv("OPENSKYDIVE_SERVER_URL", fake["url"] + "/")
    monkeypatch.setenv("OPENSKYDIVE_API_KEY", "theirs")
    url = ModelServer("4b").start()
    assert Model(url).complete([], {}) == "ok"
    assert fake["keys"][-1] == "Bearer theirs"


def test_a_server_that_is_already_listening_is_not_used_unasked(fake, monkeypatch):
    monkeypatch.setenv("OPENSKYDIVE_PORT", str(fake["port"]))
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
    monkeypatch.setenv("OPENSKYDIVE_LLAMA_SERVER", str(program))
    monkeypatch.setattr(ModelServer, "_download_model", lambda self: ("m", "p"))
    s = ModelServer("4b", port=18231)
    s.log_path = tmp_path / "log"
    with pytest.raises(ModelError, match="(?s)code 3.*out of memory"):
        s.start()


def test_wrong_checksum_is_refused(tmp_path, monkeypatch, fake):
    with pytest.raises(ModelError, match="checksum"):
        server._download(fake["url"] + "/health", tmp_path / "f", "0" * 64)


def test_presets(monkeypatch):
    assert model_files("9b").model == "Holo-3.1-9B.Q4_K_M.gguf"
    with pytest.raises(ModelError):
        model_files("70b")


def test_point_maps_to_the_screen(fake):
    fake["answer"] = '{"x": 500, "y": 250}'
    capture = Capture(Image.new("RGB", (3000, 2000)), (100, 50), 2)
    assert Model(fake["url"]).point(capture, "x") == (100 + 750, 50 + 250)


def test_cut_off_answer_is_an_error(fake):
    fake["finish"] = "length"
    with pytest.raises(ModelError, match="cut off"):
        Model(fake["url"]).complete([], {})


def test_no_server():
    with pytest.raises(ModelError, match="not answering"):
        Model("http://127.0.0.1:9").complete([], {})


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
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

with open({seen!r}, "w") as f:
    json.dump({{"argv": sys.argv, "pid": os.getpid(), "key": os.environ.get("LLAMA_API_KEY")}}, f)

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

HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Handler).serve_forever()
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
        monkeypatch.setenv("OPENSKYDIVE_LLAMA_SERVER", str(program))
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


def test_stop_does_not_wait_for_the_answer(fake):
    fake["slow"], stop = True, StopToken()
    threading.Timer(0.2, stop.stop, ("esc",)).start()
    began = time.monotonic()
    with pytest.raises(Stopped, match="esc"):
        Model(fake["url"]).complete([], {}, stop=stop)
    assert time.monotonic() - began < 1
    while "hung_up" not in fake:
        assert time.monotonic() - began < 3
        time.sleep(0.01)
    assert fake["hung_up"]

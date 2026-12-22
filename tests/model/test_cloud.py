"""The cloud model against a fake service on this machine, and the key in a fake Keychain."""
import io
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PIL import Image

from openskydive import app, cli
from openskydive.model import key, server
from openskydive.model.client import POINT_PROMPT, POINT_SCHEMA, Model, ModelError
from openskydive.settings import Cloud, SettingsError
from openskydive.types import Capture, Stopped, StopToken

KEY = "AIza-secret_123"
GOOGLE = "generativelanguage.googleapis.com"
MESSAGES = [{"role": "user", "content": "Open app: Mail"}]
SCHEMA = {"type": "object"}


@pytest.fixture
def service():
    state = SimpleNamespace(requests=[], status=200, headers={}, answer="ok", slow=False)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state.requests.append((self.path, self.headers.get("Authorization"), body.decode()))
            if state.slow:  # sends a little all the time, but never finishes
                self.send_response(200)
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(b" ")
                        time.sleep(0.05)
                except OSError:
                    return
            choice = {"message": {"content": state.answer}, "finish_reason": "stop"}
            data = json.dumps({"choices": [choice], "you_sent": self.headers["Authorization"]})
            self.send_response(state.status)
            for name, value in state.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data.encode())

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state.host = f"127.0.0.1:{httpd.server_port}"
    state.url = f"http://{state.host}"
    state.cloud = Cloud(state.url + "/v1beta/openai", "some-model", "minimal")
    yield state
    httpd.shutdown()


def write(config, text):
    config.parent.mkdir(exist_ok=True)
    config.write_text(text)


# What is sent


def test_the_request_to_a_cloud_service(service):
    assert Model.cloud(service.cloud, KEY).complete(MESSAGES, SCHEMA) == "ok"
    path, sent_key, body = service.requests[0]
    assert (path, sent_key) == ("/v1beta/openai/chat/completions", f"Bearer {KEY}")
    assert json.loads(body) == {
        "messages": MESSAGES, "max_tokens": 2000, "temperature": 0, "model": "some-model",
        "reasoning_effort": "minimal",
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "action", "schema": SCHEMA}}}


def test_pointing_in_the_cloud_has_room_for_thinking_too(service):
    service.answer = '{"x": 500, "y": 250}'
    capture = Capture(Image.new("RGB", (100, 100)), (0, 0), 1)
    assert Model.cloud(service.cloud, KEY).point(capture, "x") == (50, 25)
    assert json.loads(service.requests[0][2])["max_tokens"] == 2000


def test_a_service_without_thinking_is_not_asked_for_it(service):
    Model.cloud(Cloud(service.url, "m", ""), KEY).complete(MESSAGES, SCHEMA)
    assert "reasoning_effort" not in json.loads(service.requests[0][2])


def test_the_request_to_the_local_model_is_what_it_always_was(service):
    model = Model(service.url)
    model.complete(MESSAGES, SCHEMA)
    service.answer = '{"x": 1, "y": 1}'
    model.point(Capture(Image.new("RGB", (10, 10)), (0, 0), 1), "Save")
    (path, sent_key, body), (_, _, point) = service.requests
    assert (path, sent_key) == ("/v1/chat/completions", None)
    assert body == (  # to the letter
        '{"messages":[{"role":"user","content":"Open app: Mail"}],"max_tokens":400,"temperature":0,'
        '"chat_template_kwargs":{"enable_thinking":false},"response_format":{"type":"json_schema",'
        '"json_schema":{"name":"action","schema":{"type":"object"}}}}')
    point = json.loads(point)
    assert list(point) == ["messages", "max_tokens", "temperature", "chat_template_kwargs",
                           "response_format"]
    assert point["max_tokens"] == 60
    assert point["messages"][0]["content"][1]["text"] == POINT_PROMPT.format(
        schema=json.dumps(POINT_SCHEMA), target="Save")


# When it goes wrong


@pytest.mark.parametrize("status", [302, 307, 308, 400, 401, 429, 503])
def test_a_refusal_shows_neither_key_nor_answer_and_goes_nowhere_else(service, status):
    service.status, service.headers = status, {"Location": service.url + "/elsewhere"}
    with pytest.raises(ModelError) as caught:
        Model.cloud(service.cloud, KEY).complete(MESSAGES, SCHEMA)
    assert str(caught.value) == f"{service.host} refused the request ({status})."
    assert len(service.requests) == 1


def test_a_service_that_is_not_there():
    with pytest.raises(ModelError, match=r"^Could not reach 127.0.0.1:9\.$"):
        Model.cloud(Cloud("http://127.0.0.1:9"), KEY).complete(MESSAGES, SCHEMA)


def test_waiting_ends_even_when_the_answer_trickles_in(service):
    service.slow = True
    model = Model.cloud(service.cloud, KEY)
    assert (model._timeout, Model(service.url)._timeout) == (20, 90)
    model._timeout = 0.3
    with pytest.raises(ModelError, match="too long"):
        model.complete(MESSAGES, SCHEMA)


def test_esc_ends_waiting_for_the_service(service):
    service.slow, stop = True, StopToken()
    threading.Timer(0.2, stop.stop, ("esc",)).start()
    began = time.monotonic()
    with pytest.raises(Stopped, match="esc"):
        Model.cloud(service.cloud, KEY).complete(MESSAGES, SCHEMA, stop=stop)
    assert time.monotonic() - began < 1


# The key


def pipe(monkeypatch, data):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data), encoding="utf-8"))


def test_the_key_command_stores_a_piped_key_and_replaces_it(keychain, monkeypatch, capfd):
    for value in ("old-key", KEY):
        pipe(monkeypatch, value.encode() + b"\n")
        assert cli.main(["key"]) == 0
    assert keychain.items() == {f"openskydive {GOOGLE}": KEY} and key.read(GOOGLE) == KEY
    out, err = capfd.readouterr()
    assert GOOGLE in out and KEY not in out + err and "old-key" not in out + err
    arguments = [word for argv, _ in keychain.calls() for word in argv]
    assert not any(KEY in word or "old-key" in word for word in arguments)


def test_in_a_terminal_the_key_is_asked_for_without_showing_it(keychain, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("getpass.getpass", lambda prompt: KEY)
    assert cli.main(["key"]) == 0
    assert keychain.items() == {f"openskydive {GOOGLE}": KEY}
    assert KEY not in "".join(capsys.readouterr())


def test_a_terminal_that_would_show_the_key_is_refused(keychain, monkeypatch, capsys):
    import getpass
    import warnings

    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("getpass.getpass",
                        lambda prompt: warnings.warn("echo", getpass.GetPassWarning, stacklevel=1))
    assert cli.main(["key"]) == 1
    assert "can’t hide" in capsys.readouterr().err and not keychain.calls()


@pytest.mark.parametrize("bad", ["", "  \n", 'se"cret', "se'cret", "se\\cret", "se cret",
                                 "se\ncret", "se\x07cret", "secrét", "secret" * 400])
def test_something_that_is_no_key_is_refused_unseen(keychain, monkeypatch, capsys, bad):
    pipe(monkeypatch, bad.encode())
    assert cli.main(["key"]) == 1
    out, err = capsys.readouterr()
    assert "cret" not in out + err and not keychain.calls()


def test_a_piped_key_that_is_not_text_is_refused(keychain, monkeypatch, capsys):
    pipe(monkeypatch, b"\xff\xfesecret")
    assert cli.main(["key"]) == 1
    assert "secret" not in "".join(capsys.readouterr()) and not keychain.calls()


def test_a_key_is_only_for_its_own_host(keychain, config):
    key.store(GOOGLE, KEY)
    write(config, '[cloud]\naddress = "https://other.example:8443/v1"')
    with pytest.raises(ModelError, match="no key for other.example:8443 yet.*openskydive key"):
        app.ChosenModel().start()
    key.store("other.example:8443", "theirs")
    assert key.read(GOOGLE) == KEY and key.read("other.example:8443") == "theirs"


def test_a_keychain_that_does_not_work_says_so_without_the_key(tmp_path, monkeypatch):
    program = tmp_path / "security"
    program.write_text("#!/bin/sh\ncat >&2\ncat\necho stored-secret\nexit 51\n")
    program.chmod(0o755)
    monkeypatch.setattr(key, "SECURITY", str(program))
    for work in (lambda: key.store(GOOGLE, KEY), lambda: key.read(GOOGLE)):
        with pytest.raises(ModelError, match="code 51") as caught:
            work()
        assert KEY not in repr(caught.value) and "stored-secret" not in repr(caught.value)
    monkeypatch.setattr(key, "SECURITY", str(tmp_path / "gone"))
    with pytest.raises(ModelError, match="can’t be used"):
        key.read(GOOGLE)


def test_a_key_that_was_not_saved_is_noticed(keychain, monkeypatch):
    monkeypatch.setattr(key, "_find", lambda host: "old-key")
    with pytest.raises(ModelError, match="could not be saved"):
        key.store(GOOGLE, KEY)


# Choosing


@pytest.fixture
def no_server(monkeypatch):
    def refuse(*args, **options):
        raise AssertionError("a local server was made")

    monkeypatch.setattr(server, "ModelServer", refuse)


def test_cloud_is_the_default_and_starts_nothing_local(keychain, no_server, caplog):
    caplog.set_level(logging.DEBUG)
    key.store(GOOGLE, KEY)
    chosen = app.ChosenModel()
    model = chosen.start()
    chosen.stop()
    assert isinstance(model, Model) and model._url == Cloud().address
    assert app.loading_text() == "Getting ready"
    assert KEY not in repr(model) and KEY not in repr(vars(chosen)) and KEY not in caplog.text


def test_with_the_setting_cloud_a_request_reaches_the_service(service, keychain, no_server, config):
    write(config, f'[cloud]\naddress = "{service.cloud.address}"\nmodel = "m"')
    key.store(service.host, KEY)
    assert app.ChosenModel().start().complete(MESSAGES, SCHEMA) == "ok"
    assert service.requests[0][1] == f"Bearer {KEY}"


def test_trying_again_sees_a_new_key_and_corrected_settings(keychain, no_server, config):
    chosen = app.ChosenModel()
    with pytest.raises(ModelError, match="openskydive key"):
        chosen.start()
    write(config, "use = cloud")
    assert app.loading_text() == "Getting ready"
    with pytest.raises(SettingsError, match="Line 1"):
        chosen.start()
    write(config, 'use = "cloud"')
    key.store(GOOGLE, KEY)
    assert chosen.start()._url == Cloud().address


def test_local_uses_a_server_and_never_the_keychain(keychain, monkeypatch, config):
    write(config, 'use = "local"')
    calls = []
    monkeypatch.setattr(server, "ModelServer", lambda: SimpleNamespace(
        start=lambda: calls.append("start") or "http://127.0.0.1:1",
        stop=lambda: calls.append("stop")))
    chosen = app.ChosenModel()
    assert chosen.start()._url == "http://127.0.0.1:1"
    chosen.stop()
    assert calls == ["start", "stop"] and not keychain.calls()

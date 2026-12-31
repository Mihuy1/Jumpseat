"""The cloud model against a fake service on this machine, and the key in a fake Keychain."""
import io
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PIL import Image

from jumpseat import app, cli
from jumpseat.model import key, server
from jumpseat.model.client import POINT_PROMPT, POINT_SCHEMA, Model, ModelError
from jumpseat.settings import Cloud, SettingsError
from jumpseat.types import Capture

KEY = "AIza-secret_123"
GOOGLE = "generativelanguage.googleapis.com"
MESSAGES = [{"role": "user", "content": "Open app: Mail"}]
SCHEMA = {"type": "object"}


@pytest.fixture
def service():
    state = SimpleNamespace(requests=[], answer="ok")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state.requests.append((self.path, self.headers.get("Authorization"), body.decode()))
            choice = {"message": {"content": state.answer}, "finish_reason": "stop"}
            data = json.dumps({"choices": [choice], "you_sent": self.headers["Authorization"]})
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data.encode())

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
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


def test_the_faster_tier_is_asked_for_only_when_the_file_says_so(service):
    assert Cloud().tier == ""
    Model.cloud(Cloud(service.url, "m", tier="priority"), KEY).complete(MESSAGES, SCHEMA)
    assert json.loads(service.requests[0][2])["service_tier"] == "priority"


def test_multimodal_decision_messages_serialize_for_chat_completions(service):
    from jumpseat.agent import prompt
    from jumpseat.model.client import encode_png

    image_url = encode_png(Image.new("RGB", (2000, 1000), color=(10, 20, 30)))
    messages = prompt.messages("what color is this?", [], "Open app: Safari", cloud=True, image_url=image_url)
    model = Model.cloud(service.cloud, KEY)
    assert model.complete(messages, SCHEMA) == "ok"

    body = json.loads(service.requests[0][2])
    content = body["messages"][-1]["content"]
    assert isinstance(content, list)
    assert content[0] == {"type": "image_url", "image_url": {"url": image_url}}
    assert content[1]["type"] == "text"
    assert "Open app: Safari" in content[1]["text"]

    import base64
    raw = base64.b64decode(content[0]["image_url"]["url"].removeprefix("data:image/png;base64,"))
    assert Image.open(io.BytesIO(raw)).size == (1280, 640)


def test_multimodal_decision_vision_unsupported_raises_friendly_error():
    from jumpseat.agent import prompt
    from jumpseat.model.client import encode_png

    class RejectVision(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            data = b'{"error":{"message":"This model does not support image_url inputs."}}'
            self.send_response(400)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RejectVision)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_port}/v1"
        model = Model.cloud(Cloud(url, "text-only-model", "minimal"), KEY)
        image_url = encode_png(Image.new("RGB", (100, 100)))
        messages = prompt.messages("describe it", [], "Open app: Safari", cloud=True, image_url=image_url)
        with pytest.raises(ModelError) as caught:
            model.complete(messages, SCHEMA)
        assert "screenshots" in str(caught.value)
        assert "vision" in str(caught.value)
    finally:
        httpd.shutdown()
        httpd.server_close()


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


# The key


def pipe(monkeypatch, data):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data), encoding="utf-8"))


def test_the_key_command_stores_a_piped_key_and_replaces_it(keychain, monkeypatch, capfd):
    for value in ("old-key", KEY):
        pipe(monkeypatch, value.encode() + b"\n")
        assert cli.main(["key"]) == 0
    assert keychain.items() == {GOOGLE: KEY} and key.read(GOOGLE) == KEY
    out, err = capfd.readouterr()
    assert GOOGLE in out and KEY not in out + err and "old-key" not in out + err


def test_a_terminal_that_would_show_the_key_is_refused(keychain, monkeypatch, capsys):
    import getpass
    import warnings

    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("getpass.getpass",
                        lambda prompt: warnings.warn("echo", getpass.GetPassWarning, stacklevel=1))
    assert cli.main(["key"]) == 1
    assert "can’t hide" in capsys.readouterr().err and not keychain.calls()


@pytest.mark.parametrize("bad", ["", 'se"cret', "secret" * 400])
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
    with pytest.raises(ModelError, match="no key for other.example:8443 yet.*jumpseat key"):
        app.ChosenModel().start()
    key.store("other.example:8443", "theirs")
    assert key.read(GOOGLE) == KEY and key.read("other.example:8443") == "theirs"


def test_a_keychain_that_does_not_work_says_so_without_the_key(keychain):
    key.store(GOOGLE, "old-key")
    for name, work in (("update", lambda: key.store(GOOGLE, KEY)), ("get", lambda: key.read(GOOGLE)),
                       ("remove", lambda: key.delete(GOOGLE))):
        keychain.fails = {name: -51}
        with pytest.raises(ModelError, match="code -51") as caught:
            work()
        assert KEY not in repr(caught.value) and "old-key" not in repr(caught.value)


def test_after_a_python_update_the_key_can_be_replaced(keychain):
    key.store(GOOGLE, "old-key")
    keychain.python = 2
    for work in (key.has, key.read):
        with pytest.raises(key.Unreadable, match="Enter it again"):
            work(GOOGLE)
    key.store(GOOGLE, KEY)
    assert key.read(GOOGLE) == KEY


def test_a_locked_keychain_keeps_the_key(keychain):
    key.store(GOOGLE, "old-key")
    keychain.fails = {"get": keychain.LOCKED}
    with pytest.raises(ModelError):
        key.store(GOOGLE, KEY)
    with pytest.raises(ModelError, match="locked"):
        key.read(GOOGLE)
    assert keychain.items() == {GOOGLE: "old-key"}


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
    with pytest.raises(ModelError, match="jumpseat key"):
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


def test_chosen_model_lifecycle_local_cloud_and_4b_9b_swap(keychain, monkeypatch, config):
    key.store(GOOGLE, KEY)
    events = []

    class FakeServer:
        def __init__(self, model=None):
            self.model = model
            events.append(("init", model))

        def start(self):
            events.append(("start", self.model))
            return f"http://127.0.0.1:{9000 if self.model == '9b' else 4000}"

        def stop(self):
            events.append(("stop", self.model))

    monkeypatch.setattr(server, "ModelServer", FakeServer)
    chosen = app.ChosenModel()

    # Start in Cloud -> no local server.
    write(config, 'use = "cloud"\n')
    assert chosen.start()._url == Cloud().address
    assert events == []

    # Cloud -> Local (4b default) -> starts local server.
    write(config, 'use = "local"\n[local]\nmodel = "4b"\n')
    assert chosen.start()._url == "http://127.0.0.1:4000"
    assert events == [("init", None), ("start", None)]

    # Same 4b again -> reuses existing server.
    assert chosen.start()._url == "http://127.0.0.1:4000"
    assert events == [("init", None), ("start", None), ("start", None)]

    # 4b -> 9b -> stops old server and starts new 9b server.
    write(config, 'use = "local"\n[local]\nmodel = "9b"\n')
    assert chosen.start()._url == "http://127.0.0.1:9000"
    assert events[-3:] == [("stop", None), ("init", "9b"), ("start", "9b")]

    # 9b -> 4b -> stops 9b server and starts 4b server.
    write(config, 'use = "local"\n[local]\nmodel = "4b"\n')
    assert chosen.start()._url == "http://127.0.0.1:4000"
    assert events[-3:] == [("stop", "9b"), ("init", None), ("start", None)]

    # JUMPSEAT_MODEL env overrides config [local].model.
    monkeypatch.setenv("JUMPSEAT_MODEL", "9b")
    assert chosen.start()._url == "http://127.0.0.1:4000"  # env requested 9b, swapped!
    assert events[-3:] == [("stop", None), ("init", None), ("start", None)]
    monkeypatch.delenv("JUMPSEAT_MODEL")

    # Local -> Cloud -> stops local server cleanly.
    write(config, 'use = "cloud"\n')
    assert chosen.start()._url == Cloud().address
    assert events[-1] == ("stop", None)


def test_custom_path_key_cli_uses_same_account_as_model(keychain, config, monkeypatch):
    key.store("openrouter.ai", "named")
    write(config, '[cloud]\naddress = "https://openrouter.ai/other"\n')
    pipe(monkeypatch, b"custom")
    assert cli.main(["key"]) == 0
    assert key.read("custom:openrouter.ai") == "custom"
    assert cli.main(["logout"]) == 0
    assert not key.has("custom:openrouter.ai")
    assert key.read("openrouter.ai") == "named"

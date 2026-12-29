"""How the evals reach a model (evals/real/service.py), against a fake service on this machine and a fake Keychain."""
import json
import sys
import threading
import time
from argparse import Namespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.real import run, service
from jumpseat.agent import loop
from jumpseat.agent.prompt import messages, observation
from jumpseat.model import key
from jumpseat.model.client import Model, ModelError
from jumpseat.types import Capture, DesktopError, Element, Line, Observation, Rect, StopToken

KEY = "AIza-secret_123"
MESSAGES = [{"role": "user", "content": "Hi"}]


def reply(content="ok", status=200):
    if status != 200:
        return status, content.encode()
    body = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}], "model": "/cache/Holo-9.gguf",
            "usage": {"prompt_tokens": 100, "total_tokens": 130}}
    return status, json.dumps(body).encode()


DAILY = reply('{"quotaId": "RequestsPerDayPerProject", "retryDelay": "5s"}', 429)


def action(tool, **rest):
    return reply(json.dumps({"thought": "", "tool_call": {"tool_name": tool, **rest}, "request_complete": False}))


@pytest.fixture
def fake():
    """Answers from `replies`, the last one for good."""
    state = SimpleNamespace(replies=[reply()], bodies=[], keys=[])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            state.keys.append(self.headers.get("Authorization"))
            status, data = state.replies.pop(0) if len(state.replies) > 1 else state.replies[0]
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
    state.host = f"127.0.0.1:{httpd.server_port}"
    state.url = f"http://{state.host}"
    yield state
    httpd.shutdown()


@pytest.fixture
def cloud(fake, config, keychain):
    """The user's settings name the fake service."""
    config.parent.mkdir()
    config.write_text(f'[cloud]\naddress = "{fake.url}/v1"\nmodel = "theirs"\n[never]\napps = ["Safari"]\n')
    key.store(fake.host, KEY)
    return fake


@pytest.fixture
def waits(monkeypatch):
    """The seconds that would have been waited."""
    asked = []

    def wait(self, seconds, stop):
        asked.append(seconds)
        time.sleep(0.02)

    monkeypatch.setattr(Model, "_wait", wait)
    return asked


def args(url=None, model=""):
    return Namespace(url=url, model=model)


# Which model


def test_the_settings_choose_the_service(cloud, config, capsys):
    before = config.read_text()
    with service.chosen(args()) as model:
        assert model.complete(MESSAGES, {}) == "ok"
    with service.chosen(args(model="another")) as other:
        other.complete(MESSAGES, {})
    assert [b["model"] for b in cloud.bodies] == ["theirs", "another"]
    assert cloud.keys == [f"Bearer {KEY}"] * 2 and config.read_text() == before
    report = other.report()
    assert (report["model"], report["service"], report["stopped"]) == ("another", cloud.host, "")
    assert report["calls"]["number"] == 1 and report["calls"]["tokens_in"] == 100 and report["calls"]["tokens_out"] == 30
    said = "".join(capsys.readouterr()) + json.dumps(report)
    assert KEY not in said and "Safari" not in said and "1 calls" in said


def test_a_url_needs_neither_settings_nor_keychain(fake, config, keychain):
    with service.chosen(args(fake.url)) as model:
        model.complete(MESSAGES, {})
    assert model.report()["model"] == "Holo-9" and model.report()["service"] == fake.url
    assert "chat_template_kwargs" in fake.bodies[0] and fake.keys == [None]
    assert not config.exists() and not keychain.calls()
    with pytest.raises(SystemExit, match="--model"), service.chosen(args(fake.url, "x")):
        pass


# Limits and failures


def test_the_waiting_does_not_use_up_the_agents_time(cloud, monkeypatch, tmp_path):
    monkeypatch.setenv("JUMPSEAT_RUNS", str(tmp_path / "runs"))
    monkeypatch.setattr(Model, "_wait", lambda self, seconds, stop: time.sleep(0.6))
    cloud.replies = [reply("busy", 503), action("press_keys", keys="cmd+f"), action("finish")]
    with service.chosen(args()) as model:
        outcome = loop.Agent(Desk(), model, on_event=lambda e: None, confirm=lambda q: True, max_seconds=0.4).run("find")
    assert len(cloud.bodies) == 3 and "too long" not in outcome.message


@pytest.mark.parametrize("answer, over", [
    (reply("no", 401), True),
    (reply("API key not valid", 400), True),
    (reply("pay", 402), True),
    (DAILY, True),
    (reply("busy", 503), False),
])
def test_a_failing_service_is_noted_and_some_failures_end_the_run(cloud, waits, answer, over):
    cloud.replies = [answer]
    with service.chosen(args()) as model, pytest.raises(ModelError) as caught:
        model.complete(MESSAGES, {})
    assert model.failed == str(caught.value) and bool(model.over) == over
    assert len(cloud.bodies) == (model.tries if answer[0] == 503 else 1)


class Desk:
    """As much of a desktop as these tests need."""

    def __init__(self, *args):
        self.log, self.front_app, self.browser_open, self.tabs = [], "Safari", False, 1
        self.stop = StopToken()

    def observe(self):
        return Observation("Safari", "com.apple.Safari", "Start", [Element(1, "button", "Go", Rect(0, 0, 10, 10))],
                           outline=(Line(1),))

    def resolve_app(self, name):
        raise DesktopError("no apps here")

    def key(self, combo):
        raise DesktopError("no keys here")

    def reset(self, tabs, app):
        pass

    def shut(self):
        pass


def evaluate(monkeypatch, tmp_path, *more):
    monkeypatch.setenv("JUMPSEAT_RUNS", str(tmp_path / "runs"))
    monkeypatch.setattr(run, "TestMac", Desk)
    monkeypatch.setattr(run, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(sys, "argv", ["run", "--set", "user", *more])
    run.main()
    [file] = (tmp_path / "results").iterdir()
    return file, json.loads(file.read_text())


@pytest.mark.parametrize("answer", [reply("no", 401), DAILY])
def test_a_refused_key_or_a_used_up_day_ends_the_run_and_keeps_the_results(cloud, monkeypatch, tmp_path, capsys, answer):
    cloud.replies = [action("finish"), answer]
    file, report = evaluate(monkeypatch, tmp_path)
    assert len(report["tasks"]) == 2 and len(report["not_run"]) == len(run.USER) - 2
    assert not report["tasks"][0]["service_failure"] and report["tasks"][1]["service_failure"] == report["stopped"] != ""
    assert (report["model"], report["service"]) == ("theirs", cloud.host) and "-theirs-user" in file.name
    out = capsys.readouterr().out
    assert "STOPPED EARLY" in out and "1/1 (1 not judged" in out and KEY not in out + file.read_text()


# What may be sent


def screen(app):
    return messages("do it", [], observation(Observation(app, app, "A window", []), "1 button Go"))


PICTURE = Capture(Image.new("RGB", (10, 10)), (0, 0), 1)


def test_only_windows_of_allowed_apps_are_sent(cloud):
    cloud.replies = [reply('{"x": 1, "y": 1}')]
    with service.chosen(args(), frozenset({"Calculator"})) as model:
        model.complete(screen("Calculator"), {})
        assert len(cloud.bodies) == 1
        refused = [screen("Mail"), [*screen("Calculator"), {"role": "user", "content": "more"}],
                   [{"role": "user", "content": "<observation>\nThis window is off limits\nOpen app: Calculator\n"}]]
        for sent in refused:
            with pytest.raises(service.NotSent):
                model.complete(sent, {})
        with pytest.raises(service.NotSent, match="picture"):
            model.point(PICTURE, "Go")
    assert len(cloud.bodies) == 1 and not model.failed


def test_a_model_on_this_mac_may_see_everything_and_one_elsewhere_may_not(fake):
    fake.replies = [reply('{"x": 1, "y": 1}')]
    with service.chosen(args(fake.url), frozenset({"Calculator"})) as model:
        model.point(PICTURE, "Go")
    assert len(fake.bodies) == 1
    elsewhere = args("https://models.invalid")
    with service.chosen(elsewhere, frozenset({"Calculator"})) as model, pytest.raises(service.NotSent):
        model.point(PICTURE, "Go")  # refused before anything is sent


def test_measured_supports_chatgpt_responses_api_and_token_accounting(config, keychain, monkeypatch):
    from jumpseat.model import oauth

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            event = {
                "type": "response.completed",
                "response": {
                    "id": "r1",
                    "model": "gpt-6-luna",
                    "status": "completed",
                    "output": [{"type": "function_call", "name": "action", "arguments": '{"ok": true}'}],
                    "usage": {"input_tokens": 210, "output_tokens": 40, "total_tokens": 250},
                },
            }
            data = f"data: {json.dumps(event)}\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    try:
        config.parent.mkdir(exist_ok=True)
        config.write_text('[cloud]\naddress = "https://api.openai.com/v1"\nauth = "chatgpt"\nmodel = "gpt-6-luna"\n')
        session = oauth.ChatGPTSession(
            access_token="jwt-eval-secret",
            refresh_token="jwt-eval-refresh",
            client_id="oaiapp_eval",
            ext_agent_host_id="host-eval",
            expires_at=time.time() + 3600,
            scope=oauth.OPENAI_SCOPES,
        )
        key.store_blob(oauth.CHATGPT_ACCOUNT, session.to_record())

        real_chatgpt = service.Measured.chatgpt

        def redirected(cls, cloud_cfg, auth):
            m = real_chatgpt(cloud_cfg, auth)
            m._url = f"http://127.0.0.1:{httpd.server_port}"
            return m

        monkeypatch.setattr(service.Measured, "chatgpt", classmethod(redirected))
        with service.chosen(args(), frozenset({"Calculator"})) as model:
            assert json.loads(model.complete(screen("Calculator"), {})) == {"ok": True}
            with pytest.raises(service.NotSent):
                model.complete(screen("Mail"), {})
        report = model.report()
        assert report["calls"]["number"] == 1
        assert report["calls"]["tokens_in"] == 210 and report["calls"]["tokens_out"] == 40
        assert len(received) == 1
    finally:
        httpd.shutdown()
        httpd.server_close()

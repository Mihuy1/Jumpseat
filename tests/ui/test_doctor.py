"""`jumpseat doctor` against a fake service on this machine and a fake Keychain."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from jumpseat import cli
from jumpseat.model import key, server
from jumpseat.settings import Cloud
from jumpseat.ui import doctor

KEY = "AIza-secret_123"
real_check_permissions = doctor.check_permissions  # `this_mac` replaces it


@pytest.fixture(autouse=True)
def this_mac(monkeypatch):
    """What doctor asks macOS and the disk, answered here."""
    monkeypatch.setattr(doctor, "check_permissions",
                        lambda: [doctor.Check("Accessibility", True, "allowed")])
    monkeypatch.setattr(doctor, "check_speech", lambda _speech: doctor.Check("Speech", True, "downloaded"))
    monkeypatch.setattr(doctor, "available_gb", lambda: 2.0)


@pytest.fixture
def no_local(monkeypatch):
    def refuse(*args, **options):
        raise AssertionError("the local model was checked")

    for name in ("check_model", "check_server", "missing_model_files"):
        monkeypatch.setattr(doctor, name, refuse)
    monkeypatch.setattr(server, "ModelServer", refuse)
    monkeypatch.setattr(server, "find_binary", refuse)


@pytest.fixture
def service(config):
    """A service the settings point at. Its answers repeat the key, as a careless one might."""
    state = SimpleNamespace(requests=[], status=200)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state.requests.append((self.path, self.headers["Authorization"], json.loads(body)))
            choice = {"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}
            data = json.dumps({"choices": [choice], "sent": self.headers["Authorization"]})
            self.send_response(state.status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data.encode())

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
    state.host = f"127.0.0.1:{httpd.server_port}"
    state.cloud = Cloud(f"http://{state.host}/v1", "some-model", "minimal")
    write(config, f'[cloud]\naddress = "{state.cloud.address}"\nmodel = "some-model"\n')
    yield state
    httpd.shutdown()


def write(config, text):
    config.parent.mkdir(exist_ok=True)
    config.write_text(text)


def run(capsys):
    code = cli.main(["doctor"])
    out, err = capsys.readouterr()
    assert KEY not in out + err
    return code, out


def test_all_is_well_after_exactly_one_tiny_call(service, keychain, no_local, capsys):
    key.store(service.host, KEY)
    code, out = run(capsys)
    assert code == 0 and "Everything needed is in place." in out
    assert f"some-model at {service.host} answers" in out
    [(path, sent_key, body)] = service.requests
    assert (path, sent_key) == ("/v1/chat/completions", f"Bearer {KEY}")
    assert (body["model"], body["reasoning_effort"]) == ("some-model", "minimal")
    assert body["messages"] == doctor.TRY_MESSAGES


def test_a_service_that_is_not_there(keychain, no_local, config, capsys):
    write(config, '[cloud]\naddress = "http://127.0.0.1:9"')
    key.store("127.0.0.1:9", KEY)
    code, out = run(capsys)
    assert code == 1 and "I can’t reach 127.0.0.1:9" in out


def test_a_mistake_in_the_settings_is_told_and_the_rest_is_checked(service, keychain, no_local,
                                                                   config, capsys):
    write(config, f'use = "cloud"\n[cloud]\nmodel = 5\naddress = "{service.cloud.address}"\n')
    code, out = run(capsys)
    assert code == 1 and "FIX      Settings" in out and "Line 3 of " in out
    assert all(name in out for name in ("Accessibility", "Speech", "Memory"))
    assert not service.requests and not keychain.calls()


def test_local_is_checked_as_before_and_nothing_is_sent(service, keychain, monkeypatch, config):
    write(config, f'use = "local"\n[cloud]\naddress = "{service.cloud.address}"')
    monkeypatch.setattr(doctor, "check_model", lambda: doctor.Check("Model", True, "downloaded"))
    monkeypatch.setattr(doctor, "check_server",
                        lambda: doctor.Check("Model server", True, "version: 1"))
    checks = doctor.check_all()
    assert [c.name for c in checks] == [
        "Accessibility", "Model", "Model server", "Speech", "Memory"]
    assert (checks[-1].ok, checks[-1].detail, checks[-1].fix) == (
        False, "2.0 GB can be used now, about 5 GB needed",
        "Close some apps before starting, or everything will be slow.")
    assert not service.requests and not keychain.calls()


def test_local_9b_needs_more_memory_and_checks_9b_files(monkeypatch, config):
    write(config, 'use = "local"\n[local]\nmodel = "9b"\n')
    seen_models = []
    monkeypatch.setattr(
        "jumpseat.voice.native.cached",
        lambda pair: seen_models.append(pair) or False,
    )
    monkeypatch.setattr(doctor, "check_server",
                        lambda: doctor.Check("Model server", True, "version: 1"))
    checks = doctor.check_all()
    assert checks[-1].ok is False
    assert "about 8 GB needed" in checks[-1].detail
    assert all("9B" in name for _, name in seen_models)
    assert doctor.local_needed_gb("4b") == 5.0
    assert doctor.local_needed_gb("9b") == 8.0
    assert len(doctor.missing_model_files("4b")) == 2


def test_doctor_checks_chatgpt_auth_without_leaking_tokens(keychain, no_local, config,
                                                           monkeypatch, capsys):
    import time

    from jumpseat.model import oauth
    from jumpseat.model.client import Model

    write(config, '[cloud]\naddress = "https://api.openai.com/v1"\nauth = "chatgpt"\nmodel = "gpt-6-luna"\n')

    # Missing sign-in reports FIX with jumpseat login.
    code, out = run(capsys)
    assert code == 1 and "jumpseat login" in out

    # With a stored session, doctor sends one tiny Responses API SSE call.
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers.get("Authorization"), body))
            event = {
                "type": "response.completed",
                "response": {
                    "id": "r1",
                    "status": "completed",
                    "output": [{"type": "function_call", "name": "action", "arguments": '{"ok": true}'}],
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
        token = "jwt-doctor-secret-token"
        session = oauth.ChatGPTSession(
            access_token=token,
            refresh_token="jwt-doctor-refresh",
            client_id="oaiapp_doc",
            ext_agent_host_id="host-doc",
            expires_at=time.time() + 3600,
            scope=oauth.OPENAI_SCOPES,
        )
        key.store_blob(oauth.CHATGPT_ACCOUNT, session.to_record())

        real_chatgpt = Model.chatgpt

        def redirected(cls, service, auth):
            m = real_chatgpt(service, auth)
            m._url = f"http://127.0.0.1:{httpd.server_port}"
            return m

        monkeypatch.setattr(Model, "chatgpt", classmethod(redirected))
        code, out = run(capsys)
        assert code == 0 and "gpt-6-luna at api.openai.com (ChatGPT) answers" in out
        assert token not in out
        [(path, auth_hdr, body)] = received
        assert (path, auth_hdr) == ("/responses", f"Bearer {token}")
        assert body["store"] is False and body["stream"] is True
        assert body["input"] == doctor.TRY_MESSAGES
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_system_memory_uses_environment_override(config, monkeypatch):
    write(config, 'use = "local"\n[local]\nmodel = "4b"\n')
    monkeypatch.delenv("JUMPSEAT_MODEL_REPO", raising=False)
    monkeypatch.setenv("JUMPSEAT_MODEL", "9B")
    assert "8 GB needed" in doctor.check_system()[-1].detail


def test_memory_that_cannot_be_measured_says_so_in_its_state(monkeypatch):
    monkeypatch.setattr(doctor, "available_gb", lambda: None)
    memory = doctor.check_memory(5.0)
    assert (memory.state, memory.free_gb) == (doctor.CheckState.UNKNOWN, None)


def test_a_microphone_not_asked_about_yet_says_so_in_its_state(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "ApplicationServices",
                        SimpleNamespace(AXIsProcessTrusted=lambda: True))
    monkeypatch.setitem(sys.modules, "Quartz",
                        SimpleNamespace(CGPreflightScreenCaptureAccess=lambda: True))
    monkeypatch.setattr("jumpseat.voice.mic.permission", lambda: "unknown")
    microphone = real_check_permissions()[-1]
    assert (microphone.name, microphone.state) == ("Microphone", doctor.CheckState.WILL_ASK)

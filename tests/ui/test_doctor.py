"""`openskydive doctor` against a fake service on this machine and a fake Keychain."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from openskydive import cli
from openskydive.model import key, server
from openskydive.model.client import Model, ModelError
from openskydive.settings import Cloud
from openskydive.ui import doctor

KEY = "AIza-secret_123"


@pytest.fixture(autouse=True)
def this_mac(monkeypatch):
    """What doctor asks macOS and the disk, answered here."""
    monkeypatch.setattr(doctor, "check_permissions",
                        lambda: [doctor.Check("Accessibility", True, "allowed")])
    monkeypatch.setattr(doctor, "check_speech", lambda: doctor.Check("Speech", True, "downloaded"))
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
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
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


def test_without_a_key_nothing_is_sent(service, keychain, no_local, capsys):
    code, out = run(capsys)
    assert code == 1 and not service.requests
    assert f"some-model at {service.host}, not tried" in out
    assert f"There is no key for {service.host} yet" in out and "openskydive key" in out


def test_a_refused_key_is_told_in_the_words_of_the_client(service, keychain, no_local, capsys):
    service.status = 401
    with pytest.raises(ModelError) as said:
        Model.cloud(service.cloud, KEY).complete(doctor.TRY_MESSAGES, doctor.TRY_SCHEMA)
    key.store(service.host, KEY)
    service.requests.clear()
    code, out = run(capsys)
    assert code == 1 and len(service.requests) == 1
    assert "FIX" in out and str(said.value) in out and "Speech" in out


def test_a_service_that_is_not_there(keychain, no_local, config, capsys):
    write(config, '[cloud]\naddress = "http://127.0.0.1:9"')
    key.store("127.0.0.1:9", KEY)
    code, out = run(capsys)
    assert code == 1 and "Could not reach 127.0.0.1:9" in out


def test_a_mistake_in_the_settings_is_told_and_the_rest_is_checked(service, keychain, no_local,
                                                                   config, capsys):
    write(config, f'use = "cloud"\n[cloud]\nmodel = 5\naddress = "{service.cloud.address}"\n')
    code, out = run(capsys)
    assert code == 1 and "FIX      Settings" in out and "Line 3 of " in out
    assert all(name in out for name in ("Accessibility", "Speech", "Memory"))
    assert not service.requests and not keychain.calls()


def test_with_the_cloud_only_speech_needs_memory(service, keychain, no_local, monkeypatch, capsys):
    key.store(service.host, KEY)
    assert "ok       Memory" in run(capsys)[1]
    monkeypatch.setattr(doctor, "available_gb", lambda: 0.5)
    code, out = run(capsys)
    assert code == 0 and "warning  Memory" in out and "about 1 GB needed" in out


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

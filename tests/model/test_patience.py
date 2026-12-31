"""Giving up early on a cloud model that got lost in thought, against a pretend service that says when
the connection to it was closed."""
import json
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from jumpseat.model.client import Garbled, Model, ModelError
from jumpseat.settings import Cloud
from jumpseat.types import Stopped, StopToken

ACTION = '{"thought": "", "tool_call": {"tool_name": "click", "id": 1}, "request_complete": true}'


@pytest.fixture
def service():
    """Reads a question and answers after `delay` seconds, or never while it is None."""
    state = SimpleNamespace(delay=0.0, text="ok", finish="stop", bodies=[], closed=threading.Event())
    listening = socket.create_server(("127.0.0.1", 0))

    def serve(connection):
        with connection, connection.makefile("rb") as sent:
            length = 0
            while (line := sent.readline().strip()):
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":")[1])
            if not length:
                return
            state.bodies.append(json.loads(sent.read(length)))
            if state.delay is None:
                if not sent.read(1):  # nothing more comes: hung up
                    state.closed.set()
                return
            time.sleep(state.delay)
            body = json.dumps({"choices": [{"message": {"content": state.text},
                                            "finish_reason": state.finish}]}).encode()
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)

    def accept():
        while True:
            try:
                connection, _ = listening.accept()
            except OSError:
                return
            threading.Thread(target=serve, args=(connection,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    state.url = f"http://127.0.0.1:{listening.getsockname()[1]}"
    yield state
    listening.close()


def cloud(service, thinking="minimal", kind=Model, model="gemini-3.5-flash-lite"):
    return kind.cloud(Cloud(service.url, model, thinking), "key")


def ask(model, **options):
    return model.complete([{"role": "user", "content": "x"}], {}, **options)


def test_a_model_lost_in_thought_is_given_up_on_and_hung_up_on(service):
    service.delay = None
    began = time.monotonic()
    with pytest.raises(Garbled, match="too long to decide") as caught:
        ask(cloud(service), patience=0.2)
    assert 0.2 <= time.monotonic() - began < 1
    assert service.closed.wait(1)
    assert len(service.bodies) == 1  # asking again is up to the agent
    assert caught.value.__cause__ is None and caught.value.__context__ is None


def test_connecting_does_not_use_up_the_patience(service, monkeypatch):
    real, looked_up = socket.getaddrinfo, []

    def slow(host, *args, **options):
        looked_up.append(host)
        time.sleep(1.5)
        return real(host, *args, **options)

    monkeypatch.setattr(socket, "getaddrinfo", slow)
    service.url = service.url.replace("127.0.0.1", "localhost")  # an address is not looked up
    assert ask(cloud(service), patience=1) == "ok"
    assert looked_up


def test_stop_during_the_wait(service):
    service.delay = None
    stop = StopToken()
    threading.Timer(0.2, stop.stop, ["esc"]).start()
    began = time.monotonic()
    with pytest.raises(Stopped, match="esc"):
        ask(cloud(service), patience=5, stop=stop)
    assert time.monotonic() - began < 0.6 and service.closed.wait(1)


@pytest.mark.parametrize("thinking", ["", "high"])
def test_a_model_set_to_think_gets_the_time_and_keeps_its_setting(service, thinking):
    service.delay = 0.3
    assert ask(cloud(service, thinking), thinking="low", patience=0.1) == "ok"
    assert service.bodies[0].get("reasoning_effort", "") == thinking


def test_the_local_model_ignores_both(service):
    service.delay = 0.3
    assert ask(Model(service.url), thinking="low", patience=0.1) == "ok"
    assert "reasoning_effort" not in service.bodies[0]


def test_a_complete_answer_at_the_limit_counts(service):
    service.text, service.finish = ACTION, "length"
    assert ask(cloud(service)) == ACTION
    with pytest.raises(ModelError, match="cut off"):  # as it always was
        ask(Model(service.url))

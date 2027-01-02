"""Cloud connection lifetimes over real HTTP/1.1 sockets on loopback."""
import gc
import json
import socket
import ssl
import threading
import time
from collections import deque
from contextvars import ContextVar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from jumpseat.model import client
from jumpseat.model.client import Model, ModelError
from jumpseat.settings import Cloud
from jumpseat.types import Stopped, StopToken

CHAT = json.dumps({
    "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
}).encode()
SSE = ("data: " + json.dumps({
    "type": "response.completed",
    "response": {"output": [{"type": "function_call", "name": "action", "arguments": "{}"}]},
}) + "\n\ndata: [DONE]\n\n").encode()


@pytest.fixture
def service():
    state = SimpleNamespace(accepted=[], requests=[], warmed=[], replies=deque(), sent=threading.Event(),
                            release=threading.Event(), closed=threading.Event())

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_HEAD(self):
            state.warmed.append((self.client_address, self.headers.get("Authorization"),
                                 self.headers.get("Content-Length")))
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            state.requests.append((self.client_address, self.headers.get("Authorization"),
                                   self.headers.get("Cookie")))
            status, body = state.replies.popleft() if state.replies else (200, CHAT)
            if status == "hang up":
                self.close_connection = True
                return
            if status == "late end":
                self.send_response(200)
                self.send_header("Content-Length", str(len(SSE) + 2))
                self.end_headers()
                self.wfile.write(SSE)
                state.release.wait(5)
                self.wfile.write(b"\n\n")
                return
            self.send_response(status)
            open_stream = body is None or body == b""
            self.send_header("Content-Length", str(1000 if open_stream else len(body)))
            self.send_header("Set-Cookie", "session=private")
            self.end_headers()
            if body is None:
                self.wfile.write(SSE)
            elif body:
                self.wfile.write(body)
            if open_stream:
                state.sent.set()
                state.release.wait(5)

        def finish(self):
            super().finish()
            state.closed.set()

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        def get_request(self):
            conn, peer = super().get_request()
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            state.accepted.append(peer)
            return conn, peer

    with Server(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        state.url = f"http://127.0.0.1:{server.server_port}/v1"
        try:
            yield state
        finally:
            state.release.set()
            server.shutdown()
            thread.join()


def sign_in(service, monkeypatch, auth=None):
    monkeypatch.setattr("jumpseat.model.client._is_openai_address", lambda address: True)
    return Model.chatgpt(Cloud(service.url), auth or SimpleNamespace(access_token=lambda: "token"))


def until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def test_reuses_connection_for_busy_retry_next_decision_and_next_request(service, monkeypatch):
    model = Model.cloud(Cloud(service.url), "first")
    service.replies.extend([(503, b"busy"), (200, CHAT)])
    monkeypatch.setattr(model, "_wait", lambda seconds, stop: None)
    with model.connection_scope():
        assert model.complete([], {}) == "{}"
        assert model.tried == 2
        assert model.complete([], {}) == "{}"
        assert service.requests == [(service.accepted[0], "Bearer first", None)] * 3

    with model.connection_scope():
        assert model.complete([], {}) == "{}"
    assert model.complete([], {}) == "{}"
    assert len(service.accepted) == 1 and not service.closed.is_set()
    model.close()
    assert service.closed.wait(2)


def test_responses_reuses_connection_after_refresh_and_terminal_event(service, monkeypatch):
    class Auth:
        token = "old"

        def access_token(self):
            return self.token

        def refresh_after_unauthorized(self, token):
            assert token == "old"
            self.token = "new"

    monkeypatch.setattr("jumpseat.model.client._is_openai_address", lambda address: True)
    model = Model.chatgpt(Cloud(service.url), Auth())
    service.replies.extend([(401, b"expired"), (200, SSE), (200, SSE)])
    with model.connection_scope():
        assert model.complete([], {}) == "{}"
        assert model.complete([], {}) == "{}"
    assert len(service.accepted) == 1
    assert [request[1:] for request in service.requests] == [
        ("Bearer old", None), ("Bearer new", None), ("Bearer new", None),
    ]


@pytest.mark.parametrize("cancel", [True, False])
def test_unfinished_response_discards_connection(service, cancel):
    model = Model.cloud(Cloud(service.url), "key")
    service.replies.extend([(200, CHAT), (200, b""), (200, CHAT)])
    stop = StopToken()

    def cancel_request():
        if service.sent.wait(2):
            stop.stop("esc")

    with model.connection_scope():
        assert model.complete([], {}) == "{}"
        if cancel:
            thread = threading.Thread(target=cancel_request)
            thread.start()
            try:
                with pytest.raises(Stopped, match="esc"):
                    model.complete([], {}, stop=stop)
            finally:
                thread.join()
        else:
            model._timeout = 0.1
            with pytest.raises(ModelError, match="no complete answer"):
                model.complete([], {})
            model._timeout = 20
        assert model.complete([], {}) == "{}"
    first, second = service.accepted
    assert [request[0] for request in service.requests] == [first, first, second]


def test_completed_sse_does_not_wait_for_a_server_that_leaves_the_body_open(service, monkeypatch):
    monkeypatch.setattr("jumpseat.model.client._is_openai_address", lambda address: True)
    auth = SimpleNamespace(access_token=lambda: "token")
    model = Model.chatgpt(Cloud(service.url), auth)
    model._timeout = 0.5
    service.replies.extend([(200, None), (200, SSE)])
    with model.connection_scope():
        assert model.complete([], {}) == "{}"
        assert model.complete([], {}) == "{}"
    assert len(service.accepted) == 2
    service.release.set()
    assert service.closed.wait(2)  # the one left open was given up, not leaked


def test_a_stream_that_ends_late_is_drained_in_the_background(service, monkeypatch):
    monkeypatch.setattr(client, "DRAIN", 5)
    model = sign_in(service, monkeypatch)
    service.replies.extend([("late end", b""), (200, SSE)])
    assert model.complete([], {}) == "{}"
    assert model._kept.settling  # answered, though the body has not ended
    service.release.set()
    until(lambda: not model._kept.settling)
    assert model.complete([], {}) == "{}"
    assert len(service.accepted) == 1


@pytest.mark.parametrize("responses", [True, False])
def test_a_kept_connection_the_service_closed_is_replaced_once(service, monkeypatch, responses):
    model = sign_in(service, monkeypatch) if responses else Model.cloud(Cloud(service.url), "key")
    good = (200, SSE if responses else CHAT)
    service.replies.extend([good, ("hang up", b""), good, good])
    assert model.complete([], {}) == "{}"
    until(lambda: not model._kept.settling)
    assert model.complete([], {}) == "{}"
    assert model.tried == 2
    until(lambda: not model._kept.settling)
    assert model.complete([], {}) == "{}"
    first, second = service.accepted
    assert [request[0] for request in service.requests] == [first, first, second, second]


def test_a_new_connection_that_breaks_off_is_not_tried_again(service):
    service.replies.append(("hang up", b""))
    model = Model.cloud(Cloud(service.url), "key")
    with pytest.raises(ModelError, match="broke off"):
        model.complete([], {})
    assert len(service.requests) == 1


def test_a_connection_from_before_the_mac_slept_is_not_used(service, monkeypatch):
    model = Model.cloud(Cloud(service.url), "key")
    assert model.complete([], {}) == "{}"
    monkeypatch.setattr(client, "_wall_clock", lambda: time.time() + client.KEEPALIVE + 1)
    assert model.complete([], {}) == "{}"
    assert len(service.accepted) == 2


def test_close_ends_a_call_and_the_thread_and_can_be_repeated(service):
    model = Model.cloud(Cloud(service.url), "key")
    service.replies.append((200, b""))
    errors = []

    def ask():
        try:
            model.complete([], {})
        except ModelError as error:
            errors.append(str(error))

    asking = threading.Thread(target=ask)
    asking.start()
    assert service.sent.wait(2)
    model.close()
    model.close()
    asking.join(2)
    ask()
    assert errors == ["The connection to the model was closed."] * 2
    assert not model._kept._thread.is_alive() and len(service.requests) == 1
    Model.cloud(Cloud(service.url), "key").close()  # never used


def test_a_model_dropped_without_close_leaves_no_thread(service):
    model = Model.cloud(Cloud(service.url), "key")
    assert model.complete([], {}) == "{}"
    thread = model._kept._thread
    del model
    gc.collect()
    thread.join(2)
    assert not thread.is_alive() and service.closed.wait(2)


def test_work_on_the_loop_sees_the_callers_context():
    name = ContextVar("name", default="")
    name.set("caller")

    async def look():
        return name.get()

    transport = client._Transport()
    try:
        assert transport.run(look()) == "caller"
    finally:
        transport.close()


def test_warm_connects_without_the_key_and_the_first_decision_uses_it(service):
    model = Model.cloud(Cloud(service.url), "key")
    model.warm()
    assert model.complete([], {}) == "{}"
    [connection] = service.accepted
    assert service.warmed == [(connection, None, None)]
    assert service.requests == [(connection, "Bearer key", None)]


def test_warm_renews_the_sign_in_and_stays_silent_when_it_fails(service, monkeypatch, caplog):
    renewed = []

    def access_token():
        renewed.append(True)
        raise ModelError("Sign in again.")

    sign_in(service, monkeypatch, SimpleNamespace(access_token=access_token)).warm()
    assert renewed and len(service.warmed) == 1

    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    Model.cloud(Cloud(f"http://127.0.0.1:{port}/v1"), "key").warm()  # refused
    closed = Model.cloud(Cloud(service.url), "key")
    closed.close()
    closed.warm()
    Model(service.url).warm()  # the local model has nothing to warm
    assert len(service.accepted) == 1 and not caplog.records


def test_broken_encrypted_connection_retries_once_on_a_new_connection(service, monkeypatch):
    model = Model.cloud(Cloud(service.url), "key")
    clients = []
    real_post = httpx.AsyncClient.post

    async def flaky_post(self, *args, **kwargs):
        clients.append(self)
        if len(clients) == 2:
            raise ssl.SSLError("[SSL: SSLV3_ALERT_BAD_RECORD_MAC] ssl/tls alert bad record mac")
        return await real_post(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", flaky_post)
    with model.connection_scope():
        assert model.complete([], {}) == "{}"
        assert model.complete([], {}) == "{}"
        assert model.tried == 2

    assert clients[0] is clients[1]
    assert clients[2] is not clients[1]
    assert len(service.accepted) == 2
    assert [request[0] for request in service.requests] == [service.accepted[0], service.accepted[1]]


def test_responses_broken_encrypted_connection_retries_once_on_a_new_connection(service, monkeypatch):
    monkeypatch.setattr("jumpseat.model.client._is_openai_address", lambda address: True)
    auth = SimpleNamespace(access_token=lambda: "token")
    model = Model.chatgpt(Cloud(service.url), auth)
    service.replies.extend([(200, SSE), (200, SSE)])
    clients = []
    real_stream = httpx.AsyncClient.stream

    def flaky_stream(self, *args, **kwargs):
        clients.append(self)
        if len(clients) == 2:
            raise ssl.SSLError("[SSL: SSLV3_ALERT_BAD_RECORD_MAC] ssl/tls alert bad record mac")
        return real_stream(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "stream", flaky_stream)
    with model.connection_scope():
        assert model.complete([], {}) == "{}"
        assert model.complete([], {}) == "{}"
        assert model.tried == 2

    assert clients[0] is clients[1]
    assert clients[2] is not clients[1]
    assert len(service.accepted) == 2
    assert [request[0] for request in service.requests] == [service.accepted[0], service.accepted[1]]

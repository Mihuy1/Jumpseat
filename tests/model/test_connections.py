"""Cloud connection lifetimes over real HTTP/1.1 sockets on loopback."""
import json
import socket
import ssl
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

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
    state = SimpleNamespace(accepted=[], requests=[], replies=deque(), sent=threading.Event(),
                            release=threading.Event(), closed=threading.Event())

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            state.requests.append((self.client_address, self.headers.get("Authorization"),
                                   self.headers.get("Cookie")))
            status, body = state.replies.popleft() if state.replies else (200, CHAT)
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


def test_reuses_connection_for_busy_retry_and_next_decision(service, monkeypatch):
    model = Model.cloud(Cloud(service.url), "first")
    service.replies.extend([(503, b"busy"), (200, CHAT)])
    monkeypatch.setattr(model, "_wait", lambda seconds, stop: None)
    with model.connection_scope():
        assert model.complete([], {}) == "{}"
        assert model.tried == 2
        assert model.complete([], {}) == "{}"
        assert service.requests == [(service.accepted[0], "Bearer first", None)] * 3

    assert service.closed.wait(2)
    with model.connection_scope():
        assert model.complete([], {}) == "{}"
    assert len(service.accepted) == 2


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

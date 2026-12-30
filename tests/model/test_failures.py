"""A cloud model that fails: what the user is told, what is tried again, and how Esc ends it.
Against a fake service on this machine; waits are noted instead of slept where that is enough."""
import json
import socket
import ssl
import statistics
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from jumpseat.model import client
from jumpseat.model.client import Model, ModelError
from jumpseat.settings import Cloud
from jumpseat.types import Stopped, StopToken

KEY = "AIza-secret_123"
MESSAGES = [{"role": "user", "content": "Open app: Mail"}]
OK = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}


def reply(status=200, body=OK, headers=None):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    return status, headers or {}, data


def limit(delay=None, quota="GenerateRequestsPerMinutePerProjectPerModel-FreeTier"):
    """A 429 as Google words it."""
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [{"quotaId": quota}]}]
    if delay:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})
    return reply(429, [{"error": {"code": 429, "message": "SERVER-WORDS", "details": details}}])


DAILY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"


@pytest.fixture
def service():
    """Answers from `replies`, the last one for good. "trickle" never finishes, "hang up" says
    nothing."""
    state = SimpleNamespace(replies=[reply()], requests=0, asked=threading.Event(),
                            on_request=lambda: None, done=threading.Event())

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            state.requests += 1
            state.on_request()
            state.asked.set()
            answer = state.replies.pop(0) if len(state.replies) > 1 else state.replies[0]
            if answer == "hang up":
                return
            if answer == "trickle":
                self.send_response(200)
                self.end_headers()
                try:
                    while not state.done.wait(0.05):
                        self.wfile.write(b" ")
                except OSError:
                    return
                return
            status, headers, data = answer
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    state.host = f"127.0.0.1:{httpd.server_port}"
    state.url = f"http://{state.host}"
    state.elsewhere = state.url + "/elsewhere"
    yield state
    state.done.set()
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def waits(monkeypatch):
    """What would have been waited between tries."""
    noted = []
    monkeypatch.setattr(Model, "_wait", lambda self, seconds, stop: noted.append(seconds))
    return noted


def cloud(service, key=KEY):
    return Model.cloud(Cloud(service.url, "some-model", "minimal"), key)


def ask(model, **options):
    return model.complete(MESSAGES, {"type": "object"}, **options)


def everything(error):
    """All that a log or a traceback could show."""
    text, seen = "".join(traceback.format_exception(error)), error
    while seen is not None:
        text += repr(seen) + str(seen) + repr(getattr(seen, "__dict__", ""))
        seen = seen.__cause__ or seen.__context__
    return text


def failure(model, **options):
    """The message. It never has the key, the answer of the service, or the request with it."""
    with pytest.raises(ModelError) as caught:
        ask(model, **options)
    error = caught.value
    assert error.__cause__ is None and error.__context__ is None
    assert KEY not in everything(error) and "SERVER-WORDS" not in everything(error)
    return str(error)


# Busy


def test_a_busy_service_is_asked_twice_more_within_a_few_seconds(service, waits):
    service.replies = [reply(503, b"SERVER-WORDS")]
    assert failure(cloud(service)) == f"{service.host} is busy. Try again in a moment."
    assert service.requests == 3 and waits == [1.0, 3.0] and sum(waits) <= 5


@pytest.mark.parametrize("busy", [2])
def test_a_busy_service_that_then_answers(service, waits, busy):
    service.replies = [reply(503)] * busy + [reply()]
    assert ask(cloud(service)) == "ok"
    assert service.requests == busy + 1


# Too many calls


@pytest.mark.parametrize("answer, wait", [
    (reply(429, headers={"Retry-After": "7"}), 7),
    (reply(429, headers={"Retry-After": "0"}), 1),
    (limit("10s"), 10),
])
def test_a_wait_of_a_few_seconds_is_waited(service, waits, answer, wait):
    service.replies = [answer, reply()]
    assert ask(cloud(service)) == "ok"
    assert service.requests == 2 and waits == [wait]


def test_a_limit_that_stays_is_given_up_on(service, waits):
    service.replies = [limit("3s")]
    assert failure(cloud(service)) == (
        f"The limit for calls to {service.host} is reached. Try again in about 3 seconds.")
    assert service.requests == 3 and waits == [3, 3]


@pytest.mark.parametrize("delay, when", [
    ("40s", "in about 40 seconds"),
])
def test_a_longer_wait_is_told_instead(service, waits, delay, when):
    service.replies = [limit(delay)]
    assert failure(cloud(service)).endswith(f"Try again {when}.")
    assert service.requests == 1 and not waits


@pytest.mark.parametrize("headers, body", [
    ({}, b"\xff\xfe\x00SERVER-WORDS"),
    ({"Retry-After": "9" * 500}, b"{}"),
    ({"Retry-After": "Mon, 99 Foo 99999999999 99:99:99 GMT"}, b"{}"),
])
def test_without_a_usable_hint_it_is_said_in_general_terms(service, waits, headers, body):
    service.replies = [reply(429, body, headers)]
    assert failure(cloud(service)) == (
        f"The limit for calls to {service.host} is reached. Try again in a little while.")
    assert service.requests == 1 and not waits


@pytest.mark.parametrize("delay", ["17.3s"])
def test_a_used_up_day_is_not_tried_again(service, waits, delay):
    service.replies = [limit(delay, DAILY)]
    said = f"Today’s free limit at {service.host} is used up. Try again tomorrow."
    assert failure(cloud(service)) == said
    assert service.requests == 1 and not waits


# The bounds


def test_no_try_starts_late(service, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(client, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=time.sleep))
    waited = []
    monkeypatch.setattr(Model, "_wait", lambda self, seconds, stop: (
        waited.append(seconds), now.__setitem__(0, now[0] + seconds)))
    service.replies = [limit("10s")]
    model = cloud(service)
    model.tries = 10
    failure(model)
    assert service.requests == 3 and waited == [10, 10]  # a fourth would start after 30 s

    def slow_to_say_so():
        now[0] += 30

    service.requests, service.on_request, service.replies = 0, slow_to_say_so, [reply(503)]
    failure(model)
    assert service.requests == 1
    assert (model.latest_try, model._timeout) == (25, 20)  # so a call ends within 45 s


# Everything else


@pytest.mark.parametrize("status, body, message", [
    (401, b"", "{host} refused the key."),
    (400, [{"error": {"details": [{"reason": "API_KEY_INVALID"}]}}], "{host} refused the key."),
    (402, b"SERVER-WORDS", "The credit at {host} is used up."),
    (400, b"SERVER-WORDS", "{host} did not accept the request (400)."),
    (500, b"SERVER-WORDS", "{host} has a problem of its own (500)."),
])
def test_other_refusals_are_said_at_once(service, waits, status, body, message):
    service.replies = [reply(status, body)]
    assert failure(cloud(service)).startswith(message.format(host=service.host))
    assert service.requests == 1 and not waits


@pytest.mark.parametrize("status", [307])
def test_a_redirect_is_not_followed(service, status):
    service.replies = [reply(status, b"", {"Location": service.elsewhere}), reply()]
    assert "which is not followed" in failure(cloud(service))
    assert service.requests == 1


def test_an_answer_that_repeats_the_key_is_not_shown(service):
    for status in (200, 400, 401, 403, 429, 500):
        service.replies = [reply(status, f"SERVER-WORDS Bearer {KEY}".encode())]
        failure(cloud(service))


def test_an_answer_that_can_not_be_read(service):
    for body in (b"SERVER-WORDS", b"[]", b"[" * 100_000, {"choices": []}):
        service.replies = [reply(200, body)]
        assert failure(cloud(service)) == f"{service.host} sent an answer that could not be read."


# No answer


def names(monkeypatch, lookup):
    """No name is looked up for real."""
    real = socket.getaddrinfo

    def fake(host, *args, **options):
        if host in ("nowhere.invalid", b"nowhere.invalid"):
            return lookup()
        return real(host, *args, **options)

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    return Model.cloud(Cloud("https://nowhere.invalid/v1"), KEY)


def test_no_internet(monkeypatch):
    def unknown():
        raise socket.gaierror(socket.EAI_NONAME, "nodename nor servname provided")

    assert failure(names(monkeypatch, unknown)).startswith("I can’t reach nowhere.invalid.")


def test_an_answer_that_only_trickles_is_given_up_on(service, waits):
    service.replies = ["trickle"]
    model = cloud(service)
    assert model._timeout == 20
    model._timeout = 0.5
    began = time.monotonic()
    assert failure(model) == f"{service.host} gave no complete answer in 0.5 seconds. Try again."
    assert time.monotonic() - began < 5 and service.requests == 1


def test_a_broken_encrypted_connection_is_asked_once_more(service, monkeypatch):
    real_post = httpx.AsyncClient.post
    failures = [1]
    attempts = 0

    async def flaky_post(self, *args, **kwargs):
        nonlocal attempts
        attempts += 1
        if failures[0] > 0:
            failures[0] -= 1
            raise ssl.SSLError(f"[SSL: SSLV3_ALERT_BAD_RECORD_MAC] SERVER-WORDS {KEY}")
        return await real_post(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", flaky_post)
    model = cloud(service)
    assert ask(model) == "ok"
    assert attempts == 2 and model.tried == 2 and service.requests == 1

    attempts = 0
    failures[0] = 5
    assert failure(model) == (
        f"The connection to {service.host} broke off. Check your internet connection and try again."
    )
    assert attempts == 2 and model.tried == 2 and service.requests == 1


def test_esc_as_an_encrypted_connection_breaks_sends_no_retry(service, monkeypatch):
    stop = StopToken()
    attempts = 0

    async def broken_post(self, *args, **kwargs):
        nonlocal attempts
        attempts += 1
        stop.stop("esc")
        raise ssl.SSLError("[SSL: SSLV3_ALERT_BAD_RECORD_MAC] ssl/tls alert bad record mac")

    monkeypatch.setattr(httpx.AsyncClient, "post", broken_post)
    with pytest.raises(Stopped, match="esc"):
        ask(cloud(service), stop=stop)
    assert attempts == 1


# The local model stays as it was


@pytest.mark.parametrize("status", [503])
def test_the_local_model_is_not_asked_again(service, waits, status):
    service.replies = [reply(status, b"loading", {"Retry-After": "1"}), reply()]
    with pytest.raises(ModelError) as caught:
        ask(Model(service.url))
    assert str(caught.value) == f"The model server refused the request ({status}): loading"
    assert service.requests == 1 and not waits


# Esc and the pause


def until_stopped(model, ready):
    """Seconds from Esc, pressed once `ready` is set, until the call has ended."""
    stop, pressed = StopToken(), []

    def press():
        ready.wait(5)
        time.sleep(0.05)  # well into it
        pressed.append(time.monotonic())
        stop.stop("esc")

    thread = threading.Thread(target=press)
    thread.start()
    with pytest.raises(Stopped, match="esc"):
        ask(model, stop=stop)
    ended = time.monotonic()
    thread.join()
    ready.clear()
    return ended - pressed[0]


# The median of a few, because another program can hold up any one of them.


def test_esc_ends_a_call_at_once(service):
    service.replies = ["trickle"]
    took = [until_stopped(cloud(service), service.asked) for _ in range(5)]
    assert statistics.median(took) < 0.1, took


def test_esc_ends_a_wait_between_tries_at_once(service, monkeypatch):
    waiting, wait = threading.Event(), Model._wait

    def noted(self, seconds, stop):
        waiting.set()
        wait(self, seconds, stop)

    monkeypatch.setattr(Model, "_wait", noted)
    service.replies = [limit("10s")]
    took = [until_stopped(cloud(service), waiting) for _ in range(5)]
    assert statistics.median(took) < 0.1, took
    assert service.requests == 5  # none was asked again


def test_esc_does_not_wait_for_a_name_that_is_being_looked_up(monkeypatch):
    looking, release = threading.Event(), threading.Event()

    def hang():
        looking.set()
        release.wait(10)
        raise socket.gaierror(socket.EAI_AGAIN, "gave up")

    model = names(monkeypatch, hang)
    try:
        took = [until_stopped(model, looking) for _ in range(3)]
    finally:
        release.set()
    assert statistics.median(took) < 0.1, took


def test_after_esc_nothing_is_sent_or_waited_for(service):
    stop = StopToken()
    stop.stop("esc")
    with pytest.raises(Stopped, match="esc"):
        ask(cloud(service), stop=stop)
    assert service.requests == 0


@pytest.mark.parametrize("status", [503])
def test_esc_as_the_answer_arrives_counts_as_stopped(service, status):
    stop = StopToken()
    service.on_request, service.replies = lambda: stop.stop("esc"), [reply(status)]
    with pytest.raises(Stopped, match="esc"):
        ask(cloud(service), stop=stop)
    assert service.requests == 1


def test_a_pause_is_no_stop(service, monkeypatch):
    monkeypatch.setattr(client, "BUSY_WAITS", (0.05,))
    stop = StopToken()
    stop.pause(60)
    service.replies = [reply(503), reply()]
    model = cloud(service)
    model._wait(0.05, stop)
    assert ask(model, stop=stop) == "ok"


def test_a_look_up_that_hangs_does_not_keep_the_program_open():
    script = """
import socket, threading, time
from jumpseat.model.client import Model
from jumpseat.settings import Cloud
from jumpseat.types import Stopped, StopToken
socket.getaddrinfo = lambda *a, **k: time.sleep(30)
stop = StopToken()
threading.Timer(0.2, stop.stop, ["esc"]).start()
try:
    Model.cloud(Cloud("https://nowhere.invalid/v1"), "key").complete([], {}, stop=stop)
except Stopped:
    print("stopped")
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15, check=False)
    assert done.stdout == "stopped\n", done.stderr

"""OpenAI Responses API streaming client (Sign in with ChatGPT) against a fake local SSE server."""
import json
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PIL import Image

from jumpseat.agent import prompt
from jumpseat.model import client, key, oauth
from jumpseat.model.client import (
    CHATGPT_USAGE_LIMIT_CODE,
    Garbled,
    Model,
    ModelError,
    observe_streams,
)
from jumpseat.settings import Cloud
from jumpseat.types import Capture, Paused, Stopped, StopToken

ACCESS_TOKEN = "jwt-secret-access-token-123"
REFRESH_TOKEN = "jwt-secret-refresh-token-456"
MESSAGES = [
    {"role": "system", "content": "Decide one step."},
    {"role": "user", "content": "Open app: Mail"},
]


def sse_completed(name: str, arguments: dict, *, usage: dict | None = None,
                  model: str = "gpt-6-luna") -> list[str]:
    return [
        ": keep-alive",
        f"data: {json.dumps({'type': 'response.created', 'response': {'id': 'resp_1'}})}",
        f"data: {json.dumps({'type': 'response.function_call_arguments.delta', 'delta': '{'})}",
        "data: " + json.dumps({
            "type": "response.completed",
            "response": {
                "id": "resp_1",
                "model": model,
                "status": "completed",
                "output": [{
                    "type": "function_call",
                    "name": name,
                    "arguments": json.dumps(arguments),
                }],
                "usage": usage or {"input_tokens": 120, "output_tokens": 25, "total_tokens": 145},
            },
        }),
    ]


@pytest.fixture
def sse_service():
    """Fake OpenAI Responses + OAuth token endpoint."""
    state = SimpleNamespace(
        requests=[],
        token_requests=[],
        replies=[],
        refresh_status=200,
        refresh_payload={
            "access_token": "jwt-refreshed-access-789",
            "refresh_token": "jwt-refreshed-refresh-012",
            "expires_in": 3600,
            "scope": oauth.OPENAI_SCOPES,
        },
        asked=threading.Event(),
        before_event=lambda: None,  # around each event of "slow"
        after_event=lambda: None,
        done=threading.Event(),
    )

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/oauth/token":
                state.token_requests.append(raw.decode())
                data = json.dumps(state.refresh_payload).encode()
                self.send_response(state.refresh_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            state.requests.append((self.path, self.headers.get("Authorization"), json.loads(raw)))
            state.asked.set()
            item = state.replies.pop(0) if len(state.replies) > 1 else state.replies[0]
            if item == "slow":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for line in sse_completed("action", {"ok": True})[1:]:
                    state.before_event()
                    self.wfile.write((line + "\n\n").encode())
                    self.wfile.flush()
                    state.after_event()
                return
            if item == "trickle":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    while not state.done.wait(0.03):
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except OSError:
                    return
                return
            if isinstance(item, tuple):
                status, headers, body = item
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            # List of SSE event lines
            payload = ("\n\n".join(item) + "\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    state.url = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    state.done.set()
    httpd.shutdown()
    httpd.server_close()


def chatgpt_model(sse_service, keychain, *, model_name: str = "gpt-6-luna",
                  thinking: str = "minimal", expires_at: float | None = None,
                  tier: str = "") -> Model:
    session = oauth.ChatGPTSession(
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        client_id="oaiapp_test",
        ext_agent_host_id="host-test",
        expires_at=time.time() + 3600 if expires_at is None else expires_at,
        scope=oauth.OPENAI_SCOPES,
    )
    key.store_blob(oauth.CHATGPT_ACCOUNT, session.to_record())
    auth = oauth.ChatGPTAuth(session, token_url=f"{sse_service.url}/oauth/token")
    cloud = Cloud("https://api.openai.com/v1", model_name, thinking, tier, auth="chatgpt")
    model = Model.chatgpt(cloud, auth)
    model._url = sse_service.url
    return model


def everything(error: Exception) -> str:
    text, seen = "".join(traceback.format_exception(error)), error
    while seen is not None:
        text += repr(seen) + str(seen)
        seen = seen.__cause__ or seen.__context__
    return text


# Normal completion & multimodal point()


def test_responses_complete_streams_strict_function_call_and_adapts_reasoning(sse_service, keychain):
    action_obj = {"thought": "", "tool_call": {"tool_name": "click", "id": 1}, "request_complete": False}
    sse_service.replies = [sse_completed("action", action_obj)]
    schema = prompt.schema(ids=frozenset({1, 2}), cloud=True)

    model = chatgpt_model(sse_service, keychain, model_name="gpt-6-luna", thinking="minimal")
    out = model.complete(MESSAGES, schema)
    assert json.loads(out) == action_obj

    path, auth_hdr, body = sse_service.requests[-1]
    assert path == "/responses"
    assert auth_hdr == f"Bearer {ACCESS_TOKEN}"
    assert body["model"] == "gpt-6-luna"
    assert body["input"] == MESSAGES
    assert body["stream"] is True
    assert body["store"] is False
    assert body["max_output_tokens"] == 2000
    assert body["reasoning"] == {"effort": "none"}
    assert "temperature" not in body
    assert body["parallel_tool_calls"] is False
    assert body["tool_choice"] == {"type": "function", "name": "action"}
    assert len(body["tools"]) == 1
    tool = body["tools"][0]
    assert (tool["type"], tool["name"], tool["strict"]) == ("function", "action", True)
    assert tool["parameters"]["additionalProperties"] is False

    # Escalation on a retry overrides reasoning.effort cleanly.
    sse_service.replies = [sse_completed("action", action_obj)]
    model.complete(MESSAGES, schema, thinking="low")
    assert sse_service.requests[-1][2]["reasoning"] == {"effort": "low"}

    # Non-reasoning OpenAI model omits reasoning completely.
    m41 = chatgpt_model(sse_service, keychain, model_name="gpt-4.1", thinking="minimal")
    sse_service.replies = [sse_completed("action", action_obj)]
    m41.complete(MESSAGES, schema)
    assert "reasoning" not in sse_service.requests[-1][2]
    assert "service_tier" not in sse_service.requests[-1][2]

    # Fast mode (tier="priority") forwards service_tier="priority" on /responses.
    fast = chatgpt_model(sse_service, keychain, model_name="gpt-6-luna", tier="priority")
    sse_service.replies = [sse_completed("action", action_obj)]
    fast.complete(MESSAGES, schema)
    assert sse_service.requests[-1][2]["service_tier"] == "priority"


def test_responses_point_converts_multimodal_input_image_and_input_text(sse_service, keychain):
    sse_service.replies = [sse_completed("point", {"x": 500, "y": 250})]
    model = chatgpt_model(sse_service, keychain)
    x, y = model.point(Capture(Image.new("RGB", (200, 100)), (10, 20), 1), "Save button")
    assert (x, y) == (110.0, 45.0)

    _, _, body = sse_service.requests[-1]
    assert body["tool_choice"] == {"type": "function", "name": "point"}
    assert body["tools"][0]["parameters"] == {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
        "required": ["x", "y"],
        "additionalProperties": False,
    }
    content = body["input"][0]["content"]
    assert content[0]["type"] == "input_image"
    assert isinstance(content[0]["image_url"], str)
    assert content[0]["image_url"].startswith("data:image/png;base64,")
    assert content[1]["type"] == "input_text"
    assert "Save button" in content[1]["text"]


def test_responses_complete_serializes_multimodal_decision_and_handles_vision_unsupported(sse_service, keychain):
    from jumpseat.model.client import encode_png

    action_obj = {
        "thought": "Answer from screenshot.",
        "tool_call": {"tool_name": "answer", "content": "Blue."},
        "request_complete": True,
    }
    sse_service.replies = [sse_completed("action", action_obj)]
    schema = prompt.schema(ids=frozenset({1}), cloud=True)
    image_url = encode_png(Image.new("RGB", (2000, 1000), color=(0, 0, 255)))
    messages = prompt.messages("what color?", [], "Open app: Safari", cloud=True, image_url=image_url)

    model = chatgpt_model(sse_service, keychain)
    assert json.loads(model.complete(messages, schema)) == action_obj

    content = sse_service.requests[-1][2]["input"][-1]["content"]
    assert content[0] == {"type": "input_image", "image_url": image_url}
    assert content[1]["type"] == "input_text"
    assert "Open app: Safari" in content[1]["text"]

    import base64
    import io
    raw = base64.b64decode(content[0]["image_url"].removeprefix("data:image/png;base64,"))
    assert Image.open(io.BytesIO(raw)).size == (1280, 640)

    # Vision-unsupported SSE error surfaces friendly ModelError.
    sse_service.replies = [[
        "data: " + json.dumps({
            "type": "response.failed",
            "response": {"error": {"code": "invalid_request_error", "message": "This model does not support vision inputs."}},
        })
    ]]
    with pytest.raises(ModelError) as caught:
        model.complete(messages, schema)
    assert "screenshots" in str(caught.value)
    assert "vision" in str(caught.value)


# Cancellation & timeouts


def test_esc_cancels_active_sse_stream_within_100ms(sse_service, keychain, esc_delay):
    sse_service.replies = ["trickle"]
    model = chatgpt_model(sse_service, keychain)
    assert esc_delay(lambda stop: model.complete(MESSAGES, {"type": "object"}, stop=stop),
                     sse_service.asked) < 0.1


def test_trickling_sse_stream_hits_wall_clock_timeout(sse_service, keychain):
    sse_service.replies = ["trickle"]
    model = chatgpt_model(sse_service, keychain)
    model._timeout = 0.4
    began = time.monotonic()
    with pytest.raises(ModelError, match="no complete answer in 0.4 seconds"):
        model.complete(MESSAGES, {"type": "object"})
    assert 0.35 <= time.monotonic() - began < 3.0


# SSE error & edge-case events


def test_sse_response_failed_and_error_events(sse_service, keychain):
    model = chatgpt_model(sse_service, keychain)

    # Plan cap in response.failed
    sse_service.replies = [[
        "data: " + json.dumps({
            "type": "response.failed",
            "response": {"error": {"code": CHATGPT_USAGE_LIMIT_CODE, "message": "SERVER-WORDS"}},
        })
    ]]
    with pytest.raises(ModelError, match="ChatGPT plan usage limit") as caught:
        model.complete(MESSAGES, {"type": "object"})
    assert "SERVER-WORDS" not in everything(caught.value)
    assert ACCESS_TOKEN not in everything(caught.value)

    # Plan cap in top-level error event
    sse_service.replies = [[
        "data: " + json.dumps({
            "type": "error",
            "code": CHATGPT_USAGE_LIMIT_CODE,
            "message": "SERVER-WORDS",
        })
    ]]
    with pytest.raises(ModelError, match="ChatGPT plan usage limit"):
        model.complete(MESSAGES, {"type": "object"})

    # Generic response.failed
    sse_service.replies = [[
        "data: " + json.dumps({
            "type": "response.failed",
            "response": {"error": {"code": "server_error", "message": "INTERNAL-DETAIL"}},
        })
    ]]
    with pytest.raises(ModelError, match="could not complete") as caught:
        model.complete(MESSAGES, {"type": "object"})
    assert "INTERNAL-DETAIL" not in everything(caught.value)


def test_sse_response_incomplete_and_truncated_stream(sse_service, keychain):
    model = chatgpt_model(sse_service, keychain)

    sse_service.replies = [[
        "data: " + json.dumps({
            "type": "response.incomplete",
            "response": {"incomplete_details": {"reason": "max_output_tokens"}},
        })
    ]]
    with pytest.raises(Garbled, match="cut off"):
        model.complete(MESSAGES, {"type": "object"})

    sse_service.replies = [[
        "data: " + json.dumps({
            "type": "response.incomplete",
            "response": {"incomplete_details": {"reason": "content_filter"}},
        })
    ]]
    with pytest.raises(ModelError, match="did not finish"):
        model.complete(MESSAGES, {"type": "object"})

    # Stream ends before response.completed
    sse_service.replies = [[
        f"data: {json.dumps({'type': 'response.created', 'response': {'id': 'r1'}})}",
    ]]
    with pytest.raises(ModelError, match="stopped answering before finishing"):
        model.complete(MESSAGES, {"type": "object"})


@pytest.mark.parametrize("output", [
    [],  # zero function calls
    [{"type": "function_call", "name": "wrong_tool", "arguments": "{}"}],
    [
        {"type": "function_call", "name": "action", "arguments": "{}"},
        {"type": "function_call", "name": "action", "arguments": "{}"},
    ],
    [{"type": "function_call", "name": "action", "arguments": "[1, 2]"}],
    [{"type": "function_call", "name": "action", "arguments": "not json"}],
])
def test_sse_unexpected_function_calls_are_rejected(sse_service, keychain, output):
    sse_service.replies = [[
        "data: " + json.dumps({
            "type": "response.completed",
            "response": {"id": "r1", "status": "completed", "output": output},
        })
    ]]
    model = chatgpt_model(sse_service, keychain)
    with pytest.raises(ModelError, match="could not be read"):
        model.complete(MESSAGES, {"type": "object"})


# Token refresh & HTTP 429 plan cap


def test_proactive_refresh_and_401_retry_once(sse_service, keychain):
    # 1. Expired token refreshes proactively before hitting /responses.
    sse_service.replies = [sse_completed("action", {"ok": True})]
    expired_model = chatgpt_model(sse_service, keychain, expires_at=time.time() - 10)
    assert json.loads(expired_model.complete(MESSAGES, {"type": "object"})) == {"ok": True}
    assert len(sse_service.token_requests) == 1
    assert sse_service.requests[-1][1] == "Bearer jwt-refreshed-access-789"

    # 2. HTTP 401 on a non-expired token refreshes once and retries once.
    sse_service.requests.clear()
    sse_service.token_requests.clear()
    sse_service.replies = [
        (401, {}, {"error": {"message": "token revoked"}}),
        sse_completed("action", {"ok": True}),
    ]
    live_model = chatgpt_model(sse_service, keychain)
    assert json.loads(live_model.complete(MESSAGES, {"type": "object"})) == {"ok": True}
    assert len(sse_service.token_requests) == 1
    assert [r[1] for r in sse_service.requests] == [
        f"Bearer {ACCESS_TOKEN}",
        "Bearer jwt-refreshed-access-789",
    ]

    # 3. Persistent 401 after refresh fails cleanly without looping.
    sse_service.requests.clear()
    sse_service.token_requests.clear()
    sse_service.replies = [(401, {}, {"error": {"message": "still invalid"}})]
    failing_model = chatgpt_model(sse_service, keychain)
    with pytest.raises(ModelError, match="jumpseat login") as caught:
        failing_model.complete(MESSAGES, {"type": "object"})
    assert len(sse_service.token_requests) == 1
    assert len(sse_service.requests) == 2
    assert ACCESS_TOKEN not in everything(caught.value)
    assert "jwt-refreshed-access-789" not in everything(caught.value)


def test_http_429_plan_cap_is_not_retried(sse_service, keychain, monkeypatch):
    waits = []
    monkeypatch.setattr(Model, "_wait", lambda self, s, stop: waits.append(s))
    sse_service.replies = [(
        429,
        {"Retry-After": "2"},
        {"error": {"code": CHATGPT_USAGE_LIMIT_CODE, "message": "SERVER-WORDS"}},
    )]
    model = chatgpt_model(sse_service, keychain)
    with pytest.raises(ModelError, match="ChatGPT plan usage limit") as caught:
        model.complete(MESSAGES, {"type": "object"})
    assert len(sse_service.requests) == 1 and not waits
    assert "SERVER-WORDS" not in everything(caught.value)


def test_compressed_plan_limit(sse_service, keychain):
    import gzip

    body = gzip.compress(json.dumps({"error": {"code": CHATGPT_USAGE_LIMIT_CODE}}).encode())
    sse_service.replies = [(429, {"Content-Encoding": "gzip"}, body)]
    with pytest.raises(ModelError, match="ChatGPT plan usage limit"):
        chatgpt_model(sse_service, keychain).complete(MESSAGES, {"type": "object"})


@pytest.mark.parametrize("event", ["[DONE]", "not-json", '{"type":"response.failed","response":1}'])
def test_bad_stream_terminates_without_a_call(sse_service, keychain, event):
    sse_service.replies = [["data: " + event, *sse_completed("action", {"ok": True})]]
    with pytest.raises(ModelError):
        chatgpt_model(sse_service, keychain).complete(MESSAGES, {"type": "object"})


def test_multiline_sse_across_chunks_with_history(sse_service, keychain):
    import asyncio

    import httpx

    model = chatgpt_model(sse_service, keychain)
    history = [*MESSAGES, {"role": "assistant", "content": "Previous action"},
               {"role": "user", "content": "Next window"}]
    sse_service.replies = [sse_completed("action", {"ok": True})]
    model.complete(history, {"type": "object"})
    assert sse_service.requests[-1][2]["input"] == history

    async def stream():
        event = sse_completed("action", {"ok": True})[-1].replace('", "', '",\r\ndata: "', 1)
        for byte in (event + "\r\n\r\n").encode():
            yield bytes([byte])

    response = httpx.Response(200, content=stream())
    result = asyncio.run(model._read_responses_sse(response, "action", "model"))
    assert json.loads(model._extract_text(result)) == {"ok": True}


def test_http_400_mentions_tier_only_when_service_tier_was_sent(sse_service, keychain):
    sse_service.replies = [(400, {}, {"error": {"message": "bad request"}})]
    fast = chatgpt_model(sse_service, keychain, tier="priority")
    with pytest.raises(ModelError) as fast_err:
        fast.complete(MESSAGES, {"type": "object"})
    assert "“tier” (Fast mode)" in str(fast_err.value)
    assert len(sse_service.requests) == 1

    sse_service.requests.clear()
    sse_service.replies = [(400, {}, {"error": {"message": "bad request"}})]
    plain = chatgpt_model(sse_service, keychain, tier="")
    with pytest.raises(ModelError) as plain_err:
        plain.complete(MESSAGES, {"type": "object"})
    assert "did not accept the request (400)" in str(plain_err.value)
    assert "tier" not in str(plain_err.value)
    assert "Fast mode" not in str(plain_err.value)
    assert len(sse_service.requests) == 1


def test_active_stream_can_outlast_idle_limit(sse_service, keychain, monkeypatch):
    """Three events, each 10 seconds after the last by the client's clock, which is set forward. The
    next one waits until the client has checked the idle limit since the one before."""
    ahead, received, checked = 0, threading.Event(), threading.Event()
    idle_limit, real_received = Model.stream_idle, client._Stream.received
    assert 10 < idle_limit < 30

    def before_event():
        nonlocal ahead
        ahead += 10
        received.clear()

    def after_event():
        received.wait(5)
        if ahead < 30:  # the last event ends the call
            checked.clear()
            checked.wait(5)

    def note_received(self, kind):
        real_received(self, kind)
        received.set()

    def limit(self):
        checked.set()
        return idle_limit

    monkeypatch.setattr(client, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + ahead))
    monkeypatch.setattr(client._Stream, "received", note_received)
    monkeypatch.setattr(Model, "stream_idle", property(limit))
    sse_service.before_event, sse_service.after_event = before_event, after_event
    sse_service.replies = ["slow"]
    model = chatgpt_model(sse_service, keychain)
    assert json.loads(model.complete(MESSAGES, {"type": "object"})) == {"ok": True}
    assert len(sse_service.requests) == 1 and ahead == 30


def test_idle_stream_retries_question_once_and_records_only_metadata(sse_service, keychain):
    sse_service.replies = ["trickle", sse_completed("action", {"secret": "private text"})]
    model = chatgpt_model(sse_service, keychain)
    model.stream_idle = 0.2
    events = []
    with model.connection_scope(), observe_streams(lambda kind, **info: events.append((kind, info))):
        assert json.loads(model.complete(MESSAGES, {"type": "object"})) == {"secret": "private text"}
    assert len(sse_service.requests) == 2
    assert sse_service.requests[0] == sse_service.requests[1]
    first, status, second = events
    assert first[1]["result"] == "idle_timeout" and first[1]["first_event_s"] is None
    assert first[1]["http_status"] == 200
    assert status[0] == "status" and "Retrying" in status[1]["text"]
    assert second[1]["result"] == "completed" and second[1]["attempt"] == 2
    assert second[1]["last_event"] == "response.completed"
    assert 0 <= second[1]["first_event_s"] <= second[1]["last_event_s"]
    assert "private text" not in repr(events) and ACCESS_TOKEN not in repr(events)


def test_second_idle_stream_stops(sse_service, keychain):
    sse_service.replies = ["trickle"]
    model = chatgpt_model(sse_service, keychain)
    model.stream_idle = 0.2
    with pytest.raises(ModelError, match="no new event"):
        model.complete(MESSAGES, {"type": "object"})
    assert len(sse_service.requests) == 2


def test_retry_shares_the_original_deadline(sse_service, keychain):
    sse_service.replies = ["trickle"]
    model = chatgpt_model(sse_service, keychain)
    model.stream_idle = 0.4
    model._timeout = 0.65
    results = []
    with (
        observe_streams(lambda kind, **info: results.append(info.get("result"))),
        pytest.raises(ModelError, match="no complete answer in 0.65 seconds"),
    ):
        model.complete(MESSAGES, {"type": "object"})
    assert results == ["idle_timeout", None, "deadline"]
    assert len(sse_service.requests) == 2


def test_stop_before_retry_sends_no_second_request(sse_service, keychain):
    sse_service.replies = ["trickle"]
    model = chatgpt_model(sse_service, keychain)
    model.stream_idle = 0.2
    stop = StopToken()
    with observe_streams(lambda kind, **info: stop.stop()), pytest.raises(Stopped):
        model.complete(MESSAGES, {"type": "object"}, stop=stop)
    assert len(sse_service.requests) == 1


def test_a_pause_before_the_retry_lets_the_screen_be_read_again(sse_service, keychain):
    sse_service.replies = ["trickle"]
    model = chatgpt_model(sse_service, keychain)
    model.stream_idle = 0.2
    stop = StopToken()
    with observe_streams(lambda kind, **info: stop.pause()), pytest.raises(Paused):
        model.complete(MESSAGES, {"type": "object"}, stop=stop)
    assert len(sse_service.requests) == 1


def test_all_tries_after_a_timeout_have_a_connection_of_their_own(sse_service, keychain, monkeypatch):
    sse_service.replies = ["trickle", (503, {}, {}), sse_completed("action", {"ok": True})]
    model = chatgpt_model(sse_service, keychain)
    model.stream_idle = 0.2
    monkeypatch.setattr(model, "_wait", lambda *_: None)
    fresh, real = [], model._http
    monkeypatch.setattr(model, "_http", lambda fresh_=False, **more: (fresh.append(more.get("fresh", fresh_)), real(**more))[1])
    assert json.loads(model.complete(MESSAGES, {"type": "object"})) == {"ok": True}
    assert fresh == [False, True, True]

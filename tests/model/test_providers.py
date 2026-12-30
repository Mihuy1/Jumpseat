"""Provider-specific cloud requests and strict JSON schema normalization."""
import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PIL import Image

from jumpseat.agent import prompt
from jumpseat.model.client import (
    CEREBRAS_MAX_ENUM_VALUES,
    CEREBRAS_MAX_SCHEMA_CHARS,
    OPENAI_MAX_ENUM_VALUES,
    POINT_SCHEMA,
    STRICT_STRIPPED,
    Model,
    ModelError,
    _enum_count,
    _schema_char_count,
    json_format,
    normalize_schema,
)
from jumpseat.settings import Cloud
from jumpseat.types import Capture
from jumpseat.ui import doctor

KEY = "test-secret-key"
MESSAGES = [{"role": "user", "content": "Open app: Mail"}]


@pytest.fixture
def service():
    state = SimpleNamespace(requests=[], answer='{"ok": true}')

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state.requests.append((self.path, self.headers.get("Authorization"), json.loads(body)))
            choice = {"message": {"content": state.answer}, "finish_reason": "stop"}
            data = json.dumps({"choices": [choice]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    state.url = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    httpd.shutdown()
    httpd.server_close()


def provider_model(service, address: str, model_name: str, thinking: str = "minimal",
                   tier: str = "") -> Model:
    """Real Cloud host/provider setup, redirected to the local fake server."""
    model = Model.cloud(Cloud(address, model_name, thinking, tier), KEY)
    model._url = service.url
    return model


def assert_strict_valid(node):
    """Recursively verify OpenAI / OpenRouter / Cerebras strict JSON schema invariants."""
    if isinstance(node, dict):
        assert "const" not in node
        assert not (STRICT_STRIPPED & node.keys())
        if "enum" in node:
            assert "type" in node
        if node.get("type") == "object":
            assert node.get("additionalProperties") is False
            if "properties" in node:
                assert node.get("required") == list(node["properties"])
        for value in node.values():
            assert_strict_valid(value)
    elif isinstance(node, list):
        for item in node:
            assert_strict_valid(item)


# Schema normalization


def test_normalize_schema_handles_const_enum_objects_and_does_not_mutate():
    raw = {
        "type": "object",
        "properties": {
            "tool": {"const": "click"},
            "flag_t": {"const": True},
            "flag_f": {"const": False},
            "num": {"const": 7},
            "way": {"enum": ["up", "down"]},
            "ids": {"enum": [1, 2, 3]},
            "bools": {"enum": [True, False]},
            "mixed_num": {"enum": [1, 2.5]},
            "text": {"type": "string", "minLength": 1, "maxLength": 200},
            "items": {"type": "array", "minItems": 1, "maxItems": 10,
                      "items": {"type": "integer", "minimum": 0, "maximum": 100}},
            "nested": {
                "type": "object",
                "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
                "required": ["a"],
            },
        },
        "required": ["tool"],
    }
    before = copy.deepcopy(raw)
    out = normalize_schema(raw)
    assert raw == before  # caller's dict is untouched
    assert_strict_valid(out)
    props = out["properties"]
    assert props["tool"] == {"type": "string", "enum": ["click"]}
    assert props["flag_t"] == {"type": "boolean", "enum": [True]}
    assert props["flag_f"] == {"type": "boolean", "enum": [False]}
    assert props["num"] == {"type": "integer", "enum": [7]}
    assert props["way"] == {"type": "string", "enum": ["up", "down"]}
    assert props["ids"] == {"type": "integer", "enum": [1, 2, 3]}
    assert props["bools"] == {"type": "boolean", "enum": [True, False]}
    assert props["mixed_num"] == {"type": "number", "enum": [1, 2.5]}
    assert props["text"] == {"type": "string"}
    assert props["items"] == {"type": "array", "items": {"type": "integer"}}
    assert props["nested"]["additionalProperties"] is False
    assert props["nested"]["required"] == ["a", "b"]
    assert out["additionalProperties"] is False
    assert out["required"] == list(props)


def test_normalize_full_agent_schema_and_point_schema():
    agent_schema = prompt.schema(ids=frozenset({1, 2, 3}), sliders=frozenset({2}),
                                 draws=True, cloud=True)
    before = copy.deepcopy(agent_schema)
    normalized = normalize_schema(agent_schema)
    assert agent_schema == before
    assert_strict_valid(normalized)

    point_before = copy.deepcopy(POINT_SCHEMA)
    norm_point = normalize_schema(POINT_SCHEMA)
    assert POINT_SCHEMA == point_before
    assert norm_point == {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
        "required": ["x", "y"],
        "additionalProperties": False,
    }

    branches = normalized["properties"]["tool_call"]["anyOf"]
    answer, = [b for b in branches if b["properties"]["tool_name"]["enum"] == ["answer"]]
    finish, = [b for b in branches if b["properties"]["tool_name"]["enum"] == ["finish"]]
    assert answer["required"] == ["tool_name", "content", "marks", "summary"]
    assert finish["required"] == ["tool_name", "summary"]


# Schema size / enum-count guards (Cerebras, OpenAI, OpenRouter)


def test_cerebras_keeps_medium_integer_enums_and_relaxes_large_pages():
    # 60 visible IDs (~270 enum values) fits well under Cerebras's 500-enum and 5,000-char limits.
    medium = prompt.schema(ids=frozenset(range(1, 61)), sliders=frozenset({2}),
                           draws=True, cloud=True)
    medium_fmt = json_format("action", medium, provider="cerebras")
    assert medium_fmt["json_schema"]["strict"] is True
    medium_schema = medium_fmt["json_schema"]["schema"]
    assert _schema_char_count(medium_schema) <= CEREBRAS_MAX_SCHEMA_CHARS
    assert _enum_count(medium_schema) <= CEREBRAS_MAX_ENUM_VALUES
    medium_tools = {t["properties"]["tool_name"]["enum"][0]: t
                    for t in medium_schema["properties"]["tool_call"]["anyOf"]}
    assert medium_tools["click"]["properties"]["id"] == {
        "type": "integer",
        "enum": list(range(1, 61)),
    }

    large = prompt.schema(ids=frozenset(range(1, 200)), sliders=frozenset({10, 20}),
                          draws=True, cloud=True)
    cerebras_fmt = json_format("action", large, provider="cerebras")
    cerebras_schema = cerebras_fmt["json_schema"]["schema"]
    assert_strict_valid(cerebras_schema)
    assert _schema_char_count(cerebras_schema) <= CEREBRAS_MAX_SCHEMA_CHARS
    assert _enum_count(cerebras_schema) <= CEREBRAS_MAX_ENUM_VALUES
    tools = {t["properties"]["tool_name"]["enum"][0]: t
             for t in cerebras_schema["properties"]["tool_call"]["anyOf"]}
    # Integer ID enums relaxed, string/boolean enums preserved.
    assert tools["click"]["properties"]["id"] == {"type": "integer"}
    assert tools["scroll"]["properties"]["id"] == {"type": "integer"}
    assert tools["scroll"]["properties"]["direction"] == {"type": "string", "enum": ["up", "down"]}
    assert tools["type_in_field"]["properties"]["existing"] == {"type": "string", "enum": ["replace", "add"]}

    # OpenAI and OpenRouter keep integer enums at 200 IDs (~830 enums <= 1,000).
    for provider in ("openai", "openrouter"):
        other = json_format("action", large, provider=provider)["json_schema"]["schema"]
        other_tools = {t["properties"]["tool_name"]["enum"][0]: t
                       for t in other["properties"]["tool_call"]["anyOf"]}
        assert other_tools["click"]["properties"]["id"]["enum"] == list(range(1, 200))


def test_openai_and_openrouter_relax_integer_enums_over_1000():
    huge = prompt.schema(ids=frozenset(range(1, 251)), sliders=frozenset({10}),
                         draws=True, cloud=True)
    assert _enum_count(normalize_schema(huge)) > OPENAI_MAX_ENUM_VALUES
    for provider in ("openai", "openrouter"):
        out = json_format("action", huge, provider=provider)["json_schema"]["schema"]
        assert_strict_valid(out)
        assert _enum_count(out) <= OPENAI_MAX_ENUM_VALUES
        tools = {t["properties"]["tool_name"]["enum"][0]: t
                 for t in out["properties"]["tool_call"]["anyOf"]}
        assert tools["click"]["properties"]["id"] == {"type": "integer"}
        assert tools["scroll"]["properties"]["direction"] == {"type": "string", "enum": ["up", "down"]}


def test_oversized_non_relaxable_schema_rejected_locally():
    # > 5,000 property-name chars cannot be reduced by relaxing integer enums.
    huge_props = {f"property_name_{i:04d}_padding": {"type": "string"} for i in range(250)}
    with pytest.raises(ModelError, match="too large for Cerebras"):
        json_format("action", {"type": "object", "properties": huge_props}, provider="cerebras")

    # > 1,000 string enum values cannot be reduced by relaxing integer enums.
    huge_strings = {"type": "object",
                    "properties": {"label": {"enum": [f"v{i}" for i in range(1005)]}}}
    with pytest.raises(ModelError, match="too many enum values"):
        json_format("action", huge_strings, provider="openai")


# Provider request bodies


def test_openai_request_parameters_and_strict_schema(service):
    schema = prompt.schema(ids=frozenset({1, 2}), cloud=True)

    # Default thinking="minimal" adapts to "none" for gpt-5.4 (which rejects "minimal"),
    # and temperature stays omitted on escalation to "low".
    m = provider_model(service, "https://api.openai.com/v1", "gpt-5.4", thinking="minimal")
    m.complete(MESSAGES, schema)
    _, auth, body = service.requests[-1]
    assert auth == f"Bearer {KEY}"
    assert body["max_completion_tokens"] == 2000
    assert "max_tokens" not in body
    assert "temperature" not in body
    assert body["reasoning_effort"] == "none"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert_strict_valid(body["response_format"]["json_schema"]["schema"])

    m.complete(MESSAGES, schema, thinking="low")
    body_raised = service.requests[-1][2]
    assert "temperature" not in body_raised
    assert body_raised["reasoning_effort"] == "low"

    # gpt-5 / gpt-5-mini / gpt-5-nano omit temperature even with thinking="", and accept "minimal".
    for model_name in ("gpt-5", "gpt-5-mini", "gpt-5-nano"):
        m_no_temp = provider_model(service, "https://api.openai.com/v1", model_name, thinking="")
        m_no_temp.complete(MESSAGES, schema)
        body_nt = service.requests[-1][2]
        assert "temperature" not in body_nt
        assert "reasoning_effort" not in body_nt

    m_gpt5 = provider_model(service, "https://api.openai.com/v1", "gpt-5-mini", thinking="minimal")
    m_gpt5.complete(MESSAGES, schema)
    body_g5 = service.requests[-1][2]
    assert body_g5["reasoning_effort"] == "minimal"
    assert "temperature" not in body_g5

    # o-series adapts "minimal" -> "low" and omits temperature.
    m_o3 = provider_model(service, "https://api.openai.com/v1", "o3-mini", thinking="minimal")
    m_o3.complete(MESSAGES, schema)
    body_o3 = service.requests[-1][2]
    assert body_o3["reasoning_effort"] == "low"
    assert "temperature" not in body_o3

    # Non-reasoning OpenAI models (e.g. gpt-4o, gpt-4.1) never send reasoning_effort,
    # even with default thinking="minimal" or on second-try escalation from thinking="none".
    for model_name in ("gpt-4o", "gpt-4.1"):
        for initial in ("", "none", "minimal"):
            m_non = provider_model(service, "https://api.openai.com/v1", model_name, thinking=initial)
            m_non.complete(MESSAGES, schema)
            body_non = service.requests[-1][2]
            assert "temperature" not in body_non
            assert "reasoning_effort" not in body_non
            m_non.complete(MESSAGES, schema, thinking="low")
            body_retry = service.requests[-1][2]
            assert "temperature" not in body_retry
            assert "reasoning_effort" not in body_retry

    # point() also sends strict normalized POINT_SCHEMA and max_completion_tokens.
    m_low = provider_model(service, "https://api.openai.com/v1", "gpt-5.4", thinking="low")
    service.answer = '{"x": 500, "y": 500}'
    m_low.point(Capture(Image.new("RGB", (10, 10)), (0, 0), 1), "Save")
    body_pt = service.requests[-1][2]
    assert body_pt["max_completion_tokens"] == 2000
    assert "max_tokens" not in body_pt
    assert "temperature" not in body_pt
    assert body_pt["response_format"]["json_schema"]["strict"] is True
    assert body_pt["response_format"]["json_schema"]["schema"] == {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
        "required": ["x", "y"],
        "additionalProperties": False,
    }


def test_openrouter_request_parameters_and_strict_schema(service):
    schema = prompt.schema(ids=frozenset({1, 2}), cloud=True)

    # With active reasoning: provider.require_parameters, reasoning.effort, no temperature.
    m = provider_model(service, "https://openrouter.ai/api/v1", "anthropic/claude-sonnet-4.6",
                       thinking="low")
    m.complete(MESSAGES, schema)
    body = service.requests[-1][2]
    assert body["max_tokens"] == 2000
    assert "max_completion_tokens" not in body
    assert body["provider"] == {"require_parameters": True}
    assert body["reasoning"] == {"effort": "low"}
    assert "reasoning_effort" not in body
    assert "temperature" not in body
    assert body["response_format"]["json_schema"]["strict"] is True
    assert_strict_valid(body["response_format"]["json_schema"]["schema"])

    # OpenRouter openai/gpt-5.4 adapts "minimal" -> "none" and omits temperature so
    # require_parameters=true doesn't fail routing; escalation to "low" uses reasoning.effort.
    m_g54 = provider_model(service, "https://openrouter.ai/api/v1", "openai/gpt-5.4",
                           thinking="minimal")
    m_g54.complete(MESSAGES, schema)
    body_g54 = service.requests[-1][2]
    assert body_g54["reasoning"] == {"effort": "none"}
    assert "temperature" not in body_g54

    m_g54.complete(MESSAGES, schema, thinking="low")
    body_raised = service.requests[-1][2]
    assert body_raised["reasoning"] == {"effort": "low"}
    assert "reasoning_effort" not in body_raised
    assert "temperature" not in body_raised

    # Non-reasoning model on OpenRouter with thinking="none" keeps temperature=0; escalation omits it.
    m_none = provider_model(service, "https://openrouter.ai/api/v1", "google/gemini-2.5-flash",
                            thinking="none")
    m_none.complete(MESSAGES, schema)
    body_none = service.requests[-1][2]
    assert body_none["reasoning"] == {"effort": "none"}
    assert body_none["temperature"] == 0

    m_none.complete(MESSAGES, schema, thinking="low")
    body_none_raised = service.requests[-1][2]
    assert body_none_raised["reasoning"] == {"effort": "low"}
    assert "reasoning_effort" not in body_none_raised
    assert "temperature" not in body_none_raised

    # OpenRouter routing to openai/gpt-5-mini omits temperature even with thinking="".
    m_g5 = provider_model(service, "https://openrouter.ai/api/v1", "openai/gpt-5-mini", thinking="")
    m_g5.complete(MESSAGES, schema)
    body_g5 = service.requests[-1][2]
    assert "temperature" not in body_g5
    assert "reasoning" not in body_g5

    # OpenRouter routing to openai/gpt-4.1 drops unsupported reasoning effort (initial and retry).
    m_g41 = provider_model(service, "https://openrouter.ai/api/v1", "openai/gpt-4.1",
                           thinking="minimal")
    m_g41.complete(MESSAGES, schema)
    assert "reasoning" not in service.requests[-1][2]
    assert "temperature" not in service.requests[-1][2]
    m_g41.complete(MESSAGES, schema, thinking="low")
    assert "reasoning" not in service.requests[-1][2]
    assert "temperature" not in service.requests[-1][2]

    # With thinking="": no reasoning key, temperature=0 kept for models that accept it.
    m_off = provider_model(service, "https://openrouter.ai/api/v1", "google/gemini-2.5-flash",
                           thinking="")
    m_off.complete(MESSAGES, schema)
    body_off = service.requests[-1][2]
    assert "reasoning" not in body_off
    assert body_off["temperature"] == 0
    assert body_off["provider"] == {"require_parameters": True}


@pytest.mark.parametrize("address, model_name", [
    ("https://api.openai.com/v1", "future-model"),
    ("https://openrouter.ai/api/v1", "openai/future-model"),
])
def test_openai_omits_temperature_for_unknown_models(service, address, model_name):
    model = provider_model(service, address, model_name, thinking="")
    model.complete(MESSAGES, doctor.TRY_SCHEMA)
    assert "temperature" not in service.requests[-1][2]


def test_cerebras_request_parameters_and_effort_adaptation(service):
    schema = prompt.schema(ids=frozenset(range(1, 200)), cloud=True)
    # Default thinking="minimal" adapts to "low" on Cerebras (which rejects "minimal").
    m = provider_model(service, "https://api.cerebras.ai/v1", "gpt-oss-120b", thinking="minimal")
    m.complete(MESSAGES, schema)
    body = service.requests[-1][2]
    assert body["max_tokens"] == 2000
    assert body["temperature"] == 0
    assert body["reasoning_effort"] == "low"
    assert "provider" not in body
    assert body["response_format"]["json_schema"]["strict"] is True
    assert_strict_valid(body["response_format"]["json_schema"]["schema"])
    assert _schema_char_count(body["response_format"]["json_schema"]["schema"]) <= CEREBRAS_MAX_SCHEMA_CHARS
    assert _enum_count(body["response_format"]["json_schema"]["schema"]) <= CEREBRAS_MAX_ENUM_VALUES

    # thinking="none" omits reasoning_effort on Cerebras; "xhigh" clamps to "high".
    m_none = provider_model(service, "https://api.cerebras.ai/v1", "qwen-3.8-27b", thinking="none")
    m_none.complete(MESSAGES, schema)
    assert "reasoning_effort" not in service.requests[-1][2]

    m_xhigh = provider_model(service, "https://api.cerebras.ai/v1", "gpt-oss-120b", thinking="xhigh")
    m_xhigh.complete(MESSAGES, schema)
    assert service.requests[-1][2]["reasoning_effort"] == "high"


def test_google_gets_the_schema_with_only_its_fixed_values_rewritten(service):
    schema = prompt.schema(ids=frozenset({1, 2}), cloud=True)
    m = provider_model(service, "https://generativelanguage.googleapis.com/v1beta/openai",
                       "gemini-3.5-flash-lite", thinking="minimal", tier="priority")
    m.complete(MESSAGES, schema)
    body = service.requests[-1][2]
    assert body["max_tokens"] == 2000
    assert body["temperature"] == 0
    assert body["reasoning_effort"] == "minimal"
    assert body["service_tier"] == "priority"
    assert "strict" not in body["response_format"]["json_schema"]
    sent = body["response_format"]["json_schema"]["schema"]
    assert sent == json_format("action", schema, cloud=True)["json_schema"]["schema"]
    assert sent["properties"]["request_complete"] == schema["properties"]["request_complete"]


@pytest.mark.parametrize("address, model_name, expected_effort", [
    ("https://api.openai.com/v1", "gpt-5.4", "none"),
    ("https://openrouter.ai/api/v1", "anthropic/claude-sonnet-4.6", "minimal"),
    ("https://api.cerebras.ai/v1", "gpt-oss-120b", "low"),
])
def test_doctor_schema_is_strict_valid_for_cloud_providers(service, address, model_name,
                                                          expected_effort):
    m = provider_model(service, address, model_name, thinking="minimal")
    assert m.complete(doctor.TRY_MESSAGES, doctor.TRY_SCHEMA) == '{"ok": true}'
    body = service.requests[-1][2]
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    }
    if "openrouter.ai" in address:
        assert body["reasoning"] == {"effort": expected_effort}
    else:
        assert body["reasoning_effort"] == expected_effort


def test_vision_unsupported_400_gives_actionable_error_without_false_positives():
    import httpx

    m = Model.cloud(Cloud("https://api.cerebras.ai/v1", "gpt-oss-120b", "low"), KEY)
    for message in (
        "This model does not support image_url inputs.",
        "Image inputs are not supported by this model.",
        "Vision is not supported for gpt-oss-120b.",
        "Images are not supported.",
        "Unsupported content type: image_url",
    ):
        response = httpx.Response(400, json={"error": {"message": message}})
        error = m._refused(response)
        assert "screenshots" in str(error)
        assert "vision" in str(error)

    for message in (
        "Invalid revision parameter.",
        "Unsupported image input format.",
        "This model does not support image sizes above 10 MB.",
        "Invalid image_url: could not decode base64 payload.",
    ):
        response = httpx.Response(400, json={"error": {"message": message}})
        error = m._refused(response)
        assert "screenshots" not in str(error)
        assert "did not accept the request (400)" in str(error)


def test_list_service_models_gemini_and_cerebras():
    import json
    import threading
    import urllib.parse
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from jumpseat.model.client import list_service_models

    seen: list[tuple[str, dict[str, str]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
            if parsed.path == "/gemini/models":
                if self.headers.get("x-goog-api-key") != "AIza-test":
                    self.send_response(401)
                    self.end_headers()
                    return
                if qs.get("pageToken") == ["page-2"]:
                    body = {
                        "models": [
                            {
                                "name": "models/gemini-3.6-pro",
                                "supportedGenerationMethods": ["generateContent"],
                            },
                            {
                                "name": "models/gemini-3.5-flash-lite",  # duplicate across pages
                                "supportedGenerationMethods": ["generateContent"],
                            },
                        ]
                    }
                else:
                    body = {
                        "models": [
                            {
                                "name": "models/gemini-3.5-flash-lite",
                                "supportedGenerationMethods": ["generateContent", "countTokens"],
                            },
                            {
                                "name": "models/gemini-embedding-001",
                                "supportedGenerationMethods": ["embedContent"],
                            },
                            {
                                "name": "models/imagen-3.0",
                                "supportedGenerationMethods": ["predict"],
                            },
                        ],
                        "nextPageToken": "page-2",
                    }
            elif parsed.path == "/cerebras/models":
                if self.headers.get("authorization") != "Bearer csk-test":
                    self.send_response(401)
                    self.end_headers()
                    return
                body = {
                    "object": "list",
                    "data": [
                        {"id": "qwen-3.8-27b", "object": "model"},
                        {"id": "gpt-oss-120b", "object": "model"},
                        {"id": "gpt-oss-120b", "object": "model"},
                        {"id": "bad model with spaces", "object": "model"},
                    ],
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        gemini_models = list_service_models("gemini", "AIza-test", models_url=f"{base}/gemini/models")
        assert gemini_models == [
            ("gemini-3.5-flash-lite", "gemini-3.5-flash-lite"),
            ("gemini-3.6-pro", "gemini-3.6-pro"),
        ]
        # Key must be sent in header, never in URL query string.
        assert all("AIza-test" not in path for path, _ in seen)

        cerebras_models = list_service_models(
            "cerebras", "csk-test", models_url=f"{base}/cerebras/models"
        )
        assert cerebras_models == [
            ("qwen-3.8-27b", "qwen-3.8-27b"),
            ("gpt-oss-120b", "gpt-oss-120b"),
        ]

        # Auth failure raises ModelError; empty key and unsupported providers return [].
        with pytest.raises(ModelError, match="401"):
            list_service_models("gemini", "wrong", models_url=f"{base}/gemini/models")
        with pytest.raises(ModelError, match="401"):
            list_service_models("cerebras", "wrong", models_url=f"{base}/cerebras/models")
        assert list_service_models("cerebras", "", models_url=f"{base}/cerebras/models") == []
        assert list_service_models("openai", "sk-test") == []
    finally:
        server.shutdown()
        server.server_close()


def test_google_gets_tool_names_it_enforces_and_the_local_server_the_schema_as_it_is():
    made = prompt.schema(ids=frozenset({1, 2}), cloud=True)
    sent = json_format("action", made, cloud=True)["json_schema"]["schema"]
    tools = sent["properties"]["tool_call"]["anyOf"]
    assert {"type": "string", "enum": ["click"]} in [t["properties"]["tool_name"] for t in tools]
    assert "const" not in str(sent)
    assert json_format("action", made)["json_schema"]["schema"] is made

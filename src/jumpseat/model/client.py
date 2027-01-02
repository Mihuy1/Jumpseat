"""Talks to a model, on this Mac or in the cloud: one JSON answer under a schema, or one point in a
screenshot."""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import functools
import io
import itertools
import json
import logging
import math
import re
import socket
import ssl
import threading
import time
import weakref
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from PIL import Image

from ..diagnostics import redacted
from ..settings import Cloud, _is_openai_address
from ..types import Capture, Stopped, StopToken

# A second look at a full-resolution crop was measured and dropped: 16 of 20 hits instead of 19,
# in twice the time, because the crop hides which row a repeated icon belongs to.
OVERVIEW_WIDTH = 1280  # px
CLOUD_MAX_TOKENS = 2000  # thinking may count, and Google ignores the length limits in the schema
CUT_OFF_RETRY_TOKENS = 4000
BUSY_WAITS = (1.0, 3.0)  # seconds before the second and third try at a busy service
HARDLY = ("none", "minimal")  # thinking settings that a second try may raise
QUICK = "flash-lite"  # in the name of models that answer in 3 s or are lost; others may just need longer
KEEPALIVE = 90.0  # seconds an unused cloud connection is kept
DRAIN = 0.25  # seconds an answered stream may take to end, in the background, so that its connection can be reused
SETTLE = 0.05  # seconds to wait for a connection that is about to be free; a new one takes about as long
LONGEST_HINT = 7 * 24 * 3600  # seconds; a service that asks for more is not believed
STRICT_PROVIDERS = frozenset({"openai", "openrouter", "cerebras"})
STRICT_STRIPPED = frozenset({"maxLength", "minLength", "minItems", "maxItems", "minimum", "maximum"})
OPENAI_MAX_ENUM_VALUES = 1000
CEREBRAS_MAX_SCHEMA_CHARS = 5000
CEREBRAS_MAX_ENUM_VALUES = 500
CHATGPT_USAGE_LIMIT_CODE = "subscription_sharing_usage_limit_exceeded"
CHATGPT_USAGE_LIMIT_MESSAGE = (
    "Your ChatGPT plan usage limit for Jumpseat has been reached. Check Usage in ChatGPT "
    "settings, or try again later."
)
RESPONSES_TOOL_DESCRIPTION = (
    "Return exactly one next action or point. Stop and wait for the real result."
)
OPENAI_NO_MINIMAL = re.compile(r"^(?:gpt-5\.[1-9]|gpt-6)", re.IGNORECASE)
OPENAI_O_SERIES = re.compile(r"^o[1-9](?:$|[-.])", re.IGNORECASE)
OPENAI_GPT5_BASE = re.compile(r"^gpt-5(?![.])", re.IGNORECASE)
IMAGE_UNSUPPORTED = re.compile(
    rb"\b(?:does not support|doesn't support|unsupported)\s+"
    rb"(?:images?(?:_url)?|vision|multimodal)\b(?!\s+(?:inputs?\s+)?(?:formats?|types?|sizes?|resolution|encoding))"
    rb"|\b(?:images?(?:_url)?|vision|multimodal)(?:\s+inputs?)?\s+(?:is|are)\s+not\s+supported"
    rb"|\bunsupported\s+content\s+type[: ]+['\"]?image_url\b",
    re.IGNORECASE,
)

POINT_SCHEMA = {
    "type": "object",
    "properties": {axis: {"type": "integer", "minimum": 0, "maximum": 1000} for axis in "xy"},
    "required": ["x", "y"],
}
# Holo was trained on this wording; keep it as it is.
POINT_PROMPT = """Localize an element on the GUI image according to the provided target and output a click position.
 * You must output a valid JSON following the format: {schema}
 Your target is:
{target}"""


class ModelError(Exception):
    """The model could not be started, reached or understood. The message is for the user."""


class Garbled(ModelError):
    """An answer came, but it never ended or makes no sense, or it was given up on. Asking once more may help."""


class CutOff(Garbled):
    """The answer reached the token limit."""


class _Closed(ModelError):
    """`Model.close()` was called before or during the question."""


class _StaleConnection(httpx.NetworkError):
    """A kept connection turned out to be closed by the other side before any answer began."""


# Keys of the servers this process has ready, by base URL, so that Model(url) is enough for them.
KEYS: dict[str, str] = {}


def _options(api_key: str) -> dict[str, Any]:
    """Never through a proxy from the environment, and never on to another address: requests carry
    screenshots and the key."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    return {"headers": headers, "trust_env": False, "follow_redirects": False}


GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
CEREBRAS_MODELS_URL = "https://api.cerebras.ai/v1/models"
MODEL_LIST_SERVICES = frozenset({"gemini", "cerebras"})
_VALID_MODEL_ID = re.compile(r"[!-~]+")


def encode_png(image: Image.Image) -> str:
    """Resize to `OVERVIEW_WIDTH` if wider and encode as a PNG data URL."""
    if image.width > OVERVIEW_WIDTH:
        height = round(OVERVIEW_WIDTH * image.height / image.width)
        image = image.resize((OVERVIEW_WIDTH, height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=1)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def local_client(api_key: str = "", **options: Any) -> httpx.Client:
    return httpx.Client(**_options(api_key), **options)


def list_service_models(
    service_id: str,
    api_key: str,
    *,
    models_url: str | None = None,
) -> list[tuple[str, str]]:
    """Lists available model IDs for Gemini or Cerebras using the saved API key."""
    if not api_key or service_id not in MODEL_LIST_SERVICES:
        return []
    if service_id == "gemini":
        return _list_gemini_models(api_key, models_url=models_url or GEMINI_MODELS_URL)
    return _list_cerebras_models(api_key, models_url=models_url or CEREBRAS_MODELS_URL)


def _list_gemini_models(api_key: str, *, models_url: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    params: dict[str, str] = {"pageSize": "1000"}
    try:
        with local_client(timeout=10.0) as http:
            for _ in range(5):
                response = http.get(
                    models_url,
                    params=params,
                    headers={"x-goog-api-key": api_key},
                )
                if response.status_code != 200:
                    raise ModelError(f"Could not load Gemini models ({response.status_code}).")
                data = response.json()
                if not isinstance(data, dict) or not isinstance(data.get("models"), list):
                    raise ModelError("Gemini sent an unreadable model list.")
                for item in data["models"]:
                    if not isinstance(item, dict):
                        continue
                    methods = item.get("supportedGenerationMethods")
                    if isinstance(methods, list) and "generateContent" not in methods:
                        continue
                    raw = item.get("name")
                    if not isinstance(raw, str):
                        continue
                    slug = raw.removeprefix("models/").strip()
                    if _VALID_MODEL_ID.fullmatch(slug) and slug not in seen:
                        seen.add(slug)
                        found.append((slug, slug))
                next_token = data.get("nextPageToken")
                if not isinstance(next_token, str) or not next_token:
                    break
                params = {"pageSize": "1000", "pageToken": next_token}
    except httpx.HTTPError:
        raise ModelError("Could not reach Gemini to load models.") from None
    except ValueError:
        raise ModelError("Gemini sent an unreadable model list.") from None
    return found


def _list_cerebras_models(api_key: str, *, models_url: str) -> list[tuple[str, str]]:
    try:
        with local_client(api_key, timeout=10.0) as http:
            response = http.get(models_url)
        if response.status_code != 200:
            raise ModelError(f"Could not load Cerebras models ({response.status_code}).")
        data = response.json()
    except httpx.HTTPError:
        raise ModelError("Could not reach Cerebras to load models.") from None
    except ValueError:
        raise ModelError("Cerebras sent an unreadable model list.") from None
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ModelError("Cerebras sent an unreadable model list.")
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in data["data"]:
        if not isinstance(item, dict):
            continue
        raw = item.get("id")
        if not isinstance(raw, str):
            continue
        slug = raw.strip()
        if _VALID_MODEL_ID.fullmatch(slug) and slug not in seen:
            seen.add(slug)
            found.append((slug, slug))
    return found


def _provider(host: str) -> str:
    name = host.split(":", 1)[0].lower()
    if name == "api.openai.com":
        return "openai"
    if name == "openrouter.ai" or name.endswith(".openrouter.ai"):
        return "openrouter"
    if name == "api.cerebras.ai" or name.endswith(".cerebras.ai"):
        return "cerebras"
    return ""


def _value_type(value: Any) -> str | None:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    return None


def _enum_type(values: list[Any]) -> str | None:
    if not values:
        return None
    types = {_value_type(v) for v in values}
    if len(types) == 1:
        return next(iter(types))
    if types == {"integer", "number"}:
        return "number"
    return None


def _adapt_openai_effort(model: str, effort: str) -> str:
    if OPENAI_NO_MINIMAL.match(model):
        return "none" if effort == "minimal" else effort
    if OPENAI_O_SERIES.match(model):
        if effort == "none":
            return ""
        if effort == "minimal":
            return "low"
        if effort == "xhigh":
            return "high"
        return effort
    if OPENAI_GPT5_BASE.match(model):
        if effort == "none":
            return "minimal"
        if effort == "xhigh":
            return "high"
        return effort
    # Non-reasoning OpenAI models (e.g. gpt-4o, gpt-4.1) reject reasoning_effort altogether.
    return ""


def _adapt_effort(provider: str, model: str, effort: str) -> str:
    """Map Jumpseat's `thinking` setting onto a value the provider and model accept."""
    if not effort:
        return ""
    if provider == "cerebras":
        if effort == "none":
            return ""
        if effort == "minimal":
            return "low"
        if effort == "xhigh":
            return "high"
        return effort
    if provider == "openai":
        return _adapt_openai_effort(model, effort)
    if provider == "openrouter" and model.lower().startswith("openai/"):
        return _adapt_openai_effort(model.split("/", 1)[1], effort)
    return effort


def _omits_temperature(provider: str, model: str, effort: str) -> bool:
    # OpenAI support varies by model and OpenRouter can exclude endpoints for unsupported parameters.
    return provider == "openai" or (
        provider == "openrouter" and (model.lower().startswith("openai/") or effort not in ("", "none"))
    )


def _merge_boolean_branches(branches: list[Any]) -> list[Any]:
    """Merge pairs of strict object branches that differ only in a single boolean enum [True]/[False],
    avoiding duplicate discriminator branches such as two `tool_name: "answer"` entries."""
    merged: list[Any] = []
    for branch in branches:
        if not (isinstance(branch, dict) and branch.get("type") == "object"
                and isinstance(branch.get("properties"), dict)):
            merged.append(branch)
            continue
        props = branch["properties"]
        matched = False
        for index, existing in enumerate(merged):
            if not (isinstance(existing, dict) and existing.get("type") == "object"
                    and isinstance(existing.get("properties"), dict)):
                continue
            if ({k: v for k, v in existing.items() if k != "properties"}
                    != {k: v for k, v in branch.items() if k != "properties"}):
                continue
            ex_props = existing["properties"]
            if ex_props.keys() != props.keys():
                continue
            diffs = [k for k in props if ex_props[k] != props[k]]
            if len(diffs) != 1:
                continue
            key = diffs[0]
            pair = (ex_props[key], props[key])
            if all(isinstance(item, dict) and item.get("type") == "boolean"
                   and isinstance(item.get("enum"), list) and len(item["enum"]) == 1
                   for item in pair) and {pair[0]["enum"][0], pair[1]["enum"][0]} == {True, False}:
                combined = dict(existing)
                combined_props = dict(ex_props)
                combined_props[key] = {"type": "boolean"}
                combined["properties"] = combined_props
                merged[index] = combined
                matched = True
                break
        if not matched:
            merged.append(branch)
    return merged


def normalize_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Copy a JSON schema into the strict subset accepted by OpenAI, OpenRouter and Cerebras."""
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in STRICT_STRIPPED:
            continue
        if key == "const":
            out["enum"] = [value]
            if "type" not in schema and (kind := _value_type(value)):
                out["type"] = kind
        elif key == "properties" and isinstance(value, dict):
            out[key] = {k: normalize_schema(v) if isinstance(v, dict) else v
                        for k, v in value.items()}
        elif key == "items" and isinstance(value, dict):
            out[key] = normalize_schema(value)
        elif key in ("anyOf", "oneOf", "allOf") and isinstance(value, list):
            items = [normalize_schema(v) if isinstance(v, dict) else v for v in value]
            out[key] = _merge_boolean_branches(items) if key == "anyOf" else items
        elif key in ("$defs", "definitions") and isinstance(value, dict):
            out[key] = {k: normalize_schema(v) if isinstance(v, dict) else v
                        for k, v in value.items()}
        elif key == "enum" and isinstance(value, list):
            out[key] = list(value)
            if "type" not in schema and (kind := _enum_type(value)):
                out["type"] = kind
        else:
            out[key] = value
    if out.get("type") == "object":
        out["additionalProperties"] = False
        if isinstance(out.get("properties"), dict):
            out["required"] = list(out["properties"])
    return out


def _enum_count(node: Any) -> int:
    if isinstance(node, dict):
        own = len(node["enum"]) if isinstance(node.get("enum"), list) else 0
        return own + sum(_enum_count(v) for k, v in node.items() if k != "enum")
    if isinstance(node, list):
        return sum(_enum_count(v) for v in node)
    return 0


def _schema_char_count(node: Any) -> int:
    """Cerebras counts property names, definition names and string enum/const values toward 5,000."""
    if isinstance(node, dict):
        total = 0
        if isinstance(node.get("properties"), dict):
            total += sum(len(k) for k in node["properties"])
        for defs_key in ("$defs", "definitions"):
            if isinstance(node.get(defs_key), dict):
                total += sum(len(k) for k in node[defs_key])
        if isinstance(node.get("enum"), list):
            total += sum(len(v) for v in node["enum"] if isinstance(v, str))
        if isinstance(node.get("const"), str):
            total += len(node["const"])
        return total + sum(_schema_char_count(v) for k, v in node.items() if k not in ("enum", "const"))
    if isinstance(node, list):
        return sum(_schema_char_count(v) for v in node)
    return 0


def _relax_integer_enums(node: Any) -> Any:
    if isinstance(node, dict):
        if node.get("type") == "integer" and isinstance(node.get("enum"), list):
            return {k: v for k, v in node.items() if k != "enum"}
        return {k: _relax_integer_enums(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_relax_integer_enums(v) for v in node]
    return node


def _strict_schema(schema: dict, provider: str) -> dict:
    normalized = normalize_schema(schema)
    if provider == "cerebras":
        if (_schema_char_count(normalized) > CEREBRAS_MAX_SCHEMA_CHARS
                or _enum_count(normalized) > CEREBRAS_MAX_ENUM_VALUES):
            normalized = _relax_integer_enums(normalized)
        if (_schema_char_count(normalized) > CEREBRAS_MAX_SCHEMA_CHARS
                or _enum_count(normalized) > CEREBRAS_MAX_ENUM_VALUES):
            raise ModelError("The action schema is too large for Cerebras.")
    elif provider in ("openai", "openrouter"):
        if _enum_count(normalized) > OPENAI_MAX_ENUM_VALUES:
            normalized = _relax_integer_enums(normalized)
        if _enum_count(normalized) > OPENAI_MAX_ENUM_VALUES:
            raise ModelError("The action schema has too many enum values for this service.")
    return normalized


def _const_as_enum(node: Any) -> Any:
    """Google leaves `const` out of what it holds an answer to. Every tool's name is one: without it an answer can say "click"
    and go on in the form of another tool, where only the numbers of fields are allowed."""
    if isinstance(node, dict):
        out = {k: _const_as_enum(v) for k, v in node.items() if k != "const"}
        if "const" in node:
            out["enum"] = [node["const"]]
            if "type" not in out and (kind := _value_type(node["const"])):
                out["type"] = kind
        return out
    if isinstance(node, list):
        return [_const_as_enum(v) for v in node]
    return node


def json_format(name: str, schema: dict, *, provider: str = "", cloud: bool = False) -> dict:
    if provider in STRICT_PROVIDERS:
        normalized = _strict_schema(schema, provider)
        return {"type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": normalized}}
    return {"type": "json_schema", "json_schema": {"name": name, "schema": _const_as_enum(schema) if cloud else schema}}


def _responses_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Converts chat-style messages to OpenAI Responses API `input` items."""
    items: list[dict[str, Any]] = []
    for message in messages:
        role = message["role"]
        content = message["content"]
        if isinstance(content, str):
            items.append({"role": role, "content": content})
        elif isinstance(content, list):
            parts: list[dict[str, Any]] = []
            for part in content:
                kind = part.get("type")
                if kind == "text":
                    parts.append({"type": "input_text", "text": part["text"]})
                elif kind == "image_url":
                    image_url = part["image_url"]
                    if isinstance(image_url, dict):
                        image_url = image_url["url"]
                    parts.append({"type": "input_image", "image_url": image_url})
                else:
                    parts.append(part)
            items.append({"role": role, "content": parts})
        else:
            items.append(dict(message))
    return items


async def _look_up(loop: asyncio.AbstractEventLoop, host: Any, port: Any, **options: Any) -> Any:
    """`loop.getaddrinfo` in a thread that nobody waits for: when it hangs, the program can still end."""
    found = loop.create_future()

    def tell(set_it: Any, value: Any) -> None:
        with suppress(RuntimeError):  # the loop is closed: Esc was pressed meanwhile
            loop.call_soon_threadsafe(lambda: found.done() or set_it(value))

    def work() -> None:
        answer = found.set_exception, OSError("The look-up ended unexpectedly.")
        try:
            answer = found.set_result, socket.getaddrinfo(host, port, **options)
        except (OSError, ValueError, OverflowError) as error:  # no such host, or not a host or port at all
            answer = found.set_exception, error
        except Exception as error:
            logging.getLogger(__name__).warning("Host lookup failed", exc_info=redacted(error))
        finally:  # whatever happened, nobody may wait forever
            tell(*answer)

    threading.Thread(target=work, name="look-up", daemon=True).start()
    return await found


_wall_clock = time.time

_observer: ContextVar[Callable[..., None] | None] = ContextVar("model_observer", default=None)


@contextmanager
def observe_streams(observer: Callable[..., None]) -> Iterator[None]:
    """Report timings and status to this run only, including on the HTTP worker."""
    token = _observer.set(observer)
    try:
        yield
    finally:
        _observer.reset(token)


@dataclass
class _Stream:
    deadline: float
    started: float = field(default_factory=time.monotonic)
    first: float | None = None
    last: float | None = None
    event: str = ""
    headers: int | None = None
    first_delta: float | None = None
    args_done: float | None = None

    def received(self, kind: object) -> None:
        self.last = time.monotonic()
        if self.first is None:
            self.first = self.last
        if kind == "response.function_call_arguments.delta" and self.first_delta is None:
            self.first_delta = self.last
        elif kind == "response.function_call_arguments.done" and self.args_done is None:
            self.args_done = self.last
        # Never copy arbitrary provider strings or argument deltas into the trace.
        self.event = kind if isinstance(kind, str) and kind in {
            "response.created", "response.in_progress", "response.output_item.added",
            "response.output_item.done", "response.function_call_arguments.delta",
            "response.function_call_arguments.done", "response.completed", "response.failed",
            "response.incomplete", "error",
        } else "other"

    def _after(self, moment: float | None) -> float | None:
        return None if moment is None else round(moment - self.started, 3)

    def report(self, attempt: int, result: str) -> None:
        if observer := _observer.get():
            observer("stream", attempt=attempt, result=result, http_status=self.headers,
                     elapsed=round(time.monotonic() - self.started, 3),
                     first_event_s=self._after(self.first),
                     first_delta_s=self._after(self.first_delta),
                     args_done_s=self._after(self.args_done),
                     last_event=self.event,
                     last_event_s=self._after(self.last))


def _serve(loop: asyncio.AbstractEventLoop) -> None:
    try:
        loop.run_forever()
    finally:
        loop.close()


def _ended(task: asyncio.Task[None]) -> None:
    """Nobody waits for background work, so what went wrong in it is said here."""
    if not task.cancelled() and (error := task.exception()) is not None:
        logging.getLogger(__name__).warning("Background work on a model connection failed", exc_info=redacted(error))


class _Transport:
    """An event loop in a thread of its own, and the connections that live on it.

    The loop also runs between calls, so that an answered stream can end in the background. The thread is a
    daemon: neither a hung name look-up nor a model nobody closed keeps the program open."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._closing = False
        # Only used on the loop:
        self._http: httpx.AsyncClient | None = None
        self._used = 0.0
        self._settling: set[asyncio.Task[None]] = set()
        loop = self._loop = asyncio.new_event_loop()
        # A hung DNS lookup must not hold up cancellation or shutdown.
        loop.getaddrinfo = functools.partial(_look_up, loop)
        self._thread = threading.Thread(target=_serve, args=(loop,), name="model-http", daemon=True)
        self._thread.start()

    def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        """Waits for `work`, which runs in the caller's context. Not for use on the loop itself."""
        with self._lock:  # nothing may be added behind the shutdown, where it would never run
            if self._closing:
                work.close()
                raise _Closed("The connection to the model was closed.")
            future = asyncio.run_coroutine_threadsafe(work, self._loop)
        try:
            return future.result()
        except concurrent.futures.CancelledError:
            raise _Closed("The connection to the model was closed.") from None
        finally:
            future.cancel()  # only does something if the wait was interrupted, as by Ctrl-C

    async def client(self, options: dict[str, Any]) -> httpx.AsyncClient:
        """The client whose connections are kept."""
        # The clock that connections expire by stands still while the Mac sleeps, but the service's doesn't.
        now, old = _wall_clock(), None
        if now - self._used > KEEPALIVE:
            old, self._http = self._http, None
        self._used = now
        if self._http is None:
            self._http = httpx.AsyncClient(**options, limits=httpx.Limits(
                max_keepalive_connections=1, keepalive_expiry=KEEPALIVE))
        http = self._http
        if old is not None:
            await old.aclose()
        return http

    @property
    def settling(self) -> bool:
        return bool(self._settling)

    def settle(self, task: asyncio.Task[None]) -> None:
        """Lets `task` go on in the background. Its connection is free again when it ends."""
        self._settling.add(task)
        task.add_done_callback(self._settling.discard)
        task.add_done_callback(_ended)

    async def settled(self) -> None:
        """Gives a connection that is about to be free a moment, as that is quicker than a new one."""
        if self._settling:
            await asyncio.wait(set(self._settling), timeout=SETTLE)

    async def _shut_down(self) -> None:
        try:
            tasks = asyncio.all_tasks() - {asyncio.current_task()}
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self._http is not None:
                await self._http.aclose()
            await self._loop.shutdown_asyncgens()
        except Exception as error:
            logging.getLogger(__name__).warning("Closing the model connection failed", exc_info=redacted(error))
        finally:
            self._loop.stop()

    def abandon(self) -> None:
        """Starts the shutdown without waiting for it, so any thread may call this, also the loop's own."""
        with self._lock:
            if not self._closing:
                self._closing = True
                asyncio.run_coroutine_threadsafe(self._shut_down(), self._loop)

    def close(self) -> None:
        self.abandon()
        self._thread.join(timeout=2)


def _run(work: Coroutine[Any, Any, httpx.Response]) -> httpx.Response:
    transport = _Transport()
    try:
        return transport.run(work)
    finally:
        transport.close()


def _count(usage: Any, name: str, part: str = "") -> int:
    """A number of tokens from a service's usage, which may be anything. 0 if it doesn't say."""
    if part:
        usage = usage.get(part) if isinstance(usage, dict) else None
    value = usage.get(name) if isinstance(usage, dict) else None
    return value if type(value) is int and value >= 0 else 0


def _usage(r: httpx.Response, body: dict[str, Any]) -> dict[str, Any]:
    """What an answer cost, for the trace: numbers, and settings as they were sent. Nothing else from the service."""
    try:
        answer = r.json()
    except (ValueError, RecursionError):
        answer = None
    usage = answer.get("usage") if isinstance(answer, dict) else None
    return {
        "model": body.get("model", ""),
        "thinking": body.get("reasoning", {}).get("effort", "") or body.get("reasoning_effort", ""),
        "tier": body.get("service_tier", ""),
        "input_tokens": _count(usage, "prompt_tokens"),
        "cached_tokens": _count(usage, "cached_tokens", "prompt_tokens_details"),
        "output_tokens": _count(usage, "completion_tokens"),
        "reasoning_tokens": _count(usage, "reasoning_tokens", "completion_tokens_details"),
    }


def _asked_wait(r: httpx.Response) -> float | None:
    """Seconds the service asks to wait, if it does. What it sends may be anything."""
    header = r.headers.get("Retry-After", "").strip()
    seconds = None
    if re.fullmatch(r"\d+(\.\d+)?", header):
        seconds = float(header)
    elif header:
        try:
            date = parsedate_to_datetime(header)
            date = date.replace(tzinfo=date.tzinfo or UTC)
            seconds = max(0.0, date.timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            pass
    if seconds is None and (found := re.search(rb'"retryDelay"\s*:\s*"(\d+(\.\d+)?)s"', r.content)):
        seconds = float(found[1])
    return seconds if seconds is not None and seconds <= LONGEST_HINT else None


def _daily(r: httpx.Response) -> bool:
    return re.search(rb'"quotaId"\s*:\s*"[^"]*PerDay', r.content) is not None


def _chatgpt_usage_limit(r: httpx.Response) -> bool:
    return CHATGPT_USAGE_LIMIT_CODE.encode("ascii") in r.content


def _in(seconds: float) -> str:
    if seconds < 60:
        number, unit = max(1, math.ceil(seconds)), "second"
    elif seconds < 90 * 60:
        number, unit = math.ceil(seconds / 60), "minute"
    else:
        number, unit = round(seconds / 3600), "hour"
    return f"in about {number} {unit}{'' if number == 1 else 's'}"


def _is_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except (ValueError, RecursionError):
        return False


class Model:
    """Model(url) is a llama-server. Model.cloud(...) is a service on the internet."""

    # Asking a cloud service again. No try starts later than `latest_try` after the first for busy responses.
    # Streaming requests share one overall deadline across attempts.
    stream_idle = 20.0  # seconds without a Responses event
    tries = 3  # in all
    longest_wait = 10.0  # seconds; asked to wait longer, the user is told instead
    latest_try = 25.0  # seconds

    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        if api_key is None:
            api_key = KEYS.get(base_url.rstrip("/"), "")
        self._url = base_url.rstrip("/")
        self._options = _options(api_key)
        self._path = "/v1/chat/completions"
        self._api = "chat"
        self._auth: Any = None
        self._timeout = 90  # seconds
        self._least_max_tokens = 0
        self._extra: dict[str, Any] = {"chat_template_kwargs": {"enable_thinking": False}}
        self._thinking = ""  # configured thinking setting, for cloud services
        self.host = ""  # only for a cloud service
        self.tried = 0  # how often the last question was asked
        self.last_usage: dict[str, Any] = {}  # of the last question, see `_usage`; empty if it wasn't answered
        self._kept: _Transport | None = None
        self._kept_lock = threading.Lock()
        self._closed = False

    @classmethod
    def open_cloud(cls, service: Cloud) -> Model:
        """Builds the configured cloud model, reading either the Keychain key or ChatGPT session."""
        if service.auth == "chatgpt":
            from .oauth import ChatGPTAuth, read_chatgpt_session

            return cls.chatgpt(service, ChatGPTAuth(read_chatgpt_session()))
        from . import key

        return cls.cloud(service, key.read(service.key_account))

    @classmethod
    def chatgpt(cls, service: Cloud, auth: Any) -> Model:
        """OpenAI Responses API streaming client authenticated with Sign in with ChatGPT."""
        if not _is_openai_address(service.address):
            raise ModelError("ChatGPT sign-in requires https://api.openai.com/v1.")
        model = cls(service.address, "")
        model._path = "/responses"
        model._api = "responses"
        model._auth = auth
        model._timeout = 60
        model._least_max_tokens = CLOUD_MAX_TOKENS
        model._extra = {"model": service.model}
        model._thinking = service.thinking
        model.host = service.host
        effort = _adapt_openai_effort(service.model, service.thinking)
        if effort:
            model._extra["reasoning"] = {"effort": effort}
        return model

    @classmethod
    def cloud(cls, service: Cloud, api_key: str) -> Model:
        model = cls(service.address, api_key)
        model._path = "/chat/completions"
        model._timeout = 20
        model._least_max_tokens = CLOUD_MAX_TOKENS
        model._extra = {"model": service.model}
        model._thinking = service.thinking
        model.host = service.host
        provider = _provider(service.host)
        effort = _adapt_effort(provider, service.model, service.thinking)
        if effort:
            if provider == "openrouter":
                model._extra["reasoning"] = {"effort": effort}
            else:
                model._extra["reasoning_effort"] = effort
        if provider == "openrouter":
            model._extra["provider"] = {"require_parameters": True}
        if service.tier:
            model._extra["service_tier"] = service.tier
        return model

    def complete(self, messages: list[dict], schema: dict, max_tokens: int = 400, *,
                 stop: StopToken | None = None, thinking: str | None = None,
                 patience: float | None = None) -> str:
        """One JSON object that fits the schema, as text. Raises Stopped as soon as `stop` is set.
        `thinking`: instead of the setting, for this question. `patience`: seconds from when the question
        is sent, then it is given up as Garbled. Both only count for a cloud model that is set to hardly
        think, and patience only for a QUICK one: any other may need the time."""
        if not self.host or self._thinking not in HARDLY:
            thinking = patience = None
        if QUICK not in self._extra.get("model", ""):
            patience = None
        if self._api == "responses":
            effort = ""
            if thinking:
                effort = _adapt_openai_effort(self._extra.get("model", ""), thinking)
            return self._responses(messages, "action", schema, max_tokens, stop, patience,
                                   effort=effort)
        provider = _provider(self.host)
        constraint: dict[str, Any] = {
            "response_format": json_format("action", schema, provider=provider, cloud=bool(self.host)),
        }
        if thinking:
            effort = _adapt_effort(provider, self._extra.get("model", ""), thinking)
            if effort:
                if provider == "openrouter":
                    constraint["reasoning"] = {"effort": effort}
                else:
                    constraint["reasoning_effort"] = effort
        return self._chat(messages, max_tokens, stop, patience, bool(self.host), **constraint)

    def point(self, capture: Capture, target: str, *,
              stop: StopToken | None = None) -> tuple[float, float]:
        """Screen point of the described thing. The model always answers, even when the thing is
        not there, so the caller must check what is at that point."""
        return capture.from_model(*self._locate(capture.image, target, stop))

    def _locate(self, image: Image.Image, target: str,
                stop: StopToken | None) -> tuple[int, int]:
        url = encode_png(image)
        text = POINT_PROMPT.format(schema=json.dumps(POINT_SCHEMA), target=target)
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": url}},
                    {"type": "text", "text": text},
                ],
            }
        ]
        if self._api == "responses":
            answer = self._responses(messages, "point", POINT_SCHEMA, 60, stop)
        else:
            answer = self._chat(
                messages,
                60,
                stop,
                response_format=json_format("point", POINT_SCHEMA, provider=_provider(self.host), cloud=bool(self.host)),
            )
        try:
            point = json.loads(answer)
            x, y = point["x"], point["y"]
            if not all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1000
                       for v in (x, y)):
                raise ValueError(f"not a position: {x!r}, {y!r}")
        except (ValueError, KeyError, TypeError) as e:
            raise ModelError(f"The model gave no usable position for {target!r}.") from e
        return x, y

    def _transport(self) -> _Transport | None:
        """What keeps a cloud model's connection between Requests, from the first use until `close`.
        None for the local model, which has a new connection for each call."""
        if not self.host:
            return None
        with self._kept_lock:
            if self._closed:
                raise _Closed("The connection to the model was closed.")
            if self._kept is None:
                self._kept = _Transport()
                # For a model that is dropped without `close`. The program's end needs no clean-up.
                weakref.finalize(self, self._kept.abandon).atexit = False
            return self._kept

    @contextmanager
    def connection_scope(self) -> Iterator[None]:
        """For the length of a Request. The connection is there from the start and outlives it, until `close`."""
        self._transport()
        yield

    def close(self) -> None:
        """Ends the kept connection, and a call that still uses it. A cloud model answers nothing afterwards.
        Safe to call again and from any thread."""
        with self._kept_lock:
            self._closed = True
            kept = self._kept
        if kept is not None:
            kept.close()

    def warm(self) -> None:
        """Connects to the cloud service and renews a sign-in that is about to expire, so that the next decision
        needn't wait for either. Sends nothing of the user's. Call it from a background thread: it takes as long
        as the network does. What fails is left for the decision to run into and explain."""
        if not self.host:
            return
        for step in (self._warm_connection, self._warm_sign_in):
            try:
                step()
            except (ModelError, httpx.HTTPError):
                continue
            except Exception as error:
                logging.getLogger(__name__).warning("Model warm-up failed", exc_info=redacted(error))

    def _warm_sign_in(self) -> None:
        if self._auth is not None:
            self._auth.access_token()

    def _warm_connection(self) -> None:
        transport = self._transport()

        async def connect() -> None:
            with suppress(httpx.HTTPError, httpx.InvalidURL, ssl.SSLError):
                http = await transport.client(self._options)
                request = http.build_request("HEAD", self._url, timeout=5)
                request.headers.pop("Authorization", None)  # any answer will do
                await http.send(request)

        async def warm() -> None:
            if transport.settling:
                return  # there is a connection already
            task = asyncio.create_task(connect())
            transport.settle(task)
            await asyncio.wait({task})

        transport.run(warm())

    @asynccontextmanager
    async def _http(self, fresh: bool = False) -> AsyncIterator[httpx.AsyncClient]:
        if self._kept is None or fresh:
            async with httpx.AsyncClient(**self._options) as http:
                yield http
            return
        http = await self._kept.client(self._options)
        # Requests were previously independent, including any cookies returned by the service.
        http.cookies.clear()
        yield http

    async def _post(self, body: dict, stop: StopToken | None,
                    patience: float | None = None, *, token: str | None = None,
                    stream: _Stream | None = None, fresh: bool = False) -> httpx.Response:
        """One try. Cancelling an unfinished response closes its connection."""
        sent = math.inf  # patience starts after upload, so a slow connection doesn't use it up
        kept = None if fresh else self._kept
        connected = False
        stale = False  # as far as known: the question went out on a kept connection, and no answer began

        async def note(event: str, _: Any) -> None:
            nonlocal sent, connected, stale
            if event.endswith("connect_tcp.started"):
                connected = True
            elif event.endswith("send_request_headers.started"):
                stale = kept is not None and not connected
            elif event.endswith("send_request_body.complete"):
                sent = time.monotonic()
            elif event.endswith("receive_response_headers.complete"):
                stale = False

        if stop is not None and stop.stopped:
            raise Stopped(stop.reason)
        until = stream.deadline if stream else time.monotonic() + self._timeout
        announced = False
        if time.monotonic() >= until:
            raise httpx.ReadTimeout("deadline reached")
        timeout = httpx.Timeout(self._timeout, connect=5)
        options = {
            "json": body,
            "extensions": {"trace": note},
            "headers": {"Authorization": f"Bearer {token}"} if token else {},
            "timeout": timeout,
        }

        answered: asyncio.Future[httpx.Response] = asyncio.get_running_loop().create_future()

        async def ask(http: httpx.AsyncClient) -> None:
            """Sets `answered`, and then may go on until the connection can be used again."""
            if kept is not None:
                await kept.settled()
            url = self._url + self._path
            if self._api != "responses":
                answered.set_result(await http.post(url, **options))
                return
            async with http.stream("POST", url, **options) as response:
                if stream:
                    stream.headers = response.status_code
                if response.status_code != 200:
                    await response.aread()
                    answered.set_result(response)
                    return
                lines = response.aiter_lines()
                answered.set_result(await self._read_responses_sse(
                    lines, body["tool_choice"]["name"], str(body.get("model") or ""), stream=stream))
                if kept is not None:
                    # Only a connection whose response was read to its end can be reused. This gives up if the
                    # server leaves it open; leaving the block then closes the connection.
                    with suppress(TimeoutError, httpx.HTTPError, ssl.SSLError):
                        async with asyncio.timeout(DRAIN):
                            async for _ in lines:
                                pass

        async with self._http(fresh=fresh) as http:
            asking = asyncio.create_task(ask(http))
            try:
                while not (await asyncio.wait({asking, answered}, timeout=0.03,
                                              return_when=asyncio.FIRST_COMPLETED))[0]:
                    if stop is not None and stop.stopped:
                        raise Stopped(stop.reason)
                    if time.monotonic() > until:
                        raise httpx.ReadTimeout("no complete answer in time")
                    if stream:
                        now = time.monotonic()
                        if now - (stream.last or stream.started) >= self.stream_idle:
                            raise httpx.ReadTimeout("stream idle")
                        if not announced and now - stream.started >= 5:
                            announced = True
                            if observer := _observer.get():
                                observer("status", text="Still waiting for OpenAI…")
                    if patience is not None and time.monotonic() - sent > patience:
                        raise Garbled("The model took too long to decide.")
                if not answered.done():
                    asking.result()  # raises what went wrong
                return answered.result()
            except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError) as error:
                if stale:
                    raise _StaleConnection("the kept connection was closed") from error
                raise
            finally:
                if kept is not None and answered.done():
                    kept.settle(asking)
                else:
                    asking.cancel()
                    await asyncio.gather(asking, return_exceptions=True)

    async def _read_responses_sse(self, lines: AsyncIterator[str], expected_name: str,
                                  model_name: str, *, stream: _Stream | None = None) -> httpx.Response:
        """Reads up to the finished answer and leaves the rest of `lines` to the caller."""
        data_lines: list[str] = []
        async for raw_line in lines:
            line = raw_line.rstrip("\r")
            if not line:
                if data_lines:
                    payload = "\n".join(data_lines)
                    data_lines.clear()
                    completed = self._parse_sse_event(payload, expected_name, model_name, stream)
                    if completed is not None:
                        return completed
                continue
            if line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))
        if data_lines:
            completed = self._parse_sse_event("\n".join(data_lines), expected_name, model_name, stream)
            if completed is not None:
                return completed
        raise ModelError(f"{self.host or 'The model server'} stopped answering before finishing.")

    def _parse_sse_event(self, payload: str, expected_name: str,
                         model_name: str, stream: _Stream | None = None) -> httpx.Response | None:
        if payload.strip() == "[DONE]":
            raise ModelError(f"{self.host} stopped answering before finishing.")
        try:
            event = json.loads(payload)
        except (ValueError, RecursionError):
            raise ModelError(f"{self.host or 'The model server'} sent an answer that could not "
                             "be read.") from None
        if not isinstance(event, dict):
            raise ModelError(f"{self.host or 'The model server'} sent an answer that could not "
                             "be read.")
        kind = event.get("type")
        if stream:
            stream.received(kind)
        resp = event.get("response")
        if kind in ("response.incomplete", "response.failed") and not isinstance(resp, dict):
            raise ModelError(f"{self.host} sent an answer that could not be read.")
        if kind == "response.incomplete":
            details = resp.get("incomplete_details") or {}
            if isinstance(details, dict) and details.get("reason") == "max_output_tokens":
                raise CutOff("The model's answer was cut off because it was too long.")
            raise ModelError(f"{self.host or 'The model server'} did not finish answering.")
        if kind == "response.failed":
            err = resp.get("error")
            raise self._responses_stream_error(err if isinstance(err, dict) else {})
        if kind == "error":
            err = event.get("error") if isinstance(event.get("error"), dict) else event
            raise self._responses_stream_error(err)
        if kind != "response.completed":
            return None

        output = resp.get("output") if isinstance(resp, dict) else None
        if (not isinstance(resp, dict) or not isinstance(output, list)
                or resp.get("status", "completed") != "completed"):
            raise ModelError(f"{self.host or 'The model server'} sent an answer that could not "
                             "be read.")
        calls = [item for item in output
                 if isinstance(item, dict) and item.get("type") == "function_call"]
        if (len(calls) != 1 or calls[0].get("name") != expected_name
                or calls[0].get("status", "completed") != "completed"):
            raise ModelError(f"{self.host or 'The model server'} sent an answer that could not "
                             "be read.")
        raw_args = calls[0].get("arguments")
        if not isinstance(raw_args, str):
            raise ModelError(f"{self.host or 'The model server'} sent an answer that could not "
                             "be read.")
        try:
            arguments = json.loads(raw_args)
        except (ValueError, RecursionError):
            raise ModelError(f"{self.host or 'The model server'} sent an answer that could not "
                             "be read.") from None
        if not isinstance(arguments, dict):
            raise ModelError(f"{self.host or 'The model server'} sent an answer that could not "
                             "be read.")
        usage = resp.get("usage") if isinstance(resp.get("usage"), dict) else {}
        input_tokens, output_tokens = _count(usage, "input_tokens"), _count(usage, "output_tokens")
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(arguments)}, "finish_reason": "stop"}],
            "model": resp.get("model") if isinstance(resp.get("model"), str) else model_name,
            "usage": {
                "prompt_tokens": input_tokens,
                "completion_tokens": output_tokens,
                "total_tokens": _count(usage, "total_tokens") or input_tokens + output_tokens,
                "prompt_tokens_details": {
                    "cached_tokens": _count(usage, "cached_tokens", "input_tokens_details")},
                "completion_tokens_details": {
                    "reasoning_tokens": _count(usage, "reasoning_tokens", "output_tokens_details")},
            },
        })

    def _responses_stream_error(self, error: dict[str, Any]) -> ModelError:
        code = str(error.get("code") or "")
        message = str(error.get("message") or "").encode("utf-8", errors="ignore")
        host = self.host or "api.openai.com"
        if code == CHATGPT_USAGE_LIMIT_CODE:
            return ModelError(CHATGPT_USAGE_LIMIT_MESSAGE)
        if IMAGE_UNSUPPORTED.search(message):
            return ModelError(f"{host} says this model can’t read screenshots. Choose a model with "
                              "vision support under [cloud] in ~/.config/jumpseat/config.toml.")
        if code in ("rate_limit_exceeded", "insufficient_quota"):
            return ModelError(f"The limit for calls to {host} is reached. Try again in a little "
                              "while.")
        return ModelError(f"{host} could not complete the request. Try again.")

    def _responses(self, messages: list[dict], name: str, schema: dict, max_tokens: int,
                   stop: StopToken | None, patience: float | None = None, *,
                   effort: str = "") -> str:
        strict = _strict_schema(schema, "openai")
        body: dict[str, Any] = {
            **self._extra,
            "input": _responses_input(messages),
            "stream": True,
            "store": False,
            "max_output_tokens": max(self._least_max_tokens, max_tokens),
            "tools": [{
                "type": "function",
                "name": name,
                "description": RESPONSES_TOOL_DESCRIPTION,
                "parameters": strict,
                "strict": True,
            }],
            "tool_choice": {"type": "function", "name": name},
            "parallel_tool_calls": False,
        }
        if effort:
            body["reasoning"] = {"effort": effort}
        r = self._ask(body, stop, patience)
        return self._extract_text(r, whole=True)

    def _chat(self, messages: list[dict], max_tokens: int, stop: StopToken | None,
              patience: float | None = None, whole: bool = False, **constraint: Any) -> str:
        """`whole`: an answer that ends at the limit counts if nothing is missing."""
        provider = _provider(self.host)
        limit_key = "max_completion_tokens" if provider == "openai" else "max_tokens"
        body: dict[str, Any] = {
            "messages": messages,
            limit_key: max(self._least_max_tokens, max_tokens),
            "temperature": 0,
            **self._extra,
            **constraint,
        }
        effort = body.get("reasoning", {}).get("effort", "")
        if _omits_temperature(provider, self._extra.get("model", ""), effort):
            body.pop("temperature", None)
        r = self._ask(body, stop, patience)
        return self._extract_text(r, whole=whole)

    def _extract_text(self, r: httpx.Response, *, whole: bool = False) -> str:
        text = finish = None
        try:
            choice = r.json()["choices"][0]
            text, finish = choice["message"]["content"], choice["finish_reason"]
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            pass  # raised below, so that the error doesn't carry the answer along
        if not isinstance(text, str) or not isinstance(finish, str):
            sender = self.host or "The model server"
            raise ModelError(f"{sender} sent an answer that could not be read.")
        if finish == "length" and not (whole and _is_object(text)):
            raise CutOff("The model's answer was cut off because it was too long.")
        return text.strip()

    def _ask(self, body: dict, stop: StopToken | None, patience: float | None = None) -> httpx.Response:
        """An answer with status 200. A cloud service that is busy is asked again: only the question,
        so nothing is ever done twice. Errors are raised outside `except`, so that none carries the
        request, and with it the key, along."""
        began = time.monotonic()
        self.last_usage = {}
        refreshed = retried_timeout = retried_ssl = False
        for tried in itertools.count(1):
            self.tried, failed = tried, None
            token: str | None = None
            if self._auth is not None:
                if stop is not None and stop.stopped:
                    raise Stopped(stop.reason)
                token = self._auth.access_token()
            stream = _Stream(began + self._timeout) if self._api == "responses" else None
            result = "error"
            retry = ""
            try:
                transport = self._transport()
                post_call = self._post(body, stop, patience, token=token, stream=stream,
                                       fresh=retried_timeout or retried_ssl)
                r = transport.run(post_call) if transport is not None else _run(post_call)
                result = "completed" if r.status_code == 200 else "http_error"
            except Stopped:
                result = "stopped"
                raise
            except _Closed as error:  # below, Esc counts for more
                result, failed = "stopped", error
            except (httpx.HTTPError, ssl.SSLError) as error:
                failed = self._no_answer(error)
                if isinstance(error, ssl.SSLError):
                    expired = bool(stream and time.monotonic() >= stream.deadline)
                    if expired:
                        result = "deadline"
                    elif self.host and not retried_ssl and tried < self.tries:
                        retry = "ssl"
                elif isinstance(error, _StaleConnection):
                    # Each try takes a dead connection out of the pool, and the next one connects anew.
                    result = "stale_connection"
                    if tried < self.tries:
                        retry = "stale"
                elif stream and isinstance(error, httpx.TimeoutException):
                    expired = time.monotonic() >= stream.deadline
                    if expired:
                        result = "deadline"
                    elif isinstance(error, httpx.ConnectTimeout):
                        result = "connect_timeout"
                    else:
                        result = "idle_timeout"
                    if not expired and not retried_timeout and tried < self.tries:
                        retry = "timeout"
                    if result == "idle_timeout":
                        failed = ModelError(f"OpenAI sent no new event for {self.stream_idle:g} seconds. Try again.")
            except httpx.InvalidURL:
                failed = ModelError(f"{self.host or self._url} is not an address I can use. Check "
                                    "“address” in the settings.")
            finally:
                if stream:
                    stream.report(tried, result)
            if retry:
                if stop is not None:
                    stop.check()  # after a pause the screen is read again first
                if retry == "timeout":
                    retried_timeout = True
                    if observer := _observer.get():
                        observer("status", text="OpenAI timed out. Retrying once…")
                elif retry == "ssl":
                    retried_ssl = True
                continue
            if stop is not None and stop.stopped:
                raise Stopped(stop.reason)
            if failed:
                raise failed
            if r.status_code == 200:
                self.last_usage = _usage(r, body)
                return r
            if r.status_code == 401 and self._auth is not None and not refreshed:
                refreshed = True
                self._auth.refresh_after_unauthorized(token or "")
                continue
            wait = self._delay(r, tried)
            if wait is None or time.monotonic() - began + wait > self.latest_try:
                raise self._refused(r)
            self._wait(wait, stop)

    def _delay(self, r: httpx.Response, tried: int) -> float | None:
        """Seconds until the question is asked again. None: give up."""
        if not self.host or tried >= self.tries:
            return None
        if r.status_code == 503:
            return BUSY_WAITS[min(tried, len(BUSY_WAITS)) - 1]
        if r.status_code == 429 and not _daily(r) and not _chatgpt_usage_limit(r):
            asked = _asked_wait(r)
            if asked is not None and asked <= self.longest_wait:
                return max(asked, 1.0)
        return None

    def _wait(self, seconds: float, stop: StopToken | None) -> None:
        """Between two tries. Esc ends it; a pause doesn't, as during a call."""
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > 0:
            if stop is not None and stop.stopped:
                raise Stopped(stop.reason)
            time.sleep(min(left, 0.03))

    def _no_answer(self, error: httpx.HTTPError | ssl.SSLError) -> ModelError:
        late = isinstance(error, httpx.TimeoutException)
        if not self.host:
            if late:
                return ModelError("The model took too long to answer.")
            return ModelError(f"The model server is not answering ({error}).")
        if isinstance(error, httpx.ConnectError | httpx.ConnectTimeout):
            return ModelError(f"I can’t reach {self.host}. Check your internet connection, and "
                              "“address” in the settings if you changed it.")
        if late:
            return ModelError(f"{self.host} gave no complete answer in {self._timeout:g} seconds. "
                              "Try again.")
        return ModelError(f"The connection to {self.host} broke off. Check your internet "
                          "connection and try again.")

    def _refused(self, r: httpx.Response) -> ModelError:
        """For a cloud service without its answer, which may repeat what was sent."""
        host, code = self.host, r.status_code
        if not host:
            return ModelError(f"The model server refused the request ({code}): {r.text[:300]}")
        where = "under [cloud] in ~/.config/jumpseat/config.toml"
        asked = _asked_wait(r)
        if self._auth is not None and code == 401:
            what = ("Your ChatGPT sign-in is no longer accepted. Sign in again in Settings, "
                    "or run “jumpseat login” in a terminal, then try again.")
        elif self._auth is not None and code == 403:
            what = ("OpenAI refused access with your ChatGPT sign-in. Sign in again in Settings, "
                    "or run “jumpseat login” in a terminal, then try again.")
        elif code in (401, 403) or (code == 400 and re.search(rb"API_KEY_INVALID|valid API key"
                                                              rb"|API key not valid", r.content)):
            what = (f"{host} refused the key. Replace it in Settings, or run “jumpseat key” in a "
                    "terminal, then try again.")
        elif code == 402:
            what = (f"The credit at {host} is used up. Add credit there, or store another key in "
                    "Settings or with “jumpseat key”.")
        elif code == 429 and _chatgpt_usage_limit(r):
            what = CHATGPT_USAGE_LIMIT_MESSAGE
        elif code == 429 and _daily(r):
            # Without the time it may give: a few seconds can't be right for a day.
            what = f"Today’s free limit at {host} is used up. Try again tomorrow."
        elif code == 429:
            when = "in a little while" if asked is None else _in(asked)
            what = f"The limit for calls to {host} is reached. Try again {when}."
        elif code == 503:
            what = f"{host} is busy. Try again {'in a moment' if asked is None else _in(asked)}."
        elif code >= 500:
            what = f"{host} has a problem of its own ({code}). Try again in a moment."
        elif code == 404:
            what = f"{host} has no such model or address (404). Check “model” and “address” {where}."
        elif code == 400 and IMAGE_UNSUPPORTED.search(r.content):
            what = (f"{host} says this model can’t read screenshots. Choose a model with vision "
                    f"support {where}.")
        elif code == 400:
            if self._extra.get("service_tier"):
                what = (f"{host} did not accept the request (400). Check “model”, “address”, "
                        f"“thinking” and “tier” (Fast mode) {where}.")
            else:
                what = (f"{host} did not accept the request (400). Check “model”, “address” and "
                        f"“thinking” {where}.")
        elif 300 <= code < 400:
            what = (f"{host} points to another address ({code}), which is not followed. Check "
                    f"“address” {where}.")
        else:
            what = f"{host} refused the request ({code})."
        return ModelError(what)

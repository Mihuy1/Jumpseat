"""Talks to a model, on this Mac or in the cloud: one JSON answer under a schema, or one point in a
screenshot."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import time
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
from PIL import Image

from ..settings import Cloud
from ..types import Capture, Stopped, StopToken

# A second look at a full-resolution crop was measured and dropped: 16 of 20 hits instead of 19,
# in twice the time, because the crop hides which row a repeated icon belongs to.
OVERVIEW_WIDTH = 1280  # px
CLOUD_MAX_TOKENS = 2000  # thinking may count, and Google ignores the length limits in the schema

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


# Keys of the servers this process has ready, by base URL, so that Model(url) is enough for them.
KEYS: dict[str, str] = {}


def _options(api_key: str) -> dict[str, Any]:
    """Never through a proxy from the environment, and never on to another address: requests carry
    screenshots and the key."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    return {"headers": headers, "trust_env": False, "follow_redirects": False}


def local_client(api_key: str = "", **options: Any) -> httpx.Client:
    return httpx.Client(**_options(api_key), **options)


def json_format(name: str, schema: dict) -> dict:
    return {"type": "json_schema", "json_schema": {"name": name, "schema": schema}}


def _run(work: Coroutine[Any, Any, httpx.Response]) -> httpx.Response:
    """In a thread of its own, because the caller's may have an event loop already (Playwright's in the tests)."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, work).result()


class Model:
    """Model(url) is a llama-server. Model.cloud(...) is a service on the internet."""

    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        if api_key is None:
            api_key = KEYS.get(base_url.rstrip("/"), "")
        self._url = base_url.rstrip("/")
        self._options = _options(api_key)
        self._path = "/v1/chat/completions"
        self._timeout = 90  # seconds
        self._max_tokens: int | None = None  # None: what the caller asks for
        self._extra: dict[str, Any] = {"chat_template_kwargs": {"enable_thinking": False}}
        self._host = ""  # only for a cloud service

    @classmethod
    def cloud(cls, service: Cloud, api_key: str) -> Model:
        model = cls(service.address, api_key)
        model._path = "/chat/completions"
        model._timeout = 20
        model._max_tokens = CLOUD_MAX_TOKENS
        model._extra = {"model": service.model}
        if service.thinking:
            model._extra["reasoning_effort"] = service.thinking
        model._host = service.host
        return model

    def complete(self, messages: list[dict], schema: dict, max_tokens: int = 400, *,
                 stop: StopToken | None = None) -> str:
        """One JSON object that fits the schema, as text. Raises Stopped as soon as `stop` is set."""
        return self._chat(messages, max_tokens, stop, response_format=json_format("action", schema))

    def point(self, capture: Capture, target: str, *,
              stop: StopToken | None = None) -> tuple[float, float]:
        """Screen point of the described thing. The model always answers, even when the thing is
        not there, so the caller must check what is at that point."""
        image = capture.image
        small = image
        if image.width > OVERVIEW_WIDTH:
            height = round(OVERVIEW_WIDTH * image.height / image.width)
            small = image.resize((OVERVIEW_WIDTH, height), Image.Resampling.LANCZOS)
        return capture.from_model(*self._locate(small, target, stop))

    def _locate(self, image: Image.Image, target: str,
                stop: StopToken | None) -> tuple[int, int]:
        buffer = io.BytesIO()
        image.save(buffer, "PNG", compress_level=1)
        url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        text = POINT_PROMPT.format(schema=json.dumps(POINT_SCHEMA), target=target)
        answer = self._chat(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": url}},
                        {"type": "text", "text": text},
                    ],
                }
            ],
            60,
            stop,
            response_format=json_format("point", POINT_SCHEMA),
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

    async def _post(self, body: dict, stop: StopToken | None) -> httpx.Response:
        """Hanging up makes the server stop too, so that it is free for the next request."""
        until = time.monotonic() + self._timeout  # httpx only limits the time between two pieces
        timeout = httpx.Timeout(self._timeout, connect=5)
        async with httpx.AsyncClient(**self._options, timeout=timeout) as http:
            answer = asyncio.ensure_future(http.post(self._url + self._path, json=body))
            try:
                while not (await asyncio.wait({answer}, timeout=0.03))[0]:
                    if stop is not None and stop.stopped:
                        raise Stopped(stop.reason)
                    if time.monotonic() > until:
                        raise httpx.ReadTimeout("no complete answer in time")
                return answer.result()
            finally:
                answer.cancel()

    def _chat(self, messages: list[dict], max_tokens: int, stop: StopToken | None,
              **constraint: Any) -> str:
        try:
            r = _run(self._post(
                {
                    "messages": messages,
                    "max_tokens": self._max_tokens or max_tokens,
                    "temperature": 0,
                    **self._extra,
                    **constraint,
                },
                stop,
            ))
        except httpx.TimeoutException as e:
            raise ModelError("The model took too long to answer.") from e
        except httpx.HTTPError as e:
            raise self._unreachable(e) from e
        if r.status_code != 200:
            raise self._refused(r)
        try:
            choice = r.json()["choices"][0]
            text, finish = choice["message"]["content"], choice["finish_reason"]
            if not isinstance(text, str) or not isinstance(finish, str):
                raise TypeError("not text")
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise ModelError("The model server sent an answer that could not be read.") from e
        if finish == "length":
            raise ModelError("The model's answer was cut off because it was too long.")
        return text.strip()

    def _unreachable(self, error: httpx.HTTPError) -> ModelError:
        if self._host:
            return ModelError(f"Could not reach {self._host}.")
        return ModelError(f"The model server is not answering ({error}).")

    def _refused(self, r: httpx.Response) -> ModelError:
        if self._host:  # without the answer, which may repeat what was sent
            return ModelError(f"{self._host} refused the request ({r.status_code}).")
        return ModelError(f"The model server refused the request ({r.status_code}): {r.text[:300]}")

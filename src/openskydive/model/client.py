"""Talks to llama-server: one constrained line of text, or one point in a screenshot."""

from __future__ import annotations

import base64
import io
import json
import math
from typing import Any

import httpx
from PIL import Image

from ..types import Capture

# A second look at a full-resolution crop was measured and dropped: 16 of 20 hits instead of 19,
# in twice the time, because the crop hides which row a repeated icon belongs to.
OVERVIEW_WIDTH = 1280  # px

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


def local_client(api_key: str = "", **options: Any) -> httpx.Client:
    """Never through a proxy from the environment: requests carry screenshots and the key."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    return httpx.Client(headers=headers, trust_env=False, **options)


class Model:
    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        if api_key is None:
            api_key = KEYS.get(base_url.rstrip("/"), "")
        self._http = local_client(api_key, base_url=base_url, timeout=httpx.Timeout(90, connect=5))

    def complete(self, system: str, user: str, grammar: str, max_tokens: int = 90) -> str:
        return self._chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens,
            grammar=grammar,
        )

    def point(self, capture: Capture, target: str) -> tuple[float, float]:
        """Screen point of the described thing. The model always answers, even when the thing is
        not there, so the caller must check what is at that point."""
        image = capture.image
        small = image
        if image.width > OVERVIEW_WIDTH:
            height = round(OVERVIEW_WIDTH * image.height / image.width)
            small = image.resize((OVERVIEW_WIDTH, height), Image.Resampling.LANCZOS)
        return capture.from_model(*self._locate(small, target))

    def _locate(self, image: Image.Image, target: str) -> tuple[int, int]:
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
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "point", "schema": POINT_SCHEMA},
            },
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

    def _chat(self, messages: list[dict], max_tokens: int, **constraint: Any) -> str:
        try:
            r = self._http.post(
                "/v1/chat/completions",
                json={
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": 0,
                    "chat_template_kwargs": {"enable_thinking": False},
                    **constraint,
                },
            )
        except httpx.TimeoutException as e:
            raise ModelError("The model took too long to answer.") from e
        except httpx.HTTPError as e:
            raise ModelError(f"The model server is not answering ({e}).") from e
        if r.status_code != 200:
            raise ModelError(
                f"The model server refused the request ({r.status_code}): {r.text[:300]}"
            )
        try:
            choice = r.json()["choices"][0]
            text, finish = choice["message"]["content"], choice["finish_reason"]
            if not isinstance(text, str) or not isinstance(finish, str):
                raise TypeError("not text")
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise ModelError("The model server sent an answer that could not be read.") from e
        # A cut-off answer may have lost its last part, which can be the "never ..." line.
        if finish == "length":
            raise ModelError("The model's answer was cut off because it was too long.")
        return text.strip()

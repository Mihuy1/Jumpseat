"""Talks to a model, on this Mac or in the cloud: one JSON answer under a schema, or one point in a
screenshot."""

from __future__ import annotations

import asyncio
import base64
import functools
import io
import itertools
import json
import math
import re
import socket
import threading
import time
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from PIL import Image

from ..settings import Cloud
from ..types import Capture, Stopped, StopToken

# A second look at a full-resolution crop was measured and dropped: 16 of 20 hits instead of 19,
# in twice the time, because the crop hides which row a repeated icon belongs to.
OVERVIEW_WIDTH = 1280  # px
CLOUD_MAX_TOKENS = 2000  # thinking may count, and Google ignores the length limits in the schema
BUSY_WAITS = (1.0, 3.0)  # seconds before the second and third try at a busy service
HARDLY = ("none", "minimal")  # thinking settings that a second try may raise
QUICK = "flash-lite"  # in the name of models that answer in 3 s or are lost; others may just need longer
LONGEST_HINT = 7 * 24 * 3600  # seconds; a service that asks for more is not believed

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


async def _look_up(loop: asyncio.AbstractEventLoop, host: Any, port: Any, **options: Any) -> Any:
    """`loop.getaddrinfo` in a thread that nobody waits for: when it hangs, the program can still end."""
    found = loop.create_future()

    def tell(set_it: Any, value: Any) -> None:
        with suppress(RuntimeError):  # the loop is closed: Esc was pressed meanwhile
            loop.call_soon_threadsafe(lambda: found.done() or set_it(value))

    def work() -> None:
        try:
            result = socket.getaddrinfo(host, port, **options)
        except Exception as error:  # noqa: BLE001 - raised where it is waited for
            tell(found.set_exception, error)
        else:
            tell(found.set_result, result)

    threading.Thread(target=work, name="look-up", daemon=True).start()
    return await found


def _run(work: Coroutine[Any, Any, httpx.Response]) -> httpx.Response:
    """In a thread of its own, because the caller's may have an event loop already (Playwright's in the
    tests). Not asyncio.run: it waits for a name look-up that hangs, also after Esc."""
    def run() -> httpx.Response:
        loop = asyncio.new_event_loop()
        loop.getaddrinfo = functools.partial(_look_up, loop)
        try:
            return loop.run_until_complete(work)
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    with ThreadPoolExecutor(1) as pool:
        return pool.submit(run).result()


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

    # Asking a cloud service again. No try starts later than `latest_try` after the first and each
    # gives up after 20 s, so a call ends within 45 s.
    tries = 3  # in all
    longest_wait = 10.0  # seconds; asked to wait longer, the user is told instead
    latest_try = 25.0  # seconds

    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        if api_key is None:
            api_key = KEYS.get(base_url.rstrip("/"), "")
        self._url = base_url.rstrip("/")
        self._options = _options(api_key)
        self._path = "/v1/chat/completions"
        self._timeout = 90  # seconds
        self._max_tokens: int | None = None  # None: what the caller asks for
        self._extra: dict[str, Any] = {"chat_template_kwargs": {"enable_thinking": False}}
        self.host = ""  # only for a cloud service
        self.tried = 0  # how often the last question was asked

    @classmethod
    def cloud(cls, service: Cloud, api_key: str) -> Model:
        model = cls(service.address, api_key)
        model._path = "/chat/completions"
        model._timeout = 20
        model._max_tokens = CLOUD_MAX_TOKENS
        model._extra = {"model": service.model}
        if service.thinking:
            model._extra["reasoning_effort"] = service.thinking
        if service.tier:
            model._extra["service_tier"] = service.tier
        model.host = service.host
        return model

    def complete(self, messages: list[dict], schema: dict, max_tokens: int = 400, *,
                 stop: StopToken | None = None, thinking: str | None = None,
                 patience: float | None = None) -> str:
        """One JSON object that fits the schema, as text. Raises Stopped as soon as `stop` is set.
        `thinking`: instead of the setting, for this question. `patience`: seconds from when the question
        is sent, then it is given up as Garbled. Both only count for a cloud model that is set to hardly
        think, and patience only for a QUICK one: any other may need the time."""
        constraint: dict[str, Any] = {"response_format": json_format("action", schema)}
        if not self.host or self._extra.get("reasoning_effort") not in HARDLY:
            thinking = patience = None
        if thinking:
            constraint["reasoning_effort"] = thinking
        if QUICK not in self._extra.get("model", ""):
            patience = None
        return self._chat(messages, max_tokens, stop, patience, bool(self.host), **constraint)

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

    async def _post(self, body: dict, stop: StopToken | None,
                    patience: float | None = None) -> httpx.Response:
        """One try. Hanging up makes the server stop too, so that it is free for the next request."""
        sent = math.inf  # patience starts here, so a slow connection doesn't use it up

        async def note(event: str, _: Any) -> None:
            nonlocal sent
            if event.endswith("send_request_body.complete"):
                sent = time.monotonic()

        if stop is not None and stop.stopped:
            raise Stopped(stop.reason)
        until = time.monotonic() + self._timeout  # httpx only limits the time between two pieces
        timeout = httpx.Timeout(self._timeout, connect=5)
        async with httpx.AsyncClient(**self._options, timeout=timeout) as http:
            answer = asyncio.ensure_future(
                http.post(self._url + self._path, json=body, extensions={"trace": note}))
            try:
                while not (await asyncio.wait({answer}, timeout=0.03))[0]:
                    if stop is not None and stop.stopped:
                        raise Stopped(stop.reason)
                    if time.monotonic() > until:
                        raise httpx.ReadTimeout("no complete answer in time")
                    if patience is not None and time.monotonic() - sent > patience:
                        raise Garbled("The model took too long to decide.")  # so `_ask` doesn't ask again
                return answer.result()
            finally:
                answer.cancel()
                await asyncio.wait({answer})  # so that the connection is closed

    def _chat(self, messages: list[dict], max_tokens: int, stop: StopToken | None,
              patience: float | None = None, whole: bool = False, **constraint: Any) -> str:
        """`whole`: an answer that ends at the limit counts if nothing is missing."""
        r = self._ask(
            {
                "messages": messages,
                "max_tokens": self._max_tokens or max_tokens,
                "temperature": 0,
                **self._extra,
                **constraint,
            },
            stop,
            patience,
        )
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
            raise Garbled("The model's answer was cut off because it was too long.")
        return text.strip()

    def _ask(self, body: dict, stop: StopToken | None, patience: float | None = None) -> httpx.Response:
        """An answer with status 200. A cloud service that is busy is asked again: only the question,
        so nothing is ever done twice. Errors are raised outside `except`, so that none carries the
        request, and with it the key, along."""
        began = time.monotonic()
        for tried in itertools.count(1):
            self.tried, failed = tried, None
            try:
                r = _run(self._post(body, stop, patience))
            except httpx.HTTPError as error:
                failed = self._no_answer(error)
            except httpx.InvalidURL:
                failed = ModelError(f"{self.host or self._url} is not an address I can use. Check "
                                    "“address” in the settings.")
            if stop is not None and stop.stopped:
                raise Stopped(stop.reason)
            if failed:
                raise failed
            if r.status_code == 200:
                return r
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
        if r.status_code == 429 and not _daily(r):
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

    def _no_answer(self, error: httpx.HTTPError) -> ModelError:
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
        where = "under [cloud] in ~/.config/openskydive/config.toml"
        asked = _asked_wait(r)
        if code in (401, 403) or (code == 400 and re.search(rb"API_KEY_INVALID|valid API key"
                                                            rb"|API key not valid", r.content)):
            what = (f"{host} refused the key. Run “openskydive key” in a terminal, paste a working "
                    "one, then try again.")
        elif code == 402:
            what = (f"The credit at {host} is used up. Add credit there, or store another key with "
                    "“openskydive key”.")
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
        elif code == 400:
            what = (f"{host} did not accept the request (400). Check “model”, “address” and "
                    f"“thinking” {where}.")
        elif 300 <= code < 400:
            what = (f"{host} points to another address ({code}), which is not followed. Check "
                    f"“address” {where}.")
        else:
            what = f"{host} refused the request ({code})."
        return ModelError(what)

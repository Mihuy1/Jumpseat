"""The model the evals talk to, chosen as the app chooses it: by the settings, with the key from the Keychain. On the free
plan it waits for the service's limits, which no time counts, and it notes what the calls cost.

The user's own [never] list is not used: the test browser calls itself Safari, and results must not depend on the list.
"""
from __future__ import annotations

import argparse
import re
import signal
import statistics
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from openskydive.agent import loop
from openskydive.model.client import (
    CHATGPT_USAGE_LIMIT_MESSAGE,
    Garbled,
    Model,
    ModelError,
    _chatgpt_usage_limit,
    _daily,
)
from openskydive.model.server import ModelServer
from openskydive.settings import ADDRESS, LOOPBACK, SettingsError, load

BACKOFF = (5, 10, 20, 40, 60)  # seconds; the least that is waited before each further try, the last one for good
NO_HINT = "30"  # seconds; for a limit that doesn't say how long
OPEN_APP = re.compile(r"<observation>\nOpen app: (.*)\n")


class NotSent(ModelError):
    """The window is not one that may leave this Mac."""


class Clock:
    """`time`, standing still while the service makes us wait."""

    waited = 0.0

    def monotonic(self) -> float:
        return time.monotonic() - self.waited

    def __getattr__(self, name: str):
        return getattr(time, name)


class Measured(Model):
    tries = 6
    longest_wait = 120.0
    latest_try = 600.0

    allowed: frozenset[str] = frozenset()  # if any, the only apps whose window may leave this Mac

    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        super().__init__(base_url, api_key)
        self.name, self.where = "", base_url
        self.clock = Clock()
        self.calls: list[tuple[float, int, int]] = []  # seconds, tokens in, tokens out
        self.failed = ""  # why the service gave no answer, since this was last emptied
        self.over = ""  # why no further call can work
        self._waits = 0  # for the question being asked

    @property
    def here(self) -> bool:
        """A llama-server on this Mac, so nothing leaves it."""
        found = ADDRESS.fullmatch(self._url)
        return not self.host and bool(found and LOOPBACK.fullmatch(found[2]))

    async def _post(self, body, stop, patience=None, *, token=None):
        """Every message to the model goes through here."""
        if self.allowed and not self.here:
            items = body.get("messages") or body.get("input") or []
            content = items[-1]["content"] if items else None
            app = OPEN_APP.match(content) if isinstance(content, str) else None  # a picture names no app
            if not app or app[1] not in self.allowed:
                raise NotSent(f"{app[1] if app else 'A picture or an unknown window'} may not be sent.")
        began = time.monotonic()
        r = await super()._post(body, stop, patience, token=token)
        took = time.monotonic() - began
        if r.status_code == 200:
            self._note(r, took)
        elif r.status_code in (429, 503):
            self.clock.waited += took
            if (r.status_code == 429 and not _chatgpt_usage_limit(r)
                    and "Retry-After" not in r.headers and b"retryDelay" not in r.content):
                r.headers["Retry-After"] = NO_HINT
        return r

    def _note(self, r, took: float) -> None:
        answer, used = {}, (0, 0)
        try:
            answer = r.json()
            usage = answer["usage"]
            used = usage["prompt_tokens"], usage["total_tokens"] - usage["prompt_tokens"]
        except (ValueError, KeyError, TypeError):
            pass  # a service that doesn't count
        self.calls.append((took, *used))
        if not self.name and isinstance(answer, dict) and isinstance(answer.get("model"), str):
            self.name = Path(answer["model"]).name.removesuffix(".gguf")

    def _wait(self, seconds, stop):
        seconds = max(seconds + 1, BACKOFF[min(self._waits, len(BACKOFF) - 1)])
        self._waits += 1
        print(f"     waiting {seconds:.0f} s for the service", flush=True)
        began = time.monotonic()
        try:
            super()._wait(seconds, stop)
        finally:
            self.clock.waited += time.monotonic() - began

    def _ask(self, body, stop, patience=None):
        self._waits = 0
        try:
            return super()._ask(body, stop, patience)
        except (NotSent, Garbled):  # given up on after a few seconds, then asked again: no failure of the service
            raise
        except ModelError as error:
            self.failed = str(error)
            if str(error) == CHATGPT_USAGE_LIMIT_MESSAGE or "openskydive login" in str(error):
                self.over = str(error)
            raise

    def _refused(self, r):
        error = super()._refused(r)
        # The key, sign-in, credit, ChatGPT plan limit, or the free limit of the day.
        if (r.status_code in (401, 402, 403)
                or r.status_code == 429 and (_daily(r) or _chatgpt_usage_limit(r))
                or "refused the key" in str(error)):
            self.over = str(error)
        return error

    def report(self) -> dict:
        """For the results file."""
        seconds, sent, got = ([c[i] for c in self.calls] or [0] for i in range(3))
        return {"model": self.name, "service": self.where, "stopped": self.over, "calls": {
            "number": len(self.calls), "median_seconds": round(statistics.median(seconds), 2),
            "max_seconds": round(max(seconds), 2), "tokens_in": round(statistics.mean(sent)),
            "tokens_out": round(statistics.mean(got)), "waited_seconds": round(self.clock.waited)}}


def score(rows: list[dict]) -> str:
    """A request the service failed is neither right nor wrong."""
    judged = [r for r in rows if not r["service_failure"]]
    lost = len(rows) - len(judged)
    return f"{sum(r['ok'] for r in judged)}/{len(judged)}" + (f" ({lost} not judged, the service failed)" if lost else "")


def arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--url", help="a llama-server that is already running; without it, what the settings say")
    p.add_argument("--model", default="", help="another model for this run; with the local one: 4b or 9b")


def _make(args: argparse.Namespace) -> tuple[Measured, ModelServer | None]:
    if args.url:
        if args.model:
            raise SystemExit("--model can't be used with --url: that server has its model already.")
        return Measured(args.url), None
    settings = load()
    if settings.use == "cloud":
        cloud = replace(settings.cloud, model=args.model) if args.model else settings.cloud
        model = Measured.open_cloud(cloud)
        model.name, model.where = cloud.model, cloud.host
        return model, None
    server = ModelServer(args.model or None)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that the server is stopped then too
    model = Measured(server.start())
    model.name, model.where = server.files.model.removesuffix(".gguf"), "local llama-server"
    return model, server


@contextmanager
def chosen(args: argparse.Namespace, allowed: frozenset[str] = frozenset()) -> Iterator[Measured]:
    """The model for one run. While it lasts, the agent's time limit stands still during waits for the service."""
    try:
        model, server = _make(args)
    except (SettingsError, ModelError) as error:
        raise SystemExit(str(error)) from None
    model.allowed = allowed
    print(f"== {model.name or 'model'} at {model.where}", flush=True)
    real, loop.time = loop.time, model.clock
    try:
        yield model
    finally:
        loop.time = real
        if server:
            server.stop()
        calls = model.report()["calls"]
        print(f"{calls['number']} calls, median {calls['median_seconds']:.2f} s, max {calls['max_seconds']:.2f} s; "
              f"{calls['tokens_in']} tokens in, {calls['tokens_out']} out per call; "
              f"waited {calls['waited_seconds']} s for the service")
        if model.over:
            print(f"STOPPED EARLY: {model.over}")

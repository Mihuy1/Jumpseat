"""Eval-only pacing and retries for cloud planners with tight limits. Nothing here is used by the app.

The request itself is made by the app's `Model`, unchanged: same address, key, schema, token limit and time limit. Only
what happens after a refusal differs. The app gives up on a long `Retry-After`; a benchmark waits it out, without that
time counting against the trial. A used-up daily quota or a refused setting is not a planner miss, so it stops the run."""
from __future__ import annotations

import json
import sys
import time

import httpx

from jumpseat.model.client import Model, ModelError, _asked_wait, _daily

# Seconds between two requests to a host. Cerebras allows 15 a minute on the key used here.
SPACING = {"api.cerebras.ai": 4.2}
BACKOFF = (15.0, 30.0, 65.0, 130.0, 300.0)
FAILED_TRIES = 4  # of a request that gets no answer or a server error
LIMITED_TRIES = 40  # of a request that is rate limited, each after the wait asked for
# Kinds after which no further trial can give a fair result.
FATAL = ("quota", "key_or_model", "unsupported_reasoning", "rate_limit_persists")


class Paced(Model):
    tries = 1  # the app's own retries are replaced by the ones below

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.agent = None  # its deadline is moved by the time spent waiting
        self._last_response: httpx.Response | None = None
        self._sent_at = 0.0
        self._left: tuple[float, float, float] | None = None  # when, requests and tokens left this minute
        self.begin()

    def begin(self) -> None:
        """Forgets what was noted about the trial before."""
        self.waited = 0.0
        self.calls: list[dict] = []
        self.incidents: list[dict] = []
        self.gave_up = ""

    async def _post(self, body, *args, **kwargs) -> httpx.Response:
        r = await super()._post(body, *args, **kwargs)
        self._last_response = r
        return r

    def _sleep(self, seconds: float, why: str) -> None:
        if seconds <= 0:
            return
        if seconds > 5:
            print(f"{self.host}: waiting {seconds:.0f} s ({why})", file=sys.stderr, flush=True)
        time.sleep(seconds)
        self._count(seconds)

    def _count(self, seconds: float) -> None:
        self.waited += seconds
        if self.agent is not None:
            self.agent._deadline += seconds
            self.agent._start += seconds

    def _pace(self, body: dict) -> None:
        self._sleep(self._sent_at + SPACING.get(self.host, 0) - time.monotonic(), "spacing")
        if self._left is None:
            return
        at, requests, tokens = self._left
        # Cerebras sets aside the whole answer limit when it counts tokens.
        need = len(json.dumps(body)) / 4 + (self._max_tokens or 0)
        if requests < 1 or tokens < need:
            self._sleep(at + 61 - time.monotonic(), "minute limit nearly used")
        self._left = None

    def _ask(self, body, stop, patience=None) -> httpx.Response:
        limited = failed = 0
        while True:
            self._pace(body)
            self._last_response, began = None, time.monotonic()
            self._sent_at = began
            try:
                r = super()._ask(body, stop, patience)
            except ModelError as error:
                r = self._last_response
                spent = time.monotonic() - began
                kind = _kind(r)
                noted = {"kind": kind, "http": r.status_code if r is not None else None, "detail": _detail(r, error),
                         "seconds": round(spent, 2), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
                self.incidents.append(noted)
                if kind == "rate_limit":
                    limited += 1
                    if limited >= LIMITED_TRIES:
                        self.gave_up = "rate_limit_persists"
                        raise
                    asked = _asked_wait(r)
                    wait = asked + 1 if asked is not None else BACKOFF[min(limited, len(BACKOFF)) - 1]
                    noted["retry_after"], noted["waited"] = asked, round(wait, 1)
                elif kind == "transient":
                    failed += 1
                    if failed >= FAILED_TRIES:
                        self.gave_up = "no_answer"
                        raise
                    wait = BACKOFF[failed - 1]
                    noted["waited"] = wait
                else:
                    self.gave_up = kind
                    raise
                self._count(spent)  # a try that brought no answer is not the model's time
                self._sleep(wait, f"{kind} {noted['http'] or ''}")
                continue
            self._note(body, r, time.monotonic() - began)
            return r

    def _note(self, body: dict, r: httpx.Response, seconds: float) -> None:
        usage = r.json().get("usage") or {}
        prompt, total = usage.get("prompt_tokens"), usage.get("total_tokens")
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        if reasoning is None and prompt is not None and total is not None:  # Gemini leaves it out of the parts
            reasoning = total - prompt - (usage.get("completion_tokens") or 0)
        day = {k: r.headers[h] for k, h in (("requests_left_today", "x-ratelimit-remaining-requests-day"),
                                            ("tokens_left_today", "x-ratelimit-remaining-tokens-day"))
               if h in r.headers}
        self.calls.append({**day, "reasoning_effort": body.get("reasoning_effort"), "service_tier": body.get("service_tier"),
                           "prompt_tokens": prompt, "completion_tokens": usage.get("completion_tokens"),
                           "reasoning_tokens": reasoning, "seconds": round(seconds, 2)})
        try:
            self._left = (time.monotonic(), float(r.headers["x-ratelimit-remaining-requests-minute"]),
                          float(r.headers["x-ratelimit-remaining-tokens-minute"]))
        except (KeyError, ValueError):
            self._left = None


def _kind(r: httpx.Response | None) -> str:
    if r is None:
        return "transient"  # nothing came: the connection or the time limit
    code, said = r.status_code, r.content.lower()
    if code == 429:
        day = r.headers.get("x-ratelimit-remaining-requests-day") == "0" or b"per day" in said
        return "quota" if day or _daily(r) else "rate_limit"
    if code == 402:
        return "quota"
    if code in (401, 403, 404):
        return "key_or_model"
    if code in (408, 500, 502, 503, 504, 529):
        return "transient"
    if code in (400, 422) and (b"reasoning" in said or b"thinking" in said):
        return "unsupported_reasoning"
    return "rejected"


def _detail(r: httpx.Response | None, error: ModelError) -> str:
    """What the service said, shortened. The app's own message when nothing came."""
    if r is None:
        return str(error)[:200]
    try:
        said = r.json()
        said = said[0] if isinstance(said, list) else said
        said = said.get("error", said)
        return " ".join(str(said.get(k, "")) for k in ("code", "type", "status", "message") if said.get(k))[:300]
    except (ValueError, AttributeError, IndexError):
        return f"HTTP {r.status_code}"

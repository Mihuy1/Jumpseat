"""The same requests with a Google model instead of the local one. Every screen is sent to Google.

    uv run python -m evals.real.cloud gemini-3.5-flash-lite KEYFILE run --set user --seconds 300
    uv run python -m evals.real.cloud gemini-3.5-flash-lite KEYFILE live --wide
    uv run python -m evals.real.cloud gemini-3.5-flash-lite KEYFILE apps

Waiting for the free plan's limits is not counted in the times."""
from __future__ import annotations

import asyncio
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

from openskydive.model.client import Model

from . import apps, live, run

URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class Cloud(Model):
    name = key = ""
    waited = 0.0
    calls: ClassVar[list[tuple[float, int, int]]] = []  # seconds, tokens in, tokens out
    allowed: ClassVar[frozenset[str]] = frozenset()  # the only apps whose window may be sent; empty: all

    def __init__(self, url: str) -> None:
        super().__init__(URL, self.key)

    async def _post(self, body, stop):
        import httpx

        app = re.search(r"Open app: (.*)", str(body["messages"][-1]["content"]).replace("\\n", "\n"))
        if self.allowed and (not app or app[1] not in self.allowed):
            raise RuntimeError(f"{app[1] if app else 'an unknown window'} may not be sent")
        body = {**body, "model": self.name, "reasoning_effort": "minimal", "max_tokens": 2000}
        del body["chat_template_kwargs"]
        async with httpx.AsyncClient(**self._options, timeout=60) as http:
            for wait in (5, 10, 20, 40, 60, 0):
                began = time.monotonic()
                r = await http.post(f"{self._url}/chat/completions", json=body)
                took = time.monotonic() - began
                if r.status_code not in (429, 503) or not wait or "PerDay" in r.text:
                    break
                hint = re.search(r'retryDelay": "(\d+)', r.text)
                await asyncio.sleep(max(wait, int(hint[1]) + 1 if hint else 0))
                Cloud.waited += time.monotonic() - began
        if r.status_code == 200:
            used = r.json()["usage"]
            Cloud.calls.append((took, used["prompt_tokens"], used["total_tokens"] - used["prompt_tokens"]))
        else:
            print("   ", r.status_code, r.text[:500].replace(self.key, "<key>"))
        return r


if __name__ == "__main__":
    Cloud.name, Cloud.key = sys.argv[1], Path(sys.argv[2]).read_text().strip()
    script = {"run": run, "live": live, "apps": apps}[sys.argv[3]]
    if script is apps:
        Cloud.allowed = apps.ALLOWED
    sys.argv[1:] = sys.argv[4:] + (["--label", sys.argv[1]] if script is run else [])
    script.Model = Cloud
    script.time = SimpleNamespace(monotonic=lambda: time.monotonic() - Cloud.waited, sleep=time.sleep)
    try:
        script.main()
    finally:
        n = len(Cloud.calls) or 1
        s, i, o = (sorted(c[k] for c in Cloud.calls) or [0] for k in range(3))
        print(f"{len(Cloud.calls)} calls, median {s[len(s) // 2]:.2f} s, max {s[-1]:.2f} s; {sum(i) / n:.0f} tokens in, "
              f"{sum(o) / n:.0f} out per call; waited {Cloud.waited:.0f} s for the limits")

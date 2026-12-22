"""The whole agent with the real model on made-up screens. uv run pytest tests/model -m model -s

HELD_OUT=1 runs the cases the prompt was not tuned on. Don't tune on them."""
import os
import statistics
import time
from dataclasses import replace

import pytest
from request_cases import CASES, HELD_OUT

pytestmark = pytest.mark.model


def essence(sent):
    """A click on a field right before typing into it makes no difference."""
    return [s for s, following in zip(sent, [*sent[1:], ("",)])
            if not (s[0] == "click" and following[0] == "set_text" and s[1] == following[1])]


def test_requests(model, held, tmp_path, monkeypatch):
    from fake import FakeDesktop, run

    class World(FakeDesktop):
        def click(self, element, count=1):
            super().click(element)
            if element.editable:
                self.now = replace(self.now, elements=[
                    replace(e, focused=e.id == element.id) for e in self.now.elements])

        def open(self, target, browser=None):
            site = isinstance(target, str) and ".".join(host(target).split(".")[-2:])
            self._send("open", site or target.name)

    from openskydive.agent.addresses import host
    from openskydive.agent.loop import Agent

    monkeypatch.setattr(Agent, "_settle", lambda self, before, opening: self.desktop.observe())
    calls, right, original = [], 0, model.complete

    def timed(*args, **options):
        began = time.monotonic()
        try:
            return original(*args, **options)
        finally:
            calls.append(time.monotonic() - began)

    monkeypatch.setattr(model, "complete", timed)
    monkeypatch.setattr(model, "point", lambda capture, target, stop=None: (50, 60))
    cases = HELD_OUT if held else CASES
    if part := os.environ.get("PART"):  # "1/2"
        i, n = map(int, part.split("/"))
        cases = cases[i - 1::n]
    for case in cases:
        desktop, began = World(case.first, case.then, case.apps), time.monotonic()
        r = run(desktop, request=case.request, model=model, tmp=tmp_path, max_seconds=12)
        ok = (essence(r.sent) == case.wants and r.outcome.status in case.status
              and bool(r.asked) == case.asks)
        right += ok
        print(f"\n{'ok ' if ok else 'BAD'} {time.monotonic() - began:4.1f}s {case.request!r}: {r.sent}"
              f" {r.outcome.status}: {r.outcome.message}" + (f" asked {r.asked}" if r.asked else ""), end="")
    print(f"\n{right}/{len(cases)}; {len(calls)} model calls, median {statistics.median(calls):.2f} s,"
          f" max {max(calls):.2f} s")
    assert right >= 0.7 * len(cases)

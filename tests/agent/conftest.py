import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def no_waiting(pretend_time):
    """See `pretend_time`."""


@pytest.fixture(autouse=True)
def runs(tmp_path, monkeypatch):
    """Traces of tests don't belong among the user's."""
    monkeypatch.setenv("JUMPSEAT_RUNS", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def quick(request, monkeypatch):
    """A pretend screen settles at once."""
    from jumpseat.agent.loop import Agent

    if "real_wait" in request.keywords:
        return
    monkeypatch.setattr(Agent, "_settle", lambda self, before, opening, still=0, **kwargs: self._observe())


class Clock:
    """Pretended seconds for the waits of scrolling and feeds: a wait moves it on at once. Each look at it moves it on a
    little too, so that no loop can wait for it forever."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        self.now += 0.001
        return self.now


@pytest.fixture
def clock(monkeypatch):
    """Scrolling waits for a part to stand still and for a feed to load more: in pretended time, so that it takes none."""
    from types import SimpleNamespace

    from jumpseat.agent import feeds, scrolling
    from jumpseat.types import StopToken

    clock = Clock()
    for module in (scrolling, feeds):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=clock.monotonic))

    def wait(self, seconds):
        self.check()
        clock.now += seconds
        self.check()

    monkeypatch.setattr(StopToken, "wait", wait)
    return clock

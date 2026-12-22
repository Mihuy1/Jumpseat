import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def runs(tmp_path, monkeypatch):
    """Traces of tests don't belong among the user's."""
    monkeypatch.setenv("OPENSKYDIVE_RUNS", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def quick(request, monkeypatch):
    """A pretend screen settles at once."""
    from openskydive.agent.loop import Agent

    if "real_wait" in request.keywords:
        return
    monkeypatch.setattr(Agent, "_settle", lambda self, before, opening, still=0: self._observe())

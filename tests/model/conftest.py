"""`-m model` tests talk to a running llama-server and are skipped when there is none.

The server is JUMPSEAT_SERVER_URL, or port JUMPSEAT_PORT (8080) on this machine.

uv run pytest tests/model -m model -s            # development cases
HELD_OUT=1 uv run pytest tests/model -m model -s # held-out cases; don't tune on these
"""

import asyncio
import math
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from jumpseat.model import client
from jumpseat.model.client import Model
from jumpseat.model.server import ModelServer
from jumpseat.types import Stopped, StopToken

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1] / "agent"))


def pytest_configure(config):
    config.addinivalue_line("markers", "model: needs a running model server")


def pytest_collection_modifyitems(config, items):
    if not config.option.markexpr:  # never surprise anyone with GPU load
        for item in items:
            if "model" in item.keywords and item.get_closest_marker("model"):
                item.add_marker(pytest.mark.skip(reason="run with -m model"))


@pytest.fixture(scope="session")
def model():
    server = ModelServer()
    url = server.external_url or f"http://127.0.0.1:{server.port or 8080}"
    key = os.environ.get("JUMPSEAT_API_KEY", "")
    if not server._serves_model(url, key):
        pytest.skip(f"no {server.files.model} at {url}")
    return Model(url, key)


@pytest.fixture(scope="session")
def held():
    return bool(os.environ.get("HELD_OUT"))


@pytest.fixture
def esc_delay(monkeypatch):
    """Presses Esc during a call, just after the client looked for it, and returns how many seconds
    the client asked to sleep from then on. A busy machine wakes it later than it asked, so the real
    time only has to show that nothing else was waited for."""

    def measure(call, ready):
        stop, slept, looks, pressed = StopToken(), [], 0, 0.0

        def sleeping(seconds):
            nonlocal looks, pressed
            looks += ready.is_set()
            if looks == 2:  # well into it
                pressed = time.monotonic()
                stop.stop("esc")
            if stop.stopped:
                slept.append(math.inf if seconds is None else seconds)

        def sleep(seconds):
            sleeping(seconds)
            time.sleep(seconds)

        async def wait(tasks, *, timeout=None, **options):
            sleeping(timeout)
            return await real_wait(tasks, timeout=timeout, **options)

        real_wait = asyncio.wait
        with monkeypatch.context() as patch:
            patch.setattr(client, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep))
            patch.setattr(asyncio, "wait", wait)
            with pytest.raises(Stopped, match="esc"):
                call(stop)
        assert time.monotonic() - pressed < 2
        return sum(slept)

    return measure

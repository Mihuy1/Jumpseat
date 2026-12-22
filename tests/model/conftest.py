"""`-m model` tests talk to a running llama-server and are skipped when there is none.

The server is OPENSKYDIVE_SERVER_URL, or port OPENSKYDIVE_PORT (8080) on this machine.

uv run pytest tests/model -m model -s            # development cases
HELD_OUT=1 uv run pytest tests/model -m model -s # held-out cases; don't tune on these
"""

import os
import sys
from pathlib import Path

import pytest

from openskydive.model.client import Model
from openskydive.model.server import ModelServer

sys.path.insert(0, str(Path(__file__).parent))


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
    key = os.environ.get("OPENSKYDIVE_API_KEY", "")
    if not server._serves_model(url, key):
        pytest.skip(f"no {server.files.model} at {url}")
    return Model(url, key)


@pytest.fixture(scope="session")
def held():
    return bool(os.environ.get("HELD_OUT"))

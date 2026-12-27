"""No test sees the user's own settings, Keychain, Hugging Face cache, or outbound network."""
import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest

from jumpseat import settings
from jumpseat.model import key

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Stands in for macOS's `security`. Notes how it was called, and keeps the keys in a file.
SECURITY = """#!{python}
import json, pathlib, shlex, sys

calls, items = pathlib.Path({calls!r}), pathlib.Path({items!r})
text = sys.stdin.read()
with calls.open("a") as f:
    f.write(json.dumps([sys.argv[1:], text]) + "\\n")
stored = json.loads(items.read_text())
words = shlex.split(text) if sys.argv[1:] == ["-i"] else sys.argv[1:]
option = dict(zip(words, words[1:]))
place = option["-s"] + " " + option["-a"]
if words[0] == "add-generic-password":
    if place in stored and "-U" not in words:
        sys.exit(45)
    items.write_text(json.dumps({{**stored, place: option["-w"]}}))
elif words[0] == "delete-generic-password":
    if place not in stored:
        sys.exit(44)
    stored.pop(place)
    items.write_text(json.dumps(stored))
elif place in stored:
    print(stored[place])
else:
    sys.exit(44)
"""


@pytest.fixture(scope="session", autouse=True)
def not_the_users_own(tmp_path_factory):
    """For the whole run, so that nothing is left open between two tests either."""
    folder = tmp_path_factory.mktemp("home")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "DEFAULT", folder / "config.toml")
        patch.setattr(key, "SECURITY", str(folder / "no-security-in-tests"))
        patch.setenv("JUMPSEAT_CONFIG", str(folder / "config.toml"))
        patch.setenv("JUMPSEAT_RUNS", str(folder / "runs"))
        if not os.environ.get("JUMPSEAT_REAL_SPEECH"):
            hf_home = folder / "hf"
            hf_cache = hf_home / "hub"
            patch.setenv("HF_HOME", str(hf_home))
            patch.setenv("HF_HUB_CACHE", str(hf_cache))
            if "huggingface_hub.constants" in sys.modules:
                patch.setattr(sys.modules["huggingface_hub.constants"], "HF_HUB_CACHE", str(hf_cache))
        yield


@pytest.fixture(autouse=True)
def block_outbound_http(request, monkeypatch):
    """Fail loudly if a non-live test tries to reach the real internet over httpx."""
    if (
        request.node.get_closest_marker("live")
        or request.node.get_closest_marker("model")
        or os.environ.get("JUMPSEAT_REAL_SPEECH")
    ):
        return

    real_sync = httpx.HTTPTransport.handle_request
    real_async = httpx.AsyncHTTPTransport.handle_async_request

    def _guard_sync(self, req):
        if req.url.host not in LOCAL_HOSTS:
            raise RuntimeError(f"Blocked real outbound HTTP request in test: {req.method} {req.url}")
        return real_sync(self, req)

    async def _guard_async(self, req):
        if req.url.host not in LOCAL_HOSTS:
            raise RuntimeError(f"Blocked real outbound HTTP request in test: {req.method} {req.url}")
        return await real_async(self, req)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _guard_sync)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _guard_async)


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    """Where the settings are in this test. The file isn't there yet."""
    file = tmp_path / "settings" / "config.toml"
    monkeypatch.setenv("JUMPSEAT_CONFIG", str(file))
    return file


@pytest.fixture
def keychain(tmp_path, monkeypatch):
    calls, items = tmp_path / "security-calls", tmp_path / "security-items"
    calls.write_text("")
    items.write_text("{}")
    program = tmp_path / "security"
    program.write_text(SECURITY.format(python=sys.executable, calls=str(calls), items=str(items)))
    program.chmod(0o755)
    monkeypatch.setattr(key, "SECURITY", str(program))
    return SimpleNamespace(
        calls=lambda: [json.loads(line) for line in calls.read_text().splitlines()],
        items=lambda: json.loads(items.read_text()),
    )

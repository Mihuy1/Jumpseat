"""No test sees the user's own settings, Keychain, Hugging Face cache, or outbound network."""
import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest

try:
    import httpx2
except ImportError:  # pragma: no cover - optional when huggingface_hub doesn't pull httpx2
    httpx2 = None

from jumpseat import settings
from jumpseat.model import key

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_allowed_host(host: str) -> bool:
    return host in LOCAL_HOSTS or host == "invalid" or host.endswith(".invalid")


def _guard_httpx_library(monkeypatch, lib) -> None:
    real_sync = lib.HTTPTransport.handle_request
    real_async = lib.AsyncHTTPTransport.handle_async_request

    def _guard_sync(self, req):
        if not _is_allowed_host(req.url.host):
            raise RuntimeError(f"Blocked real outbound HTTP request in test: {req.method} {req.url}")
        return real_sync(self, req)

    async def _guard_async(self, req):
        if not _is_allowed_host(req.url.host):
            raise RuntimeError(f"Blocked real outbound HTTP request in test: {req.method} {req.url}")
        return await real_async(self, req)

    monkeypatch.setattr(lib.HTTPTransport, "handle_request", _guard_sync)
    monkeypatch.setattr(lib.AsyncHTTPTransport, "handle_async_request", _guard_async)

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
            hf_xet = hf_home / "xet"
            patch.setenv("HF_HOME", str(hf_home))
            patch.setenv("HF_HUB_CACHE", str(hf_cache))
            patch.setenv("HF_XET_CACHE", str(hf_xet))
            if (hf_constants := sys.modules.get("huggingface_hub.constants")) is not None:
                for attr, value in (
                    ("HF_HOME", str(hf_home)),
                    ("HF_HUB_CACHE", str(hf_cache)),
                    ("HUGGINGFACE_HUB_CACHE", str(hf_cache)),
                    ("HF_XET_CACHE", str(hf_xet)),
                    ("HF_TOKEN_PATH", str(hf_home / "token")),
                    ("HF_STORED_TOKENS_PATH", str(hf_home / "stored_tokens")),
                ):
                    if hasattr(hf_constants, attr):
                        patch.setattr(hf_constants, attr, value)
            if (
                hf_cache_mgr := sys.modules.get("huggingface_hub.utils._cache_manager")
            ) is not None and hasattr(hf_cache_mgr, "HF_HUB_CACHE"):
                patch.setattr(hf_cache_mgr, "HF_HUB_CACHE", str(hf_cache))
        yield


@pytest.fixture(autouse=True)
def block_outbound_http(request, monkeypatch):
    """Fail loudly if a non-live test tries to reach the real internet over httpx/httpx2."""
    if (
        request.node.get_closest_marker("live")
        or request.node.get_closest_marker("model")
        or os.environ.get("JUMPSEAT_REAL_SPEECH")
    ):
        return

    _guard_httpx_library(monkeypatch, httpx)
    if httpx2 is not None:
        _guard_httpx_library(monkeypatch, httpx2)


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    """Where the settings are in this test. The file isn't there yet."""
    file = tmp_path / "settings" / "config.toml"
    monkeypatch.setenv("JUMPSEAT_CONFIG", str(file))
    return file


@pytest.fixture
def stuck_hub(tmp_path, monkeypatch):
    """Local model downloads use a transfer that ignores what its progress callbacks raise."""
    import huggingface_hub

    from jumpseat.model import server
    from tests import stuck_hub

    folder = tmp_path / "stuck-hub"
    folder.mkdir()
    monkeypatch.setenv("STUCK_HUB", str(folder))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", stuck_hub.download)
    monkeypatch.setattr(server, "_download_worker", stuck_hub.worker, raising=False)
    return stuck_hub.StuckHub(folder)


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

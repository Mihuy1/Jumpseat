"""No test sees the user's own settings, Keychain, Hugging Face cache, or outbound network."""
import os
import sys
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

try:
    import httpx2
except ImportError:  # pragma: no cover - optional when huggingface_hub doesn't pull httpx2
    httpx2 = None

from jumpseat import settings
from jumpseat.model import key
from jumpseat.model import keychain as keychain_module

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


def pytest_configure(config):
    if "live" in (config.option.markexpr or "") and config.getoption("numprocesses", None):
        raise pytest.UsageError("live tests share one screen, run them without -n")


class FakeKeychain:
    """Stands in for `model/keychain.py`. Notes what was called, and which Python made each item."""

    OK, NOT_FOUND, REFUSED, LOCKED = (
        keychain_module.OK, keychain_module.NOT_FOUND, keychain_module.REFUSED, keychain_module.LOCKED)

    def __init__(self):
        self._calls, self._items, self.python = [], {}, 1
        self.fails = {}  # function name -> status

    def calls(self):
        return self._calls

    def items(self):
        return {account: data.decode() for account, (_, data) in self._items.items()}

    def _status(self, name, account, *, there):
        self._calls.append((name, account))
        if name in self.fails:
            return self.fails[name]
        if there != (account in self._items):
            return self.NOT_FOUND if there else -25299
        return self.OK

    def get(self, account):
        status = self._status("get", account, there=True)
        if status == self.OK and self._items[account][0] != self.python:
            status = self.REFUSED
        return status, self._items[account][1] if status == self.OK else b""

    def add(self, account, secret):
        status = self._status("add", account, there=False)
        if status == self.OK:
            self._items[account] = (self.python, secret)
        return status

    def update(self, account, secret):
        status = self._status("update", account, there=True)
        if status == self.OK:
            # As on macOS: changing the item of another Python makes it unreadable for both.
            maker = self._items[account][0]
            self._items[account] = (maker if maker == self.python else None, secret)
        return status

    def remove(self, account):
        status = self._status("remove", account, there=True)
        if status == self.OK:
            del self._items[account]
        return status


class NoKeychain:
    def __getattr__(self, name):
        raise AssertionError("A test without the `keychain` fixture used the Keychain")


@pytest.fixture(scope="session", autouse=True)
def not_the_users_own(tmp_path_factory):
    """For the whole run, so that nothing is left open between two tests either."""
    folder = tmp_path_factory.mktemp("home")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "DEFAULT", folder / "config.toml")
        patch.setattr(key, "keychain", NoKeychain())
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
def pretend_time(request, monkeypatch):
    """Waiting takes no time: the clock jumps ahead instead. Between waits it runs as usual, and the code that waits is
    the real one. Only for the thread of the test; `real_time` and `live` tests really wait."""
    if request.node.get_closest_marker("live") or request.node.get_closest_marker("real_time"):
        return
    from jumpseat import types

    monotonic, sleep, ours, skipped = time.monotonic, time.sleep, threading.current_thread(), 0.0

    def skip(seconds):
        nonlocal skipped
        if threading.current_thread() is ours:
            skipped += seconds
        else:
            sleep(seconds)

    class Event(threading.Event):
        def wait(self, timeout=None):
            if timeout is None or threading.current_thread() is not ours:
                return super().wait(timeout)
            if not self.is_set():
                skip(timeout)
            return self.is_set()

    monkeypatch.setattr(time, "monotonic", lambda: monotonic() + skipped)
    monkeypatch.setattr(time, "sleep", skip)
    monkeypatch.setattr(types, "threading", SimpleNamespace(Event=Event, Lock=threading.Lock))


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
def keychain(monkeypatch):
    fake = FakeKeychain()
    monkeypatch.setattr(key, "keychain", fake)
    return fake

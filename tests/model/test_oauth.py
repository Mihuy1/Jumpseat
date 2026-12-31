"""OAuth PKCE flows (Sign in with ChatGPT + OpenRouter) and chunked Keychain token storage."""
import base64
import hashlib
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from jumpseat.model import key, oauth
from jumpseat.model.client import ModelError


def test_a_model_list_that_cannot_be_loaded_is_an_error():
    with pytest.raises(ModelError, match="Could not reach OpenAI"):
        oauth.list_chatgpt_models("sk-secret", models_url="http://127.0.0.1:9/v1/models")


# PKCE & LoopbackCallback


def test_pkce_pair_follows_rfc7636_s256():
    verifier, challenge = oauth.pkce_pair()
    assert 43 <= len(verifier) <= 128
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    assert challenge == expected
    assert "=" not in challenge


def test_loopback_callback_ignores_other_paths_and_verifies_state():
    listener = oauth.LoopbackCallback(expected_path="/callback", expected_state="good-state")
    assert listener.redirect_uri.startswith("http://127.0.0.1:")

    def send():
        with httpx.Client(trust_env=False) as http:
            r404 = http.get(f"http://127.0.0.1:{listener.port}/favicon.ico")
            assert r404.status_code == 404
            r200 = http.get(f"{listener.redirect_uri}?code=abc123&state=good-state")
            assert r200.status_code == 200
            assert r200.headers["Cache-Control"] == "no-store"

    t = threading.Thread(target=send)
    t.start()
    params = listener.wait(timeout=5.0)
    t.join()
    assert params == {"code": "abc123", "state": "good-state"}


def test_loopback_callback_rejects_csrf_state_mismatch():
    listener = oauth.LoopbackCallback(expected_path="/callback", expected_state="expected-state")

    def send():
        with httpx.Client(trust_env=False) as http:
            r = http.get(f"{listener.redirect_uri}?code=abc123&state=wrong-state")
            assert r.status_code == 400

    t = threading.Thread(target=send)
    t.start()
    with pytest.raises(ModelError, match="state mismatch"):
        listener.wait(timeout=5.0)
    t.join()


def test_loopback_callback_times_out_cleanly():
    listener = oauth.LoopbackCallback(expected_path="/callback", expected_state="s")
    with pytest.raises(ModelError, match="timed out"):
        listener.wait(timeout=0.05)


def test_loopback_callback_cancels_promptly_and_closes_server():
    cancel = threading.Event()
    listener = oauth.LoopbackCallback(expected_path="/callback", expected_state="s")
    port = listener.port

    def cancel_soon():
        time.sleep(0.05)
        cancel.set()

    started = time.monotonic()
    t = threading.Thread(target=cancel_soon)
    t.start()
    with pytest.raises(oauth.OAuthCancelledError, match="cancelled"):
        listener.wait(timeout=180.0, cancel_event=cancel)
    elapsed = time.monotonic() - started
    t.join()

    assert elapsed < 2.0
    assert listener._closed is True
    with pytest.raises(httpx.HTTPError), httpx.Client(trust_env=False, timeout=0.3) as http:
        http.get(f"http://127.0.0.1:{port}/callback?code=late&state=s")


def test_login_chatgpt_cancels_via_cancel_event_and_exposes_url(keychain, fake_openai_oauth):
    cancel = threading.Event()
    seen_urls: list[str] = []

    def cancel_on_open(url: str) -> None:
        threading.Timer(0.05, cancel.set).start()

    started = time.monotonic()
    with pytest.raises(oauth.OAuthCancelledError, match="cancelled"):
        oauth.login_chatgpt(
            open_browser=cancel_on_open,
            on_url=seen_urls.append,
            cancel_event=cancel,
            timeout=180.0,
            discovery_url=f"{fake_openai_oauth.url}/.well-known/openid-configuration",
            models_url=f"{fake_openai_oauth.url}/v1/models",
        )
    elapsed = time.monotonic() - started

    assert elapsed < 2.0
    assert len(seen_urls) == 1
    assert "code_challenge=" in seen_urls[0]
    assert not oauth.has_chatgpt_session()


def test_login_openrouter_cancels_via_cancel_event_and_exposes_url(keychain, fake_openrouter_oauth):
    cancel = threading.Event()
    seen_urls: list[str] = []

    def cancel_on_open(url: str) -> None:
        threading.Timer(0.05, cancel.set).start()

    started = time.monotonic()
    with pytest.raises(oauth.OAuthCancelledError, match="cancelled"):
        oauth.login_openrouter(
            open_browser=cancel_on_open,
            on_url=seen_urls.append,
            cancel_event=cancel,
            timeout=180.0,
            auth_url=f"{fake_openrouter_oauth.url}/auth",
            keys_url=f"{fake_openrouter_oauth.url}/api/v1/auth/keys",
        )
    elapsed = time.monotonic() - started

    assert elapsed < 2.0
    assert len(seen_urls) == 1
    assert seen_urls[0].startswith(f"{fake_openrouter_oauth.url}/auth?")
    assert not key.has("openrouter.ai")


# Chunked Keychain storage for long JWTs


def test_keychain_blob_handles_long_jwts_and_cleans_up_on_shrink_and_delete(keychain):
    long_access = "eyJ" + ("aB1_" * 900)  # 3603 chars > USABLE 2000 limit
    long_refresh = "rt_" + ("xY9-" * 700)  # 2803 chars
    payload = {
        "access_token": long_access,
        "refresh_token": long_refresh,
        "client_id": "oaiapp_test123",
        "ext_agent_host_id": "host-uuid-1",
        "expires_at": 1234567890.0,
    }
    key.store_blob(oauth.CHATGPT_ACCOUNT, payload)

    # Multiple chunks were written, none passed via argv, each chunk <= BLOB_CHUNK.
    items = keychain.items()
    manifest = items[f"jumpseat {oauth.CHATGPT_ACCOUNT}"]
    assert manifest.startswith("v1:")
    chunk_count = int(manifest.split(":")[1])
    assert chunk_count >= 5
    for idx in range(chunk_count):
        chunk = items[f"jumpseat {oauth.CHATGPT_ACCOUNT}#{idx}"]
        assert len(chunk) <= key.BLOB_CHUNK
    argv_words = [w for argv, _ in keychain.calls() for w in argv]
    assert not any(long_access[:40] in w or long_refresh[:40] in w for w in argv_words)
    assert key.read_blob(oauth.CHATGPT_ACCOUNT) == payload

    # Overwriting with a shorter payload removes stale trailing chunks.
    small = {"client_id": "oaiapp_test123", "access_token": "short"}
    key.store_blob(oauth.CHATGPT_ACCOUNT, small)
    assert key.read_blob(oauth.CHATGPT_ACCOUNT) == small
    assert f"jumpseat {oauth.CHATGPT_ACCOUNT}#1" not in keychain.items()

    # Delete removes manifest and chunks.
    assert key.delete_blob(oauth.CHATGPT_ACCOUNT) is True
    assert keychain.items() == {}
    assert key.read_blob(oauth.CHATGPT_ACCOUNT) is None
    assert key.delete_blob(oauth.CHATGPT_ACCOUNT) is False


# Fake OAuth servers


@pytest.fixture
def fake_openai_oauth():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    state = SimpleNamespace(
        token_requests=[],
        nonce="",
        revocations=[],
        model_requests=[],
        token_status=200,
        token_response=None,
        refresh_response=None,
        models_response={
            "models": [
                {"slug": "gpt-6-luna", "display_name": "GPT-6 Luna", "visibility": "list"},
                {"slug": "internal-hidden", "display_name": "Hidden", "visibility": "hide"},
                {"slug": "gpt-5.4", "display_name": "GPT-5.4", "visibility": "list"},
            ]
        },
        url="",
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/.well-known/openid-configuration":
                data = json.dumps({
                    "issuer": oauth.OPENAI_ISSUER,
                    "jwks_uri": f"{state.url}/keys",
                    "revocation_endpoint": f"{state.url}/revoke",
                    "authorization_endpoint": f"{state.url}/api/accounts/authorize",
                    "token_endpoint": f"{state.url}/api/accounts/oauth/token",
                }).encode()
                self._send(200, data)
            elif self.path == "/keys":
                self._send(200, json.dumps({"keys": [dict(public, kid="test")]}).encode())
            elif self.path == "/v1/models":
                state.model_requests.append(self.headers.get("Authorization"))
                self._send(200, json.dumps(state.models_response).encode())
            else:
                self._send(404, b"{}")

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            form = {k: v[0] for k, v in urllib.parse.parse_qs(body).items()}
            if self.path == "/revoke":
                state.revocations.append(form)
                self._send(200, b"")
                return
            state.token_requests.append((self.path, form))
            if form.get("grant_type") == "refresh_token" and state.refresh_response is not None:
                status, payload = state.refresh_response
            elif state.token_response is not None:
                status, payload = state.token_response
            else:
                status = state.token_status
                payload = {
                    "id_token": jwt.encode({
                        "iss": oauth.OPENAI_ISSUER, "sub": "account", "aud": form["client_id"],
                        "nonce": state.nonce, "exp": int(time.time()) + 600,
                    }, private, algorithm="RS256", headers={"kid": "test"}),
                    "access_token": "jwt-access-" + ("A" * 2400),
                    "refresh_token": "jwt-refresh-" + ("R" * 2400),
                    "expires_in": 3600,
                    "scope": oauth.OPENAI_SCOPES,
                }
            self._send(status, json.dumps(payload).encode())

        def _send(self, status, data):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    state.url = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def fake_openrouter_oauth():
    state = SimpleNamespace(
        key_requests=[],
        status=200,
        response={"key": "sk-or-v1-test-key-12345"},
        url="",
    )

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.key_requests.append((self.path, body))
            data = json.dumps(state.response).encode()
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
    state.url = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    httpd.shutdown()
    httpd.server_close()


# OpenAI Sign in with ChatGPT (SIWC)


def test_chatgpt_dynamic_registration_returning_login_and_logout(keychain, fake_openai_oauth):
    opened: list[dict[str, str]] = []

    def simulate_browser(url: str) -> None:
        parsed = urllib.parse.urlsplit(url)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        fake_openai_oauth.nonce = params["nonce"]
        opened.append(params)
        cb_params = {"code": "auth-code-1", "state": params["state"]}
        if params["client_id"] == oauth.OPENAI_DYNAMIC_CLIENT_ID:
            cb_params["client_id"] = "oaiapp_issued_42"
        cb_url = f"{params['redirect_uri']}?{urllib.parse.urlencode(cb_params)}"
        threading.Thread(
            target=lambda: httpx.get(cb_url, trust_env=False), daemon=True
        ).start()

    bare_host_id = "2f1c7a52-6f0e-4f43-9a53-0d6c1f7f3b11"
    key.store_blob(oauth.CHATGPT_ACCOUNT, {"ext_agent_host_id": bare_host_id})
    session, models = oauth.login_chatgpt(
        open_browser=simulate_browser,
        discovery_url=f"{fake_openai_oauth.url}/.well-known/openid-configuration",
        models_url=f"{fake_openai_oauth.url}/v1/models",
    )

    # First login: dynamic_agent_client + agent_name_hint + ext_agent_host_id + PKCE S256 + scopes.
    first = opened[0]
    assert first["client_id"] == "dynamic_agent_client"
    assert first["agent_name_hint"] == "Jumpseat"
    # A bare UUID saved by an older version is converted; OpenAI rejects it without the prefix.
    assert first["ext_agent_host_id"] == f"urn:uuid:{bare_host_id}"
    assert first["code_challenge_method"] == "S256"
    assert first["resource"] == "https://api.openai.com/v1"
    assert "chatgpt.tokens.use.direct" in first["scope"].split()
    assert "offline_access" in first["scope"].split()
    assert first["nonce"]

    # Token exchange used issued client_id + matching PKCE verifier.
    path, form = fake_openai_oauth.token_requests[0]
    assert path == "/api/accounts/oauth/token"
    assert form["grant_type"] == "authorization_code"
    assert form["client_id"] == "oaiapp_issued_42"
    assert form["code"] == "auth-code-1"
    assert form["resource"] == "https://api.openai.com/v1"
    digest = hashlib.sha256(form["code_verifier"].encode("ascii")).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii") == first["code_challenge"]

    # Session stored in Keychain (long JWTs intact) and redacted in repr.
    assert session.client_id == "oaiapp_issued_42"
    assert len(session.access_token) > 2000
    assert session.access_token not in repr(session)
    assert session.refresh_token not in repr(session)
    assert oauth.read_chatgpt_session() == session

    # Model list filtered to visibility == "list" preserving order.
    assert models == [("gpt-6-luna", "GPT-6 Luna"), ("gpt-5.4", "GPT-5.4")]

    assert oauth.cached_chatgpt_models() == models

    # Returning login reuses saved client_id + ext_agent_host_id and omits agent_name_hint.
    session2, _ = oauth.login_chatgpt(
        open_browser=simulate_browser,
        discovery_url=f"{fake_openai_oauth.url}/.well-known/openid-configuration",
        models_url=f"{fake_openai_oauth.url}/v1/models",
    )
    second = opened[1]
    assert second["client_id"] == "oaiapp_issued_42"
    assert second["ext_agent_host_id"] == first["ext_agent_host_id"]
    assert "agent_name_hint" not in second
    assert session2.client_id == "oaiapp_issued_42"

    # Logout clears stored credentials.
    discovery = f"{fake_openai_oauth.url}/.well-known/openid-configuration"
    assert oauth.logout_chatgpt(discovery_url=discovery) is True
    assert fake_openai_oauth.revocations == [{
        "client_id": session.client_id, "token_type_hint": "refresh_token",
        "token": session.refresh_token,
    }]
    assert oauth.logout_chatgpt() is False
    assert oauth.cached_chatgpt_models() is None
    with pytest.raises(ModelError, match="jumpseat login"):
        oauth.read_chatgpt_session()


def test_chatgpt_model_cache_is_account_specific_and_survives_failed_refresh(config, monkeypatch):
    session = oauth.ChatGPTSession("secret", "renew", "client", "host", 123, subject="alice")
    record = session.to_record()
    monkeypatch.setattr(key, "read_blob", lambda account: record)
    models = [("first", "First"), ("second", "Second")]
    oauth.cache_chatgpt_models(session, models)
    path, = (config.parent / "cache").iterdir()
    assert json.loads(path.read_text()) == [list(row) for row in models]
    original = path.stat()
    oauth.cache_chatgpt_models(session, [])
    oauth.cache_chatgpt_models(session, models)
    assert path.stat().st_ino == original.st_ino
    assert oauth.cached_chatgpt_models() == models
    record["subject"] = "bob"
    assert oauth.cached_chatgpt_models() == []
    record["subject"] = "alice"
    path.write_text('[[42, "bad"]]')
    assert oauth.cached_chatgpt_models() == []
    oauth.cache_chatgpt_models(session, models[::-1])
    assert oauth.cached_chatgpt_models() == models[::-1]


def test_chatgpt_login_rejects_missing_direct_scope(keychain, fake_openai_oauth):
    fake_openai_oauth.token_response = (200, {
        "access_token": "tok-identity-only",
        "refresh_token": "ref-identity-only",
        "expires_in": 3600,
        "scope": "openid profile email offline_access",
    })

    def simulate_browser(url: str) -> None:
        params = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
        cb = f"{params['redirect_uri']}?code=c1&state={params['state']}&client_id=oaiapp_1"
        threading.Thread(target=lambda: httpx.get(cb, trust_env=False), daemon=True).start()

    with pytest.raises(ModelError, match="plan access was not granted"):
        oauth.login_chatgpt(
            open_browser=simulate_browser,
            discovery_url=f"{fake_openai_oauth.url}/.well-known/openid-configuration",
            token_url=f"{fake_openai_oauth.url}/api/accounts/oauth/token",
        )
    assert set(key.read_blob(oauth.CHATGPT_ACCOUNT)) == {"ext_agent_host_id"}


def test_chatgpt_proactive_refresh_rotation_and_invalid_grant(keychain, fake_openai_oauth):
    now = [1000.0]
    initial = oauth.ChatGPTSession(
        access_token="old-access-token",
        refresh_token="old-refresh-token",
        client_id="oaiapp_99",
        ext_agent_host_id="host-99",
        expires_at=1050.0,  # within 60s skew
        earliest_refresh_at=1020.0,
        scope=oauth.OPENAI_SCOPES,
    )
    key.store_blob(oauth.CHATGPT_ACCOUNT, initial.to_record())

    auth = oauth.ChatGPTAuth(
        initial,
        token_url=f"{fake_openai_oauth.url}/api/accounts/oauth/token",
        clock=lambda: now[0],
    )
    # Before earliest_refresh_at and not yet expired: does not refresh yet.
    assert auth.access_token() == "old-access-token"
    assert not fake_openai_oauth.token_requests

    # Once past earliest_refresh_at (and within skew), proactively refreshes and rotates token.
    now[0] = 1025.0
    fake_openai_oauth.refresh_response = (200, {
        "access_token": "new-access-token",
        "refresh_token": "rotated-refresh-token",
        "expires_in": 3600,
        "scope": oauth.OPENAI_SCOPES,
    })
    assert auth.access_token() == "new-access-token"
    _, form = fake_openai_oauth.token_requests[-1]
    assert form == {
        "grant_type": "refresh_token",
        "client_id": "oaiapp_99",
        "refresh_token": "old-refresh-token",
        "resource": "https://api.openai.com/v1",
    }
    stored = oauth.read_chatgpt_session()
    assert stored.access_token == "new-access-token"
    assert stored.refresh_token == "rotated-refresh-token"

    other = oauth.ChatGPTAuth(initial, token_url=f"{fake_openai_oauth.url}/api/accounts/oauth/token")
    assert other.refresh_after_unauthorized(initial.access_token) == "new-access-token"
    assert len(fake_openai_oauth.token_requests) == 1

    # invalid_grant clears tokens while preserving client_id & ext_agent_host_id for re-auth.
    fake_openai_oauth.refresh_response = (400, {"error": "invalid_grant"})
    with pytest.raises(ModelError, match="jumpseat login") as caught:
        auth.refresh_after_unauthorized("new-access-token")
    assert "rotated-refresh-token" not in str(caught.value)
    retained = key.read_blob(oauth.CHATGPT_ACCOUNT)
    assert retained is not None
    assert retained["client_id"] == "oaiapp_99"
    assert retained["ext_agent_host_id"] == "host-99"
    assert retained["access_token"] == "" and retained["refresh_token"] == ""


# OpenRouter OAuth PKCE


def test_openrouter_oauth_pkce_stores_key_in_keychain_and_logout(keychain, fake_openrouter_oauth):
    opened: list[dict[str, str]] = []

    def simulate_browser(url: str) -> None:
        parsed = urllib.parse.urlsplit(url)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        opened.append(params)
        cb_url = f"{params['callback_url']}?code=or-code-999"
        threading.Thread(target=lambda: httpx.get(cb_url, trust_env=False), daemon=True).start()

    host = oauth.login_openrouter(
        open_browser=simulate_browser,
        auth_url=f"{fake_openrouter_oauth.url}/auth",
        keys_url=f"{fake_openrouter_oauth.url}/api/v1/auth/keys",
    )
    assert host == "openrouter.ai"
    assert key.read("openrouter.ai") == "sk-or-v1-test-key-12345"

    req_params = opened[0]
    assert req_params["callback_url"].startswith("http://127.0.0.1:")
    assert req_params["code_challenge_method"] == "S256"

    path, body = fake_openrouter_oauth.key_requests[0]
    assert path == "/api/v1/auth/keys"
    assert body["code"] == "or-code-999"
    assert body["code_challenge_method"] == "S256"
    digest = hashlib.sha256(body["code_verifier"].encode("ascii")).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii") == req_params["code_challenge"]

    assert oauth.logout_openrouter() is True
    assert oauth.logout_openrouter() is False


def test_openrouter_oauth_error_does_not_leak_code_or_key(keychain, fake_openrouter_oauth):
    fake_openrouter_oauth.status = 400
    fake_openrouter_oauth.response = {"error": "secret-code-or-code-999"}

    def simulate_browser(url: str) -> None:
        params = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
        cb = f"{params['callback_url']}?code=secret-code-or-code-999"
        threading.Thread(target=lambda: httpx.get(cb, trust_env=False), daemon=True).start()

    with pytest.raises(ModelError, match="OpenRouter refused") as caught:
        oauth.login_openrouter(
            open_browser=simulate_browser,
            auth_url=f"{fake_openrouter_oauth.url}/auth",
            keys_url=f"{fake_openrouter_oauth.url}/api/v1/auth/keys",
        )
    assert "secret-code" not in str(caught.value)
    assert keychain.items() == {}

def test_wrong_nonce_never_replaces_session(keychain, fake_openai_oauth):
    def browser(url):
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        httpx.get(params["redirect_uri"][0], trust_env=False,
                  params={"state": params["state"][0], "client_id": "test", "code": "one"})

    with pytest.raises(ModelError, match="verify"):
        oauth.login_chatgpt(open_browser=browser,
                            discovery_url=f"{fake_openai_oauth.url}/.well-known/openid-configuration")
    assert not fake_openai_oauth.model_requests
    assert set(key.read_blob(oauth.CHATGPT_ACCOUNT)) == {"ext_agent_host_id"}


def test_failed_keychain_overwrite_preserves_previous_session(keychain, monkeypatch):
    key.store_blob("test", {"old": "a" * 2500})
    before = keychain.items()
    store = key._store_raw

    def fail_second(account, secret, error):
        if account.endswith("#1"):
            raise ModelError(error)
        store(account, secret, error)

    monkeypatch.setattr(key, "_store_raw", fail_second)
    with pytest.raises(ModelError):
        key.store_blob("test", {"new": "b" * 2500})
    assert keychain.items() == before


def test_concurrent_refresh_uses_rotating_token_once(keychain, fake_openai_oauth):
    from concurrent.futures import ThreadPoolExecutor

    session = oauth.ChatGPTSession("expired", "refresh", "client", "host", 1,
                                   scope=oauth.OPENAI_SCOPES)
    key.store_blob(oauth.CHATGPT_ACCOUNT, session.to_record())
    fake_openai_oauth.refresh_response = (200, {"access_token": "new", "refresh_token": "rotated"})
    auths = [oauth.ChatGPTAuth(session, token_url=f"{fake_openai_oauth.url}/token")
             for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda auth: auth.access_token(), auths)) == ["new", "new"]
    assert len(fake_openai_oauth.token_requests) == 1
    assert oauth.read_chatgpt_session().refresh_token == "rotated"


def test_unconfirmed_revocation_still_clears_tokens(keychain, monkeypatch):
    session = oauth.ChatGPTSession("access", "refresh", "client", "host", 1)
    key.store_blob(oauth.CHATGPT_ACCOUNT, session.to_record())
    monkeypatch.setattr(oauth, "_revoke", lambda session, url: False)
    with pytest.raises(ModelError, match="Remote revocation was not confirmed"):
        oauth.logout_chatgpt()
    with pytest.raises(ModelError, match="login"):
        oauth.read_chatgpt_session()


def test_cancel_after_browser_callback_preserves_existing_key(keychain, fake_openrouter_oauth,
                                                              monkeypatch):
    cancel = threading.Event()
    key.store("openrouter.ai", "old-key")
    usable = key.usable

    def validate(value):
        if value == fake_openrouter_oauth.response["key"]:
            cancel.set()
        return usable(value)

    def browser(url):
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        httpx.get(params["callback_url"][0], params={"code": "one"}, trust_env=False)

    monkeypatch.setattr(key, "usable", validate)
    with pytest.raises(oauth.OAuthCancelledError):
        oauth.login_openrouter(open_browser=browser, cancel_event=cancel,
                               auth_url=f"{fake_openrouter_oauth.url}/auth",
                               keys_url=f"{fake_openrouter_oauth.url}/api/v1/auth/keys")
    assert key.read("openrouter.ai") == "old-key"

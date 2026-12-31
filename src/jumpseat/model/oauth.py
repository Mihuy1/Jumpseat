"""Browser sign-in (OAuth 2.0 + PKCE) for Sign in with ChatGPT and OpenRouter.

Tokens, refresh tokens and keys are kept in the macOS Keychain. Neither they nor authorization
codes are ever written to config files, logs or error messages."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
import uuid
import webbrowser
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import jwt

from .. import settings
from . import key
from .client import ModelError, local_client

# OpenAI Sign in with ChatGPT (SIWC) for open-source / local apps
OPENAI_ISSUER = "https://auth.openai.com"
OPENAI_DISCOVERY_URL = "https://auth.openai.com/.well-known/openid-configuration"
OPENAI_AUTHORIZE_URL = "https://auth.openai.com/api/accounts/authorize"
OPENAI_TOKEN_URL = "https://auth.openai.com/api/accounts/oauth/token"
OPENAI_RESOURCE = "https://api.openai.com/v1"
OPENAI_MODELS_URL = "https://api.openai.com/v1/models"
OPENAI_DYNAMIC_CLIENT_ID = "dynamic_agent_client"
OPENAI_AGENT_NAME_HINT = "Jumpseat"
OPENAI_DIRECT_SCOPE = "chatgpt.tokens.use.direct"
OPENAI_SCOPES = (
    "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
)
CHATGPT_ACCOUNT = "chatgpt:api.openai.com"

# OpenRouter OAuth PKCE
OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"
OPENROUTER_HOST = "openrouter.ai"

LOGIN_TIMEOUT = 180.0  # seconds to finish signing in in the browser
HTTP_TIMEOUT = 20.0  # seconds for token exchange / refresh / model listing
REFRESH_SKEW = 60.0  # seconds before access-token expiry to refresh proactively

_DONE_HTML = (
    b"<!doctype html><meta charset=utf-8><title>Jumpseat</title>"
    b"<body style='font-family:system-ui,sans-serif;padding:2rem'>"
    b"<h2>Sign-in complete</h2>"
    b"<p>You can close this tab and return to Jumpseat.</p></body>"
)
_ERROR_HTML = (
    b"<!doctype html><meta charset=utf-8><title>Jumpseat</title>"
    b"<body style='font-family:system-ui,sans-serif;padding:2rem'>"
    b"<h2>Sign-in did not finish</h2>"
    b"<p>Return to your terminal to see what happened.</p></body>"
)


class OAuthCancelledError(ModelError):
    """Raised when an in-progress browser sign-in is cancelled."""


def _check_cancelled(event: threading.Event | None) -> None:
    if event is not None and event.is_set():
        raise OAuthCancelledError("Sign-in was cancelled.")


def pkce_pair() -> tuple[str, str]:
    """Returns (code_verifier, code_challenge) using PKCE S256 (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class LoopbackCallback:
    """One-shot HTTP callback listener bound strictly to 127.0.0.1."""

    def __init__(self, *, expected_path: str = "/callback",
                 expected_state: str | None = None, port: int = 0) -> None:
        self._expected_path = expected_path
        self._expected_state = expected_state
        self._done = threading.Event()
        self._params: dict[str, str] | None = None
        self._error: str = ""
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path != owner._expected_path:
                    self._reply(404, b"Not found")
                    return
                raw = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
                params = {k: v[0] for k, v in raw.items() if v}
                with owner._lock:
                    if owner._done.is_set():
                        self._reply(200, _DONE_HTML)
                        return
                    if any(len(values) != 1 for values in raw.values()):
                        self._reply(400, _ERROR_HTML)
                        return
                    if owner._expected_state is not None:
                        got_state = params.get("state", "")
                        if not got_state.isascii() or not secrets.compare_digest(
                            got_state, owner._expected_state
                        ):
                            owner._error = "state_mismatch"
                            owner._done.set()
                            self._reply(400, _ERROR_HTML)
                            return
                    owner._params = params
                    owner._done.set()
                body = _ERROR_HTML if "error" in params else _DONE_HTML
                self._reply(200, body)

            def _reply(self, status: int, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass  # never log callback URLs (they contain authorization codes)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._closed = False
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, args=(0.05,), name="oauth-callback", daemon=True
        )
        self._thread.start()

    @property
    def port(self) -> int:
        return int(self._httpd.server_port)

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.port}{self._expected_path}"

    def wait(
        self,
        timeout: float = LOGIN_TIMEOUT,
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, str]:
        try:
            deadline = time.monotonic() + timeout
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise OAuthCancelledError("Sign-in was cancelled.")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ModelError("Sign-in timed out. Try again.")
                wait_for = min(0.05, remaining) if cancel_event is not None else remaining
                if self._done.wait(wait_for):
                    break
            if self._error == "state_mismatch":
                raise ModelError("Sign-in failed security verification (state mismatch). "
                                 "Try again.")
            assert self._params is not None
            return dict(self._params)
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2.0)


@dataclass(frozen=True, slots=True)
class ChatGPTSession:
    access_token: str
    refresh_token: str
    client_id: str
    ext_agent_host_id: str
    expires_at: float
    earliest_refresh_at: float = 0.0
    scope: str = ""
    subject: str = ""

    def __repr__(self) -> str:
        return (f"ChatGPTSession(client_id={self.client_id!r}, "
                f"expires_at={self.expires_at!r}, has_refresh={bool(self.refresh_token)})")

    def to_record(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "client_id": self.client_id,
            "ext_agent_host_id": self.ext_agent_host_id,
            "expires_at": self.expires_at,
            "earliest_refresh_at": self.earliest_refresh_at,
            "scope": self.scope,
            "subject": self.subject,
        }

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> ChatGPTSession:
        return cls(
            access_token=str(record.get("access_token") or ""),
            refresh_token=str(record.get("refresh_token") or ""),
            client_id=str(record.get("client_id") or ""),
            ext_agent_host_id=str(record.get("ext_agent_host_id") or ""),
            expires_at=float(record.get("expires_at") or 0.0),
            earliest_refresh_at=float(record.get("earliest_refresh_at") or 0.0),
            scope=str(record.get("scope") or ""),
            subject=str(record.get("subject") or ""),
        )


def _parse_timestamp(value: Any) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        try:
            return float(text)
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(text).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _same_origin(url: str, reference: str) -> bool:
    a, b = urllib.parse.urlsplit(url), urllib.parse.urlsplit(reference)
    return bool(a.scheme and a.netloc and a.scheme == b.scheme and a.netloc == b.netloc)


@contextmanager
def _session_lock() -> Iterator[None]:
    """Serialize rotation across the app, CLI and eval processes sharing this Keychain."""
    path = settings.DEFAULT.with_name("chatgpt.lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
    except OSError:
        raise ModelError("Could not lock the ChatGPT sign-in data.") from None


def _discover_openai_endpoints(discovery_url: str) -> dict[str, str]:
    endpoints = {
        "authorization_endpoint": OPENAI_AUTHORIZE_URL,
        "token_endpoint": OPENAI_TOKEN_URL,
        "jwks_uri": OPENAI_ISSUER + "/.well-known/jwks.json",
        "revocation_endpoint": OPENAI_ISSUER + "/api/accounts/oauth/revoke",
    }
    try:
        with local_client(timeout=10.0) as http:
            response = http.get(discovery_url)
        data = response.json() if response.status_code == 200 else None
        if isinstance(data, dict) and data.get("issuer") == OPENAI_ISSUER:
            for name in endpoints:
                url = data.get(name)
                if isinstance(url, str) and _same_origin(url, discovery_url):
                    endpoints[name] = url
    except (httpx.HTTPError, ValueError, TypeError):
        pass
    return endpoints


def _verified_subject(token: Any, client_id: str, nonce: str, jwks_uri: str) -> str:
    try:
        if isinstance(token, str):
            kid = jwt.get_unverified_header(token)["kid"]
            with local_client(timeout=HTTP_TIMEOUT) as http:
                response = http.get(jwks_uri)
                response.raise_for_status()
            signing_key = jwt.PyJWKSet.from_dict(response.json())[kid]
            claims = jwt.decode(token, signing_key.key, algorithms=["RS256"],
                                audience=client_id, issuer=OPENAI_ISSUER,
                                options={"require": ["exp", "sub", "nonce"]})
            if claims["nonce"] == nonce and claims["sub"]:
                return claims["sub"]
    except (jwt.PyJWTError, httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
        pass
    raise ModelError("Could not verify the ChatGPT account. Try again.")


def _valid_access_token(payload: Any) -> bool:
    token = payload.get("access_token") if isinstance(payload, dict) else None
    return (isinstance(token, str) and bool(token) and token.isascii()
            and token.isprintable() and " " not in token)


def _safe_oauth_error(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    if isinstance(err, str) and err.isascii() and len(err) <= 64 and " " not in err:
        return err
    if isinstance(err, dict):
        code = err.get("code")
        if isinstance(code, str) and code.isascii() and len(code) <= 64 and " " not in code:
            return code
    return ""


def _save_chatgpt_session(session: ChatGPTSession, account: str = CHATGPT_ACCOUNT) -> None:
    key.store_blob(account, session.to_record())


def _clear_chatgpt_tokens(session: ChatGPTSession, account: str = CHATGPT_ACCOUNT) -> None:
    """Clears unusable tokens while retaining client_id and ext_agent_host_id for re-auth."""
    if session.client_id or session.ext_agent_host_id:
        key.store_blob(account, {
            "access_token": "",
            "refresh_token": "",
            "client_id": session.client_id,
            "ext_agent_host_id": session.ext_agent_host_id,
            "expires_at": 0.0,
            "earliest_refresh_at": 0.0,
            "scope": "",
            "subject": session.subject,
        })
    else:
        key.delete(account)


def has_chatgpt_session(account: str = CHATGPT_ACCOUNT) -> bool:
    """True when a ChatGPT access or refresh token is stored in the Keychain."""
    record = key.read_blob(account)
    return bool(record and (record.get("access_token") or record.get("refresh_token")))


def read_chatgpt_session(account: str = CHATGPT_ACCOUNT) -> ChatGPTSession:
    with _session_lock():
        return _read_session(account)


def _read_session(account: str) -> ChatGPTSession:
    record = key.read_blob(account)
    if not record:
        raise ModelError("You are not signed in with ChatGPT yet. Sign in under Settings, or run "
                         "“jumpseat login” in a terminal, then try again.")
    try:
        session = ChatGPTSession.from_record(record)
    except (ValueError, TypeError, OverflowError):
        raise ModelError("Invalid ChatGPT credentials. Sign in again in Settings, or run “jumpseat login”.") from None
    if session.access_token and not _valid_access_token(record):
        raise ModelError("Invalid ChatGPT credentials. Sign in again in Settings, or run “jumpseat login”.")
    if not session.access_token and not session.refresh_token:
        raise ModelError("Your ChatGPT sign-in expired. Sign in again in Settings, or run "
                         "“jumpseat login” in a terminal, then try again.")
    return session


def _model_cache_path(subject: str) -> Path:
    digest = hashlib.sha256(subject.encode()).hexdigest()
    return settings.path().parent / "cache" / f"chatgpt-models-{digest}.json"


def cached_chatgpt_models() -> list[tuple[str, str]] | None:
    """Read sign-in status and cached choices with one Keychain lookup. None means signed out."""
    record = key.read_blob(CHATGPT_ACCOUNT)
    if not record or not (record.get("access_token") or record.get("refresh_token")):
        return None
    subject = record.get("subject")
    if not isinstance(subject, str) or not subject:
        return []
    try:
        data = json.loads(_model_cache_path(subject).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list) or not all(
        isinstance(row, list) and len(row) == 2 and all(isinstance(v, str) and v for v in row)
        for row in data
    ):
        return []
    return [(slug, label) for slug, label in data]


def cache_chatgpt_models(session: ChatGPTSession, models: list[tuple[str, str]]) -> None:
    """Keep the last successful list. Cache failures must never block sign-in."""
    if not session.subject or not models:
        return
    path = _model_cache_path(session.subject)
    temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        content = json.dumps(models)
        if path.exists() and path.read_bytes() == content.encode():
            return
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            temp.write_text(content, encoding="utf-8")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    except OSError:
        pass


def list_chatgpt_models(access_token: str, *, models_url: str = OPENAI_MODELS_URL
                        ) -> list[tuple[str, str]]:
    """Returns [(slug, display_name)] in server order: of `models` those with visibility == 'list', of a plain
    `data` list all."""
    unreadable = "OpenAI sent an unreadable model list."
    try:
        with local_client(access_token, timeout=10.0) as http:
            response = http.get(models_url)
        if response.status_code != 200:
            raise ModelError(f"Could not load ChatGPT models ({response.status_code}).")
        data = response.json()
    except httpx.HTTPError:
        raise ModelError("Could not reach OpenAI to load models.") from None
    except ValueError:
        raise ModelError(unreadable) from None
    if not isinstance(data, dict):
        raise ModelError(unreadable)
    if isinstance(data.get("models"), list):
        found: list[tuple[str, str]] = []
        for item in data["models"]:
            if isinstance(item, dict) and item.get("visibility") == "list":
                slug = item.get("slug")
                if isinstance(slug, str) and slug:
                    display = item.get("display_name")
                    found.append((slug, display if isinstance(display, str) and display else slug))
        return found
    if isinstance(data.get("data"), list):
        return [
            (item["id"], item["id"])
            for item in data["data"]
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
        ]
    raise ModelError(unreadable)


def _host_id(saved: Any) -> str:
    """This Mac's stable host ID. OpenAI rejects bare UUIDs, which older versions saved."""
    if not saved:
        return uuid.uuid4().urn
    try:
        return uuid.UUID(str(saved)).urn
    except ValueError:
        return str(saved)


def login_chatgpt(
    *,
    open_browser: Callable[[str], Any] = webbrowser.open,
    on_url: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = LOGIN_TIMEOUT,
    authorize_url: str | None = None,
    token_url: str | None = None,
    discovery_url: str = OPENAI_DISCOVERY_URL,
    resource: str = OPENAI_RESOURCE,
    models_url: str = OPENAI_MODELS_URL,
    account: str = CHATGPT_ACCOUNT,
) -> tuple[ChatGPTSession, list[tuple[str, str]]]:
    """Runs Sign in with ChatGPT (PKCE + dynamic client registration) and stores tokens in Keychain."""
    if cancel_event is not None and cancel_event.is_set():
        raise OAuthCancelledError("ChatGPT sign-in was cancelled.")
    endpoints = _discover_openai_endpoints(discovery_url)
    _check_cancelled(cancel_event)
    authorize_url = authorize_url or endpoints["authorization_endpoint"]
    token_url = token_url or endpoints["token_endpoint"]

    with _session_lock():
        try:
            existing = key.read_blob(account) or {}
        except key.Unreadable:
            existing = {}
        host_id = _host_id(existing.get("ext_agent_host_id"))
        if existing.get("ext_agent_host_id") != host_id:
            existing["ext_agent_host_id"] = host_id
            key.store_blob(account, existing)
    saved_client_id = str(existing.get("client_id") or "")
    if saved_client_id == OPENAI_DYNAMIC_CLIENT_ID:
        saved_client_id = ""
    ext_agent_host_id = existing["ext_agent_host_id"]
    initial_client_id = saved_client_id or OPENAI_DYNAMIC_CLIENT_ID

    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    listener = LoopbackCallback(expected_path="/callback", expected_state=state)
    try:
        query: dict[str, str] = {
            "response_type": "code",
            "client_id": initial_client_id,
            "redirect_uri": listener.redirect_uri,
            "scope": OPENAI_SCOPES,
            "resource": resource,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "ext_agent_host_id": ext_agent_host_id,
        }
        if initial_client_id == OPENAI_DYNAMIC_CLIENT_ID:
            query["agent_name_hint"] = OPENAI_AGENT_NAME_HINT
        url = f"{authorize_url}?{urllib.parse.urlencode(query)}"
        if on_url is not None:
            on_url(url)
        _check_cancelled(cancel_event)
        open_browser(url)
        callback = listener.wait(timeout=timeout, cancel_event=cancel_event)
    finally:
        listener.close()

    _check_cancelled(cancel_event)
    if err := callback.get("error"):
        if err == "access_denied":
            raise ModelError("ChatGPT sign-in was cancelled.")
        raise ModelError("ChatGPT sign-in did not complete. Try again.")

    code = callback.get("code", "")
    if not code:
        raise ModelError("ChatGPT sign-in returned no authorization code. Try again.")

    issued_client_id = callback.get("client_id") or saved_client_id
    if saved_client_id and issued_client_id != saved_client_id:
        raise ModelError("ChatGPT returned a different client ID. Sign-in was cancelled.")
    if callback.get("iss", OPENAI_ISSUER) != OPENAI_ISSUER:
        raise ModelError("ChatGPT returned an unexpected issuer. Sign-in was cancelled.")
    if not issued_client_id or issued_client_id == OPENAI_DYNAMIC_CLIENT_ID:
        raise ModelError("ChatGPT sign-in did not return a client ID. Try again.")

    form = {
        "grant_type": "authorization_code",
        "client_id": issued_client_id,
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": listener.redirect_uri,
        "resource": resource,
    }
    try:
        with local_client(timeout=HTTP_TIMEOUT) as http:
            response = http.post(token_url, data=form)
    except httpx.HTTPError:
        raise ModelError("Could not reach OpenAI to finish signing in. Check your internet "
                         "connection and try again.") from None

    if response.status_code != 200:
        if not saved_client_id and _safe_oauth_error(response) == "invalid_grant":
            # Never replay a rejected code. Reuse this registration on the next login.
            with _session_lock():
                if key.read_blob(account) == existing:
                    key.store_blob(account, {**existing, "client_id": issued_client_id})
        raise ModelError(f"OpenAI refused to finish signing in ({response.status_code}). "
                         "Try again.")
    try:
        payload = response.json()
    except ValueError:
        raise ModelError("OpenAI sent an unreadable sign-in response. Try again.") from None
    if not _valid_access_token(payload):
        raise ModelError("OpenAI did not return an access token. Try again.")

    granted_scope = str(payload.get("scope") or "")
    if OPENAI_DIRECT_SCOPE not in granted_scope.split():
        raise ModelError("ChatGPT plan access was not granted during sign-in. Make sure your "
                         "ChatGPT plan supports direct app access, then try again.")

    subject = _verified_subject(payload.get("id_token"), issued_client_id, nonce,
                                endpoints["jwks_uri"])
    if existing.get("subject") and existing["subject"] != subject:
        raise ModelError("The ChatGPT account changed. Sign-in was cancelled.")
    now = time.time()
    expires_in = payload.get("expires_in", 3600)
    try:
        ttl = max(0.0, float(expires_in))
    except (TypeError, ValueError):
        ttl = 3600.0
    session = ChatGPTSession(
        access_token=payload["access_token"],
        refresh_token=str(payload.get("refresh_token") or ""),
        client_id=issued_client_id,
        ext_agent_host_id=ext_agent_host_id,
        expires_at=now + ttl,
        earliest_refresh_at=_parse_timestamp(payload.get("earliest_refresh_at")),
        scope=granted_scope,
        subject=subject,
    )
    try:
        models = list_chatgpt_models(session.access_token, models_url=models_url)
    except ModelError:
        models = []  # not needed to sign in; Settings asks again and says why
    with _session_lock():
        _check_cancelled(cancel_event)
        if key.read_blob(account) != existing:
            raise ModelError("ChatGPT sign-in changed during login. Please try again.")
        _save_chatgpt_session(session, account=account)
    cache_chatgpt_models(session, models)
    return session, models


def refresh_chatgpt_session(
    session: ChatGPTSession,
    *,
    token_url: str = OPENAI_TOKEN_URL,
    resource: str = OPENAI_RESOURCE,
    account: str = CHATGPT_ACCOUNT,
) -> ChatGPTSession:
    """Refreshes a ChatGPT OAuth access token and persists the rotated refresh token."""
    if not session.refresh_token or not session.client_id:
        _clear_chatgpt_tokens(session, account=account)
        raise ModelError("Your ChatGPT sign-in expired. Sign in again in Settings, or run "
                         "“jumpseat login” in a terminal, then try again.")

    form = {
        "grant_type": "refresh_token",
        "client_id": session.client_id,
        "refresh_token": session.refresh_token,
        "resource": resource,
    }
    try:
        with local_client(timeout=HTTP_TIMEOUT) as http:
            response = http.post(token_url, data=form)
    except httpx.HTTPError:
        raise ModelError("Could not reach OpenAI to refresh your ChatGPT sign-in. Check your "
                         "internet connection and try again.") from None

    if response.status_code in (400, 401):
        err = _safe_oauth_error(response)
        if err in ("invalid_grant", "invalid_refresh_token", "token_expired",
                   "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused"):
            _clear_chatgpt_tokens(session, account=account)
            raise ModelError("Your ChatGPT sign-in expired or was revoked. Sign in again in Settings, "
                             "or run “jumpseat login” in a terminal, then try again.")
        raise ModelError(f"OpenAI refused to refresh your ChatGPT sign-in ({response.status_code}). "
                         "Run “jumpseat login” in a terminal, then try again.")
    if response.status_code != 200:
        raise ModelError(f"OpenAI could not refresh your ChatGPT sign-in ({response.status_code}). "
                         "Try again in a moment.")

    try:
        payload = response.json()
    except ValueError:
        raise ModelError("OpenAI sent an unreadable refresh response. Try again.") from None
    if not _valid_access_token(payload):
        raise ModelError("OpenAI did not return a refreshed access token. Run “jumpseat login” "
                         "in a terminal, then try again.")

    granted_scope = str(payload.get("scope") or session.scope)
    if OPENAI_DIRECT_SCOPE not in granted_scope.split():
        _clear_chatgpt_tokens(session, account=account)
        raise ModelError("ChatGPT plan access is no longer active on this sign-in. Run "
                         "“jumpseat login” in a terminal, then try again.")

    now = time.time()
    expires_in = payload.get("expires_in", 3600)
    try:
        ttl = max(0.0, float(expires_in))
    except (TypeError, ValueError):
        ttl = 3600.0
    updated = ChatGPTSession(
        access_token=payload["access_token"],
        refresh_token=str(payload.get("refresh_token") or session.refresh_token),
        client_id=session.client_id,
        ext_agent_host_id=session.ext_agent_host_id,
        expires_at=now + ttl,
        earliest_refresh_at=_parse_timestamp(payload.get("earliest_refresh_at")),
        scope=granted_scope,
        subject=session.subject,
    )
    _save_chatgpt_session(updated, account=account)
    return updated


class ChatGPTAuth:
    """Thread-safe ChatGPT OAuth credential manager with proactive and 401-triggered refresh."""

    def __init__(
        self,
        session: ChatGPTSession,
        *,
        token_url: str = OPENAI_TOKEN_URL,
        resource: str = OPENAI_RESOURCE,
        account: str = CHATGPT_ACCOUNT,
        clock: Callable[[], float] = time.time,
        refresh_skew: float = REFRESH_SKEW,
    ) -> None:
        self._session = session
        self._token_url = token_url
        self._resource = resource
        self._account = account
        self._clock = clock
        self._refresh_skew = refresh_skew

    def __repr__(self) -> str:
        return f"ChatGPTAuth(session={self._session!r})"

    @property
    def session(self) -> ChatGPTSession:
        return self._session

    def _refresh(self, failed_token: str | None = None) -> str:
        with _session_lock():
            current = _read_session(self._account)
            if (current.client_id, current.subject) != (self._session.client_id, self._session.subject):
                raise ModelError("The ChatGPT account changed. Please start a new request.")
            self._session = current
            if failed_token is not None and current.access_token != failed_token:
                return current.access_token
            if failed_token is None and not self._due(current):
                return current.access_token
            if self._clock() < current.earliest_refresh_at:
                raise ModelError("ChatGPT cannot refresh this sign-in yet. Try again later.")
            self._session = refresh_chatgpt_session(
                current, token_url=self._token_url, resource=self._resource, account=self._account,
            )
            return self._session.access_token

    def _due(self, session: ChatGPTSession) -> bool:
        now = self._clock()
        return (not session.access_token or now >= session.expires_at
                or (now >= session.expires_at - self._refresh_skew
                    and now >= session.earliest_refresh_at and bool(session.refresh_token)))

    def access_token(self) -> str:
        current = self._session
        return self._refresh() if self._due(current) else current.access_token

    def refresh_after_unauthorized(self, failed_token: str) -> str:
        return self._refresh(failed_token)


def _revoke(session: ChatGPTSession, discovery_url: str) -> bool:
    url = _discover_openai_endpoints(discovery_url)["revocation_endpoint"]
    form = {"client_id": session.client_id, "token_type_hint": "refresh_token",
            "token": session.refresh_token}
    with local_client(timeout=HTTP_TIMEOUT) as http:
        for attempt in range(2):
            if attempt:
                time.sleep(1)
            try:
                response = http.post(url, data=form)
                if response.status_code < 500:
                    return response.status_code == 200
            except httpx.HTTPError:
                continue
    return False


def logout_chatgpt(account: str = CHATGPT_ACCOUNT, *,
                   discovery_url: str = OPENAI_DISCOVERY_URL) -> bool:
    """Revoke the renewable session, keeping only registration metadata for reauthorization."""
    with _session_lock():
        try:
            record = key.read_blob(account)
        except key.Unreadable:
            key.delete(account)
            raise ModelError("The unreadable sign-in was removed from this Mac. It could not be "
                             "revoked, so disconnect Jumpseat in ChatGPT Settings.") from None
        if not record or not (record.get("access_token") or record.get("refresh_token")):
            return False
        session = _read_session(account)
        confirmed = not session.refresh_token or _revoke(session, discovery_url)
        _clear_chatgpt_tokens(session, account)
        if not confirmed:
            raise ModelError("Signed out locally. Remote revocation was not confirmed. "
                             "Disconnect Jumpseat in ChatGPT Settings.")
        return True


def login_openrouter(
    *,
    open_browser: Callable[[str], Any] = webbrowser.open,
    on_url: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = LOGIN_TIMEOUT,
    auth_url: str = OPENROUTER_AUTH_URL,
    keys_url: str = OPENROUTER_KEYS_URL,
    host: str = OPENROUTER_HOST,
) -> str:
    """Runs OpenRouter OAuth PKCE and stores the resulting user-scoped API key in the Keychain."""
    if cancel_event is not None and cancel_event.is_set():
        raise OAuthCancelledError("OpenRouter sign-in was cancelled.")
    verifier, challenge = pkce_pair()
    callback_path = f"/callback/{secrets.token_urlsafe(16)}"
    listener = LoopbackCallback(expected_path=callback_path)
    try:
        query = {
            "callback_url": listener.redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        url = f"{auth_url}?{urllib.parse.urlencode(query)}"
        if on_url is not None:
            on_url(url)
        _check_cancelled(cancel_event)
        open_browser(url)
        callback = listener.wait(timeout=timeout, cancel_event=cancel_event)
    finally:
        listener.close()

    _check_cancelled(cancel_event)
    if callback.get("error"):
        raise ModelError("OpenRouter sign-in did not complete. Try again.")

    code = callback.get("code", "")
    if not code:
        raise ModelError("OpenRouter sign-in returned no authorization code. Try again.")

    body = {
        "code": code,
        "code_verifier": verifier,
        "code_challenge_method": "S256",
    }
    try:
        with local_client(timeout=HTTP_TIMEOUT) as http:
            response = http.post(keys_url, json=body)
    except httpx.HTTPError:
        raise ModelError("Could not reach OpenRouter to finish signing in. Check your internet "
                         "connection and try again.") from None

    if response.status_code != 200:
        raise ModelError(f"OpenRouter refused to create an API key ({response.status_code}). "
                         "Try again.")
    try:
        payload = response.json()
    except ValueError:
        raise ModelError("OpenRouter sent an unreadable sign-in response. Try again.") from None
    api_key = payload.get("key") if isinstance(payload, dict) else None
    if not isinstance(api_key, str) or not key.usable(api_key):
        raise ModelError("OpenRouter did not return a usable API key. Try again.")

    _check_cancelled(cancel_event)
    key.store(host, api_key)
    return host


def logout_openrouter(host: str = OPENROUTER_HOST) -> bool:
    """Removes the stored OpenRouter API key from the Keychain."""
    return key.delete(host)

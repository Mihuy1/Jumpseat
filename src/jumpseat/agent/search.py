"""Helpers for the cloud-only `search_web` Action: query safety, address-bar focus, and result checks."""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import parse_qs, quote_plus, urlencode

from ..types import Address, Element, Observation
from . import addresses

GOOGLE_SEARCH = "https://www.google.com/search"
GOOGLE_HOSTS = frozenset({"google.com", "www.google.com"})
ADDRESS_FIELD = re.compile(r"\b(web ?site|address|url|location)\b|smart search", re.IGNORECASE)
_SEARCH_PARAMS = ("q", "p", "query", "search_query", "wd", "text", "k")

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_DANGEROUS_PREFIX = re.compile(
    r"^(?:(?!https?://)[a-z][a-z0-9+.-]*://|[/\\~]|\.{1,2}/|"
    r"(?:javascript|data|blob|about|file|ftp|mailto|tel|sms|chrome|chrome-extension|"
    r"edge|safari|brave|arc|vivaldi|opera|firefox|view-source|webkit|feed|itms|itms-apps|"
    r"x-apple|shortcut|shortcuts):)",
    re.IGNORECASE,
)
_SINGLE_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:(?!\s)", re.IGNORECASE)
_LOCALHOST = re.compile(r"^localhost(?::\d{1,5})?(?:[/?#]\S*)?$", re.IGNORECASE)
_IPV4 = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?(?:[/?#]\S*)?$")
_IPV6 = re.compile(r"^(?:\[[0-9a-f:]+\](?::\d{1,5})?|::1)(?:[/?#]\S*)?$", re.IGNORECASE)
_HOST_PORT = re.compile(r"^(?=[a-z0-9-]*[a-z])[a-z0-9](?:[a-z0-9-]*[a-z0-9])?:\d{1,5}(?:[/?#]\S*)?$", re.IGNORECASE)
_DOMAIN_LIKE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}\.?(?::\d{1,5})?(?:[/?#]\S*)?$",
    re.IGNORECASE,
)
_MESSAGE_FIELD = re.compile(
    r"\b(i?message|comment|reply|respond|tweet|post|chat|happening|write (?:a|to|something))\b",
    re.IGNORECASE,
)


def normalize_query(query: str) -> str:
    """Collapse internal whitespace without altering query words."""
    return " ".join(query.split())


def _scrub(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).replace("。", ".")
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Cf").strip()


def has_control_chars(query: str) -> bool:
    return bool(_CONTROL_CHARS.search(query))


def dangerous_scheme_or_path(query: str) -> bool:
    """True for non-http schemes, URL scheme prefixes, or local/protocol-relative paths."""
    if has_control_chars(query):
        return True
    cleaned = _scrub(query).strip("\"'")
    return bool(_DANGEROUS_PREFIX.match(cleaned))


def looks_like_address(query: str) -> bool:
    """True when typing `query` into a browser address bar could navigate directly."""
    if dangerous_scheme_or_path(query):
        return True
    cleaned = _scrub(query).strip("\"'")
    if re.match(r"^https?://", cleaned, re.IGNORECASE):
        return True
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    if "://" in cleaned or cleaned.casefold().startswith("www."):
        return True
    if _SINGLE_SCHEME.match(cleaned) or _LOCALHOST.fullmatch(cleaned):
        return True
    if _IPV4.fullmatch(cleaned) or _IPV6.fullmatch(cleaned) or _HOST_PORT.fullmatch(cleaned):
        return True
    if _DOMAIN_LIKE.fullmatch(cleaned):
        return True
    return "@" in cleaned and ("." in cleaned or ":" in cleaned)


def google_url(query: str) -> str:
    """Explicit Google search URL carrying `query` as the `q` parameter."""
    return f"{GOOGLE_SEARCH}?{urlencode({'q': normalize_query(query)}, quote_via=quote_plus)}"


def is_address_field_name(name: str) -> bool:
    return bool(ADDRESS_FIELD.search(name)) and "mail" not in name.casefold()


def is_address_bar(element: Element | None) -> bool:
    """Whether `element` is a focused, enabled, editable, non-secure browser address bar."""
    return (
        element is not None
        and element.focused
        and element.enabled
        and element.editable
        and not element.secure
        and not element.page
        and element.role in ("textfield", "combobox")
        and is_address_field_name(element.name)
    )


def query_matches(expected: str, actual: str | None) -> bool:
    """Whether a field value holds exactly the intended search query."""
    return actual is not None and normalize_query(actual) == normalize_query(expected)


def is_google_page(obs: Observation) -> bool:
    return obs.address is Address.WEBSITE and addresses.host(obs.url) == "google.com"


def google_search_field(obs: Observation) -> Element | None:
    """Unique, editable, non-secure Google search field on the current page, or None."""
    if not is_google_page(obs) or obs.dialog or obs.truncated:
        return None
    matches = [
        e for e in obs.elements
        if e.page and e.enabled and e.editable and not e.secure
        and e.role in ("textfield", "combobox", "textarea")
        and (e.search or bool(re.search(r"\bsearch\b", e.name, re.IGNORECASE)))
        and not _MESSAGE_FIELD.search(e.name)
    ]
    return matches[0] if len(matches) == 1 else None


def verified(query: str, engine: str, before: Observation, now: Observation) -> bool:
    """Whether `now` honestly confirms that the requested web search loaded."""
    if now.dialog or now.loading or now.address is not Address.WEBSITE:
        return False
    parts = addresses._web_address(now.url)
    if parts is None:
        return False
    wanted = normalize_query(query).casefold()
    params = parse_qs(parts.query)
    if engine == "google":
        if (parts.hostname or "").removeprefix("www.").lower() != "google.com":
            return False
        if parts.path.rstrip("/") != "/search":
            return False
        return any(normalize_query(val).casefold() == wanted for val in params.get("q", ()))
    if now.url == before.url and (now.window_key, now.app_id) == (before.window_key, before.app_id):
        return False
    for key in _SEARCH_PARAMS:
        if any(normalize_query(val).casefold() == wanted for val in params.get(key, ())):
            return True
    return False

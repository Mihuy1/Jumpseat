"""Recognize multilingual app open and switch Instant Actions.

Follows existing Open precedence: a matching control or item in the Current window
defers to the planner, an unambiguous open window tab matches next, then a running or
installed app resolved via the desktop adapter, and only then a website that is known by name or
said as a domain. Files, unknown names, ambiguous names, negations, corrections, and compound
Requests defer safely.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ...desktop.base import Desktop
from ...desktop.macos_apps import looks_like_path_or_scheme, whole_name
from ...types import Action, AppRef, DesktopError, Item, Kind, Observation, SeveralApps
from .. import approval, words
from ..addresses import FILE_ENDINGS, _tab_title, open_tab, plain
from . import tab_actions, websites

_VOCAB_PATH = Path(__file__).with_name("apps.json")
_TRAILING_PUNCT = re.compile(r"[.!?…]+$")
_BREAK_PUNCT = re.compile(r"[.!?…]\s|[,;\n\r\t\"“”]")
_EDGE_QUOTE = re.compile(r"^['‘’]|['‘’]$")
_BAD_TARGET = re.compile(r"[/\\:<>|*?#\x00-\x1f]|^[-.~]")
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")
_TAB_SPLIT = re.compile(r"\s[-–—|·:/]\s")
_CURRENT_WINDOW_ROLES = frozenset(
    ("link", "button", "row", "menuitem", "checkbox", "radio", "combobox", "tab")
)


@lru_cache(maxsize=1)
def _vocab() -> dict[str, object]:
    data = json.loads(_VOCAB_PATH.read_text(encoding="utf-8"))
    def by_len(items: list[str]) -> tuple[str, ...]:
        return tuple(sorted({_compact(i) for i in items}, key=len, reverse=True))
    return {
        "polite_prefixes": by_len(data["polite_prefixes"]),
        "polite_suffixes": by_len(data["polite_suffixes"]),
        "open_prefixes": by_len(data["open_prefixes"]),
        "switch_prefixes": by_len(data["switch_prefixes"]),
        "target_prefixes": by_len(data["target_prefixes"]),
        "target_suffixes": by_len(data["target_suffixes"]),
        "browser_aliases": frozenset(_compact(a) for a in data["browser_aliases"]),
        "reserved_targets": frozenset(_compact(t) for t in data["reserved_targets"]),
        "defer_tokens": frozenset(_compact(t) for t in data["defer_tokens"]),
        "defer_phrases": tuple(_compact(p) for p in data["defer_phrases"]),
    }


@dataclass(slots=True, kw_only=True)
class OpenNamed(Action):
    """`text` may be another name than the one said, such as "reddit" for "redditiin"."""
    said: str = field(default="", compare=False)  # the words of the Request that name it


@dataclass(slots=True, kw_only=True)
class OpenApp(OpenNamed):
    """Pin the exact installed app across revalidation and repeats."""
    app: AppRef


@dataclass(slots=True, kw_only=True)
class OpenSite(OpenNamed):
    """A website. `url` is the exact address, pinned across revalidation and repeats."""


def recognize(
    text: str,
    obs: Observation,
    *,
    desktop: Desktop | None = None,
    resolve_app: Callable[[str], AppRef] | None = None,
) -> Action | None:
    """Match a whole open/switch Request for an app, tab or website against Open precedence rules.

    Expects normalized text (casefolded, whitespace and pauses cleaned, leading fillers
    stripped with meaningful punctuation and names preserved). Pass `desktop` (or
    `resolve_app`) to resolve running/installed apps without touching the live OS.
    """
    parsed = None if tab_actions.intent(text) else _parse_request(text)  # "open a new tab" names nothing
    if parsed is None:
        return None
    target, explicit_switch = parsed
    resolver = resolve_app or (desktop.resolve_app if desktop is not None else None)
    return _resolve(target, explicit_switch, obs, resolver, qualifiers=True)


def _resolve(target: str, explicit_switch: bool, obs: Observation,
             resolver: Callable[[str], AppRef] | None, *, qualifiers: bool) -> Action | None:
    vocab = _vocab()
    browser_aliases: frozenset[str] = vocab["browser_aliases"]  # type: ignore[assignment]
    is_browser_alias = target in browser_aliases
    lookup = "default browser" if is_browser_alias else target

    # 1. Existing Open precedence: a matching control or item in the Current window wins
    # over switching apps or tabs (skip for explicit app-switch verbs and "default browser").
    if not explicit_switch and not is_browser_alias and _in_current_window(lookup, obs):
        return None

    # 2. Open window tab (checked before installed apps, matching Agent._destination).
    if not is_browser_alias:
        tab_state = _tab_match(lookup, obs)
        if tab_state == "ambiguous":
            return None
        if tab_state == "unique":
            return Action(Kind.OPEN, text=lookup, last=True)

    # 3. Running or installed app via the provided desktop resolver.
    if resolver is None:
        return None
    app = _safe_resolve(resolver, lookup)
    if app is None:
        # Try the literal name first (App Store, Cash App). Apply the same control and
        # tab precedence to the shorter name, and never peel off a series of words.
        if qualifiers:
            shorter = _strip_target_prefix(lookup)
            variants = (shorter,) if shorter != lookup else _target_variants(lookup)
            if not variants:  # "the youtube app" is never its website
                return _website(target, explicit_switch, obs, resolver)
            if _safe_target(variants[0], vocab["reserved_targets"]):
                return _resolve(variants[0], explicit_switch, obs, resolver, qualifiers=False)
        return None
    if not whole_name(lookup, (app.name, *app.names)):
        return None
    return OpenApp(Kind.OPEN, text=lookup, last=True, app=app)


def _website(target: str, explicit_switch: bool, obs: Observation,
             resolver: Callable[[str], AppRef]) -> Action | None:
    """The last in Open precedence. Every name the site goes by is asked for on the way there."""
    site = websites.named(target)
    if site is None:
        return None
    if not explicit_switch and any(_in_current_window(n, obs) for n in site.names):
        return None
    states = {name: _tab_match(name, obs) for name in site.names}
    if "ambiguous" in states.values():
        return None
    if tabs := [name for name, state in states.items() if state == "unique"]:
        if len({getattr(open_tab(name, obs), "id", None) for name in tabs}) != 1:
            return None
        return OpenNamed(Kind.OPEN, text=tabs[0], last=True, said=target)
    apps = []
    for name in site.names:
        try:
            apps.append((name, resolver(name)))
        except SeveralApps:  # one of them may well be what is meant
            return None
        except DesktopError:
            pass
    if apps:
        name, app = apps[0]
        # "the Spotify website" with a Spotify app installed: which one is meant isn't certain.
        if site.qualified or any(other != app for _, other in apps) or not whole_name(name, (app.name, *app.names)):
            return None
        return OpenApp(Kind.OPEN, text=name, last=True, app=app, said=target)
    # A switch verb asks for what is open already. Behind a dialog the tabs can't be told.
    if explicit_switch or obs.dialog or obs.secure_input or (obs.focused and obs.focused.secure):
        return None
    return OpenSite(Kind.OPEN, text=site.names[0], url=site.url, last=True, said=target)


def _compact(value: str) -> str:
    return " ".join(value.casefold().split())


def _parse_request(text: str) -> tuple[str, bool] | None:
    cleaned = _compact(text)
    if not cleaned:
        return None
    cleaned = _TRAILING_PUNCT.sub("", cleaned).strip()
    if not cleaned:
        return None

    vocab = _vocab()
    polite_prefixes: tuple[str, ...] = vocab["polite_prefixes"]  # type: ignore[assignment]
    polite_suffixes: tuple[str, ...] = vocab["polite_suffixes"]  # type: ignore[assignment]
    open_prefixes: tuple[str, ...] = vocab["open_prefixes"]  # type: ignore[assignment]
    switch_prefixes: tuple[str, ...] = vocab["switch_prefixes"]  # type: ignore[assignment]
    reserved: frozenset[str] = vocab["reserved_targets"]  # type: ignore[assignment]

    cleaned = _strip_polite_suffix(cleaned, polite_suffixes)
    if not cleaned or _BREAK_PUNCT.search(cleaned):
        return None
    cleaned = _strip_polite_prefix(cleaned, polite_prefixes)
    cleaned = _strip_polite_suffix(cleaned, polite_suffixes)
    if not cleaned:
        return None

    target, explicit_switch = _strip_verb(cleaned, switch_prefixes, open_prefixes)
    if target is None:
        return None
    if _EDGE_QUOTE.search(target):
        return None
    if not _safe_target(target, reserved):
        return None
    return target, explicit_switch


def _strip_polite_prefix(text: str, prefixes: tuple[str, ...]) -> str:
    for prefix in prefixes:
        if text.startswith(prefix + " "):
            return text[len(prefix) + 1 :].strip()
    return text


def _strip_polite_suffix(text: str, suffixes: tuple[str, ...]) -> str:
    for suffix in suffixes:
        for sep in (", ", " "):
            tail = sep + suffix
            if text.endswith(tail):
                return text[: -len(tail)].strip()
    return text


def _strip_verb(
    text: str,
    switch_prefixes: tuple[str, ...],
    open_prefixes: tuple[str, ...],
) -> tuple[str | None, bool]:
    # Compare longest matching prefix across both lists so "switch to" beats "go to"
    # and "vaihda sovellukseen" beats "vaihda".
    best: tuple[int, str, bool] | None = None
    for is_switch, prefixes in ((True, switch_prefixes), (False, open_prefixes)):
        for prefix in prefixes:
            if text.startswith(prefix + " ") and (best is None or len(prefix) > best[0]):
                best = (len(prefix), text[len(prefix) + 1 :].strip(), is_switch)
    if best is None:
        return None, False
    return best[1], best[2]


def _strip_target_prefix(target: str) -> str:
    prefixes: tuple[str, ...] = _vocab()["target_prefixes"]  # type: ignore[assignment]
    for prefix in prefixes:
        if target.startswith(prefix + " "):
            rest = target[len(prefix) + 1 :].strip()
            if rest:
                return rest
    return target


def _target_variants(target: str) -> tuple[str, ...]:
    suffixes: tuple[str, ...] = _vocab()["target_suffixes"]  # type: ignore[assignment]
    for suffix in suffixes:
        if target.endswith(" " + suffix):
            rest = target[: -(len(suffix) + 1)].strip()
            if rest:
                return (rest,)
    return ()


def _safe_target(target: str, reserved: frozenset[str]) -> bool:
    if not target or len(target) > 60 or target in reserved:
        return False
    if _BAD_TARGET.search(target) or looks_like_path_or_scheme(target) or FILE_ENDINGS.search(target):
        return False
    vocab = _vocab()
    defer_tokens: frozenset[str] = vocab["defer_tokens"]  # type: ignore[assignment]
    defer_phrases: tuple[str, ...] = vocab["defer_phrases"]  # type: ignore[assignment]
    words = [m.group(0).replace("’", "'") for m in _WORD.finditer(target)]
    if not words:
        return False
    if any(w in defer_tokens for w in words):
        return False
    return not any(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", target) for p in defer_phrases)


def _in_current_window(target: str, obs: Observation) -> bool:
    wanted = plain(target)
    if not wanted:
        return False
    # A large section is not one thing to open. Bound the work of reading each control's owner too.
    surroundings = words.Surroundings(obs, max_elements=16) if obs.outline else None
    for element in obs.elements:
        if not element.enabled or element.closes or element.secure:
            continue
        if element.role not in _CURRENT_WINDOW_ROLES:
            continue
        if element.role == "tab" and not element.page:
            continue
        if plain(element.name) == wanted:
            return True
        if surroundings is not None:
            surround = surroundings.of(element)
            if surround and plain(surround.title) == wanted:
                return True
    for area in obs.areas:
        for entry in area.entries:
            if isinstance(entry, Item) and plain(entry.title) == wanted:
                return True
    return False


def _tab_match(target: str, obs: Observation, *, behind_dialog: bool = False) -> str:
    """Return 'unique', 'ambiguous', or 'none' for matching open window tabs. A tab behind a dialog or a
    password field can't be clicked, so it counts only with `behind_dialog`."""
    if not behind_dialog and (obs.dialog or obs.secure_input or (obs.focused and obs.focused.secure)):
        return "none"
    if not behind_dialog and approval.blocked_place(obs):
        return "none"
    if obs.hidden is None or (behind_dialog and (obs.tabs is None or obs.hidden)):
        return "ambiguous"
    wanted = plain(target)
    if not wanted:
        return "none"
    tabs = [e for e in obs.elements if e.role == "tab" and not e.page and (behind_dialog or e.enabled)]
    # The independent list may include a tab or group missing from the controls.
    places = {tab.rect for tab in tabs}
    for title, rect in obs.tabs or ():
        title = re.sub(r"^\(\d+\)\s*", "", title)
        if rect not in places and (wanted == plain(title) or wanted in map(plain, _TAB_SPLIT.split(title))):
            return "ambiguous"
    exact = 0
    partial = 0
    for tab in tabs:
        title = _tab_title(tab)
        if wanted == plain(title):
            exact += 1
        elif wanted in map(plain, _TAB_SPLIT.split(title)):
            partial += 1
    count = exact or partial
    if count == 1:
        # The tab lookup ignores punctuation. A domain or dotted app name must
        # never be mistaken for a tab with the same words separated by spaces.
        return "ambiguous" if re.search(r"[^\w ]", target) else "unique"
    if count > 1:
        return "ambiguous"
    return "none"


def _safe_resolve(resolver: Callable[[str], AppRef], name: str) -> AppRef | None:
    try:
        return resolver(name)
    except DesktopError:
        return None

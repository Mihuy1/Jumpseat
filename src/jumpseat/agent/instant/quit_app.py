"""“Close Slack”: quits a running app. The words and patterns are in quit_app.json, the polite ones those of
apps.json.

Only an app that is found by its whole name, or the one in front, and that runs exactly once. An open window tab
of that name may be what is meant, so then the planning model looks."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ...desktop.base import DesktopView
from ...desktop.macos_apps import whole_name
from ...types import Action, AppRef, DesktopError, Kind, Observation, SeveralApps
from . import apps, tab_actions, websites
from .text import pattern

_GRAMMAR = Path(__file__).with_name("quit_app.json")
_NEVER = frozenset(("com.apple.finder",))  # it isn't meant to be quit


@dataclass(slots=True, kw_only=True)
class QuitApp(Action):
    """`app` pins what was vetted, so that nothing else is closed."""
    app: AppRef
    said: str = field(default="", compare=False)  # the words of the Request that name it; "" for the app in front


@lru_cache(maxsize=1)
def _grammar() -> tuple[dict[str, tuple[re.Pattern[str], ...]], frozenset[str]]:
    data = json.loads(_GRAMMAR.read_text(encoding="utf-8"))
    name = {"name": "(?P<name>.+)"}
    patterns = {kind: tuple(pattern(row, data["words"], name) for row in data[kind])
                for kind in ("app", "browser", "named", "finnish")}
    return patterns, frozenset(data["not_names"]) | apps._vocab().reserved_targets


def recognize(text: str, obs: Observation, desktop: DesktopView) -> Action | None:
    """Expects the cleaned text that the other categories get."""
    vocab = apps._vocab()
    body = apps._TRAILING_PUNCT.sub("", text).strip()
    body = apps._strip_polite_suffix(body, vocab.polite_suffixes)
    body = apps._strip_polite_prefix(body, vocab.polite_prefixes)
    if apps._BREAK_PUNCT.search(body) or tab_actions.intent(text):
        return None
    patterns, _ = _grammar()
    matched = {kind: found for kind, rows in patterns.items()
               if (found := next(filter(None, (row.fullmatch(" " + body) for row in rows)), None))}
    if "app" in matched or "browser" in matched:
        app, said = _front(obs, desktop, browser="browser" in matched), ""
    elif found := matched.get("named") or matched.get("finnish"):
        app, said = _named(found["name"].strip(), obs, desktop, finnish="finnish" in matched)
    else:
        return None
    if app is None or app.app_id.casefold() in _NEVER or not _runs_once(app, desktop):
        return None
    return QuitApp(Kind.QUIT, text=app.name, last=True, app=app, said=said)


def _front(obs: Observation, desktop: DesktopView, *, browser: bool) -> AppRef | None:
    try:
        app = desktop.resolve_app(obs.app)
    except DesktopError:
        return None
    return app if app.app_id == obs.app_id and (app.browser or not browser) else None


def _named(target: str, obs: Observation, desktop: DesktopView, *, finnish: bool) -> tuple[AppRef | None, str]:
    """The app that `target` names, and the words that name it. Also without "app" next to it, and in Finnish
    without a genitive ending ("sulje Slackin") when the name as said is no app's."""
    names = [target]
    if (rest := apps._strip_target_prefix(target)) != target:
        names.append(rest)
    else:
        for rest in apps._target_variants(target):
            names += [rest, rest.removeprefix("the ")]  # "the Slack app"
    names = [n for n in dict.fromkeys(names) if apps._safe_target(n, _grammar()[1])]
    if _shown(target, obs) or any(_tabbed(n, obs) for n in names):
        return None, ""
    for name in names:
        try:
            app = desktop.resolve_app(name)
        except SeveralApps:
            return None, ""
        except DesktopError:
            continue
        return (app, name) if whole_name(name, (app.name, *app.names)) else (None, "")
    if not finnish:
        return None, ""
    found: dict[AppRef, str] = {}
    for short in (n[:-len(end)] for n in names for end in ("n", "in") if n.endswith(end)):
        if short != short.rstrip() or not apps._safe_target(short, _grammar()[1]):
            continue
        if _shown(short, obs) or _tabbed(short, obs):
            return None, ""
        try:
            app = desktop.resolve_app(short)
        except SeveralApps:
            return None, ""
        except DesktopError:
            continue
        if whole_name(short, (app.name, *app.names)) and _runs_once(app, desktop):
            found[app] = target  # the words as they were said
    return next(iter(found.items())) if len(found) == 1 else (None, "")


def _shown(name: str, obs: Observation) -> bool:
    """Whether something in the Current window goes by this name. An app often shows its own name: that is no other thing."""
    return not whole_name(name, (obs.app, *obs.app_names)) and apps._in_current_window(name, obs)


def _tabbed(name: str, obs: Observation) -> bool:
    """Whether an open window tab goes by this name, or by another one of the same website."""
    name = name.removesuffix(".app")
    site = websites.named(name)
    names = (name, *(site.names if site else ()))
    return any(apps._tab_match(n, obs, behind_dialog=True).state != "missing" for n in names)


def _runs_once(app: AppRef, desktop: DesktopView) -> bool:
    try:
        return desktop.running(app) == 1
    except DesktopError:
        return False

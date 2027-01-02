"""Instant Actions: what a whole Request asks for, told on this computer without the planning model.

Each category looks at a cleaned copy of the Request and at the Current window. Only one result that all
of them agree on counts. Nothing is sent from here: the agent carries the Action out on its ordinary path."""
from __future__ import annotations

from dataclasses import replace
from typing import NamedTuple

from ...desktop.base import DesktopView
from ...types import Action, Address, Kind, Observation
from ..memory import Repeat
from . import apps, navigation, quit_app, repeat, scroll, tab_actions, text
from . import websites as websites

LITTLE = scroll.AMOUNTS["little"]


class Found(NamedTuple):
    action: Action
    phrase: str  # what it was recognized from, to check the window once more for "again"


def find(request: str, obs: Observation, desktop: DesktopView, last: Repeat | None = None) -> Found | None:
    """None: the planning model has to look at it. `last`: what may be done once more."""
    for phrase in text.variants(request):
        found = _ordinary(phrase, obs, desktop)
        if again := repeat.recognize(phrase):
            return None if found else _again(again, obs, desktop, last)
        if found:
            if len(found) > 1 or not _whole_name(found[0], request):
                return None
            return Found(found[0], phrase)
    return None


def place(obs: Observation) -> tuple | None:
    """Where an Action can be done once more: the same window and page. None when that can't be told."""
    if obs.address is Address.UNREADABLE or not obs.window_key:
        return None
    # Fragments can identify routes, and numbered documents may share one window.
    page = obs.url or obs.window
    return (obs.window_key, obs.app_id, obs.address, page, obs.dialog, obs.window_dialog) if page else None


def _ordinary(phrase: str, obs: Observation, desktop: DesktopView) -> list[Action]:
    """What the categories make of it, each result once."""
    results = (scroll.recognize(phrase, obs), navigation.recognize(phrase, obs),
               tab_actions.recognize(phrase, obs, desktop), apps.recognize(phrase, obs, desktop=desktop),
               quit_app.recognize(phrase, obs, desktop))
    found: list[Action] = []
    for action in results:
        if action is not None and action not in found:
            found.append(action)
    return found


def _whole_name(action: Action, request: str) -> bool:
    """A name is not put together from two sides of a comma or a period: "Google. Chrome" is not "Google
    Chrome". "default browser" stands for other words."""
    if isinstance(action, quit_app.QuitApp):
        return action.said in text.marked(request)  # "" for the app in front, which was not named
    return (action.kind != Kind.OPEN or action.text == "default browser"
            or (getattr(action, "said", "") or action.text) in text.marked(request))


def _again(kind: str, obs: Observation, desktop: DesktopView, last: Repeat | None) -> Found | None:
    if last is None or place(obs) != last.place:
        return None
    action = last.action
    more = kind.endswith("more")
    if action.kind == Kind.SCROLL:
        if not obs.elements or more and action.percent is not None:  # further than a place means nothing
            return None
        return Found(replace(action, screens=LITTLE if more else action.screens, last=True), last.phrase)
    # Closing once more would take a tab that was never pointed at, or quit an app that may have been started
    # again meanwhile: the planning model looks.
    if more or kind == "scroll_again" or isinstance(action, (tab_actions.CloseTab, quit_app.QuitApp)):
        return None
    # Its control has another number by now, and may be gone or disabled.
    fresh = _ordinary(last.phrase, obs, desktop)
    if len(fresh) != 1 or fresh[0].kind != action.kind:
        return None
    if action.kind == Kind.OPEN and fresh[0] != action:
        return None  # a newly visible tab must not take the place of the app, or vice versa
    return Found(fresh[0], last.phrase)

"""“New tab” and “close this tab”, in a browser. The words and patterns are in tab_actions.json.

Both are the shortcut on the ordinary path. Nothing is done unless the tabs can be told well enough to
see afterwards that one was added, or that the one in front is gone."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ...desktop.base import DesktopView
from ...types import Action, Address, DesktopError, Element, Kind, Observation
from ..several import is_tab
from .text import bare, pattern

_GRAMMAR = Path(__file__).with_name("tab_actions.json")


@dataclass(slots=True, kw_only=True)
class NewTab(Action):
    """cmd+t."""


@dataclass(slots=True, kw_only=True)
class CloseTab(Action):
    """cmd+w. `tab` pins which one was in front, so that no other is closed after a change."""
    tab: tuple[int, int, str, str | None]  # its place among the tabs, how many there are, name and id


@lru_cache(maxsize=1)
def _grammar() -> tuple[tuple[str, ...], tuple[str, ...], dict[str, tuple[re.Pattern[str], ...]]]:
    data = json.loads(_GRAMMAR.read_text(encoding="utf-8"))
    patterns = {kind: tuple(pattern(row, data["words"]) for row in data[kind]) for kind in ("new", "close")}
    return tuple(data["before"]), tuple(data["after"]), patterns


def intent(text: str) -> str:
    """ "new" or "close" when the whole Request asks for that, else ""."""
    before, after, patterns = _grammar()
    found = {kind for body in bare(text.rstrip(".!?…"), before, after)
             for kind, rows in patterns.items() if any(row.fullmatch(" " + body) for row in rows)}
    return found.pop() if len(found) == 1 else ""


def recognize(text: str, obs: Observation, desktop: DesktopView) -> Action | None:
    kind = intent(text)
    if not kind or not _sure(obs) or not _in_browser(obs, desktop):
        return None
    tabs = _tabs(obs)
    front = [t for t in tabs if t.selected]
    if obs.hidden and len(front) != 1:  # the one in front may be one of those that were left out
        return None
    if kind == "new":
        return NewTab(Kind.KEY, text="cmd+t", last=True)
    # cmd+w closes every selected tab, and the close button is how one is seen to be gone afterwards.
    if len(front) != 1 or not any(e.closes == front[0].id for e in obs.elements):
        return None
    tab = tabs.index(front[0]), len(tabs), front[0].name, front[0].native_id
    return CloseTab(Kind.KEY, text="cmd+w", last=True, tab=tab)


def added(before: Observation, after: Observation, desktop: DesktopView) -> bool:
    """Whether the window has one tab more, and a new one is in front. A browser may show no tabs while there
    is only one, and two after this."""
    if ((before.window_key, before.app_id) != (after.window_key, after.app_id) or not _sure(after)
            or hidden_tabs(before) != hidden_tabs(after)):
        return False
    old, new = _tabs(before), _tabs(after)
    front = [t for t in new if t.selected]
    return (len(new) == max(len(old), 1) + 1 and len(front) == 1
            and not any(desktop.same(front[0], t) for t in old))


def _tabs(obs: Observation) -> list[Element]:
    return [e for e in obs.elements if is_tab(e)]


def hidden_tabs(obs: Observation) -> int | None:
    """How many tabs were left out. None: not known. A close button inside its tab is no other tab."""
    if obs.hidden is None:
        return None
    return sum(not any(other != place and other.contains(*place.center) and other.w * other.h > place.w * place.h
                       for other in obs.hidden) for place in obs.hidden)


def _sure(obs: Observation) -> bool:
    """Whether all tabs can be told, also how many were left out, and nothing is in the way of a shortcut. Not `truncated`: that is nearly always a
    long page, which is read after the tabs, and `tabs` is None when those were not all read. `tabs` may name more than
    there are controls: a tab group is no control, and doesn't matter to a shortcut."""
    return not (obs.window_dialog or obs.secure_input or (obs.focused and obs.focused.secure)
                or obs.tabs is None or obs.hidden is None)


def _in_browser(obs: Observation, desktop: DesktopView) -> bool:
    """Other apps show pages too, and cmd+t means something else in some of them."""
    if obs.address in (Address.NONE, Address.UNREADABLE):
        return False
    try:
        app = desktop.resolve_app(obs.app)
    except DesktopError:
        return False
    return app.browser and app.app_id == obs.app_id

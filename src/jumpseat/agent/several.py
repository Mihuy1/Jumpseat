"""Several things of the list in one action: whether the model meant what it numbered, which is which after the screen
has changed, and what to tell. Pure code; the clicking is in `loop`.

A tab's close button is known by its tab: they are all called "Close"."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace

from ..desktop.base import DesktopView
from ..types import Element, Observation
from .addresses import plain
from .approval import CONTENT
from .words import NOT_NAMES, Surroundings, name_of, quote, surround_of

ASIDE = {"close", "tab", "tabs"}  # they say what is done, not which one it is
NAME = 60  # characters of a name that the user is told


def _words(text: str) -> set[str]:
    return set(plain(text).split())


def _about(e: Element, owners: Surroundings) -> set[str]:
    if e.closes:
        return _words(e.context)
    owner = owners.of(e)
    return _words(" ".join([e.name, e.value or "", e.context, *([owner.title, *owner.details] if owner else [])]))


def _fits(said: str, e: Element, among: list[Element], owners: Surroundings) -> tuple[bool, list[Element]]:
    """Whether what the model calls `e` fits it, and which of `among` fit it better."""
    wanted = _words(said) - NOT_NAMES - ASIDE
    about = _about(e, owners)
    if not wanted or not about:
        return True, []  # nothing to go by
    score = len(wanted & about)
    scores = {o.id: len(wanted & _about(o, owners)) for o in among}
    best = max(scores.values(), default=0)
    better = [o for o in among if scores[o.id] == best] if best > score else []
    return bool(score) and not better, better


def _like(e: Element, obs: Observation, ids: frozenset[int]) -> list[Element]:
    """The other things on the list of the same kind."""
    return [o for o in obs.elements
            if o.id in ids and o.id != e.id and o.role == e.role and bool(o.closes) == bool(e.closes)]


def meant(said: str, target: Element, obs: Observation, ids: frozenset[int]) -> Element | None:
    """For a single close button: the tab that was numbered, or the one other whose name the model says. None when what
    it says is neither, but fits another tab better: nothing is clicked then, as one shared word proves nothing."""
    def named(e: Element) -> bool:
        return _words(said) - NOT_NAMES - ASIDE == _words(e.context) - NOT_NAMES - ASIDE

    if not _words(said) - NOT_NAMES - ASIDE or named(target):
        return target
    owners = Surroundings(obs)
    others = _like(target, obs, ids)
    if exact := [o for o in others if named(o)]:  # "Reddit", with the number of "Bread : Reddit": either may be meant
        return exact[0] if len(exact) == 1 and not _words(said) & _about(target, owners) - NOT_NAMES - ASIDE else None
    fits, better = _fits(said, target, others, owners)
    return target if fits or not better else None


def unnamed(picks: list[Element]) -> str:
    """Why nothing of a group is clicked: a button without a name is judged by what the model says it does, such as
    "Delete", and in a group it only says what each belongs to. "" when all have one."""
    for e in picks:
        if not e.name.strip() and e.role not in CONTENT:
            return f"number {e.id} has no name, so click it on its own and say what it does"
    return ""


def misnamed(picks: list[tuple[Element, str]], obs: Observation, ids: frozenset[int]) -> str:
    """Why nothing of a group is clicked: a name and a number that don't go together. "" when all do."""
    owners = Surroundings(obs)
    for e, said in picks:
        fits, better = _fits(said, e, _like(e, obs, ids), owners)
        if not fits:
            other = f", and {better[0].id} is {quote(_about_said(better[0], obs), NAME)}" if len(better) == 1 else ""
            return f"number {e.id} is {quote(_about_said(e, obs), NAME)}, not {quote(said, NAME)}{other}"
    return ""


def _about_said(e: Element, obs: Observation) -> str:
    if e.closes:
        return e.context
    owner = surround_of(e, obs)
    return owner.title if owner and owner.title else e.name


def anchor(e: Element, obs: Observation) -> Element:
    """What a thing is known by: a close button by its tab."""
    return obs.by_id(e.closes) if e.closes else e


def is_tab(e: Element) -> bool:
    """A tab of a window, not one that a page draws itself."""
    return e.role == "tab" and not e.page


def alone_in_front(tab: Element, obs: Observation) -> bool:
    """Whether cmd+w closes this tab and no other: it closes all that are selected."""
    return tab.selected and sum(is_tab(e) and e.selected for e in obs.elements) == 1


def _key(e: Element, obs: Surroundings) -> tuple:
    """What it is. A tab without numbers: unread counts and times change by themselves. Anything else exactly, with
    the title and details of what it belongs to: mails of one sender differ in those only, and lists reuse their rows."""
    if is_tab(e):
        return e.role, e.secure, re.sub(r"\d+", "", e.name).strip(), re.sub(r"\d+", "", e.context).strip()
    owner = obs.of(e)
    return e.role, e.secure, e.name, e.context, (owner.title, owner.details) if owner else ()


def _alike(a: Element, before: Surroundings, b: Element, now: Surroundings) -> bool:
    """For two that the app says are one and the same: whether it still shows the same thing. A tab may be renamed
    a little, such as when it starts to play."""
    if not is_tab(a) or not is_tab(b):
        return _key(a, before) == _key(b, now)
    x, y = _words(a.name), _words(b.name)
    return a.secure == b.secure and (a.name == b.name or len(x & y) * 2 > min(len(x), len(y)))


def find(desktop: DesktopView, e: Element, before: Observation, now: Observation, *,
         only: Callable[[Element], bool] | None = None) -> Element | None:
    """`e` of `before` as it is in `now`, wherever it has moved. None when it is gone, or when it could be one of
    two: then nothing may be clicked. One that is listed twice is still one."""
    if e.closes:
        tab = find(desktop, before.by_id(e.closes), before, now)
        return tab and next((o for o in now.elements if o.closes == tab.id), None)
    old, new = Surroundings(before), Surroundings(now)
    keep = only or (lambda _: True)
    same = [o for o in now.elements if keep(o) and desktop.same(e, o) and _alike(e, old, o, new)]
    if same:
        return same[0]
    key = _key(e, old)
    was, found = ([o for o in seen.obs.elements if keep(o) and _key(o, seen) == key] for seen in (old, new))
    return found[0] if len(was) == 1 and len(found) == 1 else None


def on_list(desktop: DesktopView, hit: Element | None, obs: Observation) -> Element | None:
    """What is at a point, with the number of the one thing on the list that it is, which tells what is around it. All else
    about it stays as it was found there."""
    if hit is None:
        return None
    fits = [e for e in obs.elements if desktop.same(hit, e)] or [
        e for e in obs.elements if (e.role, e.name, e.rect) == (hit.role, hit.name, hit.rect)]
    return replace(hit, id=fits[0].id) if len(fits) == 1 else hit


def still_there(desktop: DesktopView, e: Element, before: Observation, now: Observation, clicked: list[Element]) -> bool:
    """Whether a thing that was to disappear is still on screen. `clicked`: all that were so far, `e` among them."""
    old, new = Surroundings(before), Surroundings(now)
    if any(desktop.same(e, o) and _alike(e, old, o, new) for o in now.elements):
        return True
    key = _key(e, old)
    was, found = (sum(_key(o, seen) == key for o in seen.obs.elements) for seen in (old, new))
    return found > was - sum(_key(o, old) == key for o in clicked)  # another of this name may not be it


def order(targets: list[Element], obs: Observation) -> list[Element]:
    """The tab in front last, so that no other page comes to the front on the way."""
    return sorted(targets, key=lambda e: bool(e.closes) and obs.by_id(e.closes).selected)


def said(e: Element, obs: Observation) -> str:
    """What the user is told it is."""
    return quote(e.context, NAME) if e.closes else name_of(e, obs)


def _listed(names: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def told(done: list[str], unclear: list[str], left: list[str], tabs: bool) -> str:
    """What happened to a group, by what code saw, in the names it gave them. `tabs`: all were close buttons."""
    verb = "Closed" if tabs else "Clicked"
    what = f"the tab{'s' if len(done) > 1 else ''} " if tabs else ""
    out = [f"{verb} {what}{_listed(done)}"] if done else []
    if unclear:
        out.append(f"Tried to close {_listed(unclear)}, but could not see whether it closed" if tabs
                   else f"Clicked {_listed(unclear)}, but saw nothing change there")
    out += [f"Not {verb.lower()}: {_listed(left)}"] if left else []
    if not done and not unclear:
        out.insert(0, f"Nothing was {verb.lower()}")
    return ". ".join(out)


def told_checked(done: list[str], already: list[str], unclear: list[str], left: list[str], checked: bool,
                 *, with_old: bool = False) -> str:
    """What happened to a checkbox group, by what code saw, in the names it gave them."""
    state = "on" if checked else "off"
    old = f" from {'off' if checked else 'on'}" if with_old else ""
    out = [f"Set {_listed(done)} to {state}{old}"] if done else []
    if already:
        verb = "was" if len(already) == 1 else "were"
        out.append(f"{_listed(already)} {verb} already {state}")
    if unclear:
        out.append(f"Clicked {_listed(unclear)}, but could not verify that "
                   f"{'it was' if len(unclear) == 1 else 'they were'} {state}")
    if left:
        out.append(f"Not set: {_listed(left)}")
    if not done and not already and not unclear:
        out.insert(0, "Nothing was changed")
    return ". ".join(out)

"""Which website a name in an "open" Request means: one of sites.json, or a domain that was said or written.

Nothing is guessed: a domain is never made from a name. The words around a name are in websites.json."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from ...desktop.base import Desktop
from ...types import Address, Observation
from .. import addresses
from ..several import is_tab

_WORDS = Path(__file__).with_name("websites.json")
_SITES = Path(__file__).parent.parent / "sites.json"
_VOWELS = "aeiouyåäö"
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"


class Site(NamedTuple):
    url: str
    names: tuple[str, ...]  # what it goes by, to look for a control, tab or app of that name first
    qualified: bool = False  # it was called a website or a page


@lru_cache(maxsize=1)
def _words() -> tuple[dict, re.Pattern[str], re.Pattern[str]]:
    data = json.loads(_WORDS.read_text(encoding="utf-8"))
    dot = re.compile(rf" (?:{'|'.join(data['dot_words'])}) ")
    domain = re.compile(rf"(?:{_LABEL}\.)+(?:{'|'.join(data['endings'])})")
    for key in ("page_after", "page_before"):
        data[key] = sorted(data[key], key=len, reverse=True)
    return data, dot, domain


@lru_cache(maxsize=1)
def _sites() -> dict[str, Site]:
    """Every name and form of a name, and the site it means."""
    data = json.loads(_SITES.read_text(encoding="utf-8"))
    listed: dict[str, Site] = {}
    derived: dict[str, set[Site]] = {}
    for address, entry in data.items():
        names = tuple(" ".join(name.casefold().split()) for name in entry["names"])
        site = Site("https://" + address, names)
        for name in (*names, *entry.get("forms", ())):
            listed[name] = site
        for name in names:
            for form in _finnish(name):
                derived.setdefault(form, set()).add(site)
    # A listed name wins, and a form that two sites could have means neither.
    return {form: found.pop() for form, found in derived.items() if len(found) == 1} | listed


def _finnish(name: str) -> tuple[str, ...]:
    """ "youtuben" and "youtubeen", "redditin" and "redditiin": of the site, and into it."""
    if len(name) < 3 or not name[-1].isalpha():
        return ()
    last = name[-1]
    return (name + "n", name + last + "n") if last in _VOWELS else (name + "in", name + "iin")


def _plain_name(target: str) -> Site | None:
    if found := _sites().get(target):
        return found
    _, dot, domain = _words()
    address = dot.sub(".", target)
    return Site("https://" + address, (address,)) if domain.fullmatch(address) else None


def named(target: str) -> Site | None:
    """The website that `target` names, as a whole. None when that isn't certain."""
    if found := _plain_name(target):
        return found
    data = _words()[0]
    rests = [target[:-len(word) - 1] for word in data["page_after"]
             if target.endswith((" " + word, "-" + word))]
    rests += [target[len(word) + 1:] for word in data["page_before"] if target.startswith(word + " ")]
    for rest in rests:
        for article in data["article"]:
            rest = rest.removeprefix(article + " ")
        # "Reddits hemsida", "reddit's website"
        owner = next((rest[:-len(end)] for end in ("'s", "’s", "s")
                      if rest.endswith(end) and rest[:-len(end)] in _sites()), "")
        if found := _plain_name(rest) or _plain_name(owner):
            return found._replace(qualified=True)
    return None


def arrived(goal: str, before: Observation, now: Observation, desktop: Desktop) -> bool:
    """Whether an Instant website Action landed on `goal`. Allows redirects to any path on the same
    https host (ignoring "www."), provided the window, address or front tab changed — or the exact
    home page is already in front."""
    if now.dialog or now.loading or now.address in (Address.OTHER, Address.UNREADABLE):
        return False
    wanted, actual = addresses._web_address(goal), addresses._web_address(now.url)
    if wanted is None or actual is None or actual.scheme != "https":
        return False
    if ((actual.hostname or "").removeprefix("www.") != (wanted.hostname or "").removeprefix("www.")
            or (actual.port or 443) != (wanted.port or 443)):
        return False
    if addresses.arrived(goal, None, now):
        return True
    if (now.window_key, now.app_id) != (before.window_key, before.app_id) or now.url != before.url:
        return True
    return _tab_changed(before, now, desktop)


def _tab_changed(before: Observation, now: Observation, desktop: Desktop) -> bool:
    """Whether a new or different tab is in front in the same window."""
    if now.truncated or now.tabs is None or now.hidden is None:
        return False
    old = [e for e in before.elements if is_tab(e)]
    new = [e for e in now.elements if is_tab(e)]
    old_front = [t for t in old if t.selected]
    new_front = [t for t in new if t.selected]
    if len(new_front) != 1:
        return False
    if not old_front:
        return len(new) > 1
    if len(old_front) != 1:
        return False
    if desktop.same(old_front[0], new_front[0]):
        return False
    if old_front[0].handle is not None and new_front[0].handle is not None:
        return True
    return (len(new) != len(old)
            or (old_front[0].name, old_front[0].native_id) != (new_front[0].name, new_front[0].native_id))

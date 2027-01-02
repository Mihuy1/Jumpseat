"""Where "open X" goes: names of tabs and sites, and which web addresses may be opened."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Literal, NamedTuple
from urllib.parse import SplitResult, urlsplit

from ..types import Address, AppRef, Element, Observation


@lru_cache(maxsize=1)
def listed_sites() -> dict[str, dict]:
    """sites.json: each site's address, with what it is called."""
    return json.loads(Path(__file__).with_name("sites.json").read_text(encoding="utf-8"))


# What the planning model's `open` knows a site by: the first name of those marked for it.
SITES = {entry["names"][0]: address for address, entry in listed_sites().items()
         if entry.get("planned")}
BROWSER = re.compile(r"(?:(?:the|my|default|web|internet)\s+)*browser")
FILE_ENDINGS = re.compile(
    r"\.(txt|pdf|docx?|xlsx?|pptx?|pages|numbers|key|csv|md|jpe?g|png|gif|zip|dmg|pkg|exe|msi|bat"
    r"|sh|py|js|command|scpt|html?)$",
    re.IGNORECASE,
)
DOMAIN = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}(?::\d{1,5})?(?:[/?#]\S*)?", re.IGNORECASE
)
TAB_PARTS = re.compile(r"\s[-–—|·:/]\s")


class TabMatch(NamedTuple):
    state: Literal["unique", "ambiguous", "missing"]
    tab: Element | None = None  # the one tab, when "unique"


def open_target(spoken: str) -> str:
    """An app name or an http(s) URL. ValueError for anything else: files, paths, other schemes."""
    text = spoken.strip().strip("\"'").rstrip(".")
    text = re.sub(r"\s+dot\s+", ".", text, flags=re.IGNORECASE)
    if re.match(r"https?://", text, re.IGNORECASE):
        url = text
    elif DOMAIN.fullmatch(text) and not FILE_ENDINGS.search(text.partition("/")[0]):
        url = "https://" + text
    else:
        if (
            not text
            or len(text) > 60
            or re.search(r"[/\\:<>|*?\x00-\x1f]|^[-.~]", text)
            or FILE_ENDINGS.search(text)
        ):
            raise ValueError(f"{spoken!r} is neither an app name nor a web address")
        return text
    if _web_address(url) is None:
        raise ValueError(f"{spoken!r} is not a web address I can open")
    return url


def _web_address(url: str) -> SplitResult | None:
    if re.search(r"\s|[\x00-\x1f\\]", url):
        return None
    try:
        parts = urlsplit(url)
        if (parts.scheme in ("http", "https") and parts.hostname
                and "@" not in parts.netloc and parts.port != 0):
            return parts
    except ValueError:
        pass
    return None


def same_web_address(expected: str, actual: str) -> bool:
    """Match a link's destination, allowing an HTTP upgrade, default ports, "www." and a slash at the end."""
    wanted, seen = _web_address(expected), _web_address(actual)
    if wanted is None or seen is None:
        return False
    if wanted.scheme != seen.scheme and (wanted.scheme, seen.scheme) != ("http", "https"):
        return False
    return _destination(wanted) == _destination(seen)


def host(url: str) -> str:
    try:
        name = urlsplit(url if "://" in url else "https://" + url).hostname or ""
    except ValueError:
        return ""
    return name.removeprefix("www.")


def plain(name: str) -> str:
    return " ".join(re.findall(r"\w+", name.casefold()))


def app_name(spoken: str) -> str:
    """ "my browser" is the user's default one."""
    return "default browser" if BROWSER.fullmatch(plain(spoken)) else spoken


def website(name: str, guess: str) -> str:
    """The address of a site: a known name, a name that is an address, or else the model's guess.
    ValueError when there is none that may be opened."""
    if site := SITES.get(plain(name)):
        return "https://" + site
    for text in (name, guess):
        try:
            target = open_target(text)
        except ValueError:
            continue
        if "://" in target:
            return target
    raise ValueError(f"there is no app, tab or website called {name!r}")


def titled(wanted: str, title: str) -> Literal["whole", "part", ""]:
    """How a tab's title answers to `wanted`, a `plain` name: as a whole, or by a part such as Gmail in
    "(3) Inbox - Gmail"."""
    title = _tab_title(title)
    if wanted == plain(title):
        return "whole"
    return "part" if wanted in map(plain, TAB_PARTS.split(title)) else ""


def match_tab(name: str, tabs: Iterable[Element]) -> TabMatch:
    """Which of `tabs` goes by `name`: whole titles come before parts. The caller says which tabs count."""
    wanted = plain(name)
    if not wanted:
        return TabMatch("missing")
    found: dict[str, list[Element]] = {"whole": [], "part": []}
    for tab in tabs:
        if how := titled(wanted, tab.name):
            found[how].append(tab)
    matches = found["whole"] or found["part"]
    if len(matches) == 1:
        return TabMatch("unique", matches[0])
    return TabMatch("ambiguous" if matches else "missing")


def open_tab(name: str, obs: Observation) -> Element | None:
    """The one enabled window tab of that name."""
    tabs = (e for e in obs.elements if e.role == "tab" and not e.page and e.enabled)
    return match_tab(name, tabs).tab


def _tab_title(name: str) -> str:
    return re.sub(r"^\(\d+\)\s*", "", name)


def arrived(goal: AppRef | str, tab: Element | None, now: Observation) -> bool:
    """Whether the requested app, window tab, or web address is in front."""
    if tab is not None:
        if now.window_dialog or tab.role != "tab" or tab.page:
            return False
        title = _tab_title(tab.name)
        matches = [
            e for e in now.elements if e.role == "tab" and not e.page and e.enabled
            and (_tab_title(e.name), e.context) == (title, tab.context)
            and (not tab.native_id or e.native_id == tab.native_id)
        ]
        return len(matches) == 1 and matches[0].selected
    if now.dialog:
        return False
    if isinstance(goal, AppRef):
        return bool(goal.app_id and now.app_id == goal.app_id and (now.window or now.window_rect))
    if now.loading or now.address in (Address.OTHER, Address.UNREADABLE):
        return False
    wanted, actual = _web_address(goal), _web_address(now.url)
    if wanted is None or actual is None:
        return False
    return (not (wanted.scheme == "https" and actual.scheme == "http")
            and _destination(wanted) == _destination(actual))


def _destination(url: SplitResult) -> tuple[str, int | None, str, str, str]:
    default_port = 443 if url.scheme == "https" else 80
    return ((url.hostname or "").removeprefix("www."),
            None if url.port == default_port else url.port,
            url.path.removesuffix("/"), url.query, url.fragment)

"""Which cloud actions the window has something for, and evidence for those on links, toggles, and dropdowns."""
from __future__ import annotations

import re
from dataclasses import replace

from ..desktop.base import Desktop
from ..types import Address, Element, Kind, Observation
from . import addresses, several
from .approval import CONTENT

KINDS = (Kind.OPEN_LINK, Kind.SET_CHECKED, Kind.SELECT_OPTION)
FIELDS = ("textfield", "textarea", "combobox")  # what a backend types into


def offered(obs: Observation, shown: frozenset[int]) -> dict[Kind, frozenset[int]]:
    elements = [e for e in obs.elements if e.id in shown and e.enabled and not e.secure and not e.closes]
    if obs.truncated or obs.secure_input or (obs.focused and obs.focused.secure) or obs.address is Address.UNREADABLE:
        return {}
    checked = frozenset(e.id for e in elements if e.role == "checkbox" and e.checked is not None)
    return {
        Kind.OPEN_LINK: frozenset(e.id for e in elements if e.role == "link" and _can_verify(e, obs)),
        Kind.SET_CHECKED: checked,
        Kind.SET_CHECKED_MANY: checked if len(checked) > 1 else frozenset(),
        Kind.SELECT_OPTION: frozenset(e.id for e in elements if e.role == "combobox" and not e.editable),
    }


def targets(obs: Observation, shown: frozenset[int]) -> dict[Kind, frozenset[int]]:
    """What the general cloud tools could be used on. It decides whether a tool is worth offering, and for typing also
    which ids it takes. Unlike `offered` it leans towards yes, also in a window that was not read completely."""
    elements = [e for e in obs.elements if e.id in shown and e.enabled and not e.secure]
    closers = [e.closes for e in elements if e.closes]
    group = frozenset(e.id for e in elements if not e.closes and not several.is_tab(e)
                      and (e.name.strip() or e.role in CONTENT))
    return {
        Kind.CLOSE_TABS: frozenset(e.id for e in elements if several.is_tab(e) and closers.count(e.id) == 1),
        Kind.CLICK_ALL: group if len(group) > 1 else frozenset(),
        # A dropdown too: some take text, and not every app says so.
        Kind.TYPE: frozenset(e.id for e in elements if e.editable or e.role in FIELDS),
    }


def _can_verify(link: Element, obs: Observation) -> bool:
    """Not a script, a mail address, or the page that is in front already: a click on those is no navigation that an
    address could prove, so they are left to `click`. Nor one without a name: an arrow that votes is a link too."""
    if link.nameless:
        return False
    href = link_address(link)
    return not href or addresses.same_web_address(href, href) and not addresses.same_web_address(href, obs.url)


def label(value: str | None) -> str:
    return " ".join((value or "").split()).casefold()


def link_address(link: Element) -> str:
    """Use a literal address in the accessible label when the destination attribute is missing."""
    if link.href:
        return link.href
    name = link.name.strip()
    if name.endswith("…") or not (name.lower().startswith(("http://", "https://")) or addresses.DOMAIN.fullmatch(name)):
        return ""
    try:
        return addresses.open_target(name)
    except ValueError:
        return ""


def same_control(desktop: Desktop, target: Element, before: Observation, now: Observation) -> Element | None:
    if target.closes:
        found = several.find(desktop, target, before, now)
    else:
        scope = target.popup if target.role in ("row", "menuitem") else ""
        before, now = (replace(obs, elements=[e for e in obs.elements if e.key == target.key
                                             and (not scope or e.popup == scope)]) for obs in (before, now))
        found = several.find(desktop, target, before, now)
    if found is None or (found.href, found.page, found.popup, found.editable) != (
            target.href, target.page, target.popup, target.editable):
        return None
    if target.nameless and not desktop.same(target, found):
        return None
    if target.native_id and found.native_id != target.native_id:
        return None
    return found


def link_arrived(desktop: Desktop, link: Element, before: Observation, now: Observation, href: str) -> bool:
    if now.loading or now.address is Address.UNREADABLE:
        return False
    surface_changed = (now.app_id, now.app, now.window_key) != (before.app_id, before.app, before.window_key)
    address_changed = bool(now.url and now.url != before.url)
    if href and (surface_changed or address_changed) and addresses.same_web_address(href, now.url):
        return True

    old_tabs, tabs = (replace(o, elements=[e for e in o.elements if several.is_tab(e)]) for o in (before, now))
    selected = next((e for e in tabs.elements if e.selected), None)
    was = next((e for e in old_tabs.elements if e.selected), None)
    old_tab = several.find(desktop, was, old_tabs, tabs) if was and selected and not surface_changed else None
    tab_changed = bool(old_tab and not old_tab.selected)
    if href:
        return (tab_changed and addresses.same_web_address(href, now.url)
                or not surface_changed and _new_tab_matches(desktop, href, old_tabs, tabs))
    wanted = label(link.name)
    if now.truncated or not wanted or link.name.endswith("…"):
        return False
    title_changed = now.window != before.window and not now.url
    if not (surface_changed or tab_changed or address_changed or title_changed):
        return False
    titles = [now.window] if surface_changed or now.window != before.window else []
    if selected and (surface_changed or tab_changed or not was or selected.name != was.name):
        titles.append(selected.name)
    if (now.app_id, now.app) != (before.app_id, before.app):
        titles.append(now.app)
    return any(wanted in (label(title), label(re.split(r"\s[|·—–-]\s", title, maxsplit=1)[0]))
               for title in titles)


def _new_tab_matches(desktop: Desktop, href: str, before: Observation, now: Observation) -> bool:
    if before.tabs is None or now.tabs is None or now.truncated:
        return False
    old, tabs = before.elements, now.elements
    if len(tabs) != len(old) + 1 or not old:
        return False
    known = {found.id for tab in old if (found := several.find(desktop, tab, before, now)) is not None}
    return len(known) == len(old) and any(
        not tab.selected and tab.id not in known and addresses.same_web_address(href, tab.href) for tab in tabs)


def options(desktop: Desktop, dropdown: Element, before: Observation, now: Observation) -> list[Element] | None:
    """The complete options of the open dropdown, or None without a complete, attributable list."""
    if now.truncated or now.shortened:
        return None
    if before.menu_items is None and now.menu_items is not None and not dropdown.popup:
        count = now.menu_items
        items = [e for e in now.elements if e.role == "menuitem"]
    elif dropdown.popup and (current := same_control(desktop, dropdown, before, now)) and current.expanded:
        count = current.option_count
        items = [e for e in now.elements if e.id != current.id and e.popup == current.popup
                 and e.role in ("row", "menuitem")]
    else:
        return None
    # A missing or clipped option could have the very same label. The backend counts it as well.
    return items if items and len(items) == count else None

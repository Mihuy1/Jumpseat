"""Leaves tabs of blocked sites out of an observation, and out of everything made from it.

Only tabs: bookmarks, shortcuts and text in pages stay. The page of such a tab is blocked by its
address, once it is in front."""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import replace

from ..never import Never
from ..types import PICTURE, Address, Area, Element, Item, Line, Observation, Rect

LISTS = ("tabs", "dialog")  # where a browser shows tabs as something else, such as its tab search


def hide(obs: Observation, never: Never) -> Observation:
    if not (never.sites or never.tab_words):
        return obs
    browser = obs.address is not Address.NONE
    by_id = {e.id: e for e in obs.elements}
    area = {i: a.name for a in obs.areas for entry in a.entries for i in _ids(entry)}
    named = [rect for name, rect in obs.tabs or () if never.tab(name)]

    def is_tab(e: Element) -> bool:
        """Or tells about one, such as the preview when the mouse is over it."""
        return not e.page and (e.role == "tab" or browser and (
            e.role == "text" or area.get(e.id) in LISTS))

    gone = {e.id: e for e in obs.elements if is_tab(e)
            and (never.tab(e.name) or e.role == "tab" and e.rect in named)}
    for entry in (i for a in obs.areas if a.name in LISTS for i in a.entries if isinstance(i, Item)):
        if (opener := by_id.get(entry.open)) and is_tab(opener) and (
                opener.id in gone or any(map(never.tab, (entry.title, *entry.details)))):
            gone |= {i: e for i in _ids(entry) if (e := by_id.get(i))}
    for line in _walk(obs.outline):  # an entry whose name doesn't tell, but something written in it does
        if (e := by_id.get(line.element or 0)) and is_tab(e) and any(
                (inner := by_id.get(i.element or 0)) and not inner.page and never.tab(inner.name)
                or not i.page and never.tab(i.name) for i in _walk(line.lines)):
            gone[e.id] = e
    for line in _walk(obs.outline):  # what is inside a tab goes with it
        if line.element in gone:
            gone |= {i: e for inner in _walk(line.lines) if (i := inner.element) and (e := by_id.get(i))}
    around = [e for e in gone.values() if e.role != "text"]
    gone |= {e.id: e for e in obs.elements  # its close button, or when it was used
             if not e.page and e.role != "tab" and (e.closes in gone or any(
                 area.get(e.id) == area.get(g.id) and g.rect.contains(*e.rect.center) for g in around))}

    places = tuple(dict.fromkeys([*named, *(e.rect for e in gone.values())]))
    unknown = browser and obs.tabs is None or not all(map(_usable, places))
    return replace(
        obs, tabs=(), hidden=None if unknown else places,
        window="" if browser and never.tab(obs.window) else obs.window,
        elements=[replace(e, context="") if browser and not e.page and never.tab(e.context) else e
                  for e in obs.elements if e.id not in gone],
        areas=tuple(Area(a.name, entries) for a in obs.areas if (entries := _left(a, gone))),
        outline=_lines_left(obs.outline, gone, never if browser else None),
    )


def _walk(lines: tuple[Line, ...]) -> Iterator[Line]:
    for line in lines:
        yield line
        yield from _walk(line.lines)


def _lines_left(lines: tuple[Line, ...], gone: dict[int, Element], never: Never | None) -> tuple[Line, ...]:
    """`never`: in a browser, a title outside the page loses its name when that names a blocked tab, and a picture outside
    the page that names one goes."""
    left = []
    for line in lines:
        if line.element in gone:
            continue
        inner = _lines_left(line.lines, gone, never)
        blocked = never and not line.page and never.tab(line.name)
        if line.element is None and (blocked if line.kind == PICTURE else not inner):
            continue  # a picture is nothing but its description
        if blocked:
            line = replace(line, name="")
        left.append(replace(line, lines=inner))
    return tuple(left)


def _ids(entry: int | Item) -> tuple[int, ...]:
    return (entry.open, *entry.parts) if isinstance(entry, Item) else (entry,)


def _left(area: Area, gone: dict[int, Element]) -> tuple[int | Item, ...]:
    return tuple(
        replace(entry, parts=tuple(i for i in entry.parts if i not in gone))
        if isinstance(entry, Item) else entry
        for entry in area.entries if _ids(entry)[0] not in gone)


def _usable(rect: Rect) -> bool:
    return all(map(math.isfinite, rect)) and rect.w > 0 and rect.h > 0

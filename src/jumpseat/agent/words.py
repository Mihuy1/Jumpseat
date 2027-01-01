"""Actions in words, for the user, the model and the questions."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import NamedTuple

from ..types import PICTURE, Action, Element, Kind, Line, Observation, number
from .serious import plain

NOT_NAMES = {"the", "a", "an", "button", "link", "text", "option", "item", "icon", "image"}
NOT_ITEM_NAMES = NOT_NAMES | {"app", "application", "file", "folder", "result"}  # what may be opened or pressed
OWNER_KINDS = ("row", "article", "group")
AGREE_KINDS = ("popover", "form", "section")
AGREE_LIMITS = {"popover": (12, 600), "form": (6, 400), "section": (6, 400)}  # (max controls, max text chars)
TEXT_LIKE = ("text", "link", "row", "checkbox", "radio", "tab")


class Phrase(NamedTuple):
    ask: str  # Click “Save”
    doing: str  # Clicking “Save”
    did: str  # Clicked “Save”


class Surround(NamedTuple):
    """What a control belongs to: the nearest row, article or group around it."""

    title: str
    details: tuple[str, ...] = ()


def quote(text: str, limit: int = 90) -> str:
    text = " ".join(text.split())
    return f"“{text if len(text) <= limit else text[: limit - 1] + '…'}”"


def part_named(said: str, text: str) -> str:
    """The part of `text` that has the words of `said` next to each other, but for NOT_ITEM_NAMES in either. "" when none has."""
    def names(written: str) -> list[re.Match[str]]:
        return [word for word in re.finditer(r"\w+", written) if word[0].casefold() not in NOT_ITEM_NAMES]

    text = plain(text)
    wanted, have = [word[0].casefold() for word in names(plain(said))], names(text)
    for i in range(len(have) - len(wanted) + 1 if wanted else 0):
        part = have[i:i + len(wanted)]
        if [word[0].casefold() for word in part] == wanted:
            return text[part[0].start():part[-1].end()]
    return ""


class Surroundings:
    """An index for one observation, shared while checking several controls in it."""

    def __init__(self, obs: Observation, *, max_elements: int | None = None) -> None:
        self.obs = obs
        self.elements = {e.id: e for e in obs.elements}
        self.paths: dict[int, tuple[Line, ...]] = {}
        self.multiple: dict[int, bool] = {}
        self.owners: dict[int, Surround | None] = {}

        def visit(lines: tuple[Line, ...], path: tuple[Line, ...]) -> None:
            for line in lines:
                here = (*path, line)
                if line.element is not None:
                    self.paths[line.element] = here
                if line.lines:
                    start = len(self.paths)
                    visit(line.lines, here)
                    if max_elements is not None and len(self.paths) - start > max_elements:
                        self.multiple[id(line)] = True

        visit(obs.outline, ())

    def of(self, element: Element) -> Surround | None:
        if id(element) not in self.owners:
            self.owners[id(element)] = self._find(element)
        return self.owners[id(element)]

    def _find(self, element: Element) -> Surround | None:
        path = self.paths.get(element.id)
        if path is None:
            return None
        for ancestor in reversed(path[:-1]):
            if ancestor.element is None and ancestor.kind == "dialog":
                break  # what it asks need not be about the card it is written in
            if not _is_owner(ancestor, self.elements):
                continue
            if id(ancestor) not in self.multiple:
                self.multiple[id(ancestor)] = _has_cards(ancestor, self.elements)
            if self.multiple[id(ancestor)]:
                break  # a larger wrapper around multiple cards, not this control's own card
            return _surround_from(ancestor, element, self.elements)
        return Surround(path[-1].name) if element.nameless and path[-1].name else None


def surround_of(element: Element, obs: Observation) -> Surround | None:
    """The title and details of what `element` belongs to, from the outline."""
    return Surroundings(obs).of(element)


def nested_captions(element: Element, obs: Observation) -> Iterator[str]:
    """Only the captions under this control, never a sibling or a password field."""
    path = _path_to(obs.outline, element.id)
    if not path:
        return
    stack = list(reversed(path[-1].lines))
    while stack:
        line = stack.pop()
        if line.element is not None:
            child = obs.by_id(line.element)
            if not child or child.secure:
                continue
            if child.name:
                yield child.name
        elif line.kind == PICTURE and line.name:
            yield line.name
        stack.extend(reversed(line.lines))


def named_around(element: Element, obs: Observation) -> str:
    """The name of the nearest container with one, which the element's context may leave out for a text."""
    path = _path_to(obs.outline, element.id) or ()
    return next((line.name for line in reversed(path[:-1]) if line.element is None and line.name), "")


def agree_around(element: Element, obs: Observation) -> str:
    """Text of the nearest enclosing popover or small form/section, for judging agreeing buttons like OK/Confirm."""
    path = _path_to(obs.outline, element.id)
    if not path:
        return ""
    elements = {e.id: e for e in obs.elements}
    for ancestor in reversed(path[:-1]):
        if ancestor.element is None and ancestor.kind in ("dialog", "page", "main"):
            return ""
        if ancestor.element is not None or ancestor.kind not in AGREE_KINDS:
            continue
        if ancestor.kind != "popover" and _has_cards(ancestor, elements):
            return ""
        max_controls, max_chars = AGREE_LIMITS[ancestor.kind]
        controls, chars, texts = 0, 0, []
        if ancestor.name.strip():
            texts.append(ancestor.name.strip())
            chars += len(texts[-1])
        stack = list(reversed(ancestor.lines))
        while stack:
            line = stack.pop()
            if line.element is None and line.kind == "dialog":
                continue
            if line.element is not None:
                el = elements.get(line.element)
                if el is None or el.secure or el.role == PICTURE:
                    continue
                if el.role != "text":
                    controls += 1
                    if controls > max_controls:
                        return ""
                elif name := el.name.strip():
                    chars += len(name)
                    if chars > max_chars:
                        return ""
                    texts.append(name)
            elif line.kind == "heading":
                if heading := _heading_text(line, elements):
                    chars += len(heading)
                    if chars > max_chars:
                        return ""
                    texts.append(heading)
                continue
            stack.extend(reversed(line.lines))
        return " ".join(texts)
    return ""


def dialogs(obs: Observation) -> list[set[int]]:
    """The ids of what is in each dialog on the Screen list, also in one that is inside another."""
    found: list[set[int]] = []

    def visit(lines: tuple[Line, ...], around: tuple[set[int], ...]) -> None:
        for line in lines:
            here = around
            if line.element is None and line.kind == "dialog":
                found.append(set())
                here = (*around, found[-1])
            elif line.element is not None:
                for ids in around:
                    ids.add(line.element)
            visit(line.lines, here)

    visit(obs.outline, ())
    return found


def _path_to(lines: tuple[Line, ...], target_id: int) -> tuple[Line, ...] | None:
    for line in lines:
        if line.element == target_id:
            return (line,)
        if line.lines and (sub := _path_to(line.lines, target_id)) is not None:
            return (line, *sub)
    return None


def _is_owner(line: Line, elements: dict[int, Element]) -> bool:
    if line.element is not None:
        el = elements.get(line.element)
        return el is not None and el.role == "row"
    return line.kind in OWNER_KINDS


def _is_card_line(line: Line, elements: dict[int, Element]) -> bool:
    if line.element is not None:
        el = elements.get(line.element)
        return el is not None and el.role == "row"
    return line.kind in ("row", "article") or (line.kind == "group" and not line.name.strip())


def _has_cards(line: Line, elements: dict[int, Element]) -> bool:
    """Whether a container wraps multiple cards or rows rather than being one itself."""
    count = 0

    def walk(children: tuple[Line, ...]) -> None:
        nonlocal count
        for child in children:
            if count >= 2:
                return
            if _is_card_line(child, elements):
                count += 1
                continue
            walk(child.lines)

    walk(line.lines)
    return count >= 2


def _heading_text(line: Line, elements: dict[int, Element]) -> str:
    parts: list[str] = []

    def walk(children: tuple[Line, ...]) -> None:
        for child in children:
            if child.element is not None:
                el = elements.get(child.element)
                if el is None or el.secure:
                    continue
                if el.name.strip():
                    parts.append(el.name.strip())
            walk(child.lines)

    walk(line.lines)
    return " ".join(parts)


def _surround_from(line: Line, target: Element, elements: dict[int, Element]) -> Surround | None:
    """With another control of the same name in there, the heading or first words may be about that one: then the text of
    the target's own block comes first."""
    row_name = ""
    if line.element is not None:
        el = elements.get(line.element)
        row_name = el.name.strip() if el is not None and not el.secure else ""
    heading = preceding = ""
    texts: list[str] = []
    twins = False

    def walk(children: tuple[Line, ...]) -> None:
        nonlocal heading, preceding, twins
        local_heading = ""
        for child in children:
            if child.element is not None:
                el = elements.get(child.element)
                if el is None or el.secure:
                    continue  # never read password fields or anything nested in them
                if el.id == target.id:
                    preceding = local_heading
                elif not el.closes and (el.role, el.name) == (target.role, target.name):
                    twins = True
                    local_heading = ""
                if not el.closes and el.id != target.id and el.role in TEXT_LIKE and (name := el.name.strip()):
                    texts.append(name)
            elif child.kind == "heading":
                local_heading = _heading_text(child, elements)
                heading = heading or local_heading
                continue
            walk(child.lines)

    walk(line.lines)
    container_name = line.name.strip() if line.element is None else ""
    if twins:
        title = row_name or target.context.strip() or preceding
    else:
        title = row_name or preceding or heading or container_name or (texts[0] if texts else "")
    details = tuple(dict.fromkeys(
        t for t in (heading, container_name, *texts) if t and t != title
    ))
    return Surround(title, details) if title or details else None


def name_of(element: Element | None, obs: Observation) -> str:
    """What it is called, and what it belongs to when that says more."""
    if element is None:
        return "a spot I can’t identify"
    name = quote(element.name) if element.name.strip() else f"a {element.role} without a name"
    if element.closes or not obs.outline:  # found by sight in a window that could not be read
        owner = element.context
    else:
        found = surround_of(element, obs)
        owner = found.title if found else ""
    return f"{name} in {quote(owner)}" if owner and owner != element.name.strip() else name


def screens_of(count: float) -> str:
    """Heights of what a part shows, to a tenth."""
    count = max(0.1, round(count, 1))
    return f"{number(count)} screen{'' if count == 1 else 's'}"


def part_with(element: Element) -> str:
    """The part of a window that `element` is in. The words of a row in a native list are often only the value of a field."""
    name = element.name.strip() or ("" if element.secure else (element.value or "").strip())
    return f"the part with {quote(name, 40)}" if name else "that part"


def to_place(percent: float) -> str:
    """Where in the whole length: 0 is the top, 100 the bottom."""
    return "the top" if percent <= 0 else "the bottom" if percent >= 100 else f"{number(percent)}%"


def phrase(action: Action, obs: Observation, element: Element | None = None,
           place: str = "") -> Phrase:
    """`place`: where an open action turned out to go."""
    match action.kind:
        case Kind.DOUBLE_CLICK:
            what = name_of(element, obs) if element else quote(action.text)
            return Phrase(*(f"{verb} {what}" for verb in ("Double-click", "Double-clicking", "Double-clicked")))
        case Kind.CLICK | Kind.LOOK:
            what = name_of(element, obs)
            by_number = action.id is not None and element
            if action.kind == Kind.LOOK and not by_number and not (element and element.name and element.role not in ("text", PICTURE)):
                what = f"what looks like {quote(action.text)}"
            return Phrase(f"Click {what}", f"Clicking {what}", f"Clicked {what}")
        case Kind.TYPE:
            what = quote(action.text) + (f" into {name_of(element, obs)}" if element else " as key presses")
            end = " and press Return" if action.submit else ""
            past = " and pressed Return" if action.submit else ""
            return Phrase(f"Type {what}{end}", f"Typing {what}", f"Typed {what}{past}")
        case Kind.KEY:
            return Phrase(*(f"{verb} {action.text}" for verb in ("Press", "Pressing", "Pressed")))
        case Kind.SLIDE:
            return Phrase(*(f"{verb} {name_of(element, obs)} to {action.text}"
                            for verb in ("Set", "Setting", "Set")))
        case Kind.SCROLL:
            part = f" {part_with(element)}" if element is not None else ""
            if action.percent is not None:
                where = f"to {to_place(action.percent)}"
            else:
                where = action.direction + ("" if action.screens is None else f" {screens_of(action.screens)}")
            return Phrase(*(f"{verb}{part} {where}" for verb in ("Scroll", "Scrolling", "Scrolled")))
        case Kind.SCROLL_TO_TEXT:
            what = quote(action.text, 60) if action.text else "that place"
            return Phrase(*(f"{verb} {what}" for verb in ("Scroll to", "Scrolling to", "Scrolled to")))
        case Kind.OPEN:
            return Phrase(*(f"{verb} {place or action.text}"
                            for verb in ("Open", "Opening", "Opened")))
        case Kind.QUIT:
            return Phrase(*(f"{verb} {action.text}" for verb in ("Close", "Closing", "Closed")))
        case Kind.SEARCH_WEB:
            where = " on Google" if action.engine == "google" else ""
            what = f"the web for {quote(action.text)}{where}"
            return Phrase(f"Search {what}", f"Searching {what}", f"Searched {what}")
        case Kind.SET_CHECKED:
            state = "on" if action.checked else "off"
            return Phrase(*(f"{verb} {name_of(element, obs)} to {state}" for verb in ("Set", "Setting", "Set")))
        case Kind.SET_CHECKED_MANY:
            state = "on" if action.checked else "off"
            count = len(action.picks)
            return Phrase(*(f"{verb} {count} checkboxes to {state}" for verb in ("Set", "Setting", "Set")))
        case Kind.SELECT_OPTION:
            return Phrase(*(f"{verb} {quote(action.text)} in {name_of(element, obs)}"
                            for verb in ("Select", "Selecting", "Selected")))
        case Kind.READ:
            return Phrase("Read more of the page", "Reading more of the page", "Read more of the page")
        case Kind.SCREENSHOT:
            return Phrase("Take a screenshot", "Taking a screenshot", "Took a screenshot")
    return Phrase(action.text, action.text, action.text)

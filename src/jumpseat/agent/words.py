"""Actions in words, for the user, the model and the questions."""
from __future__ import annotations

from typing import NamedTuple

from ..types import Action, Element, Item, Kind, Observation, number


class Phrase(NamedTuple):
    ask: str  # Click “Save”
    doing: str  # Clicking “Save”
    did: str  # Clicked “Save”


def quote(text: str, limit: int = 90) -> str:
    text = " ".join(text.split())
    return f"“{text if len(text) <= limit else text[: limit - 1] + '…'}”"


def item_of(element: Element, obs: Observation) -> Item | None:
    """The item an element belongs to, when the backend groups them."""
    items = (i for area in obs.areas for i in area.entries if isinstance(i, Item))
    return next((i for i in items if element.id == i.open or element.id in i.parts), None)


def name_of(element: Element | None, obs: Observation) -> str:
    """What it is called, and what it belongs to when that says more."""
    if element is None:
        return "a spot I can’t identify"
    item = item_of(element, obs)
    if item and item.open == element.id:
        return quote(item.title or element.name)
    name = quote(element.name) if element.name.strip() else f"a {element.role} without a name"
    owner = item.title if item else element.context
    return f"{name} in {quote(owner)}" if owner and owner != element.name else name


def screens_of(count: float) -> str:
    """Heights of what a part shows, to a tenth."""
    count = max(0.1, round(count, 1))
    return f"{number(count)} screen{'' if count == 1 else 's'}"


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
            if action.kind == Kind.LOOK and not (element and element.name and element.role != "text"):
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
            part = f" the part with {quote(element.name, 40)}" if element is not None else ""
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
        case Kind.SEARCH_WEB:
            where = " on Google" if action.engine == "google" else ""
            what = f"the web for {quote(action.text)}{where}"
            return Phrase(f"Search {what}", f"Searching {what}", f"Searched {what}")
        case Kind.OPEN_LINK:
            return Phrase(*(f"{verb} {name_of(element, obs)}" for verb in ("Open", "Opening", "Opened")))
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
        case Kind.SCREENSHOT:
            return Phrase("Take a screenshot", "Taking a screenshot", "Took a screenshot")
    return Phrase(action.text, action.text, action.text)

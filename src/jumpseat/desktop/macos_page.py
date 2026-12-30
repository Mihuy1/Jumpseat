"""The text of a web page around what is in view, and where words are written.

Chrome tells where a text out of view is only through the bounds of its characters. Its own frame is squeezed to the edge of
what hides it: the column it scrolls in, or the box it is folded into. Both facts are used here."""
from __future__ import annotations

import time
from collections.abc import Iterator
from itertools import islice, pairwise
from typing import Any

from ..types import Column, Element, Passage, Rect
from . import macos_ax as ax
from .macos_keys import utf16_len
from .macos_tree import DIALOG_SUBROLES, READABLE, Handle, clean, intersect, without_copies

FOLD = 0.4  # of the page's height: a box that hides text and is lower than this is folded, a taller one is scrolled
TALL = 0.4  # of the page's height: what an element's column is at least
SAME_EDGE = 1.5  # points
MOST_LINES = 40  # of one text that are told apart
TURN = 12  # texts read below, then above, and so on
OUTSIDE = {"AXLandmarkBanner", "AXLandmarkNavigation", "AXLandmarkContentInfo", "AXLandmarkComplementary", "AXLandmarkSearch"}
# Captions and what somebody typed are not text to read. Another page inside this one stays out too.
SKIPPED = {"AXTextField", "AXTextArea", "AXComboBox", "AXButton", "AXPopUpButton", "AXMenuButton", "AXMenu", "AXWebArea",
           "AXCheckBox", "AXRadioButton", "AXSlider", "AXListMarker", "AXImage"}
PARTS = ["AXRole", "AXSubrole", "AXPosition", "AXSize", "AXChildren"]


def bounds(ref: Any, text: str, start: int, end: int) -> Rect | None:
    """Around some characters, also when they are out of view. None when the app doesn't tell, or tells nonsense."""
    at = utf16_len(text[:start])
    got = ax.get_param(ref, "AXBoundsForRange", ax.make_range(at, utf16_len(text[start:end])))
    if got is None or not hasattr(got, "size") or got.size.width < 2 or got.size.height < 4:
        return None
    return Rect(got.origin.x, got.origin.y, got.size.width, got.size.height)


def lines(ref: Any, text: str, start: int, end: int) -> list[Rect] | None:
    """The same, line by line."""
    while start < end and text[start].isspace():
        start += 1
    while start < end and text[end - 1].isspace():
        end -= 1
    whole, one = bounds(ref, text, start, end), bounds(ref, text, start, start + 1) or bounds(ref, text, start, start + 2)
    if whole is None:
        return None
    if one is None or whole.h > one.h * MOST_LINES * 1.5:
        return [whole]
    out: list[Rect] = []

    def split(a: int, b: int, rect: Rect) -> None:
        middle = text.find(" ", (a + b) // 2, b)
        middle = middle if middle > 0 else text.rfind(" ", a + 1, b)
        parts = [(a, middle), (middle + 1, b)] if a < middle < b - 1 and rect.h > one.h * 1.5 else []
        rects = [bounds(ref, text, *p) for p in parts]
        if parts and all(rects):
            for part, r in zip(parts, rects, strict=True):
                split(*part, r)
        elif out and abs(out[-1].y - rect.y) < one.h / 2 and rect.h <= one.h * 1.5:
            out[-1] = around([out[-1], rect])
        else:
            out.append(rect)

    split(start, end, whole)
    return out


def around(rects: list[Rect]) -> Rect:
    x, y = min(r.x for r in rects), min(r.y for r in rects)
    return Rect(x, y, max(r.x + r.w for r in rects) - x, max(r.y + r.h for r in rects) - y)


class _Reader:
    """Reads the texts of one column, going outward from an element."""

    def __init__(self, ref: Any, window_key: str, deadline: float) -> None:
        self.window_key, self.deadline = window_key, deadline
        self.path: list[tuple[Any, Rect]] = []  # from the element up to its page or dialog, with their frames
        self.roles: list[str] = []  # of the same ones
        self.inside: dict[int, list[Any]] = {}  # their children, for both directions
        self.page: Rect | None = None
        self.blocks = 0
        self.views: list[Rect] = []  # what texts out of view are hidden by
        while ref is not None and len(self.path) < 60:
            _, got = ax.get_many(ref, ["AXRole", "AXSubrole", "AXPosition", "AXSize"])
            rect = ax.rect_from(got)
            if rect is None:
                break
            self.path.append((ref, rect))
            self.roles.append(got.get("AXRole", ""))
            if got.get("AXRole") == "AXWebArea":
                self.page = rect
                break
            ref = ax.get(ref, "AXParent")
        self.top = len(self.path) - 1
        for n, (ref, _) in enumerate(self.path):
            if ax.get(ref, "AXSubrole") in DIALOG_SUBROLES:  # what is behind it is out of reach
                self.top = n
                break
        if self.page:
            tall = next((r for _, r in self.path if r.h >= self.page.h * TALL), self.page)
            self.sides = tall.x, tall.x + tall.w

    def beside(self, rect: Rect) -> bool:
        a, b = max(rect.x, self.sides[0]), min(rect.x + rect.w, self.sides[1])
        return b - a < min(rect.w, self.sides[1] - self.sides[0]) / 2

    def here(self) -> list[Passage]:
        ref, _ = self.path[0]
        return list(self.texts(ref, [r for _, r in reversed(self.path[1:])], "", False, 0))

    def outward(self, where: str) -> Iterator[Passage]:
        """What comes after the element, or before it, nearest first."""
        for n in range(self.top):
            (ref, _), (parent, _) = self.path[n], self.path[n + 1]
            if n not in self.inside:
                self.inside[n], _ = without_copies(ax, parent, self.roles[n + 1], list(ax.get(parent, "AXChildren") or []))
            kids = self.inside[n]
            at = next((i for i, kid in enumerate(kids) if kid == ref), None)
            if at is None:
                continue
            chain = [r for _, r in reversed(self.path[n + 1:])]
            self.blocks += 1
            for kid in kids[at + 1:] if where == "below" else reversed(kids[:at]):
                yield from self.texts(kid, chain, where, False, self.blocks)

    def texts(self, ref: Any, chain: list[Rect], where: str, heading: bool, block: int) -> Iterator[Passage]:
        _, got = ax.get_many(ref, PARTS)
        role, rect = got.get("AXRole"), ax.rect_from(got)
        if role in SKIPPED or got.get("AXSubrole") in OUTSIDE or rect is None or len(chain) > 60:
            return
        if rect.w >= 4 and self.beside(rect):
            return
        if role == "AXStaticText":
            if passage := self.passage(ref, rect, chain, where, heading, block):
                yield passage
            return
        if role != "AXLink":  # a link is part of the sentence around it
            self.blocks += 1
            block = self.blocks
        kids, _ = without_copies(ax, ref, role, list(got.get("AXChildren") or []))
        for kid in reversed(kids) if where == "above" else kids:
            yield from self.texts(kid, [*chain, rect], where, heading or role == "AXHeading", block)

    def passage(self, ref: Any, seen: Rect, chain: list[Rect], where: str, heading: bool, block: int) -> Passage | None:
        text = ax.get(ref, "AXValue")
        if not isinstance(text, str) or not text.strip() or seen.w < 4:
            return None
        place = bounds(ref, text, 0, len(text)) or seen
        over, under = seen.y - place.y, place.y + place.h - seen.y - seen.h  # how much is hidden on either side
        shown, cut = seen.h >= min(READABLE, place.h - 1), ""
        if max(over, under) > 3 or not shown:
            bottom = under > over if place != seen else where == "below"
            box = _hider(seen, chain, bottom)
            folded = box is not None and box.h < self.page.h * FOLD
            if box and not folded:
                self.views.append(box)
            if shown:
                cut = "folded" if folded else "edge"
            else:
                where = "folded" if folded else ("below" if bottom else "above")
        element = Element(0, "text", clean(text, 200), seen, page=True)
        element.handle = Handle(ref, seen, seen.center, element.name, web=True, press=False, window_key=self.window_key)
        return Passage(text, element, place, "" if shown else where, cut, heading, block)


def _hider(seen: Rect, chain: list[Rect], bottom: bool) -> Rect | None:
    """The box whose edge a text is squeezed to: the outermost one around it that ends there."""
    def edge(r: Rect) -> float:
        return r.y + r.h if bottom else r.y

    return next((r for r in chain if abs(edge(r) - edge(seen)) <= SAME_EDGE), None)


def _tuck(passages: list[Passage]) -> None:
    """Notes what is in a fold that is out of view itself. The frames can't tell, as all are squeezed to the edge of the window.
    But what comes after a fold begins further up than what is hidden in it. Its first line tells that from text that flows
    around a picture with a caption."""
    for i, (a, b) in enumerate(pairwise(passages)):
        if not a.where or not b.where or a.block == b.block or b.place.y > a.place.y - 4:
            continue
        first = (lines(b.element.handle.ref, b.text, 0, len(b.text)) or [b.place])[0]
        if min(first.x + first.w, a.place.x + a.place.w) - max(first.x, a.place.x) < 4:
            continue
        for p in reversed(passages[:i + 1]):
            if not p.where or p.place.y + p.place.h <= b.place.y + 4:
                break
            p.tucked = True


def read_column(ref: Any, window_key: str, seconds: float, usable: Rect | None) -> Column | None:
    """The column that an element of a web page is in. None when it isn't in one."""
    reader = _Reader(ref, window_key, time.monotonic() + seconds)
    if reader.page is None:
        return None
    found: dict[str, list[Passage]] = {"below": [], "above": []}
    coming = {where: reader.outward(where) for where in found}
    middle = reader.here()
    while coming and time.monotonic() < reader.deadline:
        for where in list(coming):
            some = []
            for passage in islice(coming[where], TURN):
                some.append(passage)
                if time.monotonic() >= reader.deadline:
                    break
            else:
                if len(some) < TURN:
                    del coming[where]
            found[where] += some
    top = max([reader.page.y, *(r.y for r in reader.views)])
    bottom = min([reader.page.y + reader.page.h, *(r.y + r.h for r in reader.views)])
    view = Rect(reader.sides[0], top, reader.sides[1] - reader.sides[0], bottom - top)
    view = intersect(view, usable) if usable else view
    if view is None or view.h < 40:
        return None
    passages = [*reversed(found["above"]), *middle, *found["below"]]
    _tuck(passages)
    return Column(view, passages, "above" in coming, "below" in coming)

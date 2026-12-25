"""How far a part of a web page is scrolled, and moving it there without the mouse.

Chrome tells no scroll bar, page height or position, and a page's frame is only what is in view. But Chrome gives all texts of a
page in one question, with their real places also out of view, and the texts furthest out tell how much of a part is above and
below. Asking for a text to be shown puts it in the middle. Measured in docs/research/scrolling.md."""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from typing import Any

from ..types import END, Position, Rect
from . import macos_ax as ax
from .macos_page import FOLD, _Reader, bounds, read_column
from .macos_tree import intersect

SEARCH = {"AXSearchKey": "AXStaticTextSearchKey", "AXDirection": "AXDirectionNext", "AXResultsLimit": -1,
          "AXVisibleOnly": False}
ENDS = 25  # texts of the part looked at from each end. All of them took 0.4 s on Wikipedia, and one hidden text spoiled it
LOOKED = 400  # texts at most looked through from each end for those, as many may be in other parts
SAMPLE = 150  # texts looked at to find the one nearest to a goal; then those around the best
AFTER = 40  # texts after one that are looked at to tell whether it is in a fold
SQUEEZED = 2.0  # points: a text out of view has its frame squeezed to the edge of what hides it


class Part:
    """A part of a page that scrolls as one, with all texts of the page, of which only those in this part count. `small`: a box
    lower than FOLD of the page, which is moved only by the wheel, as it may be a fold: asking for a text in it would scroll
    inside the fold (decision 39), and the wheel doesn't move a fold. `page`: the page's frame, when other boxes in the part may
    scroll on their own."""

    def __init__(self, view: Rect, refs: list[Any], beside: Callable[[Rect], bool] | None, small: bool = False,
                 page: Rect | None = None) -> None:
        self.view, self.refs, self.beside, self.small, self.page = view, refs, beside, small, page
        self.squeezed: list[tuple[Any, Rect, bool]] = []  # texts hidden by something else, and whether at its bottom

    def place(self, ref: Any) -> Rect | None:
        """Where a text of this part is written, also out of view. None for one of another part."""
        text = ax.get(ref, "AXValue")
        if not isinstance(text, str) or not text.strip():
            return None
        seen, real = ax.frame(ref), bounds(ref, text, 0, len(text))
        view = self.view
        if seen is None or real is None or seen.w < 4 or seen.x + seen.w <= view.x or seen.x >= view.x + view.w:
            return None
        if self.beside and self.beside(seen):
            return None
        # Out of view and squeezed to another edge than this part's: something else hides it, such as a fold or another box.
        if real.y + real.h > view.y + view.h + 3 and abs(seen.y + seen.h - view.y - view.h) > SQUEEZED:
            self.squeezed.append((ref, seen, True))
            return None
        if real.y < view.y - 3 and abs(seen.y - view.y) > SQUEEZED:
            self.squeezed.append((ref, seen, False))
            return None
        return real

    def _ends(self, up: bool) -> list[tuple[Any, Rect]]:
        """The first or last texts of this part, in the page's order."""
        found: list[tuple[Any, Rect]] = []
        refs: Iterable[Any] = self.refs[:LOOKED] if up else reversed(self.refs[-LOOKED:])
        for ref in refs:
            if (place := self.place(ref)) is not None:
                found.append((ref, place))
                if len(found) >= ENDS:
                    break
        return found

    def position(self) -> Position | None:
        self.squeezed = []
        first, last = self._ends(True), self._ends(False)
        if not first and not last:
            return None
        view = self.view
        above = max([0.0, *(view.y - q.y for _, q in first)])
        below = max([0.0, *(q.y + q.h - view.y - view.h for _, q in last)])
        now = Position(view, above, below)
        if now.fits and self.page is not None and self._elsewhere():
            return None  # a box of its own scrolls, out of reach of this reading: that the page fits says nothing
        return now

    def _elsewhere(self) -> bool:
        """Whether a text out of view is hidden by a box too tall to be a fold, which then scrolls on its own."""
        for ref, seen, bottom in self.squeezed[:8]:
            edge = seen.y + seen.h if bottom else seen.y
            box, up = None, ax.get(ref, "AXParent")
            for _ in range(30):
                rect = ax.frame(up) if up is not None else None
                if rect is None or ax.get(up, "AXRole") == "AXWebArea":
                    break
                if abs((rect.y + rect.h if bottom else rect.y) - edge) <= SQUEEZED:
                    box = rect  # the outermost one that ends there hides it
                up = ax.get(up, "AXParent")
            if box is not None and box.h >= FOLD * self.page.h:
                return True
        return False

    def toward(self, far: float, now: Position) -> Any:
        """The text to ask for so that the part moves by about `far`, or None when none gets within half of it. As far as an
        end or past it: the text furthest out at that end."""
        if far >= now.below - END or far <= END - now.above:
            ends = self._ends(far < 0)
            key: Callable[[tuple[Any, Rect]], float] = (lambda p: p[1].y) if far < 0 else (lambda p: -(p[1].y + p[1].h))
            return min(ends, key=key)[0] if ends else None
        view = self.view
        goal = view.center[1] + far
        looked: dict[int, Rect | None] = {}

        def at(i: int) -> Rect | None:
            if i not in looked:
                looked[i] = self.place(self.refs[i])
            return looked[i]

        count = len(self.refs)
        step = max(1, count // SAMPLE)
        sampled = [i for i in range(0, count, step) if usable(at(i), view)]
        if not sampled:
            return None
        best = min(sampled, key=lambda i: abs(at(i).center[1] - goal))
        near = [i for i in range(max(0, best - step), min(count, best + step + 1)) if usable(at(i), view)]
        for i in sorted({*sampled, *near}, key=lambda i: abs(at(i).center[1] - goal)):
            gets = at(i).center[1] - view.center[1]
            if abs(gets - far) >= abs(far) / 2:
                return None
            if not self._tucked(i, at):
                return self.refs[i]
        return None

    def _tucked(self, i: int, at: Callable[[int], Rect | None]) -> bool:
        """Whether a text is in a fold: what comes after a fold begins further up than what is hidden in it. Asking for such a
        text would scroll inside the fold (decision 39)."""
        place, seen = at(i), 0
        for j in range(i + 1, len(self.refs)):
            after = at(j)
            if after is None:
                continue
            seen += 1
            beside = min(after.x + after.w, place.x + place.w) - max(after.x, place.x) < 4
            if not beside and after.y + after.h <= place.y - 4:
                return True
            if seen >= AFTER:
                break
        return False


def usable(place: Rect | None, view: Rect) -> bool:
    """A text that can be asked for: in the part, and short enough that the place it lands in tells something."""
    return place is not None and place.h <= view.h / 2


def part(ref: Any, main: bool, screen: Rect | None) -> Part | None:
    """The part of the page that the element `ref` is in. `main`: a box lower than FOLD of the page doesn't count, then it is
    the page itself. Else the box around the element that hides some of its own texts, however small, and in a dialog at
    most the dialog. None outside web pages."""
    reader = _Reader(ref, "", time.monotonic() + 0.3)
    if reader.page is None:
        return None
    if not main:
        return _box(reader, screen)
    web = reader.path[-1][0]
    column = read_column(ref, "", 0.05, screen)
    if column is not None and column.view.h >= FOLD * reader.page.h:
        view, beside = column.view, reader.beside
    else:
        view, beside = (intersect(reader.page, screen) if screen else reader.page), None
    if view is None:
        return None
    refs = list(ax.get_param(web, "AXUIElementsForSearchPredicate", SEARCH) or [])
    return Part(view, refs, beside, page=reader.page)


LOWEST = 40.0  # points: a box lower than this isn't taken for one that scrolls
WIDER = 80.0  # points: a box around the one that hides texts, wider than it by more, is another part, such as both columns
_last: list[Any] = []  # the element and the box found for it, and when: the position is read many times while a part moves


def _box(reader: _Reader, screen: Rect | None) -> Part | None:
    """The innermost box around the element that hides some of its own texts, as boxes that scroll do. Going out from there
    as long as the box around it ends at the same edge and is about as wide, as an entry of a list ends where the list ends.
    Without one, the dialog or the page."""
    path, top = reader.path, reader.top
    ref = path[0][0]
    if _last and _last[0] == ref and time.monotonic() - _last[2] < 5:
        box, rect = _last[1]
    else:
        n = _clipping(path, top, screen)
        box, rect = path[top if n is None else n]
        if n is None and top < len(path) - 1:  # in a dialog, but not in a box that scrolls: the dialog's own
            box, rect = _inner(box, rect, screen) or (box, rect)
        _last[:] = [ref, (box, rect), time.monotonic()]
    view = intersect(rect, screen) if screen else rect
    if view is None:
        return None
    refs = list(ax.get_param(box, "AXUIElementsForSearchPredicate", SEARCH) or [])
    page = reader.page if box == path[-1][0] else None
    return Part(view, refs, None, small=rect.h < FOLD * reader.page.h, page=page)


def _inner(dialog: Any, rect: Rect, screen: Rect | None) -> tuple[Any, Rect] | None:
    """The box in a dialog that scrolls, found from a text of it that is hidden there."""
    view = intersect(rect, screen) if screen else rect
    if view is None:
        return None
    found = Part(view, list(ax.get_param(dialog, "AXUIElementsForSearchPredicate", SEARCH) or []), None)
    found.position()
    if not found.squeezed:
        return None
    reader = _Reader(found.squeezed[0][0], "", time.monotonic() + 0.3)
    path = reader.path[:next((n for n, (r, _) in enumerate(reader.path) if r == dialog), reader.top) + 1]
    n = _clipping(path, len(path) - 1, screen)
    return path[n] if n is not None and n < len(path) - 1 else None


def _clipping(path: list[tuple[Any, Rect]], top: int, screen: Rect | None) -> int | None:
    """Where in `path`, from the element up to `top`, the box is that scrolls. None when none hides any of its texts."""
    for n in range(top + 1):
        ref, rect = path[n]
        if rect.h < LOWEST or n < top and ax.get(ref, "AXRole") == "AXStaticText":
            continue
        view = intersect(rect, screen) if screen else rect
        found = Part(view, list(ax.get_param(ref, "AXUIElementsForSearchPredicate", SEARCH) or []), None) if view else None
        now = found.position() if found else None
        if now is None or now.fits:
            continue
        while n < top:
            outer = path[n + 1][1]
            same = (now.above >= END and abs(outer.y - rect.y) <= SQUEEZED
                    or now.below >= END and abs(outer.y + outer.h - rect.y - rect.h) <= SQUEEZED)
            if not same or outer.w > rect.w + WIDER:
                break
            n, rect = n + 1, outer
        return n
    return None

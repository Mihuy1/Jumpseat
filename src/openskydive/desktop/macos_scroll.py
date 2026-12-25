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
    """A part of a page that scrolls as one, with all texts of the page, of which only those in this part count."""

    def __init__(self, view: Rect, refs: list[Any], beside: Callable[[Rect], bool] | None) -> None:
        self.view, self.refs, self.beside = view, refs, beside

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
            return None
        if real.y < view.y - 3 and abs(seen.y - view.y) > SQUEEZED:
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
        first, last = self._ends(True), self._ends(False)
        if not first and not last:
            return None
        view = self.view
        above = max([0.0, *(view.y - q.y for _, q in first)])
        below = max([0.0, *(q.y + q.h - view.y - view.h for _, q in last)])
        return Position(view, above, below)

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
    the page itself. None outside web pages."""
    reader = _Reader(ref, "", time.monotonic() + 0.3)
    if reader.page is None:
        return None
    web = reader.path[-1][0]
    column = read_column(ref, "", 0.05, screen)
    if column is not None and (not main or column.view.h >= FOLD * reader.page.h):
        view, beside = column.view, reader.beside
    else:
        view, beside = (intersect(reader.page, screen) if screen else reader.page), None
    if view is None:
        return None
    refs = list(ax.get_param(web, "AXUIElementsForSearchPredicate", SEARCH) or [])
    return Part(view, refs, beside)

"""How far a part of a web page is scrolled, and moving it there without the mouse.

Chrome tells no scroll bar, page height or position, and a page's frame is only what is in view. But Chrome gives all texts of a
page in one question, with their real places also out of view, and the texts furthest out tell how much of a part is above and
below. Asking for a text to be shown puts it in the middle. Measured in docs/research/scrolling.md."""
from __future__ import annotations

import time
from collections.abc import Callable
from itertools import pairwise
from typing import Any

from ..types import END, Column, Position, Rect
from . import macos_ax as ax
from .macos_page import FOLD, _Reader, bounds, read_column
from .macos_tree import DIALOG_SUBROLES, intersect

SEARCH = {"AXSearchKey": "AXStaticTextSearchKey", "AXDirection": "AXDirectionNext", "AXResultsLimit": -1,
          "AXVisibleOnly": False}
ENDS = 25  # texts of the part looked at from each end. All of them took 0.4 s on Wikipedia, and one hidden text spoiled it
LOOKED = 400  # texts at most looked through from each end for those, as many may be in other parts
SAMPLE = 150  # texts looked at to find the one nearest to a goal; then those around the best
AFTER = 40  # texts after one that are looked at to tell whether it is in a fold
STRAY = 5  # heights of the view: a gap larger than this between the texts furthest out and the next ones puts that end in doubt,
# as links for screen readers sit 9999 points above the page, or a title sits over long pictures
SQUEEZED = 2.0  # points: a text out of view has its frame squeezed to the edge of what hides it


class Part:
    """A part of a page that scrolls as one, with all texts of the page, of which only those in this part count. `small`: a box
    lower than FOLD of the page, which is moved only by the wheel, as it may be a fold: asking for a text in it would scroll
    inside the fold, and the wheel doesn't move a fold. `page`: the page's frame, when other boxes in the part may
    scroll on their own. `shown`: what can be seen of the page, for a box in it: a text of the box that is also out of the page's
    view is squeezed to the edge of that instead."""

    def __init__(self, view: Rect, refs: list[Any], beside: Callable[[Rect], bool] | None, small: bool = False,
                 page: Rect | None = None, shown: Rect | None = None) -> None:
        self.view, self.refs, self.beside, self.small, self.page = view, refs, beside, small, page
        self.tops, self.bottoms = [view.y, *([shown.y] if shown else [])], [view.y + view.h, *([shown.y + shown.h] if shown else [])]
        self.squeezed: list[tuple[Any, Rect, bool]] = []  # texts hidden by something else, and whether at its bottom

    def place(self, ref: Any) -> Rect | None:
        """Where a text of this part is written, also out of view. None for one of another part."""
        text = ax.get(ref, "AXValue")
        if not isinstance(text, str) or not text.strip():
            return None
        seen = ax.frame(ref)
        view = self.view
        if seen is None or seen.w < 4 or seen.x + seen.w <= view.x or seen.x >= view.x + view.w:
            return None
        if self.beside and self.beside(seen):
            return None
        real = bounds(ref, text, 0, len(text))
        if real is None:
            return None
        # Out of view and squeezed to another edge than this part's: something else hides it, such as a fold or another box.
        if real.y + real.h > view.y + view.h + 3 and all(abs(seen.y + seen.h - edge) > SQUEEZED for edge in self.bottoms):
            self.squeezed.append((ref, seen, True))
            return None
        if real.y < view.y - 3 and all(abs(seen.y - edge) > SQUEEZED for edge in self.tops):
            self.squeezed.append((ref, seen, False))
            return None
        return real

    def _ends(self, up: bool, looked: dict[int, Rect | None]) -> list[tuple[Any, Rect]]:
        """The first or last texts of this part, in the page's order. What is in view may be a bar that stays in place, so it
        goes on through that until the texts on the other side of the view begin."""
        found: list[tuple[Any, Rect]] = []
        out, across = 0, False
        indices = range(len(self.refs))
        for i in indices[:LOOKED] if up else reversed(indices[-LOOKED:]):
            ref = self.refs[i]
            if i not in looked:
                looked[i] = self.place(ref)
            if (place := looked[i]) is not None:
                found.append((ref, place))
                out += self._out(place, not up) > 0
                across |= self._out(place, up) > 0
                if out >= ENDS or across and len(found) >= ENDS:
                    break
        return found

    def _out(self, place: Rect, down: bool) -> float:
        """Points that a text reaches out of view at an end."""
        view = self.view
        return place.y + place.h - view.y - view.h if down else view.y - place.y

    def _reach(self, texts: list[tuple[Any, Rect]], down: bool) -> tuple[float, bool]:
        """How much is out of view. A single isolated text is weaker evidence than a group."""
        far = sorted((o for _, q in texts if (o := self._out(q, down)) > 0), reverse=True)
        if not far:
            return 0.0, False
        check = [*far, 0.0] if len(far) < ENDS else far
        lone = check[0] - check[1] > self.view.h
        return far[0], lone or any(a - b > STRAY * self.view.h for a, b in pairwise(check))

    def position(self) -> Position | None:
        self.squeezed = []
        looked: dict[int, Rect | None] = {}  # the two scans can cover the same texts
        first, last = self._ends(True, looked), self._ends(False, looked)
        if not first and not last:
            return None
        (above, over), (below, under) = self._reach(first, False), self._reach(last, True)
        now = Position(self.view, above, below, over or under)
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
            ends = self._ends(far < 0, {})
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
        text would scroll inside the fold."""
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


def part(ref: Any, main: bool, screen: Rect | None, column: Column | None = None) -> Part | None:
    """The part of the page that the element `ref` is in. `main`: a box lower than FOLD of the page doesn't count, then it is
    the page itself. Else the box around the element that hides some of its own texts, however small, and in a dialog at
    most the dialog. None outside web pages. `column`: the one of `ref`, if it was read just now. It isn't read again unless
    it doesn't fit where the element and the page are now."""
    reader = _Reader(ref, "", time.monotonic() + 0.3)
    if reader.page is None:
        return None
    if not main:
        return _box(reader, screen)
    web = reader.path[-1][0]
    if column is None or not _fits(column, reader, screen):
        column = read_column(ref, "", 0.05, screen)
    if column is not None and column.view.h >= FOLD * reader.page.h:
        view, beside = column.view, reader.beside
    else:
        view, beside = (intersect(reader.page, screen) if screen else reader.page), None
    if view is None:
        return None
    refs = list(ax.get_param(web, "AXUIElementsForSearchPredicate", SEARCH) or [])
    return Part(view, refs, beside, page=reader.page)


def _fits(column: Column, reader: _Reader, screen: Rect | None) -> bool:
    """Whether a column read before has the sides of the element's column now, and lies in what is seen of the page now."""
    left, right = reader.sides
    whole = Rect(left, reader.page.y, right - left, reader.page.h)
    now, view = intersect(whole, screen) if screen else whole, column.view
    return (now is not None and abs(view.x - now.x) < 1 and abs(view.w - now.w) < 1
            and view.y > now.y - 1 and view.y + view.h < now.y + now.h + 1)


LOWEST = 40.0  # points: a box lower than this isn't taken for one that scrolls
WIDER = 80.0  # points: a box around the one that hides texts, wider than it by more, is another part, such as both columns
_last: list[Any] = []  # the element and the box found for it, and when: the position is read many times while a part moves


def _box(reader: _Reader, screen: Rect | None) -> Part | None:
    """The innermost box around the element that hides some of its own texts, as boxes that scroll do. Going out from there
    as long as the box around it ends at the same edge and is about as wide, as an entry of a list ends where the list ends.
    Without one, the dialog or the page."""
    path, top = reader.path, reader.top
    ref, shown = path[0][0], intersect(reader.page, screen) if screen else reader.page
    kept = _last[1] if _last and _last[0] == ref and time.monotonic() - _last[2] < 5 else None
    if kept is not None and (rect := ax.frame(kept)) is not None:
        box = kept  # its place now: the page around it may have moved meanwhile
    else:
        n = _clipping(path, top, screen, shown)
        box, rect = path[top if n is None else n]
        if n is None and top < len(path) - 1:  # in a dialog, but not in a box that scrolls: the dialog's own
            box, rect = _inner(box, rect, screen, shown) or (box, rect)
        _last[:] = [ref, box, time.monotonic()]
    view = intersect(rect, screen) if screen else rect
    if view is None:
        return None
    refs = list(ax.get_param(box, "AXUIElementsForSearchPredicate", SEARCH) or [])
    page = reader.page if box == path[-1][0] else None
    return Part(view, refs, None, small=rect.h < FOLD * reader.page.h, page=page, shown=shown)


def _inner(dialog: Any, rect: Rect, screen: Rect | None, shown: Rect | None) -> tuple[Any, Rect] | None:
    """The box in a dialog that scrolls, found from a text of it that is hidden there."""
    view = intersect(rect, screen) if screen else rect
    if view is None:
        return None
    found = Part(view, list(ax.get_param(dialog, "AXUIElementsForSearchPredicate", SEARCH) or []), None, shown=shown)
    found.position()
    if not found.squeezed:
        return None
    reader = _Reader(found.squeezed[0][0], "", time.monotonic() + 0.3)
    path = reader.path[:next((n for n, (r, _) in enumerate(reader.path) if r == dialog), reader.top) + 1]
    n = _clipping(path, len(path) - 1, screen, shown)
    return path[n] if n is not None and n < len(path) - 1 else None


def _clipping(path: list[tuple[Any, Rect]], top: int, screen: Rect | None, shown: Rect | None) -> int | None:
    """Where in `path`, from the element up to `top`, the box is that scrolls. None when none hides any of its texts."""
    for n in range(top + 1):
        ref, rect = path[n]
        if rect.h < LOWEST or n < top and ax.get(ref, "AXRole") == "AXStaticText":
            continue
        view = intersect(rect, screen) if screen else rect
        found = Part(view, list(ax.get_param(ref, "AXUIElementsForSearchPredicate", SEARCH) or []), None,
                     shown=shown) if view else None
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


# --- native windows ----------------------------------------------------------------------------------------------------
# A scroll area there has a scroll bar whose value is how far down it is, 0 to 1, and its content has its whole height. Setting
# the value scrolls it at once, without the mouse.

QUICK = 0.1  # seconds an app gets for one question here: a slow app gives no line rather than keeping the user waiting
BUDGET = 0.15  # seconds for finding the scroll areas of a window or dialog
NODES = 300  # looked at, at most, for them
KEPT = 1.0  # seconds the scroll areas found stay known, for the readings while a move settles
CLEARLY = 1.5  # times the surface of the next: then the largest scroll area is the main part
SMALL = 0.04  # of the window's surface: a smaller scroll area is never the main part
ROOTS = ("AXWindow", "AXSheet", "AXPopover", "AXDrawer")
INSIDE = {"AXGroup", "AXSplitGroup", "AXTabGroup", "AXLayoutArea", "AXLayoutItem", "AXUnknown", "AXBrowser", *ROOTS}


class Slow(Exception):
    """The app didn't answer in time."""


class _Asking:
    """Questions to an app, each with a short timeout and all within a budget."""

    def __init__(self, seconds: float) -> None:
        self.until = time.monotonic() + seconds

    def many(self, ref: Any, names: list[str]) -> dict[str, Any]:
        if time.monotonic() > self.until:
            raise Slow
        ax.timeout(ref, QUICK)
        try:
            err, found = ax.get_many(ref, names)
        finally:
            ax.timeout(ref, 0)  # back to the default: the same element is read and pressed elsewhere
        if err == ax.CANNOT_COMPLETE:
            raise Slow
        return found


class Bar:
    """A scroll area of a native window, with its vertical scroll bar if it has one."""

    def __init__(self, area: Any, view: Rect, web: bool = False) -> None:
        self.area, self.view = area, view
        self.web = web  # it holds a web page, which has no bar: then the page's own reading applies

    def _parts(self, ask: _Asking) -> tuple[Any, Any]:
        found = ask.many(self.area, ["AXVerticalScrollBar", "AXContents"])
        contents = found.get("AXContents") or []
        return found.get("AXVerticalScrollBar"), contents[0] if contents else None

    def position(self) -> Position | None:
        """From the bar's value and the content's height; from where the content is when there is no bar. None when the two
        don't agree, as for a list that only has what is in view."""
        try:
            ask = _Asking(BUDGET)
            bar, content = self._parts(ask)
            view = ax.rect_from(ask.many(self.area, ["AXPosition", "AXSize"]))
            whole = ax.rect_from(ask.many(content, ["AXPosition", "AXSize", "AXRole"])) if content is not None else None
            value = ask.many(bar, ["AXValue"]).get("AXValue") if bar is not None else None
        except Slow:
            return None
        if view is None or whole is None:
            return None
        self.view = view
        room = max(0.0, whole.h - view.h)
        if isinstance(value, int | float) and 0 <= value <= 1:
            if room < END and 0.01 < value < 0.99:
                return None  # the bar says it is in the middle of something that seems to fit
            return Position(view, value * room, (1 - value) * room)
        if bar is not None:
            return None
        return Position(view, max(0.0, view.y - whole.y), max(0.0, whole.y + whole.h - view.y - view.h))

    def set(self, share: float) -> bool:
        """Puts the bar at `share`, 0 the top. Whether it went there or at least moved."""
        try:
            ask = _Asking(BUDGET)
            bar, _ = self._parts(ask)
            if bar is None:
                return False
            before = ask.many(bar, ["AXValue"]).get("AXValue")
            share = min(max(share, 0.0), 1.0)
            if ax.put(bar, "AXValue", share) != ax.OK:
                return False
            after = ask.many(bar, ["AXValue"]).get("AXValue")
        except Slow:
            return False
        return isinstance(after, int | float) and (abs(after - share) < 0.005 or after != before)


_kept: tuple[Any, float, list[Bar]] | None = None  # the root last looked through, when, and what was found


def native(ref: Any, main: bool) -> Bar | None:
    """The scroll area that the native element `ref` is in. `main`: the main one of its window or dialog instead, by size;
    when two are about as large, the one with `ref` in it, and if neither, none. A thing in a dialog that is in no scroll
    area, such as its Close button, means the dialog's main one. None also for web pages, which have no bar, and when the app
    is slow."""
    global _kept
    try:
        ask = _Asking(BUDGET)
        path: list[tuple[Any, str]] = []
        while ref is not None and len(path) < 30:
            found = ask.many(ref, ["AXRole", "AXParent"])
            role = found.get("AXRole", "")
            if role == "AXWebArea":
                return None
            path.append((ref, role))
            if role in ROOTS:
                break
            ref = found.get("AXParent")
        root = next((r for r, role in path if role in ROOTS), None)
        if not main:
            area = next((r for r, role in path if role == "AXScrollArea"), None)
            if area is not None or root is None or not _dialog(root, ask):
                view = ax.rect_from(ask.many(area, ["AXPosition", "AXSize"])) if area is not None else None
                return Bar(area, view) if view is not None and not _paged(area, ask) else None
        if root is None:
            return None
        if _kept is not None and _kept[0] == root and time.monotonic() - _kept[1] < KEPT:
            bars = _kept[2]
        else:
            bars = _areas(root, ask)
            _kept = (root, time.monotonic(), bars)
    except Slow:
        return None
    return _main(bars, [r for r, role in path if role == "AXScrollArea"], ax.frame(root))


def _dialog(root: Any, ask: _Asking) -> bool:
    found = ask.many(root, ["AXRole", "AXSubrole"])
    return found.get("AXRole") == "AXSheet" or found.get("AXSubrole") in DIALOG_SUBROLES


def _paged(area: Any, ask: _Asking) -> bool:
    contents = ask.many(area, ["AXContents"]).get("AXContents") or []
    return any(ask.many(c, ["AXRole"]).get("AXRole") == "AXWebArea" for c in contents[:1])


def _areas(root: Any, ask: _Asking) -> list[Bar]:
    """The scroll areas of a window or dialog that aren't inside another. A sheet in front of the window has them instead.
    Web pages count too, so that a browser's page is its main part."""
    found: list[Bar] = []
    todo, seen = [root], 0
    while todo and seen < NODES:
        ref = todo.pop(0)
        seen += 1
        attrs = ask.many(ref, ["AXRole", "AXChildren", "AXPosition", "AXSize"])
        role = attrs.get("AXRole", "")
        if role == "AXSheet" and ref != root:
            return _areas(ref, ask)
        if role == "AXScrollArea":
            if (view := ax.rect_from(attrs)) is not None:
                found.append(Bar(ref, view, _paged(ref, ask)))
        elif ref == root or role in INSIDE and role not in ROOTS:
            todo.extend(attrs.get("AXChildren") or [])
    return found


def _main(bars: list[Bar], around: list[Any], window: Rect | None) -> Bar | None:
    least = SMALL * window.w * window.h if window else 0
    big = sorted((b for b in bars if b.view.w * b.view.h >= least), key=lambda b: -b.view.w * b.view.h)
    if not big:
        return None
    if len(big) == 1 or _surface(big[0]) >= CLEARLY * _surface(big[1]):
        chosen: Bar | None = big[0]
    else:
        close = [b for b in big if _surface(b) * CLEARLY > _surface(big[0])]
        chosen = next((b for b in close if any(b.area == r for r in around)), None)
    return None if chosen is None or chosen.web else chosen


def _surface(bar: Bar) -> float:
    return bar.view.w * bar.view.h

"""How a page is scrolled so that what is marked can be seen well. Pure code: `_bring` in `actions/marking.py` does the moving.

An app can be asked to bring a text into view, but not where to: Chrome puts it in the middle, others may put it at the edge.
So another text is asked for, one that is as far from the goal as the marked one should be from where such a text lands."""
from __future__ import annotations

from ..types import Column, Element, Passage, Rect
from .drawing import Found, around, written_in

# Parts of the height of the column, from its top.
TOP, LOW = 0.1, 0.75  # between these is comfortable to read. A page's own bar is often above it
GOAL = 0.3  # where the marked place goes
FITS = 0.65  # what is taller is shown from its start, or in parts
MIDDLE = 0.5  # where a text lands that the app was asked for, until it is seen where


def comfortable(box: Rect, view: Rect) -> bool:
    if box.h > FITS * view.h:
        return 0 <= box.y - view.y <= 1.5 * GOAL * view.h
    return box.y >= view.y + TOP * view.h and box.y + box.h <= view.y + LOW * view.h


def distance(box: Rect, view: Rect) -> float:
    """How far to scroll, downwards when positive."""
    return box.y - view.y - max(TOP * view.h, min(GOAL * view.h, LOW * view.h - box.h))


def beside(box: Rect, view: Rect) -> bool:
    """In another column, which doesn't move with this one."""
    return min(box.x + box.w, view.x + view.w) - max(box.x, view.x) < min(box.w, view.w) / 2


def group(found: list[Found], view: Rect) -> list[Found]:
    """The marks to be shown together: all when they fit, else those that are comfortably in view already, else the first
    ones from the top. Empty when nothing has to move."""
    rows = sorted(found, key=lambda f: f.rect.y)
    if not rows:
        return []
    fits = [f for f in rows if f.rect.y + f.rect.h - rows[0].rect.y <= FITS * view.h] or rows[:1]
    if len(fits) == len(rows):
        return rows
    if any(f.shown and comfortable(f.rect, view) for f in rows) or all(f.shown for f in rows):
        return []
    return fits


def box(found: list[Found]) -> Rect:
    return around([f.rect for f in found])


def stepping_stone(far: float, target: Rect, column: Column, lands: float) -> tuple[Element, float] | None:
    """The text to ask for so that the page scrolls by about `far` and the target stays in view, and the middle of it.
    Only one that is out of view moves anything. None: there is none, as at the end of a page."""
    view, best = column.view, None
    for p in column.passages:
        if p.where not in ("above", "below") or p.tucked or p.place.h > view.h:  # in a fold it would scroll the fold
            continue
        middle = p.place.center[1]
        moves = middle - view.y - lands * view.h
        then = target.y - moves - view.y
        if moves * far <= 0 or then < 0.03 * view.h or then + min(target.h, FITS * view.h) > 0.97 * view.h:
            continue
        if best is None or abs(moves - far) < best[0]:
            best = abs(moves - far), p.element, middle
    return best and best[1:]


def after_fold(element: Element, column: Column) -> Passage | None:
    """What comes after the fold that a text is in. "Show more" is right above it."""
    at = next((i for i, p in enumerate(column.passages) if written_in(p, element)), None)
    return None if at is None else next(
        (p for p in column.passages[at:] if not p.tucked and "folded" not in (p.where, p.cut)), None)


def pushed(column: Column | None) -> Element | None:
    """The first text that is hidden at the top of a fold. A fold hides its end, so this one was scrolled inside, and its "show
    more" went out of sight with that."""
    return next((p.element for p in (column.passages if column else ())
                 if "folded" in (p.where, p.cut) and p.place.y < p.element.rect.y - 3), None)


def end_in_view(after: Rect, view: Rect) -> bool:
    """Whether the end of a fold can be seen, by what comes after it."""
    return view.y + TOP * view.h <= after.y <= view.y + view.h

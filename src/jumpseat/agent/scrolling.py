"""Scrolling a part of the window to a place, and telling where it got. The model only says where to; code moves, reads the
position again and says the truth, as for sliders. Measured in docs/research/scrolling.md; decision 48.

The way to a place: up to MOVES moves, each by `Gate.move` (the desktop picks how), each followed by waiting until the part
stands still. Before every move the agent checks the stop key, the window and its limits (`may`)."""
from __future__ import annotations

import inspect
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..desktop.areas import main_text
from ..desktop.base import DesktopView
from ..types import END, DesktopError, Element, Observation, Position, StaleTarget, Uncertain
from . import feeds
from .words import part_with, screens_of, to_place

MOVES = 3  # one, and two corrections
NEAR = 5.0  # percentage points from the goal that count as there; the ends must be reached
STILL = 0.3  # seconds a part has to stand still after it jumped at once; with less a move came in the middle of an animation
ANIMATED = 0.7  # the same when it moved later: while a page animates, Chrome tells new places only about every 0.5 s
NOTHING = 1.0  # seconds after which a part that didn't begin to move counts as still; an animating page told its first new place after 0.5 s
LONGEST = 3.0  # seconds of waiting after one move; pages that animate took up to 3.7 s for all moves
FIRST_LOOK = 0.05  # seconds before the first reading, to catch an immediate jump
LOOK = 0.1  # seconds between later readings; an AX position read itself can take 50–160 ms
CLOSE = 0.02  # of the length, and at most a tenth of a screen: near enough not to move again


@dataclass
class Went:
    """How a request to go to a place went."""

    goal: float  # 0 the top, 1 the bottom
    before: Position
    after: Position | None  # None: it could not be read afterwards
    ways: list[str] = field(default_factory=list)  # of each move, as `Desktop.move` said
    seconds: float = 0.0
    rounds: int = 0  # to the bottom: moves to the end when the part loaded more there (feeds.py); 0 when it didn't
    grows: bool = False  # it still loaded more when the limit was reached: the end of what has loaded counts then

    @property
    def reached(self) -> bool:
        return self.after is not None and (self.grows or there(self.after, self.goal, NEAR))


def there(now: Position, goal: float, near: float) -> bool:
    """`near`: percentage points that are enough, for a goal that isn't an end."""
    if goal <= 0:
        return now.top
    if goal >= 1:
        return now.bottom
    return not now.doubt and abs(now.share - goal) * 100 <= near


def in_dialog(obs: Observation) -> bool:
    """A dialog is in front, so the main part is that dialog, whatever it is called."""
    dialogs = [a for a in obs.areas if a.name == "dialog"]
    if not dialogs:
        return False
    # A browser popover can be listed as a dialog beside the page. It doesn't make a page element
    # stand for a scrolling box inside a web dialog.
    page = {e.id for e in obs.elements if e.page}
    return not page or any(i in page for a in dialogs for i in a.entries)


def is_main(obs: Observation, part: Element) -> bool:
    """Whether the desktop is to find the main part itself when `part` stands for it. Not with a dialog in front on a web page,
    where the main part is the box around `part`. In a native window the desktop looks in the dialog or sheet itself."""
    return not (part.page and in_dialog(obs))


def anchor(obs: Observation, main: Element | None = None) -> Element | None:
    """What stands for the main part: the main text, or anything in the page when it has none. In a native window the main
    text, or anything in what is in front, such as a dialog: the desktop finds the main part of that."""
    found = main if main is not None else main_text(obs)
    if found is not None and found.page:
        return found
    page = next((e for e in obs.elements if e.page and not e.secure), None)
    if page is not None or found is not None:
        return page or found
    front = obs.areas[0].entries[:1] if obs.areas and obs.areas[0].name in ("dialog", "main content") else ()
    return next((e for e in obs.elements if e.id in front and not e.secure), None)


def where(desktop: DesktopView, obs: Observation, main: Element | None = None) -> Position | None:
    """Of the main part, for the line the model sees."""
    main = main if main is not None else main_text(obs)
    part = anchor(obs, main)
    if part is None:
        return None
    whole = is_main(obs, part)
    # `obs.column` is the one of the main text. In a dialog, or for another element, it says nothing about this part.
    known = {"column": obs.column} if whole and part is main and obs.column is not None and _takes_column(desktop) else {}
    try:
        return desktop.position(part, whole, **known)
    except DesktopError:
        return None


def _takes_column(desktop: DesktopView) -> bool:
    """Not every backend reads a position from the column."""
    return "column" in inspect.signature(desktop.position).parameters


def line(now: Position | None, dialog: bool = False) -> str:
    """What the model is told about where the main part is. Nothing when that isn't known, or when nothing could be found
    further on: that may be all of it or not. `dialog`: the main part is the dialog in front."""
    of = "the dialog" if dialog else "the main part"
    if now is None or now.fits or now.doubt:
        return ""
    if now.top:
        return f"Scrolled to: 0% of {of} (the top), {screens(now, now.below)} left below"
    if now.bottom:
        return f"Scrolled to: 100% of {of} (the bottom), {screens(now, now.above)} above"
    return f"Scrolled to: {percent(now)} of {of}, {screens(now, now.below)} left below"


def screens(now: Position, points: float) -> str:
    return screens_of(now.screens(points))


def percent(now: Position) -> str:
    """Never 0 or 100 when it is not at that end."""
    return "the top" if now.top else "the bottom" if now.bottom else f"{min(99, max(1, round(now.share * 100)))}%"


def distance(desktop: DesktopView, obs: Observation, element: Element | None, count: float | None) -> float | None:
    """Points for a number of screens, by what the part shows. None: the usual amount."""
    if count is None:
        return None
    part = element or anchor(obs)
    try:
        now = desktop.position(part, element is None and is_main(obs, part)) if part is not None else None
    except DesktopError:
        now = None
    height = now.view.h if now else obs.window_rect.h if obs.window_rect else 0
    return count * height if height else None


def go_to(desktop: DesktopView, move: feeds.Move, element: Element, goal: float, main: bool,
          may: Callable[[], bool]) -> Went:
    """Moves the part that `element` is in to `goal`, 0 to 1 of its length. `main`: it stands for the main part. `may`: whether
    another move may be made; it raises Stopped or Paused itself. DesktopError when nothing was sent."""
    began = time.monotonic()
    before = desktop.position(element, main)
    if before is None:
        raise DesktopError("where this part is scrolled to can't be told here. Use scroll instead")
    went, now = Went(goal, before, before), before
    if before.fits:
        if 0 < goal < 1:
            raise DesktopError("nothing further up or down could be found here, so there is nothing to scroll")
        return _probe(desktop, move, element, main, may, went)
    if before.doubt and 0 < goal < 1:
        raise DesktopError("how long this part is can't be told here. Use scroll instead, or go to the top or the bottom")
    for _ in range(MOVES):
        if now.doubt and 0 < goal < 1:
            break  # more of the page may have appeared since the first move
        far = goal * now.room - now.above
        if there(now, goal, 0) or 0 < goal < 1 and abs(far) <= max(END, min(CLOSE * now.room, now.view.h / 10)):
            break
        if not may():
            if went.ways:
                break
            raise StaleTarget("the window changed before it could be scrolled")
        wheel = went.ways[-1:] == ["text"]  # else a text is asked for; after one, the rest is too near for another
        try:
            went.ways.append(move(element, far, main, wheel))
        except DesktopError:
            if not went.ways:
                raise
            break
        moved = _still(desktop, element, main, now, far=far if went.ways[-1] == "wheel" else None)
        if moved is None or _same(moved, now) and went.ways[-1] == "wheel":
            now = moved
            break
        now = moved
    if goal >= 1 and now is not None and element.page:  # a native window's bar says where its end is: no wait for more
        try:
            now, went.rounds, went.grows = feeds.more(desktop, move, element, main, may, before, now, began, _still, went.ways)
        except DesktopError as error:
            if not went.ways:
                raise
            raise Uncertain("I could not check the page after scrolling") from error
    if went.ways and now is not None and not (went.grows or there(now, goal, NEAR)):
        now = _still(desktop, element, main, now)  # once more before saying so: a page that animates tells its place late
    went.after, went.seconds = now, time.monotonic() - began
    return went


def _probe(desktop: DesktopView, move: feeds.Move, element: Element, main: bool, may: Callable[[], bool],
           went: Went) -> Went:
    """Nothing could be found further on, which may be all there is. It is at that end only if the wheel moves nothing."""
    if not may():
        raise StaleTarget("the window changed before it could be scrolled")
    began = time.monotonic()
    went.ways.append(move(element, went.before.view.h * (1 if went.goal else -1), main, True))
    moved = _still(desktop, element, main, went.before)
    went.after = moved if moved is not None and _same(moved, went.before) else None
    went.seconds = time.monotonic() - began
    return went


def named(element: Element | None, dialog: bool = False) -> str:
    """The part, in words: the one `element` is in, or the main part. With a dialog in front, everything is in it."""
    if dialog:
        return " of the dialog"
    return f" of {part_with(element)}" if element is not None else " of the main part"


def told(went: Went, element: Element | None, dialog: bool = False) -> tuple[str, str]:
    """What was done, in words, and what is unclear about it."""
    of = named(element, dialog)
    goal = to_place(went.goal * 100)
    if went.reached and unmoved(went):
        return f"It was at {goal}{of} already", ""
    if went.after is None:
        return f"Scrolled toward {goal}{of}, but could not check where it is now", "where it is can't be read now"
    if went.after.doubt and not went.reached:
        if unmoved(went):
            return (f"Tried to scroll to {goal}{of}, but nothing moved, and it can't be told whether it is at {goal}",
                    f"nothing moved, and it can't be told whether it is at {goal}")
        return f"Scrolled toward {goal}{of}, but could not check where it is now", "where it is can't be read now"
    if went.grows:
        return (f"Scrolled to the bottom{of} {times(went.rounds)}, and each time more loaded. It keeps loading more as it is "
                "scrolled, so it has no end to get to"), ""
    if went.reached and went.rounds:
        return f"Scrolled to the bottom{of}. It loaded more on the way, then no more came: this is the end of what has loaded", ""
    if went.reached:
        return f"Scrolled to {goal}{of}", ""
    at = percent(went.after) + (" of what has loaded" if went.rounds else "")
    return f"Tried to scroll to {goal}{of}, but it is at {at}", f"it is at {at}, not {goal}"


def times(count: int) -> str:
    return "once" if count == 1 else f"{count} times"


def _still(desktop: DesktopView, element: Element, main: bool, before: Position, until: float = math.inf,
           far: float | None = None) -> Position | None:
    """The position once the part has begun to move and then stands still, or when nothing seems to come. `far`: points the
    wheel was turned by. Once it has gone about that far, no long wait is needed. Short of that it may still be on its way,
    and moving again then would go too far."""
    at = time.monotonic()
    deadline, quiet = min(at + LONGEST, until), at + NOTHING
    last, first = before, True
    while at < deadline:
        desktop.stop.wait(min(FIRST_LOOK if first else LOOK, deadline - at, quiet - at))
        try:
            now = desktop.position(element, main)
        except DesktopError as error:
            raise Uncertain("I could not check the position after scrolling") from error
        if now is None:
            return None
        at = time.monotonic()
        if not _same(now, last):
            last = now
            ready = _arrived(before, now, far, not element.page) if far is not None else first
            # A page can snap back immediately while Chrome still reports the top for half a second.
            if element.page and now.top:
                ready = False
            quiet = at + (STILL if ready else ANIMATED)
        elif at >= quiet:
            break
        first = False
    return last


def _arrived(before: Position, now: Position, far: float, native: bool) -> bool:
    """Whether a move by `far` points is about done, or at the end it was going to."""
    return (now.bottom if far > 0 else now.top) or abs(shifted(before, now, native) - far) <= max(ROUGH, ABOUT * abs(far))


def unmoved(went: Went) -> bool:
    return went.after is not None and _same(went.after, went.before)


def _same(a: Position, b: Position) -> bool:
    return abs(a.above - b.above) < 1 and abs(a.below - b.below) < 1


SMALL = 0.5  # screens at most that go by the wheel alone: a page doesn't move for a text already in view
USUAL = 0.7  # screens when the model gives no number, as before: some overlap, so that nothing is skipped
ABOUT = 0.15  # of the distance asked for, and at least ROUGH points: what still counts as about as far
ROUGH = 10.0


@dataclass
class Moved(Went):
    """How a request to scroll by a distance went. `goal` is where that would end, as for a place."""

    far: float = 0.0  # points asked for, down when positive
    count: float | None = None  # screens the model asked for; None: the usual amount
    native: bool = False  # in a native window, where what is above is measured from where the content begins

    @property
    def moved(self) -> float:
        return shifted(self.before, self.after, self.native) if self.after is not None else 0.0

    @property
    def end(self) -> bool:
        """At the end it was going to."""
        return self.after is not None and (self.after.bottom if self.far > 0 else self.after.top)

    @property
    def about(self) -> bool:
        return abs(self.moved - self.far) <= max(ROUGH, ABOUT * abs(self.far))

    @property
    def reached(self) -> bool:
        """Moved about as asked, or as far as the end before that."""
        return self.after is not None and (self.about or self.end and self.moved * self.far > 0 and abs(self.moved) >= 1)


def go_by(desktop: DesktopView, move: feeds.Move, element: Element, count: float | None, down: bool, main: bool,
          may: Callable[[], bool]) -> Moved | None:
    """Moves the part that `element` is in by `count` heights of what it shows. Small distances by the wheel, which is exact,
    bigger ones as to a place. None, with nothing sent, when where it is can't be read, or nothing could be found further on:
    then the agent scrolls as it did before. DesktopError when nothing was sent."""
    began = time.monotonic()
    try:
        before = desktop.position(element, main)
    except DesktopError:
        return None
    if before is None or before.fits:
        return None
    far = (count or USUAL) * before.view.h * (1 if down else -1)
    went = Moved(min(max((before.above + far) / before.room, 0.0), 1.0), before, before, far=far, count=count,
                 native=not element.page)
    now = before
    for _ in range(MOVES):
        rest, probe = far - shifted(before, now, went.native), False
        rest = min(rest, now.below) if down else max(rest, -now.above)
        if abs(rest) <= max(END, min(ABOUT * abs(far), now.view.h / 10)):
            if went.ways or not (now.bottom if down else now.top):
                break
            rest, probe = far, True  # at the end already: one turn of the wheel, as more may come
        if not may():
            if went.ways:
                break
            raise StaleTarget("the window changed before it could be scrolled")
        wheel = probe or abs(rest) <= SMALL * now.view.h or went.ways[-1:] == ["text"]
        try:
            went.ways.append(move(element, rest, main, wheel))
        except DesktopError:
            if not went.ways:
                raise
            break
        moved = _still(desktop, element, main, now, far=rest if went.ways[-1] == "wheel" else None)
        if moved is None or _same(moved, now) and went.ways[-1] == "wheel":
            now = moved
            break
        now = moved
    went.after, went.seconds = now, time.monotonic() - began
    return went


def shifted(before: Position, now: Position, native: bool = False) -> float:
    """How far a part moved, down when positive. What is above and below tells it, but on a page empty space before the first
    text or after the last one isn't counted, so near an end one of the two falls short: the larger one is right. When the
    length changed, what is above tells it: always in a native window, whose text is laid out as it comes into view, and on a
    page that loaded more on the way down."""
    by_above, by_below = now.above - before.above, before.below - now.below
    if native or by_above > 0 and feeds.longer(now, before.room):
        return by_above
    return by_above if abs(by_above) >= abs(by_below) else by_below


def told_by(went: Moved, element: Element | None, dialog: bool = False) -> tuple[str, str]:
    """What was done, in words, and what is unclear about it."""
    of = named(element, dialog).replace(" of ", " in ", 1)
    way = "down" if went.far > 0 else "up"
    asked = way if went.count is None else f"{way} {screens_of(went.count)}"
    end = "the bottom" if went.far > 0 else "the top"
    if went.after is None:
        return f"Scrolled {asked}{of}, but could not check where it is now", "where it is can't be read now"
    moved = abs(went.moved)
    if went.about:
        return f"Scrolled {asked}{of}" + (f", to {end}" if went.end else ""), ""
    if went.reached:
        return f"Scrolled {way} {screens_of(went.before.screens(moved))}{of}, to {end}: that is as far as it goes", ""
    if moved < 1 and went.end:
        return f"Tried to scroll {asked}{of}, but it is at {end} already", f"it is at {end} already"
    if moved < 1:
        return f"Tried to scroll {asked}{of}, but it did not move", "it did not move"
    got = screens_of(went.before.screens(moved))
    if went.moved * went.far < 0:
        return f"Tried to scroll {asked}{of}, but it moved {got} the other way", "it moved the other way"
    return f"Tried to scroll {asked}{of}, but it moved {got}", f"it moved {got}, not {screens_of(abs(went.far) / went.before.view.h)}"

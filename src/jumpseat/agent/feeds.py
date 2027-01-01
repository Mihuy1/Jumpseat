"""Going to the bottom of a page that loads more when its end is reached, such as a feed. After the part has got to its end,
it waits a moment for more; if more came, it goes to the end again. Within a limit, as some never end. Decision 48.

A feed that takes longer than the wait to load more can't be told from a page that has ended, so its end is the end of what
has loaded. What waiting costs on a page that doesn't grow is measured in `evals/real/scrolling.py --feeds`."""
from __future__ import annotations

import time
from collections.abc import Callable

from ..desktop.base import DesktopView
from ..types import Element, Position

ROUNDS = 5  # moves at most to the end, those before the first wait too
LIMIT = 10.0  # seconds at most from the first move, all moves and waits together
WAIT = 1.0  # seconds after getting to the end for more to come; made-up feeds took 0.3 and 0.9 s, dev.to less than 0.5 s
LONGER = 2.0  # the same once it has loaded more: it is a feed then. Bluesky took 1.1 s
STILL = 0.3  # of WAIT already gone once a part counts as still (scrolling.STILL)
LOOK = 0.1  # seconds between readings while waiting
MORE = 0.25  # of a screen that the length has to grow by to count as more: a long page read at its top and at its bottom
# differed by 68 points, as other texts are furthest out there. A feed adds a post or more at a time.

Move = Callable[[Element, float, bool, bool], str]  # `Gate.move`
Settle = Callable[[DesktopView, Element, bool, Position, float], Position | None]


def more(desktop: DesktopView, move: Move, element: Element, main: bool, may: Callable[[], bool], before: Position,
         now: Position, began: float, settle: Settle, ways: list[str]) -> tuple[Position | None, int, bool]:
    """From the end of the part, or where more has come below it: waits for more and goes to the end again while it grows.
    `before`: where the part was before the first move; `ways`: the moves so far, to which those made here are added.
    Returns the position afterwards (None: it can't be read now), the moves to the end in all when more loaded (0 when
    nothing did), and whether it still grew when the limit was reached. `may` and the waits raise Stopped or Paused for Esc
    and the user taking over."""
    deadline, loads, room = began + LIMIT, 0, before.room

    def ended(now: Position | None, grows: bool = False) -> tuple[Position | None, int, bool]:
        return now, max(1, len(ways)) if loads else 0, grows

    while True:
        grew = longer(now, room)
        if grew:
            loads, room = loads + 1, now.room
        if now.bottom:
            until = time.monotonic() + (LONGER if loads else WAIT) - STILL
            grown = _wait(desktop, element, main, now, room, min(until, deadline))
            if grown is None or grown.bottom:  # nothing more came: its end, or the end of what has loaded; or time is up
                return ended(grown, grown is not None and loads > 0 and until > deadline)
            now = grown
            continue
        if not grew:
            return ended(now)  # it didn't get to the end, and nothing more came: not a feed
        if len(ways) >= ROUNDS or time.monotonic() >= deadline:
            return ended(now, True)
        if not may():
            return ended(now)
        ways.append(move(element, now.below + now.view.h, main, False))
        moved = settle(desktop, element, main, now, deadline)
        if moved is None:
            return ended(None)
        now = moved


def _wait(desktop: DesktopView, element: Element, main: bool, now: Position, room: float, until: float) -> Position | None:
    """The position once the part has grown beyond `room`, or the last one at `until`."""
    while time.monotonic() < until:
        desktop.stop.wait(min(LOOK, max(0.0, until - time.monotonic())))
        now = desktop.position(element, main)
        if now is None or longer(now, room):
            return now
    return now


def longer(now: Position, room: float) -> bool:
    return now.room > room + MORE * now.view.h

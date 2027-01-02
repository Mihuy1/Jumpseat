"""What the agent needs from an operating system. One implementation per platform."""
from __future__ import annotations

import logging
import time
from threading import Thread
from typing import Protocol

from ..types import (
    Address,
    AppRef,
    Capture,
    Column,
    Element,
    Look,
    Observation,
    Position,
    Rect,
    StopToken,
    Written,
)

PAGE_PATIENCE = 5.0  # seconds a page gets to tell its address; GitHub took 1.5
log = logging.getLogger(__name__)


class DesktopView(Protocol):
    """What can be read. The agent gets only this part, except in its gate."""

    stop: StopToken

    def observe(self, *, loading: bool = True) -> Observation:
        """The front window's elements, visible ones only, in reading order, ids from 1.
        Must return within about a second even if the app hangs (set `truncated`).

        What is left out has to be reported: rows out of view and the number of selected rows in
        `lists`, a list cut to a sensible length in `shortened`. Rows in view, editable fields and
        whatever is selected or focused are never left out to keep the list short. `tabs` is None unless
        every tab that can be seen is in it.

        `loading`: False leaves out asking the browser itself whether it is loading, for a look that only checks a target.
        `browser_loading` is None then: not known, and never to be taken for loaded. Optional: a backend without such a
        question may lack the parameter."""

    def window_key(self) -> str:
        """Identity of the front window right now. Cheap: called before every action."""

    def front_window(self) -> tuple[str, str] | None:
        """`window_key` and `window` as `observe` would give them now, without reading what is in the window. Takes a few
        milliseconds. None when either can't be told for sure, or while the OS says a password is being typed. Optional:
        without it, nothing that was read before a Request is used for it."""

    def look_at_window(self) -> tuple[str, Rect | None, str | None] | None:
        """The front window's key, place, and title without its digits, as counts of unread mails change by
        themselves. None when it can't be read. Cheap, and safe to call from another thread, like the next one."""

    def look_at(self, element: Element) -> Look | None:
        """Where an observed thing is now and what it says; None when it doesn't answer. StaleTarget when it is
        gone. Never what is in a password field."""

    def written(self, element: Element, words: str = "", last: bool = False) -> Written | None:
        """Where the words of an element are written, or only these ones in it: its own rect is often a whole column.
        `last`: of several places in it, the last. None when that can't be told exactly, never something larger."""

    def column(self, element: Element, seconds: float = 0.25) -> Column | None:
        """The column of the page that an element is in, with the text around it, the nearest first when time runs out.
        Nothing from beside it, and nothing from fields. None outside web pages."""

    def covered(self, element: Element, x: float, y: float) -> bool:
        """Whether something fixed over the page, such as a bar, hides the element at this point."""

    def capture(self, alone: bool = False) -> Capture:
        """The front window (whole display if there is none), native pixels, without our overlay.
        `alone`: also without windows of other apps that cover it or show beside it. DesktopError
        when that can't be done. Nothing in it may show the name of a tab that `Observation.tabs` of the
        same moment lacks, such as a preview card or a tooltip."""

    def element_at(self, x: float, y: float) -> Element | None:
        """What a click at this point would hit. Used to vet clicks chosen by sight."""

    def same(self, element: Element, other: Element) -> bool:
        """Whether two elements from different observations are the very same thing to the app, such as a tab that
        has moved. False when that can't be told."""

    def control_state(self, element: Element) -> bool | None:
        """Read a toggle or tab by its handle while its name and location still agree. None if uncertain."""

    def position(self, element: Element, main: bool = True, column: Column | None = None) -> Position | None:
        """How far the part that `element` is in is scrolled, read from that part itself. `main`: the element stands for the
        main part, so a small box around it, such as a box of code, doesn't count: then it is the whole page. None when it
        can't be told; never a guess. A native window: the scroll area around `element`, by its scroll bar, in a dialog the
        dialog's main one when `element` is in none; for the main part the largest of the window or of the dialog in front,
        and when two are about as large the one around `element`, else None. Cheap enough to be read before every question to the model, and quick to give up on an app that is slow.
        `column`: what `column` gave for this element in the same look at the window, so that it isn't read twice; only with
        `main`. Optional: a backend that has no use for it may lack the parameter."""

    def resolve_app(self, name: str) -> AppRef:
        """The running or installed app with exactly this name, running ones first. DesktopError when
        there is none; never a similar one. "default browser" is the user's own. Opens nothing.
        The approvals judge the result, not the name that was asked for."""

    def running(self, app: AppRef) -> int:
        """How many instances of an app from `resolve_app` run now. Cheap: asked again and again while one closes."""

    def menu_items(self) -> list[tuple[str, ...]]:
        """Paths of enabled menu bar items, e.g. ("File", "New Window"). [] if none."""

    def permissions(self) -> dict[str, bool]:
        """e.g. {"accessibility": True, "screen": True, "microphone": False}"""


class Desktop(DesktopView, Protocol):
    """With the input methods. A new method goes here unless it only reads. Rules for every implementation:

    - Input methods call `stop.check()` before each event they post, and release any key or mouse
      button they hold if interrupted.
    - Input methods re-check their target right before acting: same window in front, element still
      there, enabled, roughly where it was. If not, raise StaleTarget having sent nothing.
    - `stop.check()` raises Stopped or Paused. Let both through; never turn them into another error.
    - Raise DesktopError when nothing was sent, Uncertain when something may have been.
    - Never type while a password field has focus or secure input is on: raise DesktopError.
    """

    def reveal(self, element: Element) -> None:
        """Scrolls until an element is in view, without the mouse. Where it ends up is up to the app. DesktopError when
        the app can't do that."""

    def click(self, element: Element, count: int = 1) -> None:
        """Prefer the OS's own press action; fall back to a mouse click at the centre."""

    def click_at(self, x: float, y: float, count: int = 1, window_key: str = "", *,
                 target: Element | None = None) -> None:
        """Mouse click. With `window_key`, StaleTarget unless that window is in front. Recheck a supplied target after hover."""

    def set_text(self, element: Element, text: str) -> None:
        """Focus the field and replace its content."""

    def caret_to_end(self, element: Element) -> None:
        """In a field that has the keyboard: what is typed next goes after what is there. A click lands in the middle of it."""

    def type_text(self, text: str) -> None:
        """Type into whatever has focus."""

    def type_keys(self, text: str) -> None:
        """One real key press per character, for a window that takes letters without a field, such as a
        game. DesktopError when a field has the keyboard, checked again before every key."""

    def set_slider(self, element: Element, to: float, share: bool = False) -> float | None:
        """Moves a slider and returns the value it has then, which may be another one; None when it can't
        be read. `share`: `to` is a part of the track, 0 to 1, for a slider that doesn't tell its range."""

    def key(self, combo: str) -> None:
        """e.g. "cmd+n", "return", "escape". `cmd` maps to ctrl on Windows."""

    def scroll(self, direction: str, element: Element | None = None, by: float | None = None) -> None:
        """In the column of `element`: most of what it shows, or `by` points. Up and down in a native window by its scroll
        bar where it has one, so that the pointer stays; else with the wheel. Without `element` in a native window, the
        main part, as for `position`."""

    def move(self, element: Element, far: float, main: bool = True, wheel: bool = False) -> str:
        """Moves the same part once by about `far` points, down when positive; as far as an end or past it means to that end.
        Without the mouse where it can: a native window's scroll bar is set; a page is asked to show the text nearest to
        where the view should be, never one in a fold. `wheel`: by exactly that distance. A page takes the mouse wheel for
        that, as it shows nothing new for a text already in view; a native window its bar, which is exact, and the wheel only
        at that end already. Returns how it moved: "bar", "text" or "wheel". Where it lands is up to the app, and it may take
        a moment: read the position again until it stands still. Checks the window as other input does. DesktopError when
        nothing was sent."""

    def open(self, target: AppRef | str, browser: AppRef | None = None) -> None:
        """An app from `resolve_app`, or an http(s) URL. Nothing else: no files, no other schemes.
        `browser`: where the URL opens; None is the default one."""

    def quit(self, app: AppRef) -> None:
        """Asks an app from `resolve_app` to quit, also one in the background, without bringing it to the front or
        pressing keys. Never by force: the app itself asks about unsaved work, and may stay open. DesktopError when
        not exactly one instance runs or it can't be asked."""

    def menu(self, path: tuple[str, ...]) -> None: ...

    def close(self) -> None:
        """Undo anything changed in other apps or started for this session. Safe to call twice."""


def ask_after_request(desktop: Desktop) -> Thread | None:
    """Run the optional desktop permission hook without changing the Request's outcome."""
    try:
        if ended := getattr(desktop, "request_ended", None):
            return ended()
    except Exception:
        log.exception("Could not ask for permission after the Request")
    return None


def observe_page(desktop: DesktopView, seen: Observation | None = None) -> Observation:
    """`observe`, but a page that doesn't tell its address may still be loading, so it gets a moment."""
    seen = seen or desktop.observe()
    end = time.monotonic() + PAGE_PATIENCE
    while seen.address is Address.UNREADABLE and time.monotonic() < end:
        desktop.stop.wait(0.2)
        seen = desktop.observe()
    return seen

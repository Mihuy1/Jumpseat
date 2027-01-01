"""The last check before input. Every method checks that its input is still allowed, then sends it or raises Refused.
Nothing here reads the screen, looks for a target or asks the user: that is done by then."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from ..desktop.base import Desktop, DesktopView
from ..types import Action, AppRef, DesktopError, Element, Kind, Observation
from .words import dialogs


class Refused(DesktopError):
    """This input is not allowed, so it was not sent. Without the reason for a block: the model may read this."""


@dataclass(frozen=True)
class Judged:
    """What an input is judged by. One Action may send several, and not each lands on what it is judged by."""

    action: Action
    obs: Observation  # the latest reading the Action has
    element: Element | None = None
    goal: AppRef | str = ""  # where an open action goes, or the app that is closed
    browser: AppRef | None = None  # where a website opens; None is the default one
    approved: str = ""  # the question the user said yes to


_READS = {*vars(DesktopView), *DesktopView.__annotations__}


class _ReadOnly:
    def __init__(self, desktop: Desktop) -> None:
        self._desktop = desktop

    def __getattr__(self, name: str) -> Any:
        if name not in _READS:
            raise AttributeError(f"{name} can't be used outside the gate")
        return getattr(self._desktop, name)


def read_only(desktop: Desktop) -> DesktopView:
    """The desktop for the rest of the agent: input methods are missing from it."""
    return cast(DesktopView, _ReadOnly(desktop))


class Gate:
    def __init__(self, desktop: Desktop, *, dry_run: bool, blocked: Callable[[Judged], str],
                 question: Callable[[Action, Observation, Element | None], str]) -> None:
        """`blocked` and `question` are called before every input, as the Approval mode may change while a Request runs."""
        self._desktop, self._dry_run = desktop, dry_run
        self._blocked, self._question = blocked, question

    def click(self, judged: Judged, element: Element) -> None:
        self._check(judged)
        self._desktop.click(element)

    def click_at(self, judged: Judged, point: tuple[float, float]) -> None:
        self._check(judged)
        self._desktop.click_at(*point, window_key=judged.obs.window_key)

    def double_click(self, judged: Judged, element: Element, point: tuple[float, float] | None = None) -> None:
        self._check(judged)
        if point is None:
            self._desktop.click(element, count=2)
        else:
            self._desktop.click_at(*point, count=2, window_key=judged.obs.window_key, target=element)

    def open(self, judged: Judged, target: AppRef | str, browser: AppRef | None = None) -> None:
        self._check(judged)
        self._desktop.open(target, browser)

    def quit(self, judged: Judged, app: AppRef) -> None:
        self._check(judged)
        self._desktop.quit(app)

    def key(self, judged: Judged, combo: str) -> None:
        self._check(judged)
        self._desktop.key(combo)

    def type_keys(self, judged: Judged, text: str) -> None:
        self._check(judged)
        self._desktop.type_keys(text)

    def type_text(self, judged: Judged, text: str) -> None:
        self._check(judged)
        self._desktop.type_text(text)

    def set_text(self, judged: Judged, element: Element, text: str) -> None:
        self._check(judged)
        self._desktop.set_text(element, text)

    def caret_to_end(self, judged: Judged, element: Element) -> None:
        self._check(judged)
        self._desktop.caret_to_end(element)

    def set_slider(self, judged: Judged, element: Element, to: float, share: bool) -> float | None:
        self._check(judged)
        return self._desktop.set_slider(element, to, share)

    def scroll(self, judged: Judged, direction: str, element: Element | None, by: float | None) -> None:
        """Scrolling, here and in the next two, never needs a question."""
        self._check_blocked(judged)
        self._desktop.scroll(direction, element, by=by)

    def reveal(self, judged: Judged, element: Element) -> None:
        self._check_blocked(judged)
        self._desktop.reveal(element)

    def move(self, judged: Judged, element: Element, far: float, main: bool, wheel: bool) -> str:
        self._check_blocked(judged)
        return self._desktop.move(element, far, main, wheel)

    def return_after_typing(self, typed: Judged, now: Observation, fields: list[Element]) -> None:
        """The yes to typing covers Return in that field only. `now`: the screen after typing. `fields`: what on it may be
        the field that was typed into."""
        self._check(typed)
        enter = Judged(Action(Kind.KEY, text="return"), now)
        self._check_blocked(enter)
        # Some dropdowns take text but aren't reported as editable.
        in_field = any(e.focused and (e.editable or typed.element and e.role == typed.element.role) for e in fields)
        if not in_field:
            if _new_dialog(typed.obs, now, fields):
                raise Refused("a dialog opened and the field no longer has the keyboard")
            self._check_approved(enter)
        self._desktop.key("return")

    def _check(self, judged: Judged) -> None:
        self._check_blocked(judged)
        self._check_approved(judged)

    def _check_blocked(self, judged: Judged) -> None:
        self._desktop.stop.check()
        if self._dry_run:
            raise Refused("this is a dry run")
        if self._blocked(judged):
            raise Refused("it is off limits now")

    def _check_approved(self, judged: Judged) -> None:
        if self._question(judged.action, judged.obs, judged.element) not in ("", judged.approved):
            raise Refused("the user has to be asked about it first")


def _new_dialog(before: Observation, now: Observation, fields: list[Element]) -> bool:
    """The text of a dialog changes with what is found in it. It is the same one while the field is still in it."""
    inside = dialogs(now)
    stayed = now.dialog == before.dialog or any(e.id in ids for e in fields for ids in inside)
    return (len(inside) > len(dialogs(before)) or bool(now.dialog) and not stayed
            or now.asks_permission and not before.asks_permission)

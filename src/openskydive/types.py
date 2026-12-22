"""Shared vocabulary between the agent, the desktop backends and the UI.

Coordinates are always global screen *points* with the origin at the top left of the primary
display. Backends convert to and from pixels; nothing outside a backend sees pixels except
through `Capture.to_screen`.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, NamedTuple

from PIL import Image


class Stopped(Exception):
    """The user stopped or took over. Raised from inside input primitives."""


class DesktopError(Exception):
    """An action failed and nothing was sent to the app. Safe to try another way."""


class StaleTarget(DesktopError):
    """The element is gone, moved, disabled, or its window is no longer in front."""


class Uncertain(Exception):
    """Input may have reached the app but the outcome is unknown. Observe again, never blindly retry."""


class StopToken:
    """Set from any thread. Backends call `check()` before every single input event."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason = ""

    def stop(self, reason: str = "stopped") -> None:
        if not self._event.is_set():
            self.reason = reason
            self._event.set()

    @property
    def stopped(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise Stopped(self.reason)

    def wait(self, seconds: float) -> None:
        """Sleep that ends early, raising Stopped, when the token is set."""
        if self._event.wait(seconds):
            raise Stopped(self.reason)


class Rect(NamedTuple):
    x: float
    y: float
    w: float
    h: float

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x <= self.x + self.w and self.y <= y <= self.y + self.h


@dataclass(slots=True)
class Element:
    """One actionable or informative thing on screen. `id` is valid for one Observation only."""

    id: int
    role: str  # button, textfield, textarea, checkbox, radio, link, row, tab, menuitem, combobox, slider, text
    name: str
    rect: Rect
    value: str | None = None
    enabled: bool = True
    focused: bool = False
    selected: bool = False
    checked: bool | None = None  # None: not a toggle
    editable: bool = False  # text can be put into it
    secure: bool = False  # password field: never read, never typed into
    context: str = ""  # nearest named container (row, dialog, toolbar), for ranking and safety
    native_id: str = ""  # AXIdentifier / AutomationId when the app provides one
    list: str = ""  # rows: opaque id of the list they are in, a key of `Observation.lists`
    handle: Any = field(default=None, repr=False, compare=False)  # opaque, backend only

    @property
    def key(self) -> str:
        """Identity across observations, where ids are not stable. Not guaranteed unique."""
        return f"{self.role}|{self.name}|{self.context}"


@dataclass(frozen=True, slots=True)
class ListInfo:
    """What the app says about a whole list, including the part that is out of view. Reported only
    when every row in view was read."""

    selected: int | None = None  # selected rows, seen or not; None: the app doesn't say
    unseen: int | None = None  # rows that are not among the elements; None: unknown
    focused: bool = False  # it has the keyboard, so menu commands and shortcuts act on it


@dataclass(slots=True)
class Observation:
    app: str
    app_id: str  # bundle id on macOS, executable name on Windows
    window: str
    elements: list[Element]
    window_key: str = ""  # opaque process + window identity, equal only for the same window
    window_rect: Rect | None = None
    dialog: str = ""  # title or text of a modal dialog/sheet, "" when none
    secure_input: bool = False  # the OS says a password is being typed somewhere
    truncated: bool = False  # part of the window could not be read: time or node limit, hung app
    shortened: bool = False  # all was read, but some texts and controls were left out of `elements`
    lists: dict[str, ListInfo] = field(default_factory=dict)
    url: str = ""  # browsers, when known

    def by_id(self, id: int) -> Element | None:
        return next((e for e in self.elements if e.id == id), None)

    @property
    def focused(self) -> Element | None:
        return next((e for e in self.elements if e.focused), None)


@dataclass(slots=True)
class Capture:
    image: Image.Image  # RGB, native pixels
    origin: tuple[float, float]  # screen point of the image's top left
    scale: float  # image pixels per screen point

    def from_model(self, nx: float, ny: float) -> tuple[float, float]:
        """A model answer in 0-1000 of the full image, whatever size it was resized to."""
        return self.to_screen(nx / 1000 * self.image.width, ny / 1000 * self.image.height)

    def to_screen(self, px: float, py: float) -> tuple[float, float]:
        return self.origin[0] + px / self.scale, self.origin[1] + py / self.scale


@dataclass(frozen=True, slots=True)
class AppRef:
    """One exact installed app, so that what was vetted is what gets opened."""

    name: str
    app_id: str


class Kind(StrEnum):
    CLICK = "click"
    TYPE = "type"
    KEY = "key"
    MENU = "menu"
    OPEN = "open"
    SCROLL = "scroll"
    LOOK = "look"  # find by sight, then click
    DONE = "done"
    ASK = "ask"


@dataclass(slots=True)
class Action:
    kind: Kind
    id: int | None = None
    text: str = ""  # type: the text. open/look: the target. key: the combo. done/ask: the message
    path: tuple[str, ...] = ()  # menu
    direction: str = "down"  # scroll
    count: int = 1  # click
    submit: bool = False  # type: press Return afterwards
    point: tuple[float, float] | None = None  # filled in by grounding
    within: str = ""  # the list whose selected row a command is meant for, once that is proven


@dataclass(slots=True)
class Event:
    """Progress for the UI and the log. kind: status, heard, plan, action, result, confirm, ask,
    highlight, done, failed, stopped."""

    kind: str
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Outcome:
    """How a task ended. status: done (checked by code), unverified (probably done, could not be
    checked), failed, refused, stopped, needs_user."""

    status: str
    message: str
    steps: int = 0
    seconds: float = 0.0

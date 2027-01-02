"""Shared vocabulary between the agent, the desktop backends and the UI.

Coordinates are always global screen *points* with the origin at the top left of the primary
display. Backends convert to and from pixels; nothing outside a backend sees pixels except
through `Capture.to_screen`.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, NamedTuple

from PIL import Image, ImageDraw


class Stopped(Exception):
    """The user stopped or took over. Raised from inside input primitives."""


class DesktopError(Exception):
    """An action failed and nothing was sent to the app. Safe to try another way."""


class SeveralApps(DesktopError):
    """Several installed apps fit a name, so which one is meant can't be told."""


class StaleTarget(DesktopError):
    """The element is gone, moved, disabled, or its window is no longer in front."""


class InvalidKeyCombo(DesktopError):
    """A key combination could not be parsed, so no keys were sent."""


class Uncertain(Exception):
    """Input may have reached the app but the outcome is unknown. Observe again, never blindly retry."""


class Paused(Stopped):
    """The user is using the mouse or keyboard. Raised like Stopped, so input ends the same safe way,
    but the request goes on once they are done."""


class Discarded(Exception):
    """What was read ahead of the Request may no longer hold. `why`: a fixed code for the trace."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


QUIET = 2.0  # seconds without input from the user before a paused request goes on


class StopToken:
    """Set from any thread. Backends call `check()` before every single input event."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._quiet_at: float | None = None  # paused until then, and until the agent noticed
        self.reason = ""

    def stop(self, reason: str = "stopped") -> None:
        if not self._event.is_set():
            self.reason = reason
            self._event.set()

    def pause(self, seconds: float = QUIET) -> bool:
        """The user touched something. Returns whether this is what started the pause."""
        with self._lock:
            started = self._quiet_at is None
            self._quiet_at = time.monotonic() + seconds
            return started

    def cut_pause_short(self) -> None:
        """What looked like the user taking over was meant for us."""
        with self._lock:
            if self._quiet_at is not None:
                self._quiet_at = 0.0

    @property
    def stopped(self) -> bool:
        return self._event.is_set()

    @property
    def paused(self) -> bool:
        return self._quiet_at is not None

    def check(self) -> None:
        if self._event.is_set():
            raise Stopped(self.reason)
        if self.paused:
            raise Paused("paused")

    def wait(self, seconds: float) -> None:
        """Sleep that ends early, raising Stopped or Paused, when the token is set."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.check()
            self._event.wait(min(left, 0.05))
        self.check()

    def wait_for_quiet(self) -> None:
        """Only the agent calls this, and looks at the screen afresh afterwards: it ends the pause."""
        while not self._event.wait(0.02):
            with self._lock:
                if self._quiet_at is None or time.monotonic() >= self._quiet_at:
                    self._quiet_at = None
                    return
        raise Stopped(self.reason)


def number(value: float) -> str:
    """As a person writes it: 75, 0.3, 1432000."""
    value = round(value, 3)
    return str(int(value)) if value == int(value) else str(value)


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
    editable: bool = False
    search: bool = False  # the page or the app marks it as a place to search
    secure: bool = False  # password field: never read, never typed into
    page: bool = False  # in a web page, not in the app's own window around it
    low: float | None = None  # sliders: the ends of the range, both or neither
    high: float | None = None
    said: str = ""  # sliders: the value as the app words it, such as "1:20 of 23:52"
    context: str = ""  # nearest named container (row, dialog, toolbar), to tell controls apart and for safety
    native_id: str = ""  # AXIdentifier / AutomationId when the app provides one
    list: str = ""  # rows: opaque id of the list they are in, a key of `Observation.lists`
    handle: Any = field(default=None, repr=False, compare=False)  # opaque, backend only
    full: str = field(default="", repr=False)  # long texts of a page: all of it, where `name` is cut short
    closes: int = 0  # a tab's close button: the id of that tab, whose name is in `context`
    unshown: bool = False  # such a button that the browser doesn't show now: the tab has to be selected first
    href: str = ""  # destination reported by the backend, if known
    expanded: bool | None = None  # whether a dropdown is open, if the app says
    open_state: bool | None = None  # whether what a control folds away is open; None: not known, or it folds nothing
    popup: str = ""  # an explicitly associated web popup, shared by a dropdown and its options
    option_count: int | None = None  # options in that popup, including those outside the visible list
    cut: bool = False  # it would be pressed, but its middle is out of view, where some native apps ignore that

    @property
    def key(self) -> str:
        """Identity across observations, where ids are not stable. Not guaranteed unique."""
        return f"{self.role}|{self.name}|{self.context}"

    @property
    def nameless(self) -> bool:
        """A button or link, such as an arrow, that doesn't say what it does. Only a guess can tell."""
        return self.role in ("button", "link") and not self.name


@dataclass(frozen=True, slots=True)
class ListInfo:
    """What the app says about a whole list, including the part that is out of view. Reported only
    when every row in view was read."""

    selected: int | None = None  # selected rows, seen or not; None: the app doesn't say
    unseen: int | None = None  # rows that are not among the elements; None: unknown
    focused: bool = False  # it has the keyboard, so menu commands and shortcuts act on it


@dataclass(frozen=True, slots=True)
class Area:
    """A part of the window, such as "toolbar", "sidebar", "main content" or "dialog"."""

    name: str
    entries: tuple[int, ...]  # ids of elements, in reading order


PICTURE = "image"  # role of a named picture Element (also accepted on synthetic Line.kind in tests)


@dataclass(frozen=True, slots=True)
class Line:
    """A line of the Screen list, with what is indented under it. It writes an element, names a container or describes a
    picture."""

    element: int | None = None  # id of the element; None: a container or a picture
    kind: str = ""  # of a container, such as "navigation" or "dialog", or PICTURE
    # Of a container, as the app or website names it; of a picture, its description; of a control without a name, the text
    # that shares a container with it and no other control.
    name: str = ""
    page: bool = False  # named by what is in a web page, and not a title
    lines: tuple[Line, ...] = ()


@dataclass(slots=True)
class Passage:
    """A piece of text in a column of a page, in view or not."""

    text: str
    element: Element  # to look at it again; its `rect` is what can be seen of it, which may be nothing
    place: Rect  # where it is written, also when that is out of view
    where: str = ""  # "": in view, "above", "below" or "folded"
    cut: str = ""  # in view, but not all of it: "edge" or "folded"
    heading: bool = False
    block: int = 0  # pieces with the same number are one paragraph
    tucked: bool = False  # out of view, and scrolling won't show it: it is in a fold that is out of view too


@dataclass(slots=True)
class Column:
    """A part of a page that scrolls as one, with its text in reading order."""

    view: Rect  # where it can be seen
    passages: list[Passage] = field(default_factory=list)
    more_above: bool = False  # not all could be read in the time
    more_below: bool = False


END = 2.0  # points: with less of a part further on, it is at that end


@dataclass(frozen=True, slots=True)
class Position:
    """How far a part of the window that scrolls is scrolled, as its own texts or its scroll bar say. Never a guess: a backend
    that can't tell gives None instead."""

    view: Rect  # where the part can be seen
    above: float  # points of it above the view
    below: float  # points below
    doubt: bool = False  # an isolated text or group at an end puts the length and that end in doubt

    @property
    def room(self) -> float:
        """How far it can scroll at all."""
        return self.above + self.below

    @property
    def share(self) -> float:
        """How far down it is, 0 at the top and 1 at the bottom."""
        return 0.0 if self.top else 1.0 if self.bottom else self.above / self.room

    @property
    def top(self) -> bool:
        return self.above < END

    @property
    def bottom(self) -> bool:
        return self.below < END

    @property
    def fits(self) -> bool:
        """All of it can be seen: there is nothing to scroll, or nothing could be found further on."""
        return self.top and self.bottom

    def screens(self, points: float) -> float:
        return points / self.view.h if self.view.h > 0 else 0.0


@dataclass(frozen=True, slots=True)
class Written:
    """Where some words are."""

    lines: tuple[Rect, ...]  # one for each line, also those that are out of view
    shown: bool  # all of them can be seen


class Address(StrEnum):
    """What is known about the address of the page in the window."""

    NONE = ""  # no page, and not a browser
    WEBSITE = "known"
    OTHER = "not a website"  # a new tab, the browser's settings, a file
    UNREADABLE = "can’t be read"  # browsers only: it may be any website


MANY_TEXTS = 100  # pieces of text in all of a loaded page; with as many it isn't only a header. Unfinished ones had up to 62, long ones 127


@dataclass(slots=True)
class Observation:
    app: str
    app_id: str  # bundle id on macOS, executable name on Windows
    window: str
    elements: list[Element]
    window_key: str = ""  # opaque process + window identity, equal only for the same window
    window_rect: Rect | None = None
    dialog: str = ""  # title or text of a modal dialog/sheet, "" when none
    dialog_in_page: bool = False  # the dialog is inside a web page, not blocking the whole window
    asks_permission: bool = False  # the browser asks whether a site may know the location, use the camera and so on
    secure_input: bool = False  # the OS says a password is being typed somewhere
    truncated: bool = False  # part of the window could not be read: time or node limit, hung app
    shortened: bool = False  # all was read, but some texts and controls were left out of `elements`
    lists: dict[str, ListInfo] = field(default_factory=dict)
    url: str = ""  # of the page, when it is a website
    address: Address = Address.NONE
    # Whether a browser is still getting its page, or the next one while the old one still shows. None: it doesn't say.
    # "Loaded" is no promise: a script may bring the content later.
    loading: bool | None = None
    texts: int | None = None  # pieces of text in the browser's page, also out of view. Exact only below `MANY_TEXTS`. None: not known
    addresses: tuple[str, ...] = ()  # of every page in the window, also those that aren't websites
    app_names: tuple[str, ...] = ()  # what else the app is called: in the Dock, on disk
    areas: tuple[Area, ...] = ()  # which part of the window each element is in; () when a backend can't tell
    outline: tuple[Line, ...] = ()  # what the Screen list is written from; () when nothing could be read

    column: Column | None = None  # the one with the main text, with what is out of view; read only for a cloud model
    position: Position | None = None  # of the main part, filled in by the agent for a cloud model; None: not known

    # Names and places of the tabs and tab groups outside the page, also those that `elements` lacks.
    # None: there may be more, because that part of the window was not read completely.
    tabs: tuple[tuple[str, Rect], ...] | None = ()
    # Set by `agent.tabs.hide`: where the tabs are that were left out. None: not known for all.
    hidden: tuple[Rect, ...] | None = ()
    menu_items: int | None = None  # count in a single isolated native menu, if one is in front
    browser_loading: bool | None = False  # the tab says it is busy even though the visible page reports loaded; None: not asked

    def by_id(self, id: int) -> Element | None:
        return next((e for e in self.elements if e.id == id), None)

    @property
    def focused(self) -> Element | None:
        return next((e for e in self.elements if e.focused), None)

    @property
    def window_dialog(self) -> bool:
        """Whether a window-blocking modal dialog or sheet is open, excluding in-page web dialogs."""
        return bool(self.dialog) and not self.dialog_in_page


PRECAPTURE_TTL = 25.0  # seconds; of 560 real Requests the longest took about 20 to say


@dataclass(frozen=True)
class Precaptured:
    """The Current window as it was read while the user spoke or typed the Request."""

    observation: Observation
    captured_at: float  # when the reading was complete, in `time.monotonic` seconds
    has_column: bool = False  # `observation.column` was read too, and None means that there is none
    has_position: bool = False  # the same for `observation.position`

    def expired(self, now: float) -> bool:
        return now - self.captured_at > PRECAPTURE_TTL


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

    def from_screen(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.origin[0]) * self.scale, (y - self.origin[1]) * self.scale

    def covered(self, places: tuple[Rect, ...], margin: float = 4) -> Capture:
        """A copy in which nothing can be seen at these places on the screen."""
        if not places:
            return self
        image = self.image.copy()
        draw = ImageDraw.Draw(image)
        for x, y, w, h in places:
            draw.rectangle((*self.from_screen(x - margin, y - margin),
                            *self.from_screen(x + w + margin, y + h + margin)), fill=(128, 128, 128))
        return Capture(image, self.origin, self.scale)


@dataclass(frozen=True, slots=True)
class AppRef:
    """One exact installed app, so that what was vetted is what gets opened."""

    name: str
    app_id: str
    browser: bool = field(default=False, compare=False)
    names: tuple[str, ...] = field(default=(), compare=False)  # what else it is called


class Kind(StrEnum):
    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    SET_CHECKED = "set_checked"
    SET_CHECKED_MANY = "set_checked_many"
    SELECT_OPTION = "select_option"
    TYPE = "type"
    KEY = "key"
    OPEN = "open"
    SEARCH_WEB = "search_web"  # cloud only: search the web via browser address bar or Google
    SCROLL = "scroll"
    SCROLL_TO_TEXT = "scroll_to_text"  # bring a named place of a page into view
    LOOK = "look"  # find by sight, then click
    SCREENSHOT = "screenshot"  # view the current window without clicking
    READ = "read_page"  # cloud only: more of the page's text comes with the next Screen list
    SLIDE = "slide"  # put a slider at a value
    CLOSE_TABS = "close_tabs"
    CLICK_ALL = "click_all"  # click several things, one after the other
    QUIT = "quit_app"  # only an Instant Action: the planning model is never offered it
    DONE = "done"
    ASK = "ask"


@dataclass(slots=True)
class Action:
    kind: Kind
    id: int | None = None  # type: None means as key presses. double_click: None means find by sight.
    text: str = ""  # type: the text. open/look: the name. key: the combo. slide: "75%" or "0.4". ask: the question.
    # done: the answer, if the user asked to know something
    url: str = ""  # open: the model's guess at a web address
    engine: str = ""  # search_web: "default" or "google"
    direction: str = "down"  # scroll
    screens: float | None = None  # scroll: how far, in heights of what the part shows. None: the usual amount
    percent: float | None = None  # scroll to a place in the whole length instead, 0 the top and 100 the bottom. id: in that part
    submit: bool = False  # type: press Return afterwards
    add: bool | None = None  # type: keep what is in the field and add to it. None: the model didn't say
    last: bool = field(default=False, compare=False)  # the model says that this completes the request
    marks: tuple[dict[str, Any], ...] = ()  # done: what to draw, as the model said it. Not checked yet. scroll_to_text:
    # the one place to bring into view, in the same form
    show: bool = False  # done: the user asked to be shown it, so the page may be scrolled there
    highlight: bool = False  # scroll_to_text: mark the place too
    picks: tuple[tuple[int, str], ...] = ()  # click_all, close_tabs or set_checked_many: each id and title
    checked: bool | None = None  # set_checked or set_checked_many: the requested state


@dataclass(frozen=True, slots=True)
class Mark:
    """Something drawn over the screen."""

    shape: str  # circle, box, underline, arrow
    on: Rect
    to: Rect | None = None  # arrow: where it ends
    label: str = ""  # the model's words
    lines: tuple[Rect, ...] = ()  # underline: each line of the words, when there are several


Look = tuple[Rect, str]  # where a thing is and what it says, to compare with later


@dataclass(slots=True)
class Drawing:
    """Marks, and what has to stay as it is for them to fit."""

    marks: list[Mark]
    seen: list[Element]  # what is in the window, to keep labels off it
    window: tuple[str, Rect | None, str | None]  # as `Desktop.look_at_window` gave it
    held: list[list[tuple[Element, Look]]]  # for each marked place, things in it and how they were
    owners: tuple[tuple[int, bool], ...] = ()  # parallel to `held`: (mark index, is_arrow_end)


@dataclass(slots=True)
class Event:
    """Progress for the UI and the log. kind: status, action, paused, highlight,
    instant (what follows is an Instant Action)."""

    kind: str
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Outcome:
    """How a task ended. status: done (the model called it finished and the last action changed something),
    unverified (maybe done: nothing changed, or it was unclear), failed, refused, stopped, needs_user,
    needs_planner (there was no planning model and it is no Instant Action: nothing was done)."""

    status: str
    message: str  # what was done and why it ended, told by code
    steps: int = 0
    seconds: float = 0.0
    answer: str = ""  # the model's words, only when the user asked to know something. Not to be trusted
    drawing: Drawing | None = field(default=None, repr=False)  # to be put on the screen
    instant: bool = False
    reason: str | None = None  # why it ended or what to check, without the actions. None: `message` names none

    @property
    def only_answered(self) -> bool:
        return self.status == "done" and bool(self.answer) and not self.steps

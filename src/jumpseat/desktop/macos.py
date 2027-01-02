"""The `Desktop` for macOS. Reading is in macos_read/macos_tree, event posting in macos_input."""
from __future__ import annotations

import atexit
import functools
import math
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import AVFoundation
import objc
import Quartz
from AppKit import NSRunningApplication

from .. import spans
from ..types import (
    END,
    PICTURE,
    Address,
    AppRef,
    Capture,
    Column,
    DesktopError,
    Element,
    InvalidKeyCombo,
    Line,
    Look,
    Observation,
    Position,
    Rect,
    SeveralApps,
    StaleTarget,
    StopToken,
    Uncertain,
    Written,
)
from . import (
    macos_apps,
    macos_browser,
    macos_input,
    macos_page,
    macos_read,
    macos_screen,
    macos_scroll,
    plain,
)
from . import macos_ax as ax
from .macos_keys import (
    COMMAND,
    NAMED,
    SHIFT,
    Press,
    clean_single_line,
    parse_combo,
    typing_chunks,
    utf16_len,
)
from .macos_read import EDITABLE_ROLES, MENU_LAYER, Front, Spotlight
from .macos_tree import (
    Handle,
    Node,
    by_itself,
    clean,
    find_dialog,
    intersect,
    list_infos,
    name_of,
    permission_question,
    role_of,
    row_cells,
    row_text,
    tab_places,
    without_copies,
)

# A press that opens a sheet or menu does not return until that closes, so stop waiting early.
PRESS_TIMEOUT = 0.6
MOVED = 12  # points an element may drift and still count as the same target
MANY_STEPS = 80  # of a slider, before the mouse is quicker
MOST_PIECES = 80  # of an element, looked through for its words
SLIDER_PATIENCE = 6.0  # seconds
RETURN, DELETE = Press(NAMED["return"], 0), Press(NAMED["delete"], 0)
ESCAPE = Press(NAMED["escape"], 0)
SHOW_SPOTLIGHT = Press(NAMED["space"], COMMAND)


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)  # sends nothing
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _pooled(method: Callable) -> Callable:
    """Worker threads have no autorelease pool, so without this every call would leak."""

    @functools.wraps(method)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with objc.autorelease_pool():
            return method(*args, **kwargs)

    return wrapper


class _OtherHit(StaleTarget):
    """The hit test names another control at the pointer. Some apps answer it wrongly for their toolbar."""


@dataclass(slots=True)
class _Slider:
    """One that is being set."""

    ref: Any
    window: str
    low: float | None
    high: float | None
    until: float
    sent: bool = False  # something went out, so a failure is no longer harmless

    @property
    def exact(self) -> float:
        return (self.high - self.low) / 1000 if self.low is not None else 1e-3

    @property
    def near(self) -> float:
        return 5 * self.exact


class MacDesktop:
    """Create it on the main thread: only there does macOS reveal the keyboard layout."""

    def __init__(
        self, stop: StopToken | None = None,
        app_folders: Iterable[Path] = macos_apps.APP_FOLDERS,
    ) -> None:
        self.stop = stop or StopToken()
        self._layout = macos_input.current_layout()
        self._app_folders = tuple(app_folders)
        self._web = macos_read.WebAccess()
        self._browsers = macos_browser.Browsers()
        # The window last observed. Input must still find it in front. Most input clears this
        # because it may change windows. Spotlight stays pinned until the next observation.
        self._seen_window: str | None = None
        self._last_press: Any = None
        self._surfaces_local = threading.local()
        atexit.register(self.close)

    @property
    def _observe_surfaces(self) -> list[macos_read.Surface] | None:
        local = self.__dict__.get("_surfaces_local")
        return getattr(local, "surfaces", None) if local is not None else None

    @_observe_surfaces.setter
    def _observe_surfaces(self, value: list[macos_read.Surface] | None) -> None:
        local = self.__dict__.setdefault("_surfaces_local", threading.local())
        local.surfaces = value

    def close(self) -> None:
        """Undo the accessibility switches set in browsers."""
        self._web.restore()

    def request_ended(self) -> threading.Thread | None:
        return self._browsers.ask_permission()

    # --- reading ------------------------------------------------------------------------------

    @_pooled
    def observe(self, *, loading: bool = True) -> Observation:
        browser_deadline = time.monotonic() + macos_read.BUDGET + macos_browser.TIMEOUT
        self._observe_surfaces = macos_read.surfaces()
        try:
            front = self._front()
            if isinstance(front, Spotlight):
                return self._observe_spotlight(front)
            deadline = time.monotonic() + macos_read.BUDGET
            fresh = self._web.enable(front.pid, front.app)
            roots, cut = self._read(front, deadline)
            if fresh and not _web_ready(roots):
                self._observe_surfaces = None
                wait_until = time.monotonic() + 1
                while time.monotonic() < wait_until and not _web_ready(roots):
                    self.stop.wait(0.1)
                    deadline = time.monotonic() + macos_read.BUDGET
                    roots, cut = self._read(front, deadline)
                cut |= not _web_ready(roots)
            macos_read.mark_tab_lists(roots, _page_address)
            window = self._window_rect(front)
        finally:
            self._observe_surfaces = None
        usable = macos_screen.usable(window)
        running = NSRunningApplication.runningApplicationWithProcessIdentifier_(front.pid)
        bundle = running.bundleURL() if running else None
        bundle = Path(str(bundle.path())) if bundle else None
        url, address, addresses = self._address(front, roots, bundle)
        browser = bundle is not None and macos_apps.shows_websites(bundle)
        asked = next((q for r in roots if (q := permission_question(r))), "") if browser else ""
        dialog, dialog_in_page = (clean(asked, 300), False) if asked else find_dialog(roots)
        read = plain.read(roots, usable, browser=address is not Address.NONE)
        for element in read.elements:
            element.handle.window_key = front.key
        self._seen_window = front.key
        observation = Observation(
            app=str(running.localizedName() or "") if running else "",
            app_id=str(running.bundleIdentifier() or "") if running else "",
            window=ax.text(ax.get(front.window, "AXTitle")) if front.window is not None else "",
            elements=read.elements,
            window_key=front.key,
            window_rect=window,
            dialog=dialog,
            dialog_in_page=dialog_in_page,
            asks_permission=bool(asked),
            secure_input=ax.secure_input(),
            truncated=cut,
            lists=list_infos(roots),
            url=url,
            address=address,
            addresses=addresses,
            loading=macos_read.loading(roots) if browser else None,
            texts=macos_read.texts(roots, deadline) if browser else None,
            app_names=macos_apps.names(bundle) if bundle else (),
            areas=read.areas,
            outline=read.outline,
            tabs=() if not cut and front.window is None and not front.window_id and not roots else _tabs(front, roots),
            menu_items=_menu_items(roots),
        )
        # While the pages are swapped there is no answer from Accessibility, but there is from the browser.
        if (browser and observation.loading is not True and bundle is not None and not cut and not observation.window_dialog
                and _only_page_is_in(front.window, roots)
                and any(e.role == "tab" and e.selected and not e.page for e in read.elements)
                and (launched := running.launchDate()) is not None):
            target = macos_browser.Browser(front.pid, bundle, launched.timeIntervalSinceReferenceDate())
            if not loading:
                observation.browser_loading = None  # not asked, which is not the same as loaded
            elif self._browsers.loading(target, browser_deadline):
                observation.browser_loading = self.window_key() == front.key
        return observation

    def _observe_spotlight(self, front: Spotlight) -> Observation:
        elements = []
        if front.search_field:
            node = macos_read.make_node(front.focus, front.attrs, front.rect, web=False)
            node.focused = True
            node.title = "Spotlight Search"
            node.editable |= node.subrole == "AXSearchField"
            elements = plain.read([node], front.rect, browser=False).elements
            for element in elements:
                element.search = True
                element.handle.window_key = front.key
        self._seen_window = front.key
        return Observation(
            app="Spotlight", app_id=macos_read.SPOTLIGHT_ID, window="Spotlight",
            elements=elements, window_key=front.key, window_rect=front.rect,
            outline=tuple(Line(e.id) for e in elements),
            secure_input=ax.secure_input(), truncated=front.focus is None,
        )

    def _address(self, front: Front, roots: list[Node],
                 bundle: Path | None) -> tuple[str, Address, tuple[str, ...]]:
        """The address of the page if it is a website, what is known about it, and the addresses of
        every page in the window."""
        browser = bundle is not None and macos_apps.shows_websites(bundle)
        pages, none = [p for r in roots for p in macos_read.pages(r)], False
        if browser and not pages and front.window is not None:
            pages, none = macos_read.find_pages(front.window, time.monotonic() + macos_read.BUDGET)
            # The browser's question has a window of its own, over the one with the page. Any other window without a page
            # stays unreadable: the main window may show another website.
            if (not pages and not none and any(r.ref == front.window and permission_question(r) for r in roots)
                    and (behind := ax.get(front.app, "AXMainWindow")) is not None and behind != front.window):
                pages, none = macos_read.find_pages(behind, time.monotonic() + macos_read.BUDGET)
        if not pages:
            # Without any window there is nothing to see. A window that can't be read is another thing.
            closed = front.window is None and not front.window_id and not self._hangs(front)
            if not browser or none or closed:
                return "", Address.OTHER if none else Address.NONE, ()
            return "", Address.UNREADABLE, ()
        main = max(pages, key=lambda p: p.visible.w * p.visible.h)
        known = {id(p): p.href or _page_address(p.ref) for p in pages}
        addresses = tuple(filter(None, known.values()))
        here = known[id(main)]
        url = here if here.lower().startswith(("http://", "https://")) else ""
        # A second page without anything in it, such as a side bar, tells nothing.
        if browser and any(not known[id(p)] and (p is main or p.kids) for p in pages):
            return url, Address.UNREADABLE, addresses
        if url:
            return url, Address.WEBSITE, addresses
        return "", Address.OTHER if here else Address.NONE, addresses

    def _hangs(self, front: Front) -> bool:
        return ax.read(front.app, "AXRole")[0] == ax.CANNOT_COMPLETE

    def _read(self, front: Front, deadline: float) -> tuple[list[Node], bool]:
        roots: list[Node] = []
        cut = False
        if front.window is None and self._hangs(front):
            return roots, True
        surfaces = macos_read.surfaces() if self._observe_surfaces is None else self._observe_surfaces
        found = macos_read.find_roots(front, surfaces)
        for ref, clip in found:
            root, short = macos_read.walk(ref, clip, deadline=deadline)
            cut |= short
            if root is None:
                continue
            if root.role == "AXWindow" and not ax.get(ref, "AXModal"):
                root.subrole = ""  # many ordinary panels call themselves dialogs
            roots.append(root)
        return roots, cut or (bool(found) and not roots)

    def _window_rect(self, front: Front) -> Rect | None:
        if isinstance(front, Spotlight):
            return front.rect
        if front.window is not None and (rect := ax.frame(front.window)):
            return rect
        known = self._observe_surfaces
        surfaces = macos_read.surfaces() if known is None else known
        return next((s.rect for s in surfaces if s.id == front.window_id), None)

    @_pooled
    def window_key(self) -> str:
        return self._front().key

    @_pooled
    def front_window(self) -> tuple[str, str] | None:
        if ax.secure_input():
            return None
        front = self._front()
        if isinstance(front, Spotlight):
            return front.key, "Spotlight"
        if front.window is None:
            return None
        error, title = ax.read(front.window, "AXTitle")
        if error not in (ax.OK, ax.NO_VALUE, ax.ATTRIBUTE_UNSUPPORTED):  # not the same as a window without a title
            return None
        return front.key, ax.text(title)

    @_pooled
    def look_at_window(self) -> tuple[str, Rect | None, str | None] | None:
        front = self._front()
        if isinstance(front, Spotlight):
            return front.key, front.rect, "Spotlight"
        if front.window is None:
            return front.key, self._window_rect(front), None
        error, title = ax.read(front.window, "AXTitle")
        return front.key, self._window_rect(front), None if error else re.sub(r"\d+", "", ax.text(title))

    @_pooled
    def look_at(self, element: Element) -> Look | None:
        if element.secure:
            return None
        if element.handle.text_refs:
            pieces = _text_fragments(element.handle.text_refs)
            rect = _union([box for _, _, box in pieces])
            return rect and (rect, "\n".join(text for _, text, _ in pieces))
        error, got = ax.get_many(element.handle.ref, ["AXPosition", "AXSize", "AXTitle", "AXValue", "AXDescription"])
        if error == ax.INVALID_ELEMENT:
            raise StaleTarget("it is gone")
        rect = None if error else ax.rect_from(got)
        said = "\n".join(str(got.get(n, "")) for n in ("AXTitle", "AXValue", "AXDescription"))
        if rect and not said.strip():  # browsers keep the words of a link or a paragraph in the texts inside it
            said = "\n".join(str(got.get("AXValue", "")) for _, got in _texts_in(element.handle.ref, element.handle.web))
        return rect and (rect, said)

    @_pooled
    def written(self, element: Element, words: str = "", last: bool = False) -> Written | None:
        if element.secure or element.handle is None:
            return None
        pieces = (_text_fragments(element.handle.text_refs) if element.handle.text_refs else
                  [(ref, str(got.get("AXValue") or ""), rect) for ref, got in _texts_in(element.handle.ref, element.handle.web)
                   if (rect := ax.rect_from(got))])
        texts = [text for _, text, _ in pieces]
        if words:
            hits = spans.best(spans.find(texts, words))
            parts = hits[-1 if last else 0].parts if hits else ()
        else:
            parts = tuple((i, 0, len(text)) for i, text in enumerate(texts) if text.strip())
        usable = macos_screen.usable(element.rect) if element.rect.h > 0 else None
        found, shown = [], True
        for i, start, end in parts:
            ref, text, seen = pieces[i]
            lines = macos_page.lines(ref, text, start, end)
            if lines is None:  # the app doesn't tell, so only all of it has a place
                if (start, end) != (0, len(text)):
                    return None
                lines = [seen]
            found += lines
            free = intersect(seen, usable) if usable else seen
            shown &= free is not None and all(_inside(line, free) for line in lines)
        return Written(tuple(found), shown) if found else None

    @_pooled
    def column(self, element: Element, seconds: float = 0.25) -> Column | None:
        handle = element.handle
        if not isinstance(handle, Handle) or not element.page or element.secure:
            return None
        front = self._expect_window(handle.window_key)
        return macos_page.read_column(handle.ref, front.key, seconds, macos_screen.usable(self._window_rect(front)))

    @_pooled
    def covered(self, element: Element, x: float, y: float) -> bool:
        """What is hit there has to be the element, in it or around it. Something else counts as over it when the two have
        only a large part of the page in common: links are often laid over the card they belong to."""
        handle = element.handle
        if not isinstance(handle, Handle) or not element.page:
            return False
        hit = _hit(self._front().app, x, y)
        if hit is None:
            return False
        theirs, own = _upward(hit), _upward(handle.ref)
        if any(r == handle.ref or r in handle.text_refs for r in theirs) or any(r == hit for r in own):
            return False
        page = next((ax.frame(r) for r in own if ax.get(r, "AXRole") == "AXWebArea"), None)
        shared = next((ax.frame(r) for r in own if any(r == t for t in theirs)), None)
        return bool(page and (shared is None or shared.h > page.h * macos_page.FOLD))

    def _front(self) -> Front:
        pid = ax.frontmost_pid()
        known = self._observe_surfaces  # asked for once: an `observe` on another thread may end meanwhile
        if spotlight := macos_read.spotlight(pid, screen=known):
            return spotlight
        if pid == os.getpid():  # our own panel is not what the user is talking about
            surfaces = macos_read.surfaces() if known is None else known
            others = (s.pid for s in surfaces if s.layer == 0 and s.pid != pid)
            pid = next(others, pid)
        front = macos_read.front(pid)
        if front.window is None:  # games and some toolkits have windows AX knows nothing about
            surfaces = macos_read.surfaces() if known is None else known
            front.window_id = _top_window(pid, surfaces)
        return front

    @_pooled
    def capture(self, alone: bool = False) -> Capture:
        front = self._front()
        if isinstance(front, Spotlight):
            raise DesktopError("Spotlight is available for typing a search")
        screen = macos_read.surfaces()
        only = None
        if alone:
            if not any(s.id == front.window_id and s.pid == front.pid for s in screen):
                raise DesktopError("there is no window to take a picture of")
            only = {front.window_id} | macos_read.usable_over(front, screen)  # with its menus
        areas = [
            s.rect for s in screen
            if s.pid == front.pid and (s.id == front.window_id or s.layer == MENU_LAYER)
        ]
        if rect := self._window_rect(front):
            areas.append(rect)
        return macos_screen.capture(_union(areas), only)

    @_pooled
    def element_at(self, x: float, y: float) -> Element | None:
        front = self._front()
        if isinstance(front, Spotlight):
            return None
        ref = _hit(ax.SYSTEM, x, y)
        if ref is None or ax.pid_of(ref) == os.getpid():
            ref = _hit(front.app, x, y)
        if ref is None:
            return None
        # The window tells whose it is: web content may live in a helper process.
        window = ax.get(ref, "AXWindow")
        pid = ax.pid_of(window if window is not None else ref)
        if pid != front.pid:  # a click there is refused anyway, and its name is nobody's business
            raise DesktopError("a window of another app is in the way there")
        chain = [ref]
        while len(chain) < macos_read.MAX_DEPTH and (
                parent := ax.get(chain[-1], "AXParent")) is not None:
            chain.append(parent)
        page = next((i for i, c in enumerate(chain) if ax.get(c, "AXRole") == "AXWebArea"), -1)
        deadline = time.monotonic() + 0.4
        fallback: Element | None = None
        for i, candidate in enumerate(chain[:6]):
            # A row that is not read completely can't be known again, so a click on it would be refused.
            nodes = macos_read.MAX_NODES if ax.get(candidate, "AXRole") == "AXRow" else 60
            node, _ = macos_read.walk(candidate, None, deadline=deadline, max_nodes=nodes, web=i <= page)
            if node is None or node.role in ("AXWindow", "AXWebArea", "AXSheet"):
                break
            parent_role = ax.get(chain[i + 1], "AXRole") if i + 1 < len(chain) else ""
            role = role_of(node, Node(role=parent_role or ""))
            found = by_itself(node)
            if role and found is None:  # an unnamed control: better to report it than to hide it
                found = Element(0, role, "", node.rect or Rect(x, y, 0, 0), secure=node.secure, page=node.web)
                found.handle = Handle(candidate, found.rect, (x, y), "")
            if found is not None:
                found.context = found.context or self._context(chain[i + 1:12])
                found.handle.window_key = front.key
                if found.role not in ("text", PICTURE):
                    return found
                fallback = fallback or found
        return fallback

    def _context(self, ancestors: list[Any]) -> str:
        for ref in ancestors:
            _, attrs = ax.get_many(ref, ["AXRole", "AXTitle", "AXDescription"])
            role = attrs.get("AXRole")
            if role == "AXRow":
                node, _ = macos_read.walk(
                    ref, None, deadline=time.monotonic() + 0.1, max_nodes=60
                )
                return clean(name_of(node, "row"), 60) if node else ""
            named = clean(attrs.get("AXTitle") or attrs.get("AXDescription"), 60)
            if named or role in ("AXWindow", "AXWebArea"):
                return named
        return ""

    # --- checks before input --------------------------------------------------------------------

    def _expect_window(self, key: str | None, *, spotlight: bool = False) -> Front:
        front = self._front()
        if key and front.key != key:
            raise StaleTarget("another window is in front now")
        if isinstance(front, Spotlight) and not spotlight:
            raise DesktopError("Spotlight is available for typing a search")
        return front

    def _verify(self, element: Element, *, spotlight: bool = False) -> Handle:
        """StaleTarget unless the element is still there, enabled, in place and the same thing."""
        handle = element.handle
        if not isinstance(handle, Handle):
            raise DesktopError("this element cannot be acted on")
        self._expect_window(handle.window_key, spotlight=spotlight)
        names = ["AXRole", "AXPosition", "AXSize", "AXEnabled"]
        if handle.web:
            names.append("AXWindow")
        _, attrs = ax.get_many(handle.ref, names)
        rect = ax.rect_from(attrs)
        if rect is None or "AXRole" not in attrs:
            raise StaleTarget(f"{element.name or element.role!r} is gone")
        # In a background tab it still answers, but belongs to no window. A menu or popup may name one of its own.
        if handle.web and attrs.get("AXWindow") is None:
            raise StaleTarget(f"{element.name or element.role!r} is not in a window any more")
        if not attrs.get("AXEnabled", True):
            raise StaleTarget(f"{element.name or element.role!r} is disabled")
        (x, y), (old_x, old_y) = rect.center, handle.rect.center
        if abs(x - old_x) > MOVED or abs(y - old_y) > MOVED:
            raise StaleTarget(f"{element.name or element.role!r} moved")
        if (element.nameless and element.role == "link"
                and macos_read.url_text(ax.get(handle.ref, "AXURL")) != element.href):
            raise StaleTarget("the link leads somewhere else now")
        # Lists reuse one row object for different content while scrolling or reloading.
        if element.role == "row" and not self._same_row(handle.ref, handle, handle.name):
            raise StaleTarget(f"the row {handle.name!r} shows something else now")
        row = handle.row_ref
        if row is not None and not self._same_row(row, handle, handle.row_name):
            raise StaleTarget(f"the row {handle.row_name!r} shows something else now")
        return handle

    def _same_row(self, ref: Any, handle: Handle, name: str) -> bool:
        cells = handle.wide_rows.get(ref)
        if cells == ():
            return False  # not all of it was read, so nothing tells
        node, cut = macos_read.walk(
            ref, None, deadline=time.monotonic() + 0.3, web=handle.web, only=[place for place, _ in cells or ()]
        )
        if cells:
            if cut or node is None or row_cells(node) != cells:
                return False
            # A row of controls may have no cell text. Its own name still has to match.
            return any(text for _, text in cells) or name_of(node, "row") == name
        if cut and handle.web:
            return False  # too wide to read in time, and two rows without the rest of their words look the same
        return (name_of(node, "row") if node else "") == name or bool(
            node and handle.row_text and row_text(node) == handle.row_text)

    def _check_point(self, x: float, y: float, pid: int) -> None:
        """StaleTarget unless a click here lands in app `pid`."""
        under = next(
            (s for s in macos_read.surfaces() if s.pid != os.getpid() and s.rect.contains(x, y)),
            None,
        )
        if under and under.pid == pid:
            return
        # Click-through overlays of other apps sit on top without receiving clicks; the
        # accessibility hit test sees past them.
        hit = ax.at(ax.SYSTEM, x, y)
        if hit is None or ax.pid_of(hit) != pid:
            raise StaleTarget("something else covers that spot")

    def _sending(self, front: Front | None = None) -> None:
        """A row of clicks ends. Keep Spotlight pinned until the next observation."""
        self._seen_window = front.key if isinstance(front, Spotlight) else None
        self._last_press = None

    # --- pointing -------------------------------------------------------------------------------

    @_pooled
    def same(self, element: Element, other: Element) -> bool:
        a, b = element.handle, other.handle
        return isinstance(a, Handle) and isinstance(b, Handle) and a.ref is not None and a.ref == b.ref

    @_pooled
    def control_state(self, element: Element) -> bool | None:
        """Read a toggle or tab at its observed location if it still has the same name."""
        handle = element.handle
        if (element.role not in ("checkbox", "radio", "tab") or not isinstance(handle, Handle)
                or handle.ref is None or not handle.window_key):
            return None
        self.stop.check()
        try:
            front = self._expect_window(handle.window_key)
        except StaleTarget:
            return None
        err, attrs = ax.get_many(handle.ref, [
            "AXRole", "AXSubrole", "AXPosition", "AXSize", "AXWindow", "AXIdentifier",
            "AXTitle", "AXDescription", "AXHelp", "AXValue", "AXSelected",
        ])
        rect = ax.rect_from(attrs)
        if err or rect is None or "AXRole" not in attrs:
            return None
        window = attrs.get("AXWindow")
        if (handle.web and window is None) or (window is not None and window != front.window):
            return None
        if any(abs(now - old) > MOVED for now, old in zip(rect.center, handle.rect.center)):
            return None
        node = Node(
            attrs["AXRole"], subrole=attrs.get("AXSubrole", ""), title=attrs.get("AXTitle", ""),
            desc=attrs.get("AXDescription", ""), help=attrs.get("AXHelp", ""),
            identifier=attrs.get("AXIdentifier", ""),
        )
        role = role_of(node)
        if role == "radio" and (parent := ax.get(handle.ref, "AXParent")) is not None:
            role = role_of(node, Node(ax.get(parent, "AXRole") or ""))
        if role != element.role or ((role == "checkbox" or element.native_id)
                                    and node.identifier != element.native_id):
            return None
        if name_of(node, role) != handle.name:
            return None
        if handle.row_ref is not None and not self._same_row(handle.row_ref, handle, handle.row_name):
            return None
        value = attrs.get("AXValue")
        checked = True if value in (1, "1") else False if value in (0, "0") else None
        if role == "tab":
            selected = attrs.get("AXSelected")
            if selected == 1 or checked is True:
                return True
            if selected == 0:
                return False
        return checked

    @_pooled
    def click(self, element: Element, count: int = 1) -> None:
        self.stop.check()
        handle = self._verify(element)
        # Some apps accept a press and do nothing. The agent looks before it tries again, so a
        # second attempt at the same element goes through the mouse instead.
        repeated = self._last_press is not None and self._last_press == handle.ref
        use_press = count == 1 and handle.press and not repeated
        if use_press and "AXPress" in ax.actions(handle.ref):
            self._press(handle.ref, handle.window_key)
            self._last_press = handle.ref
            return
        try:
            self._click_point(*handle.point, count, handle.window_key, target=handle, row=element.role == "row")
        except _OtherHit:
            if count != 1 or not self._press_field(element):
                raise
            app = ax.app_element(int(handle.window_key.split(":")[0]))
            if not self._wait_for(lambda: _has_focus(app, handle.ref), 0.5):
                raise Uncertain(f"pressed {element.name!r} but it did not take focus") from None

    def _press_field(self, element: Element) -> bool:
        """Presses a text field that offers it, to give it the keyboard. Whether a press went out: only `_has_focus` tells
        whether it worked. Not for a combobox, where a press opens the list."""
        if element.role not in ("textfield", "textarea") or element.secure:
            return False
        handle = self._verify(element)
        if ax.get(handle.ref, "AXSubrole") == "AXSecureTextField" or "AXPress" not in ax.actions(handle.ref):
            return False
        try:
            self._press(handle.ref, handle.window_key)
        except Uncertain:
            pass
        except DesktopError:
            return False
        return True

    def _press(self, ref: Any, window_key: str) -> None:
        self.stop.check()
        self._expect_window(window_key)
        self._sending()
        err = ax.perform(ref, "AXPress", PRESS_TIMEOUT)
        if err == ax.OK:
            return
        if err == ax.INVALID_ELEMENT:
            raise StaleTarget("the element is gone")
        if err == ax.ACTION_UNSUPPORTED:
            raise DesktopError("the element does not support being pressed")
        # No answer in time usually means that the press opened something modal.
        self._last_press = ref
        if not self._something_opened(window_key):
            raise Uncertain(f"the app did not confirm the press (AX error {err})")

    def _something_opened(self, window_key: str) -> bool:
        pid = int(window_key.split(":")[0])
        if any(s.pid == pid and s.layer == MENU_LAYER for s in macos_read.surfaces()):
            return True
        return self._front().key != window_key

    @_pooled
    def click_at(self, x: float, y: float, count: int = 1, window_key: str = "", *,
                 target: Element | None = None) -> None:
        handle = self._verify(target) if target is not None else None
        self._click_point(x, y, count, window_key or self._seen_window or "",
                          target=handle, row=target is not None and target.role == "row")

    def _click_point(
        self, x: float, y: float, count: int, window_key: str, *,
        target: Handle | None = None, row: bool = False,
    ) -> None:
        if not any(d.contains(x, y) for d in macos_screen.displays().values()):
            raise DesktopError("that point is not on any display")

        def recheck() -> None:
            self.stop.check()
            front = self._expect_window(window_key)
            self._check_point(x, y, front.pid)
            if target is not None:
                hit = self._point_hit(front, x, y, settled=target.web)
                self._check_hit(hit, target.ref, same_leaf=hit is not None and hit == before)

        self.stop.check()
        front = self._expect_window(window_key)
        self._check_point(x, y, front.pid)
        # A row's caption can itself be pressable. Allow the same caption through the hover check.
        before = self._point_hit(front, x, y) if row else None
        self._sending()
        macos_input.click(x, y, count, self.stop, recheck)

    def _point_hit(self, front: Front, x: float, y: float, *, settled: bool = False) -> Any:
        at = _hit if settled else ax.at
        hit = at(ax.SYSTEM, x, y)
        return at(front.app, x, y) if hit is None or ax.pid_of(hit) == os.getpid() else hit

    def _check_hit(self, hit: Any, target: Any, *, same_leaf: bool) -> None:
        """Hover can uncover another control even within the same window."""
        for _ in range(macos_read.MAX_DEPTH):
            if hit is None:
                break
            if hit == target:
                return
            _, attrs = ax.get_many(hit, ["AXRole", "AXParent"])
            role = attrs.get("AXRole", "")
            if role in ("AXWindow", "AXWebArea") or role_of(Node(role)) or (
                not same_leaf and role in macos_read.MAY_BE_PRESSABLE and "AXPress" in ax.actions(hit)
            ):
                break
            hit = attrs.get("AXParent")
        raise _OtherHit("the pointer is over something else now")

    @_pooled
    def reveal(self, element: Element) -> None:
        self.stop.check()
        handle = element.handle
        if not isinstance(handle, Handle):
            raise DesktopError("this element cannot be scrolled to")
        self._expect_window(handle.window_key)
        pressed = self._last_press
        self._sending()
        if pressed is not None and pressed == handle.ref:
            self._last_press = pressed  # brought into view for its second click, which still goes through the mouse
        error = ax.perform(handle.ref, "AXScrollToVisible", PRESS_TIMEOUT)
        if error == ax.INVALID_ELEMENT:
            raise StaleTarget("it is gone")
        if error not in (ax.OK, ax.CANNOT_COMPLETE):  # no answer in time: it may have scrolled, which can be seen
            raise DesktopError("the app can't scroll to it")

    @_pooled
    def scroll(self, direction: str, element: Element | None = None, by: float | None = None) -> None:
        signs = {"down": (0, 1), "up": (0, -1), "right": (1, 0), "left": (-1, 0)}
        if direction not in signs:
            raise DesktopError(f"cannot scroll {direction!r}")
        dx, dy = signs[direction]
        self.stop.check()
        area = None
        if element is not None:
            handle = element.handle
            if by is None:  # for a distance that was worked out the element may be out of view
                handle = self._verify(element)
            front = self._expect_window(handle.window_key)
            column = self.column(element, 0.1)
            area = column.view if column else self._scroll_area(handle.ref)
        else:
            front = self._expect_window(self._seen_window)
        # A native window: by the scroll bar, so that the pointer stays where it is.
        native = front.window if element is None else None if element.page else element.handle.ref
        bar = macos_scroll.native(native, element is None) if dy and native is not None else None
        if bar is not None:
            reach = by or max(bar.view.h * 0.7, 60)
            if self._set_bar(bar, dy * reach):
                return
            area = bar.view
        if area is None and front.window is not None:
            area = ax.frame(front.window)
        if area is None:
            raise DesktopError("there is nothing to scroll")
        point = self._free_point(area, front.pid)
        self._sending()
        # Most of what it shows, keeping some overlap so nothing is skipped.
        reach_x, reach_y = (by, by) if by else (max(area.w * 0.7, 60), max(area.h * 0.7, 60))
        self._wheel(*point, dx * reach_x, dy * reach_y)

    @_pooled
    def position(self, element: Element, main: bool = True, column: Column | None = None) -> Position | None:
        handle = element.handle
        if not isinstance(handle, Handle):
            return None
        front = self._front()
        if front.key != handle.window_key:
            return None
        if not element.page:
            bar = macos_scroll.native(handle.ref, main)
            return bar.position() if bar else None
        found = self._part(handle, main, front, column)
        return found.position() if found else None

    @_pooled
    def move(self, element: Element, far: float, main: bool = True, wheel: bool = False) -> str:
        self.stop.check()
        handle = element.handle
        if not isinstance(handle, Handle):
            raise DesktopError("this can't be scrolled to a place")
        front = self._expect_window(handle.window_key)
        if not element.page:
            return self._move_bar(handle, far, main, wheel, front)
        found = self._part(handle, main, front)
        if found is None:
            raise DesktopError("there is nothing to scroll")
        now = found.position()
        text = found.toward(far, now) if now and not wheel and not found.small else None
        if text is not None:
            self.stop.check()
            self._sending()
            if ax.perform(text, "AXScrollToVisible", PRESS_TIMEOUT) in (ax.OK, ax.CANNOT_COMPLETE):
                return "text"
        if now and (far >= now.below - END or far <= END - now.above):
            far += math.copysign(found.view.h / 2, far)  # to an end: past the last text, as space may come after it
        point = self._free_point(found.view, front.pid)
        self.stop.check()
        self._sending()
        self._wheel(*point, 0, far)
        return "wheel"

    def _move_bar(self, handle: Handle, far: float, main: bool, wheel: bool, front: Front) -> str:
        """A native window: by its scroll bar, which is exact, so also where `wheel` asks for an exact distance. Else the
        wheel, and for `wheel` at that end already, where only the wheel may bring more."""
        bar = macos_scroll.native(handle.ref, main)
        if bar is None:
            raise DesktopError("there is nothing here that can be scrolled to a place")
        now = bar.position() if wheel else None
        if not (now and (now.bottom if far > 0 else now.top)) and self._set_bar(bar, far, now):
            return "bar"
        point = self._free_point(bar.view, front.pid)
        self.stop.check()
        self._sending()
        self._wheel(*point, 0, far)
        return "wheel"

    def _set_bar(self, bar: macos_scroll.Bar, far: float, now: Position | None = None) -> bool:
        """Moves by `far` points with the scroll bar. Whether it did; nothing was sent if not."""
        if now is None:
            now = bar.position()
        if now is None or now.room < END:
            return False
        self.stop.check()
        self._sending()
        return bar.set((now.above + far) / now.room)

    def _part(self, handle: Handle, main: bool, front: Front, column: Column | None = None) -> macos_scroll.Part | None:
        return macos_scroll.part(handle.ref, main, macos_screen.usable(self._window_rect(front)), column)

    def _free_point(self, area: Rect, pid: int) -> tuple[float, float]:
        """A spot in the area where the wheel reaches the app, not our own panel or another window."""
        spots = [(area.x + area.w * x, area.y + area.h * y) for y in (0.5, 0.7, 0.3) for x in (0.5, 0.25, 0.75)]
        screen = macos_read.surfaces()
        ours = [s.rect for s in screen if s.pid == os.getpid()]
        for spot in sorted(spots, key=lambda p: any(r.contains(*p) for r in ours)):
            try:
                self._check_point(*spot, pid)
                return spot
            except StaleTarget as error:
                covered = error
        raise covered

    def _wheel(self, x: float, y: float, dx: float, dy: float) -> None:
        macos_input.scroll(x, y, dx, dy, self.stop)

    # --- sliders --------------------------------------------------------------------------------

    @_pooled
    def set_slider(self, element: Element, to: float, share: bool = False) -> float | None:
        """Setting the value, then steps, then a click on the track. The value is read after each, because
        Chromium says yes to the first and does nothing. Web numeric inputs (AXIncrementor) take a string
        AXValue, fall back to typing when needed, and have no track to click."""
        self.stop.check()
        if element.secure:
            raise DesktopError("this is a password field")
        if element.role != "slider":
            raise DesktopError(f"a {element.role} has no value to set")
        handle = self._verify(element)
        _, attrs = ax.get_many(handle.ref, ["AXRole", "AXSubrole"])
        if attrs.get("AXSubrole") == "AXSecureTextField":
            raise DesktopError("this is a password field")
        ax_role = attrs.get("AXRole") or "AXSlider"
        incrementor = ax_role == "AXIncrementor"
        web_number = incrementor and handle.web
        if share and incrementor:
            raise DesktopError("this control has no track; give a number instead")
        node = Node(ax_role)
        macos_read.read_range(handle.ref, node)
        slider = _Slider(handle.ref, handle.window_key, node.low, node.high, time.monotonic() + SLIDER_PATIENCE)
        before = value = self._slider_value(slider)
        try:
            if share:
                return self._click_track(slider, handle, to, value)
            if value is not None and abs(value - to) <= slider.exact:
                return value
            if ax.settable(handle.ref, "AXValue"):
                self._before_slide(slider)
                slider.sent = True
                ax.put(handle.ref, "AXValue", _number_text(to) if web_number else float(to))
                value = self._slid(slider, value, to)
            if web_number and (value is None or (value == before and abs(value - to) > slider.exact)):
                value = self._type_slider(slider, handle, _number_text(to), value, to)
            if value is None:
                if ax.get(handle.ref, "AXValue") == "":
                    raise Uncertain(f"{element.name or 'the field'!r} is still empty")
                if slider.sent:
                    return None
                raise DesktopError("this slider doesn't tell its value")
            if web_number and value != before:
                return value
            value = self._step(slider, value, to)
            if not incrementor and abs(value - to) > slider.near and slider.low is not None:
                part = (to - slider.low) / (slider.high - slider.low)
                clicked = self._click_track(slider, handle, part, value)
                if clicked is None or clicked == value:
                    return clicked
                value = self._step(slider, clicked, to)
            return value
        except DesktopError as error:
            if slider.sent:
                raise Uncertain(f"stopped halfway: {error}") from error
            raise

    def _type_slider(
        self, slider: _Slider, handle: Handle, text: str, before: float | None, to: float,
    ) -> float | None:
        """Fallback for web numeric inputs (AXIncrementor) when string AXValue did not take effect."""
        ref = handle.ref
        window = handle.window_key
        app = ax.app_element(int(window.split(":")[0]) if window else ax.pid_of(ref))
        clicked = False
        if not _has_focus(app, ref):
            ax.put(ref, "AXFocused", True)
            if not self._wait_for(lambda: _has_focus(app, ref), 0.3):
                if before is not None:
                    return before  # e.g. non-focusable ARIA spinbutton: let AXIncrement/AXDecrement handle it
                self._click_point(*handle.point, 1, window, target=handle)
                slider.sent = clicked = True
                if not self._wait_for(lambda: _has_focus(app, ref), 0.5):
                    raise Uncertain("clicked the numeric field, but it did not take focus")
        if not self._wait_for(lambda: not ax.secure_input(), 0.3):
            raise DesktopError("a password is being typed somewhere; keys are off limits")
        raw_before = ax.get(ref, "AXValue")
        front, _ = self._ready_to_type(window, ref=ref, after_click=clicked)
        window = front.key
        has_old = raw_before not in (None, "")
        if has_old:
            old_text = (
                _number_text(raw_before)
                if isinstance(raw_before, (int, float)) and not isinstance(raw_before, bool)
                else str(raw_before)
            )
            slider.sent |= self._select_all(ref, old_text, window)
        slider.sent = True
        self._type(text, front, ref, checked=not has_old)
        return self._slid(slider, before, to)

    def _before_slide(self, slider: _Slider) -> None:
        self.stop.check()
        self._expect_window(slider.window)
        self._sending()

    def _slider_value(self, slider: _Slider) -> float | None:
        value = ax.get(slider.ref, "AXValue")
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _slid(self, slider: _Slider, before: float | None, to: float | None = None) -> float | None:
        """The value once it has changed and stays the same, or as it was when nothing comes."""
        end, last = time.monotonic() + 0.35, before
        while time.monotonic() < end:
            self.stop.wait(0.03)
            now = self._slider_value(slider)
            if now is not None and now != before and (
                    now == last or to is not None and abs(now - to) <= slider.exact):
                return now
            last = now
        return last

    def _step(self, slider: _Slider, value: float, to: float) -> float:
        """Presses "more" or "less". How much one is, is measured, as no app tells it."""
        able, size = ax.actions(slider.ref), 0.0
        for _ in range(6):
            left = to - value
            count = round(abs(left) / size) if size else 1
            action = "AXIncrement" if left > 0 else "AXDecrement"
            if abs(left) <= slider.exact or not count or count > MANY_STEPS or action not in able:
                break
            for _ in range(count):
                self._before_slide(slider)
                if time.monotonic() > slider.until:
                    now = self._slid(slider, None)
                    return value if now is None else now
                slider.sent = True
                if ax.perform(slider.ref, action, PRESS_TIMEOUT) == ax.INVALID_ELEMENT:
                    raise StaleTarget("the slider is gone")
            now = self._slid(slider, value, to)
            if now is None or now == value:
                break
            size, value = abs(now - value) / count, now
        return value

    def _click_track(self, slider: _Slider, handle: Handle, part: float,
                     value: float | None) -> float | None:
        """`part` of the way, 0 to 1. A knob takes up some of the track, so a click may land beside it and
        is corrected."""
        track = self._track(slider, handle)
        if track is None:
            if slider.sent:
                return value
            raise DesktopError("there is no track to click on")
        aim = part
        for _ in range(3):
            at = min(max(aim, 0.0), 1.0)
            x = track.x + 1 + at * (track.w - 2)
            y = track.y + track.h - 1 - at * (track.h - 2)
            x, y = (x, track.center[1]) if track.w > track.h else (track.center[0], y)
            self._before_slide(slider)
            self._click_point(x, y, 1, slider.window)
            slider.sent = True
            now = self._slid(slider, value)
            if now is None or slider.low is None or now == value or time.monotonic() > slider.until:
                return now
            value = now
            off = part - (value - slider.low) / (slider.high - slider.low)
            if abs(off) < 0.005:
                break
            aim = at + off
        return value

    def _track(self, slider: _Slider, handle: Handle) -> Rect | None:
        """Where a slider can be clicked: itself if it is long. Many pages call only the knob a slider;
        then what it lies in, when that is hardly wider than the knob and nothing else."""
        own = ax.frame(slider.ref)
        if own is None:
            return None
        if max(own.w, own.h) >= 3 * min(own.w, own.h) > 0:
            return own
        parent = ax.get(slider.ref, "AXParent")
        around = ax.frame(parent) if parent is not None else None
        if around is None or max(around.w, around.h) < 3 * min(around.w, around.h):
            return None
        kids = ax.get(parent, "AXChildren") or []
        alone = all(kid == slider.ref for kid in kids)
        thin = min(around.w, around.h) <= 2 * min(own.w, own.h)
        return around if alone and thin and around.contains(*own.center) else None

    def _scroll_area(self, ref: Any) -> Rect | None:
        for _ in range(macos_read.MAX_DEPTH):
            if ref is None:
                return None
            if ax.get(ref, "AXRole") in ("AXScrollArea", "AXWebArea"):
                return ax.frame(ref)
            ref = ax.get(ref, "AXParent")
        return None

    # --- typing ---------------------------------------------------------------------------------

    def _ready_to_type(
        self, window_key: str | None, *, ref: Any = None, after_click: bool = False, dismiss: bool = False,
    ) -> tuple[Front, Any]:
        """The front window and focused element, once it is certain keys may go there."""
        self.stop.check()
        front = self._expect_window(None if after_click else window_key, spotlight=True)
        moved = after_click and bool(window_key) and front.key != window_key
        if moved and front.pid != int(window_key.split(":")[0]):
            raise StaleTarget("another app is in front now")
        if not isinstance(front, Spotlight) and ax.frontmost_pid() == os.getpid():
            self._activate(front.pid)
            front = self._expect_window(front.key)
        if ax.secure_input():
            raise DesktopError("a password is being typed somewhere; keys are off limits")
        if isinstance(front, Spotlight):
            focus = front.focus
            if focus is None or ref is not None and focus != ref:
                raise StaleTarget("could not verify where Spotlight has the keyboard")
            if front.secure_field:
                raise DesktopError("a password field has focus")
            if not dismiss and not front.editable_search:
                raise StaleTarget("the Spotlight search field does not have the keyboard")
        else:
            focus = ax.get(front.app, "AXFocusedUIElement")
            if ref is not None and focus != ref:
                if moved or focus is not None or not ax.get(ref, "AXFocused"):
                    raise StaleTarget("something else has the keyboard now")
                focus = ref
            if focus is not None and ax.get(focus, "AXSubrole") == "AXSecureTextField":
                raise DesktopError("a password field has focus")
        return front, focus

    def _activate(self, pid: int) -> None:
        """Our panel has the keyboard; hand it back to the app the user means."""
        ax.put(ax.app_element(pid), "AXFrontmost", True)
        if not self._wait_for(lambda: ax.frontmost_pid() == pid, 1):
            raise DesktopError("the app could not be brought to the front")

    def _wait_for(self, condition: Callable[[], bool], seconds: float) -> bool:
        end = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > end:
                return False
            self.stop.wait(0.02)
        return True

    @_pooled
    def set_text(self, element: Element, text: str) -> None:
        """Types rather than setting AXValue: that changes what is shown without the app noticing
        in web pages, Electron and many native forms."""
        self.stop.check()
        if element.secure:
            raise DesktopError("this is a password field")
        if element.role not in ("textfield", "textarea", "combobox"):
            raise DesktopError(f"text cannot be typed into a {element.role}")
        handle = self._verify(element, spotlight=True)
        ref = handle.ref
        _, attrs = ax.get_many(ref, ["AXSubrole", "AXRole"])
        if attrs.get("AXSubrole") == "AXSecureTextField":
            raise DesktopError("this is a password field")
        if attrs.get("AXRole") == "AXPopUpButton":
            raise DesktopError("this is a list to choose from, not a text field")
        window, sent = handle.window_key, False
        app = ax.app_element(int(window.split(":")[0]) if window else ax.pid_of(ref))
        if not _has_focus(app, ref):
            if isinstance(self._expect_window(window, spotlight=True), Spotlight):
                self._ready_to_type(window, ref=ref)
            else:
                ax.put(ref, "AXFocused", True)
                if not self._wait_for(lambda: _has_focus(app, ref), 0.3):
                    sent = self._press_field(element)
                    if not (sent and self._wait_for(lambda: _has_focus(app, ref), 0.5)):
                        if sent and self._something_opened(window):
                            raise Uncertain(f"pressed {element.name!r} and something else opened")
                        try:
                            self._click_point(*handle.point, 1, window, target=handle)
                        except DesktopError as error:
                            if sent:
                                raise Uncertain(f"pressed {element.name!r} but it did not take focus: {error}") from error
                            raise
                        sent = True
                        if not self._wait_for(lambda: _has_focus(app, ref), 0.5):
                            raise Uncertain(f"clicked {element.name!r} but it did not take focus")
        single_line = element.role != "textarea"
        text = clean_single_line(text) if single_line else text
        try:
            # Leaving a password field ends secure input a moment later.
            if not self._wait_for(lambda: not ax.secure_input(), 0.3):
                raise DesktopError("a password is being typed somewhere; keys are off limits")
            before = ax.get(ref, "AXValue")
            front, _ = self._ready_to_type(window, ref=ref, after_click=sent)
            window = front.key
            if before:
                sent |= self._select_all(ref, before, window)
            if text:
                self._type(text, front, ref, checked=not before)
            elif before:
                self._press_key(DELETE, window, ref=ref)
        except DesktopError as error:
            if sent:
                raise Uncertain(f"stopped halfway: {error}") from error
            raise
        status = "unavailable"
        current: Any = None
        became_secure = False
        before_text = "" if before is None else str(before)

        def check() -> bool:
            nonlocal current, status, became_secure
            if ax.get(ref, "AXSubrole") == "AXSecureTextField":
                became_secure = True
                current, status = None, "unavailable"
                return True
            current = ax.get(ref, "AXValue")
            if isinstance(front, Spotlight):
                if (current is None or not isinstance(current, (str, int, float))
                        or isinstance(current, bool) or _is_masked(str(current))):
                    status = "unavailable"
                else:
                    status = "confirmed" if str(current) == text else "mismatch"
            else:
                status = _check_value(current, before_text, text)
            return status == "confirmed"

        if not self._wait_for(check, 0.5) or became_secure:
            if became_secure:
                raise Uncertain(
                    f"typed into {element.name!r}, but it became a password field "
                    "and could not be checked"
                )
            if status == "unavailable":
                if current is None:
                    raise Uncertain(f"typed into {element.name!r}, but could not read back its value")
                if isinstance(current, str) and _is_masked(current):
                    raise Uncertain(
                        f"typed into {element.name!r}, but its value is masked "
                        "and could not be checked"
                    )
                raise Uncertain(f"typed into {element.name!r}, but could not verify its value")
            if not text:
                raise Uncertain(f"tried to clear {element.name!r}, but it still has text")
            if current == "":
                raise Uncertain(f"typed into {element.name!r} but it still looks empty")
            raise Uncertain(
                f"typed into {element.name!r}, but something else is in it now, "
                "maybe with the old text"
            )

    def _press_key(self, pressed: Press, window_key: str | None, *, ref: Any = None) -> None:
        if pressed == SHOW_SPOTLIGHT:
            self.stop.check()
            shown = self._front()
            if isinstance(shown, Spotlight):
                self._seen_window = shown.key
                return
        front, _ = self._ready_to_type(window_key, ref=ref, dismiss=pressed == ESCAPE)
        if isinstance(front, Spotlight):
            if pressed == SHOW_SPOTLIGHT:
                return
            if pressed not in (ESCAPE, DELETE, parse_combo("cmd+a", self._layout)):
                raise DesktopError("use Spotlight to search, then choose a result yourself")
            self._sending(front)
            macos_input.press(pressed, self.stop, pid=front.pid)
        else:
            self._sending()
            macos_input.press(pressed, self.stop)

    def _select_all(self, ref: Any, value: Any, window_key: str) -> bool:
        """Whether that took a key press."""
        ax.put(ref, "AXSelectedTextRange", ax.make_range(0, utf16_len(str(value))))
        wanted = len(str(value).strip())
        if self._wait_for(lambda: len(ax.get(ref, "AXSelectedText") or "") >= wanted, 0.15):
            return False
        self._press_key(parse_combo("cmd+a", self._layout), window_key, ref=ref)
        return True

    @_pooled
    def caret_to_end(self, element: Element) -> None:
        """Nothing is sent. An app that doesn't take it leaves the caret where it was."""
        self.stop.check()
        handle = element.handle
        ref = handle.ref
        if isinstance(self._expect_window(handle.window_key, spotlight=True), Spotlight):
            self._ready_to_type(handle.window_key, ref=ref)
        if not element.secure and (value := ax.get(ref, "AXValue")):
            ax.put(ref, "AXSelectedTextRange", ax.make_range(utf16_len(str(value)), 0))

    @_pooled
    def type_text(self, text: str) -> None:
        front, focus = self._ready_to_type(self._seen_window)
        role = ax.get(focus, "AXRole") if focus is not None else ""
        single_line = role in ("AXTextField", "AXComboBox")
        self._type(clean_single_line(text) if single_line else text, front, focus)

    @_pooled
    def type_keys(self, text: str) -> None:
        try:
            keys = [parse_combo("space" if c == " " else "plus" if c == "+" else c, self._layout) for c in text]
        except ValueError as error:
            raise DesktopError(str(error)) from None
        # `_seen_window` is forgotten after the first key, so it is kept here for the others.
        window = self._seen_window or self._front().key
        for i, (char, pressed) in enumerate(zip(text, keys, strict=True)):
            try:
                _, focus = self._ready_to_type(window)
                if focus is not None and ax.get(focus, "AXRole") in EDITABLE_ROLES:
                    raise DesktopError("a text field has the keyboard")
            except DesktopError as error:
                if i:
                    raise Uncertain(f"stopped before “{char}”, key {i + 1}: {error}") from error
                raise
            if char.isupper():  # the layout knows small letters and capitals as different keys
                pressed = pressed._replace(flags=pressed.flags | SHIFT)
            self._sending()
            macos_input.press(pressed, self.stop)
            self.stop.wait(0.03)  # a game may drop keys that come at once

    def _type(self, text: str, front: Front, focus: Any, *, checked: bool = False) -> None:
        """Check the keyboard target before each piece, reusing an immediately preceding check."""
        window_key = front.key
        if isinstance(front, Spotlight):
            text = clean_single_line(text)
        for i, chunk in enumerate(typing_chunks(text)):
            try:
                if i or not checked or isinstance(front, Spotlight):
                    front, current = self._ready_to_type(window_key, ref=focus)
                    if current != focus:
                        raise StaleTarget("something else has the keyboard now")
            except DesktopError as error:
                if i:
                    raise Uncertain(f"stopped while typing: {error}") from error
                raise
            self._sending(front)
            if isinstance(front, Spotlight):
                macos_input.type_chunk(chunk, self.stop, pid=front.pid)
            elif chunk == "\n":
                # Plain Return would send the message in most chat apps.
                macos_input.press(RETURN._replace(flags=SHIFT), self.stop)
            else:
                macos_input.type_chunk(chunk, self.stop)

    @_pooled
    def key(self, combo: str) -> None:
        try:
            pressed = parse_combo(combo, self._layout)
        except ValueError as error:
            raise InvalidKeyCombo(str(error)) from None
        if pressed != parse_combo("cmd+q", self._layout) or not self._quit():
            self._press_key(pressed, self._seen_window)

    def _quit(self) -> bool:
        """As from the Dock, because Chrome wants cmd+q held down. The app still asks about unsaved
        work. False when it can't be done that way; Finder isn't meant to be quit at all."""
        front, _ = self._ready_to_type(self._seen_window)
        if isinstance(front, Spotlight):
            return False
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(front.pid)
        return app is not None and self._terminate(app)

    def _terminate(self, app: Any) -> bool:
        """Asks a running app to quit, never by force. False when it wasn't asked. Not with cmd+q: Chrome may only answer
        that with "Hold ⌘Q to Quit" and stay open."""
        if app.bundleIdentifier() == "com.apple.finder":
            return False
        self._sending()
        return bool(app.terminate())

    def _instances(self, target: AppRef) -> list[Any]:
        """The list is only updated while a run loop turns, so whether each process is still there is asked too."""
        found = NSRunningApplication.runningApplicationsWithBundleIdentifier_(target.app_id)
        return [a for a in found if not a.isTerminated() and _alive(a.processIdentifier())]

    @_pooled
    def running(self, app: AppRef) -> int:
        return len(self._instances(app))

    @_pooled
    def quit(self, app: AppRef) -> None:
        self.stop.check()
        found = self._instances(app)
        if len(found) != 1 or found[0].processIdentifier() == os.getpid():
            raise DesktopError(f"{app.name} can't be closed")
        # A renamed copy can share the bundle ID without sharing the vetted name.
        bundle = found[0].bundleURL()
        if not bundle or Path(str(bundle.path())).stem != app.name:
            raise DesktopError(f"{app.name} is not the running app")
        self.stop.check()
        if not self._terminate(found[0]):
            raise DesktopError(f"{app.name} did not take the request to quit")

    # --- apps and menus -------------------------------------------------------------------------

    @_pooled
    def resolve_app(self, name: str) -> AppRef:
        if macos_apps.looks_like_path_or_scheme(name):
            raise DesktopError("only apps and http(s) addresses can be opened")
        # The system knows this one at once, so the other apps needn't be looked through.
        bundle = macos_apps.default_browser() if macos_apps.norm(name) == "default browser" else None
        if bundle is None:
            apps = macos_apps.installed(self._app_folders)
            try:
                bundle = apps[macos_apps.match_app(name, apps)]
            except macos_apps.Several as error:
                raise SeveralApps(str(error)) from None
            except macos_apps.NoMatch as error:
                raise DesktopError(str(error)) from None
        # The file name, unlike the one Finder shows, is the same in every language.
        if not (app_id := macos_apps.bundle_id(bundle)):
            raise DesktopError(f"{bundle.stem} is not installed")
        return AppRef(bundle.stem, app_id, macos_apps.is_browser(bundle), macos_apps.names(bundle))

    @_pooled
    def open(self, target: AppRef | str, browser: AppRef | None = None) -> None:
        self.stop.check()
        url = ""
        if isinstance(target, str):
            if not (url := macos_apps.web_url(target) or ""):
                target = self.resolve_app(target)
            elif browser is None:
                self._sending()
                if not macos_apps.open_url(url):
                    raise DesktopError(f"could not open {url}")
                return
            else:
                target = browser
        bundle = next((
            b for b in dict.fromkeys(macos_apps.installed(self._app_folders).values())
            if target.app_id and b.stem == target.name and macos_apps.bundle_id(b) == target.app_id
        ), None)
        if bundle is None:
            raise DesktopError(f"{target.name} is not installed")
        self.stop.check()
        self._sending()
        try:
            pid = macos_apps.launch(bundle, url)
        except TimeoutError as error:
            raise Uncertain(str(error)) from None
        except RuntimeError as error:
            raise DesktopError(str(error)) from None
        if not self._wait_for(lambda: ax.frontmost_pid() == pid, 5):
            raise Uncertain(f"{bundle.stem} started but did not come to the front")
        # A cold start shows its window a little after the app itself is in front.
        self._wait_for(lambda: self._front().window is not None, 3)

    @_pooled
    def menu_items(self) -> list[tuple[str, ...]]:
        front = self._front()
        if isinstance(front, Spotlight):
            return []
        bar = ax.get(front.app, "AXMenuBar")
        if bar is None:
            return []
        deadline = time.monotonic() + 0.8
        out: list[tuple[str, ...]] = []

        def visit(menu_owner: Any, path: tuple[str, ...]) -> None:
            for title, enabled, kids, ref in _menu_entries(menu_owner):
                if time.monotonic() > deadline or len(out) >= 600:
                    return
                if not title or not enabled or title == "Services":
                    continue
                if kids and len(path) < 4:
                    visit(ref, (*path, title))
                else:
                    out.append((*path, title))

        # The first menu is Apple's: shut down, restart, log out. Not something to offer.
        for title, _, _, ref in _menu_entries(bar)[1:]:
            if title:
                visit(ref, (title,))
        return out

    @_pooled
    def menu(self, path: tuple[str, ...]) -> None:
        self.stop.check()
        if len(path) < 2:
            raise DesktopError("a menu command needs a menu and an item")
        front = self._expect_window(self._seen_window)
        owner = ax.get(front.app, "AXMenuBar")
        if owner is None:
            raise DesktopError("this app has no menu bar")
        for depth, wanted in enumerate(path):
            entries = _menu_entries(owner)[1 if depth == 0 else 0:]
            match = [e for e in entries if _menu_norm(e[0]) == _menu_norm(wanted)]
            if not match:
                raise DesktopError(f"no menu item {' > '.join(path[: depth + 1])!r}")
            _, enabled, _, owner = match[0]
            if not enabled:
                raise StaleTarget(f"the menu item {wanted!r} is disabled")
        self._press(owner, front.key)

    # --- permissions ----------------------------------------------------------------------------

    def permissions(self) -> dict[str, bool]:
        microphone = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
            AVFoundation.AVMediaTypeAudio
        )
        return {
            "accessibility": bool(ax.AS.AXIsProcessTrusted()),
            "screen": bool(Quartz.CGPreflightScreenCaptureAccess()),
            "microphone": microphone == AVFoundation.AVAuthorizationStatusAuthorized,
        }


def _number_text(value: float) -> str:
    """Plain decimal text for web numeric inputs, without scientific notation or trailing .0."""
    text = f"{value:.10f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _page_address(ref: Any) -> str:
    return macos_read.url_text(ax.get(ref, "AXURL"))


def _top_window(pid: int, screen: list[macos_read.Surface]) -> int:
    return next((s.id for s in screen if s.pid == pid and s.layer == 0), 0)


def _only_page_is_in(window: Any, roots: list[Node]) -> bool:
    """False under a sheet or another window with a page, and for a split tab: Chromium's front tab may be another page
    then. A bubble over the window, such as the preview of a tab, has no page and doesn't count."""
    with_page = [r for r in roots for _ in macos_read.pages(r)]
    return len(with_page) == 1 and with_page[0].role == "AXWindow" and with_page[0].ref == window


def _menu_items(roots: list[Node]) -> int | None:
    if len(roots) != 1 or roots[0].role != "AXMenu":
        return None
    menu = list(roots[0].walk())
    if any(n.unread for n in menu):
        return None
    # Separators have no name, and are not among the elements either.
    return sum(n.role == "AXMenuItem" and bool(name_of(n, "menuitem")) for n in menu)


def _tabs(front: Front, roots: list[Node]) -> tuple[tuple[str, Rect], ...] | None:
    """None under an open menu or sheet too: the window with the tabs isn't read then."""
    whole = any(r.role == "AXWindow" and r.ref == front.window for r in roots)
    return tab_places(roots) if whole else None


def _web_ready(roots: list[Node]) -> bool:
    page = next((p for r in roots if (p := macos_read.web_area(r))), None)
    return bool(page and page.kids)


def _texts_in(ref: Any, web: bool) -> Iterator[tuple[Any, dict[str, Any]]]:
    """The pieces of text an element is written with, each with its place and words."""
    waiting = deque([(ref, 0)])
    for _ in range(MOST_PIECES):
        if not waiting:
            return
        ref, depth = waiting.popleft()
        got = ax.get_many(ref, ["AXRole", "AXPosition", "AXSize", "AXValue", "AXChildren"])[1]
        if got.get("AXRole") == "AXStaticText":
            yield ref, got
        elif depth < 8:
            kids = got.get("AXChildren") or []
            if web:
                kids, _ = without_copies(ax, ref, got.get("AXRole", ""), kids)
            waiting += [(kid, depth + 1) for kid in kids]


def _text_fragments(refs: tuple[Any, ...]) -> list[tuple[Any, str, Rect]]:
    """Look up only the fragments that contributed to a joined text."""
    pieces = []
    for ref in refs:
        error, got = ax.get_many(ref, ["AXPosition", "AXSize", "AXValue", "AXTitle", "AXDescription"])
        rect = ax.rect_from(got)
        text = next((value for attr in ("AXValue", "AXTitle", "AXDescription")
                     if isinstance(value := got.get(attr), str) and value.strip()), "")
        if error or rect is None or not text:
            raise StaleTarget("it is gone")
        pieces.append((ref, text, rect))
    return pieces


def _hit(root: Any, x: float, y: float) -> Any:
    """What is at a point. Chrome's first answer is a guess from the frames it knows; the right one comes a moment later."""
    last = ax.at(root, x, y)
    for _ in range(3):
        time.sleep(0.03)
        now = ax.at(root, x, y)
        if now == last:
            break
        last = now
    return last


def _inside(line: Rect, seen: Rect) -> bool:
    """Whether a line of text can be seen, up to a hair."""
    return line.y >= seen.y - 3 and line.y + line.h <= seen.y + seen.h + 3


def _upward(ref: Any) -> list[Any]:
    """The element and what it is in, up to the page."""
    out = []
    while ref is not None and len(out) < macos_read.MAX_DEPTH:
        out.append(ref)
        if ax.get(ref, "AXRole") == "AXWebArea":
            break
        ref = ax.get(ref, "AXParent")
    return out


def _union(rects: list[Rect]) -> Rect | None:
    if not rects:
        return None
    x, y = min(r.x for r in rects), min(r.y for r in rects)
    return Rect(
        x, y, max(r.x + r.w for r in rects) - x, max(r.y + r.h for r in rects) - y
    )


_MASK_DOTS = frozenset("•●∙·◦")


def _is_masked(value: str) -> bool:
    stripped = value.strip()
    return bool(stripped) and (
        all(c in _MASK_DOTS for c in stripped)
        or len(stripped) >= 3 and all(c in _MASK_DOTS for c in stripped[:-1])
    )


def _check_value(now: Any, before: str, text: str) -> str:
    """Compare a field's AXValue with what was typed: confirmed, mismatch, or unavailable.

    The app may format numbers ("1,000") or autocomplete what was typed. Absent values and
    masking dots cannot prove the edit succeeded.
    """
    if now is None or not isinstance(now, (str, int, float)) or isinstance(now, bool):
        return "unavailable"
    actual = str(now)
    if _is_masked(actual):
        return "unavailable"
    if not text:
        return "confirmed" if actual == "" else "mismatch"
    if actual == "":
        return "mismatch"
    if actual == text:
        return "confirmed"

    if actual == before:
        return "mismatch"

    def number(value: str) -> str:
        if re.fullmatch(r"[+-]?\d{1,3}([., ])\d{3}(?:\1\d{3})*", value):
            return re.sub(r"[., ]", "", value)
        if re.fullmatch(r"\(\d{3}\) \d{3}-\d{4}", value):
            return re.sub(r"\D", "", value)
        return value

    if number(actual) == number(text):
        return "confirmed"
    # Allow a completion after the typed phrase, but never a retained suffix or extra digits.
    if any(c.isalpha() for c in text) and actual.startswith(text):
        suffix = actual[len(text):]
        if suffix.startswith(" ") and suffix.strip() and suffix.strip() != before.strip():
            return "confirmed"
    return "mismatch"


def _took(now: Any, before: str, text: str) -> bool:
    """Whether a field's AXValue confirms what was typed instead of what was there."""
    return _check_value(now, before, text) == "confirmed"


def _has_focus(app: Any, ref: Any) -> bool:
    focus = ax.get(app, "AXFocusedUIElement")
    return focus == ref or (focus is None and bool(ax.get(ref, "AXFocused")))


def _menu_entries(owner: Any) -> list[tuple[str, bool, bool, Any]]:
    """(title, enabled, has submenu, ref) of what is in a menu bar, menu or menu item."""
    kids = ax.get(owner, "AXChildren") or []
    if len(kids) == 1 and ax.get(kids[0], "AXRole") == "AXMenu":
        kids = ax.get(kids[0], "AXChildren") or []
    out = []
    for ref in kids:
        err, attrs = ax.get_many(ref, ["AXTitle", "AXEnabled", "AXChildren"])
        if not err:
            out.append((
                ax.text(attrs.get("AXTitle")), bool(attrs.get("AXEnabled", True)),
                bool(attrs.get("AXChildren")), ref,
            ))
    return out


def _menu_norm(title: str) -> str:
    return title.casefold().replace("…", "").rstrip(". ")

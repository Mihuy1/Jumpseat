"""Reads the front app's accessibility tree into `Node`s, within a time budget."""
from __future__ import annotations

import os
import re
import time
from collections import defaultdict, deque
from collections.abc import Callable, Collection
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from typing import Any

import Quartz
from AppKit import NSRunningApplication

from ..types import MANY_TEXTS, Rect
from . import macos_ax as ax
from .macos_tree import (
    FOLDING_ROLES,
    LIST_ROLES,
    TEXT_ROLES,
    Node,
    intersect,
    is_shown,
    is_shown_rect,
    role_of,
    without_copies,
)

BUDGET = 0.6  # seconds for one walk; normal windows take well under half of this
MAX_NODES = 3000
MAX_DEPTH = 60  # web pages nest deeply
MENU_LAYER = Quartz.CGWindowLevelForKey(Quartz.kCGPopUpMenuWindowLevelKey)
SPOTLIGHT_ID = "com.apple.Spotlight"
SPOTLIGHT_PATH = "/System/Library/CoreServices/Spotlight.app"

# AXValue is not here on purpose: it is read separately, once the role shows it is not a password.
ATTRIBUTES = [
    "AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXPosition", "AXSize", "AXEnabled",
    "AXChildren", "AXIdentifier", "AXFocused", "AXSelected", "AXPlaceholderValue", "AXHelp",
    "AXTitleUIElement", "AXURL", "AXExpanded",
]
WITH_PARENT = [*ATTRIBUTES, "AXParent"]
VALUE_ROLES = TEXT_ROLES | {
    "AXTextField", "AXTextArea", "AXComboBox", "AXPopUpButton", "AXSlider", "AXIncrementor",
    "AXCheckBox", "AXSwitch", "AXRadioButton", "AXDisclosureTriangle", "AXDateTimeArea",
}
EDITABLE_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXDateTimeArea"}
MAY_BE_PRESSABLE = {"AXGroup", "AXImage", "AXStaticText", "AXGenericElement"}
LONG_TEXT = 5000
ENOUGH_UNSEEN = 50  # things out of view read in one page before the browser is asked what is in view, which takes 2 to 80 ms
MUCH_UNSURE = 400  # found in one page's boxes and rows in view and not, or not yet, seen to be in view: then it is asked too. Hacker News has up to 363
WIDE_ROW = 10  # with more cells, a row can be thinned, its table's size is estimated, and each cell read is checked when acting
BESIDE = 20  # things read on each side of one in view in a box with very many, as several kinds can take turns in it
NEIGHBOURS = 3  # blocks out of view read for each kind in view: as many alike make them cards, see `plain._repeated_cards`
NEIGHBOUR_NODES = 60  # per block
MOST_ASKED_IF_CLOSED = 300  # controls of one walk, about 0.07 ms each
IN_VIEW = {"AXSearchKey": "AXAnyTypeSearchKey", "AXDirection": "AXDirectionNext", "AXResultsLimit": -1, "AXVisibleOnly": True}
TEXTS = {"AXSearchKey": "AXStaticTextSearchKey", "AXDirection": "AXDirectionNext", "AXResultsLimit": MANY_TEXTS,
         "AXVisibleOnly": False}
_Item = tuple[Any, Node | None, Rect | None, int, Node | None]  # waiting to be read: element, parent, clip, depth, the row it is in


@dataclass(slots=True)
class Front:
    """The app and window in front. `window` is None for an app without windows."""

    pid: int
    app: Any
    window: Any
    window_id: int

    @property
    def key(self) -> str:
        return f"{self.pid}:{self.window_id}"


@dataclass(slots=True)
class Spotlight(Front):
    """A Spotlight surface, with keyboard focus only when it can be verified."""

    rect: Rect | None
    focus: Any = None
    attrs: dict[str, Any] | None = None

    @property
    def search_field(self) -> bool:
        return bool(self.attrs and self.attrs.get("AXRole") == "AXTextField"
                    and self.attrs.get("AXEnabled", True)
                    and self.attrs.get("AXSubrole") in ("AXSearchField", "AXSecureTextField"))

    @property
    def secure_field(self) -> bool:
        return bool(self.attrs and self.attrs.get("AXSubrole") == "AXSecureTextField")

    @property
    def editable_search(self) -> bool:
        return self.search_field and not self.secure_field


@dataclass(slots=True)
class Surface:
    """One on-screen window as the window server sees it."""

    pid: int
    id: int
    layer: int
    rect: Rect


def surfaces() -> list[Surface]:
    """On-screen windows, front to back. Includes menus and popovers, which AX hides elsewhere."""
    out = []
    listed = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0
    )
    for w in listed or []:
        b = w["kCGWindowBounds"]
        if w.get("kCGWindowAlpha", 1) > 0:
            out.append(Surface(
                w["kCGWindowOwnerPID"], w["kCGWindowNumber"], w["kCGWindowLayer"],
                Rect(b["X"], b["Y"], b["Width"], b["Height"]),
            ))
    return out


def front(pid: int) -> Front:
    app = ax.app_element(pid)
    err, window = ax.read(app, "AXFocusedWindow")
    if window is None and err != ax.CANNOT_COMPLETE:
        window = ax.get(app, "AXMainWindow")
        if window is None:
            window = next(iter(ax.get(app, "AXWindows") or []), None)
    return Front(pid, app, window, ax.window_id(window) if window is not None else 0)


def spotlight(foreground_pid: int, screen: list[Surface] | None = None) -> Spotlight | None:
    """Spotlight can own the keyboard while the process manager still reports Finder."""
    for running in NSRunningApplication.runningApplicationsWithBundleIdentifier_(SPOTLIGHT_ID):
        url = running.bundleURL()
        if url is not None and url.path() == SPOTLIGHT_PATH:
            break
    else:
        return None
    pid = running.processIdentifier()
    screen = surfaces() if screen is None else screen
    mine = [s for s in screen if s.pid == pid and s.rect.w >= 40 and s.rect.h >= 20]
    if not mine and pid != foreground_pid:
        return None

    app = ax.app_element(pid)
    top = next(iter(mine), None)
    # Keep keyboard input away from the underlying app even during a focus transition.
    pending = Spotlight(pid, app, None, top.id if top else 0, top.rect if top else None)
    if top is None:
        return pending
    focused = ax.get(ax.SYSTEM, "AXFocusedUIElement")
    system_focus = focused is not None and ax.pid_of(focused) == pid
    if not system_focus:
        focused = ax.get(app, "AXFocusedUIElement")
        # A remembered app-local field is insufficient: it must say it has the keyboard.
        if focused is None or ax.pid_of(focused) != pid or not ax.get(focused, "AXFocused"):
            return pending
    error, attrs = ax.get_many(
        focused, ["AXRole", "AXSubrole", "AXEnabled", "AXWindow", "AXPosition", "AXSize"],
    )
    frame = ax.rect_from(attrs)
    if error or not frame or frame.w < 4 or frame.h < 4:
        return pending
    window = attrs.get("AXWindow")
    if window is None:
        window = ax.get(app, "AXFocusedWindow")
    if window is not None and ax.pid_of(window) != pid:
        return pending
    wid = ax.window_id(window if window is not None else focused)
    # If AX cannot give a window number, the field must fall inside exactly one owned surface.
    matching = [s for s in mine if (not wid or s.id == wid) and s.rect.contains(*frame.center)]
    if len(matching) != 1:
        return pending
    surface = matching[0]
    hit = next((s for s in screen if s.pid != os.getpid() and s.rect.contains(*frame.center)), None)
    if hit is None or hit.pid != pid:
        return pending
    return Spotlight(pid, app, window, surface.id, surface.rect, focused, attrs)


def find_roots(at_front: Front, screen: list[Surface]) -> list[tuple[Any, Rect | None]]:
    """What can be used right now, as (element, clip) pairs. An open menu or sheet blocks the
    window under it, so then only that is returned. Popovers and panels come before the window."""
    mine = [s for s in screen if s.pid == at_front.pid]
    menus = [s for s in mine if s.layer == MENU_LAYER]
    if menus:
        found = [(_root_at(at_front.app, s.rect, {"AXMenu", "AXList"}), s.rect) for s in menus]
        found = [(ref, clip) for ref, clip in found if ref is not None]
        if found:
            return found
    if at_front.window is None:
        return []
    window = at_front.window
    if ax.get(window, "AXRole") != "AXSheet":
        for kid in ax.get(window, "AXChildren") or []:
            if ax.get(kid, "AXRole") == "AXSheet":
                window = kid
                break
    roots: list[tuple[Any, Rect | None]] = [(window, ax.frame(window))]
    for s in mine:
        if s.id in (at_front.window_id, ax.window_id(window)):
            break  # everything further back is covered
        if s.rect.w < 40 or s.rect.h < 20 or len(roots) > 3:
            continue
        ref = _root_at(at_front.app, s.rect, {"AXPopover", "AXWindow", "AXSheet"})
        if ref is not None and all(ref != r for r, _ in roots):
            roots.insert(0, (ref, s.rect))
    return roots


def usable_over(at_front: Front, screen: list[Surface]) -> set[int]:
    """Windows of the app over its front one that have something to click in them. A tooltip or the
    preview of a tab has not: it can show what the list leaves out, and nobody wants to click it."""
    found = set()
    for s in screen:
        if s.id == at_front.window_id:
            break
        if s.pid != at_front.pid:
            continue
        ref = _root_at(at_front.app, s.rect, {"AXMenu", "AXList", "AXPopover", "AXWindow", "AXSheet"})
        if ref is None or ref == at_front.window:
            continue
        root, _ = walk(ref, s.rect, deadline=time.monotonic() + 0.2, max_nodes=300)
        if root and any(role_of(n) for n in root.walk()):
            found.add(s.id)
    return found


def _root_at(app: Any, rect: Rect, roles: set[str]) -> Any:
    ref = ax.at(app, *rect.center)
    for _ in range(MAX_DEPTH):
        if ref is None:
            return None
        role = ax.get(ref, "AXRole")
        if role in roles:
            return ref
        ref = ax.get(ref, "AXParent")
    return None


def url_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    absolute = getattr(value, "absoluteString", None)
    return str(absolute() or "") if absolute else ""


def make_node(
    ref: Any, attrs: dict[str, Any], clip: Rect | None, web: bool, in_row: bool = False
) -> Node:
    rect = ax.rect_from(attrs)
    role = ax.text(attrs.get("AXRole"))
    node = Node(
        role=role, subrole=ax.text(attrs.get("AXSubrole")), rect=rect,
        visible=intersect(rect, clip) if rect and clip else rect,
        title=ax.text(attrs.get("AXTitle")), desc=ax.text(attrs.get("AXDescription")),
        placeholder=ax.text(attrs.get("AXPlaceholderValue")), help=ax.text(attrs.get("AXHelp")),
        identifier=ax.text(attrs.get("AXIdentifier")),
        enabled=bool(attrs.get("AXEnabled", True)), focused=bool(attrs.get("AXFocused", False)),
        selected=bool(attrs.get("AXSelected", False)), web=web or role == "AXWebArea", ref=ref,
    )
    if (node.visible or in_row) and role in VALUE_ROLES and not node.secure:
        node.value = read_value(ref, role)
    if node.visible and role in ("AXSlider", "AXIncrementor"):
        read_range(ref, node)
    if role in ("AXLink", "AXRadioButton", "AXWebArea"):
        node.href = url_text(attrs.get("AXURL"))
    if role in ("AXComboBox", "AXPopUpButton") and "AXExpanded" in attrs:
        node.expanded = bool(attrs["AXExpanded"])
    if node.web and attrs.get("AXExpanded"):
        node.open_state = True  # False says nothing by itself, see `_find_closed`
    if role == "AXMenuItem" and ax.get(ref, "AXMenuItemMarkChar"):
        node.value = "✓"
    label = attrs.get("AXTitleUIElement")
    if label is not None and not node.title:
        node.label = ax.text(ax.get(label, "AXValue")) or ax.text(ax.get(label, "AXTitle"))
    if node.visible and role in EDITABLE_ROLES:
        node.editable = not node.secure and ax.settable(ref, "AXValue")
    return node


def read_value(ref: Any, role: str) -> Any:
    size = (ax.get(ref, "AXNumberOfCharacters") or 0) if role == "AXTextArea" else 0
    if size > LONG_TEXT:
        # A terminal's or editor's value is its whole buffer. What is on screen is enough, as long
        # as nobody takes it for everything: the "…" says that there is more.
        shown = ax.get(ref, "AXVisibleCharacterRange")
        if shown is None:
            return None
        location, length = shown[0], min(shown[1], LONG_TEXT)  # a CFRange; this PyObjC gives it as a plain pair
        part = ax.get_param(ref, "AXStringForRange", ax.make_range(location, length))
        return f"{part}…" if isinstance(part, str) else None
    value = ax.get(ref, "AXValue")
    return value if isinstance(value, (str, int, float, bool)) else None


def read_range(ref: Any, node: Node) -> None:
    _, attrs = ax.get_many(ref, ["AXMinValue", "AXMaxValue", "AXValueDescription"])
    low, high = attrs.get("AXMinValue"), attrs.get("AXMaxValue")
    if isinstance(low, (int, float)) and isinstance(high, (int, float)) and low < high:
        node.low, node.high = float(low), float(high)
    node.said = ax.text(attrs.get("AXValueDescription"))


def _measure_list(ref: Any, node: Node) -> None:
    """Selection and length as the app counts them, whatever part of the list is in view."""
    table = node.role in ("AXTable", "AXOutline")
    node.selected_count = ax.count(ref, "AXSelectedRows" if table else "AXSelectedChildren")
    node.row_count = ax.count(ref, "AXRows" if table else "AXChildren")


def _children(ref: Any, role: str, attrs: dict[str, Any]) -> list[Any]:
    kids = list(attrs.get("AXChildren") or [])
    if len(kids) < 30:
        return kids
    if role in ("AXTable", "AXOutline"):
        rows = ax.get(ref, "AXVisibleRows")
        if rows:
            header = ax.get(ref, "AXHeader")
            return ([header] if header is not None else []) + list(rows)
    return list(ax.get(ref, "AXVisibleChildren") or kids)


def walk(
    ref: Any, clip: Rect | None, *, deadline: float, max_nodes: int = MAX_NODES, web: bool = False,
    only: Collection[int] = (),
) -> tuple[Node | None, bool]:
    """Breadth first, so that when time runs out the whole window is known coarsely rather than
    one corner of it in detail. What is in web pages comes last: a long one would leave no time for
    the browser's own tabs and buttons. In a page, what is inside something out of view waits for
    what is in view. `only`: when `ref` is a wide row, the places of the cells to read. Returns the root
    and whether anything was cut off."""
    root: Node | None = None
    queue: deque[_Item] = deque([(ref, None, clip, 0, None)])
    in_pages: deque[_Item] = deque()
    # The rest of rows that are partly in view: a click on a row that lost some of its words is refused, see below.
    rest_of_rows: deque[_Item] = deque()
    # A long page has thousands of boxes squeezed flat out of view. They can't be skipped, as one may hold something in
    # view, but read in their turn they would use up the budget before the links that are seen. Each page, also one in a
    # frame, has its own such queue in `pages`: one that wasn't asked about must not hold up another. This is for the rest.
    later: deque[_Item] = deque()
    # The headers of web tables come after everything else: only what no row gave is read from them, such as a header that
    # stays in view while its row has scrolled away.
    headers: deque[_Item] = deque()
    reordered: set[Node] = set()  # rows whose offscreen cells wait until the visible texts are read
    cells: set[Any] = set()  # cells that a row gave
    unopened: list[Node] = []  # of web pages, with AXExpanded False
    webui_nodes: set[int] = set()  # id(node) inside Chrome's non-web WebUIToolbarWebView
    pages_of: dict[Node, _Page] = {}
    pages: list[_Page] = []
    read: set[Any] = set()
    fetched: dict[Any, dict[str, Any]] = {}  # attributes of things not read yet, from looking for the way to what is in view
    blocks: dict[Node, Node] = {}  # what is out of view in pages: the outermost thing out of view around it
    count = failures = 0
    cut = False
    while True:
        source = queue or in_pages
        if not source:
            in_turn = sorted(pages, key=_Page.turn)
            # Once the browser can tell, look through flat boxes (including spacers between visible rows)
            # before reading the offscreen cells of the first row.
            known = bool(in_turn) and in_turn[0].turn() == 0
            source = (None if known else rest_of_rows) or next((q for p in in_turn if (q := p.waiting())), later) or headers
        if not source:
            break
        if count >= max_nodes or time.monotonic() > deadline or failures >= 2:
            cut = True
            for _, parent, *_ in chain(queue, in_pages, rest_of_rows, later, headers, *(q for p in pages for q in (p.later, p.nearby()))):
                if parent is not None:
                    parent.unread = True
            break
        item = source.popleft()
        ref, parent, clip, depth, row = item
        if cells and ref in cells:
            continue
        # A box can be thinned after its children were queued.
        if source is not headers and parent is not None and parent.places is not None and ref not in parent.places:
            continue
        if parent in pages_of and source is pages_of[parent].later and pages_of[parent].set_aside(item, deadline):
            continue
        if parent is not None and parent.web and parent.role == "AXRow":
            if source is in_pages and parent.places is not None and parent in pages_of and pages_of[parent].in_view(ref) is False:
                rest_of_rows.append(item)
                reordered.add(parent)
                continue
            cells.add(ref)
        err, attrs = 0, fetched.pop(ref, None)
        if attrs is None:
            err, attrs = ax.get_many(ref, ATTRIBUTES)
        if err:
            failures += err == ax.CANNOT_COMPLETE
            if parent is not None:
                parent.unread = True
            continue
        count += 1
        read.add(ref)
        node = make_node(ref, attrs, clip, web or bool(parent and parent.web), row is not None)
        if not node.web and parent is not None:
            in_webui = id(parent) in webui_nodes
            if node.role == "AXButton" and parent.role == "AXRadioButton" and parent.subrole == "AXTabButton":
                node.dom_classes = _dom_classes(ax.get(ref, "AXDOMClassList"))
            elif node.role == "AXGroup" and parent.role == "AXToolbar":
                if in_webui:
                    node.dom_id = ax.text(ax.get(ref, "AXDOMIdentifier"))
                else:
                    node.dom_classes = _dom_classes(ax.get(ref, "AXDOMClassList"))
                    in_webui = "WebUIToolbarWebView" in node.dom_classes
            if in_webui:
                webui_nodes.add(id(node))
        if node.web and "AXExpanded" in attrs and not attrs["AXExpanded"]:
            unopened.append(node)
        if parent is None:
            root = node
        else:
            parent.kids.append(node)
        if node.secure or depth >= MAX_DEPTH or node.role == "AXMenuBar" or (parent and node.role == "AXMenu"):
            continue
        if node.role in LIST_ROLES:
            _measure_list(ref, node)
        has_size = node.rect is not None and node.rect.w > 1 and node.rect.h > 1
        if has_size and clip and node.visible is None and row is None:
            continue  # scrolled out of view, and so is everything in it
        # A row half in view keeps its full name, or it would look like another row later.
        if row is None and node.role == "AXRow":
            row = node
        inner = node.visible if node.role in ("AXScrollArea", "AXWebArea") and has_size else clip
        if node.web:
            kids, header = without_copies(ax, ref, node.role, list(attrs.get("AXChildren") or []), node.row_count)
            page = _Page(node, inner, read, blocks, fetched) if node.role == "AXWebArea" else pages_of.get(parent)
            if page is not None:
                pages_of[node] = page
                if node.role == "AXWebArea":
                    pages.append(page)
            # Chrome squeezes what is above the view to a line at its top edge, which is not in view either.
            in_view = is_shown(node)
            if not in_view:
                blocks[node] = blocks.get(parent, node)
            out_of_view = page.later if page else later
            waiting = in_pages if in_view else rest_of_rows if row and is_shown(row) else out_of_view
            if only and node is root:
                node.places = {kids[i]: i for i in only if i < len(kids)}
            elif page is not None:
                # In a row only its own cells may be left out, or it could not be known again.
                # A flat table gives us one row at a time. Estimate its size before spending the budget on the first row.
                rows = parent.row_count if row is node and parent and len(kids) > WIDE_ROW else None
                # Things from `later` and the page itself were never counted as unsure.
                seen = in_view and node.role != "AXWebArea" and (source is in_pages or source is rest_of_rows)
                page.found(node, kids, seen, waiting is not out_of_view, in_view and row in (None, node), deadline, rows)
            # Even without a search the shortened name can miss a change in a later cell.
            if node.role == "AXRow" and len(kids) > WIDE_ROW and node.places is None:
                node.places = {kid: i for i, kid in enumerate(kids)}
            kept = kids if node.places is None else node.places
            if source is rest_of_rows and waiting is rest_of_rows:
                # Finish the cells of one row before the next. An incomplete row cannot be acted on.
                waiting.extendleft((kid, node, inner, depth + 1, row) for kid in reversed(kept))
            else:
                waiting.extend((kid, node, inner, depth + 1, row) for kid in kept)
            if header is not None:
                headers.append((header, node, inner, depth + 1, row))
        else:
            queue += [(kid, node, inner, depth + 1, row) for kid in _children(ref, node.role, attrs)]
    for line in reordered:
        line.kids.sort(key=lambda kid: line.places[kid.ref])
    if root is not None:
        _show_links(root)
        _find_pressable(root, deadline)
        if failures < 2:  # it takes a few ms, and long pages, which use up the time, are where it matters most
            _find_closed(unopened, max(deadline, time.monotonic() + 0.03))
    return root, cut


class _Page:
    """Which things are read in one web page. A flat box may hold something in view, but a long page has thousands of them,
    and a table can have as many cells beside the view. So once much was read out of view, or much is waiting, the browser is
    asked what is in view, and then only what leads to that is read. Without an answer that can be trusted, everything is."""

    def __init__(self, node: Node, clip: Rect | None, read: set[Any], blocks: dict[Node, Node],
                 fetched: dict[Any, dict[str, Any]]) -> None:
        self._node, self._clip, self._read, self._blocks, self._fetched = node, clip, read, blocks, fetched
        self.later: deque[_Item] = deque()  # in what is out of view
        self._aside: deque[_Item] = deque()  # from `later`, leading to nothing in view. Once `_left` is known, only what is to be read
        self._unsure = 0  # things found, other than in `later`, without those seen to be in view
        self._unseen = 0  # things read from `later`
        self._asked = False
        self._boxes: list[tuple[Node, list[Any]]] = []  # in view, found before the browser was asked
        self._way: set[Any] | None = None  # to what is in view and was not read yet, from the last thing read. None: not known
        self._left: dict[Node, int] | None = None  # blocks still read as neighbours, and how much of each

    def found(
        self, node: Node, kids: list[Any], seen: bool, soon: bool, may_thin: bool, deadline: float, rows: int | None,
    ) -> None:
        """`node` was read, and `kids` are in it. `seen`: it was counted as unsure, and is in view. `soon`: `kids` don't go
        to `later`."""
        if self._asked:
            if may_thin and self._way is not None:
                self._thin(node, kids, self._way)
            return
        if may_thin:
            self._boxes.append((node, kids))
        self._unsure += len(kids) * soon - seen
        if self._unsure >= MUCH_UNSURE or (may_thin and rows and rows * len(kids) >= MUCH_UNSURE):
            self._ask(deadline)

    def _thin(self, node: Node, kids: list[Any], way: set[Any]) -> None:
        """Of the things in a box, leaves those that were read, that are or lead to something in view, and a few beside each.
        In a row the first ones too: they often say what it is about."""
        if node.role == "AXRow" and len(kids) <= WIDE_ROW:
            return
        # Every extra column can cost dozens of cells and their texts across the visible rows.
        first, beside = (3, 1) if node.role == "AXRow" else (0, BESIDE)
        read = {kid.ref: is_shown(kid) for kid in node.kids}
        keep = {i + by for i, kid in enumerate(kids) if kid in way or read.get(kid) for by in range(-beside, beside + 1)}
        keep.update(range(first))
        if not keep.issuperset(range(len(kids))):
            node.places = {kid: i for i, kid in enumerate(kids) if i in keep or kid in read}

    def turn(self) -> int:
        """Which page is read first: what may lead to something in view, then pages that can still be asked about, then
        neighbours, and last pages without an answer, which can take all the time there is."""
        if self._way is None:
            return 3 if self._asked else 1
        return 0 if self.later else 2

    def waiting(self) -> deque[_Item]:
        return self.later or self.nearby()

    def nearby(self) -> deque[_Item]:
        """What is read of the neighbours. They are chosen at the first call, so only once what is in view was read."""
        if self._left is None and self._aside:
            self._left = dict.fromkeys(self._neighbours(), NEIGHBOUR_NODES)
            self._aside = deque(item for item in self._aside if self._take(item))
        return self._aside

    def in_view(self, ref: Any) -> bool | None:
        """Whether this leads to something visible. Unknown without a reliable answer."""
        return None if self._way is None else ref in self._way

    def set_aside(self, item: _Item, deadline: float) -> bool:
        """Whether this thing from `later` leads to nothing in view. Then it is read after the rest, if it is in a neighbour."""
        self._unseen += 1
        if self._unseen >= ENOUGH_UNSEEN:
            self._ask(deadline)
        if self.in_view(item[0]) is not False:
            return False
        if self._left is None or self._take(item):
            self._aside.append(item)
        return True

    def _take(self, item: _Item) -> bool:
        """Whether this is in a neighbour of which not enough was taken yet."""
        block = self._blocks[item[1]]
        if not self._left.get(block):
            return False
        self._left[block] -= 1
        return True

    def _ask(self, deadline: float) -> None:
        if not self._asked:
            now = time.monotonic()
            # The other half of the time is for reading what is found.
            self._asked, self._way = True, self._find_way(now + (deadline - now) / 2)
            if self._way is not None:
                for box in self._boxes:
                    self._thin(*box, self._way)
            self._boxes.clear()

    def _find_way(self, deadline: float) -> set[Any] | None:
        if time.monotonic() > deadline:
            return None
        found = ax.get_param(self._node.ref, "AXUIElementsForSearchPredicate", IN_VIEW)
        if found is None or (not found and is_shown(self._node)):
            return None
        way: set[Any] = set()
        for ref in set(found) - self._read:
            if time.monotonic() > deadline:
                return None
            attrs = self._attributes(ref)
            rect = ax.rect_from(attrs)
            if rect is None:
                return None
            # The browser also names boxes that are flat.
            if not is_shown_rect(intersect(rect, self._clip) if self._clip else rect):
                continue
            way.add(ref)
            ref = attrs.get("AXParent")
            for _ in range(MAX_DEPTH):
                if ref in way:
                    break
                if ref is None or time.monotonic() > deadline:
                    return None
                way.add(ref)
                if ref in self._read:
                    break
                ref = self._attributes(ref).get("AXParent")
            else:
                return None
        return way

    def _attributes(self, ref: Any) -> dict[str, Any]:
        """All that `walk` needs of a thing not read yet, and its parent. `walk` reads what is on the way next, and takes
        them from here instead of asking again. An answer without a frame isn't kept: `walk` then asks for itself."""
        if (known := self._fetched.get(ref)) is not None:
            return known
        err, attrs = ax.get_many(ref, WITH_PARENT)
        if not err and ax.rect_from(attrs) is not None:
            self._fetched[ref] = attrs
        return attrs

    def _neighbours(self) -> set[Node]:
        """The blocks out of view that are nearest to one in view, with the same parent and of the same kind."""
        found: set[Node] = set()
        for parent in self._node.walk():
            if parent in self._blocks:
                continue
            alike: dict[tuple[str, str], list[int]] = defaultdict(list)
            for i, kid in enumerate(parent.kids):
                if not role_of(kid, parent):
                    alike[kid.role, kid.subrole].append(i)
            for places in alike.values():
                shown = [i for i in places if is_shown(parent.kids[i])]
                hidden = [i for i in places if parent.kids[i] in self._blocks]
                if shown:
                    hidden.sort(key=lambda i: min(abs(i - s) for s in (shown[0], shown[-1])))
                    found.update(parent.kids[i] for i in hidden[:NEIGHBOURS])
        return found


def _show_links(root: Node) -> None:
    """A link laid over a whole card has the frame of its headline only. With that out of view, what is seen of the link is
    what is seen of the things in it, such as the empty box over the photo."""
    for node in root.walk():
        if node.web and node.visible is None and role_of(node) in ("link", "button"):
            seen = [n.visible for n in node.walk() if n.visible]
            node.visible = max(seen, key=lambda r: r.w * r.h, default=None)


def _find_pressable(root: Node, deadline: float) -> None:
    """Web pages and custom views make plain groups, images and generic elements clickable. Asking for
    the actions costs a round trip, so only ask about small ones that hold no control of their own."""
    asked = 0

    def visit(node: Node) -> bool:
        """Whether there is a control in here."""
        nonlocal asked
        inside = False
        for kid in node.kids:
            inside |= visit(kid)
        if role_of(node):
            return True
        # A post or card can be clickable as a whole although it holds links and buttons.
        article = node.web and node.subrole == "AXDocumentArticle" and node.visible is not None
        if article and asked < 150 and time.monotonic() < deadline:
            asked += 1
            node.pressable = "AXPress" in ax.actions(node.ref)
            return inside or node.pressable
        if inside or node.role not in MAY_BE_PRESSABLE or node.visible is None:
            return inside
        plain_text = node.role == "AXStaticText"
        too_big = node.rect.w * node.rect.h > 200_000
        if too_big or (plain_text and not node.web) or not (node.desc or node.web or node.title):
            return False
        if asked < 150 and time.monotonic() < deadline:
            asked += 1
            node.pressable = "AXPress" in ax.actions(node.ref)
        return node.pressable

    visit(root)


def _find_closed(unopened: list[Node], deadline: float) -> None:
    """Chromium's AXExpanded is False for everything, so it means "closed" only when the element names the attribute,
    which costs a round trip. Those not asked in time stay unknown."""
    found = [(role, n) for n in unopened if n.visible and (role := role_of(n)) in FOLDING_ROLES]
    found.sort(key=lambda pair: pair[0] == "link")  # links are many and seldom fold anything
    for _, node in found[:MOST_ASKED_IF_CLOSED]:
        if time.monotonic() > deadline:
            return
        if "AXExpanded" in ax.attribute_names(node.ref):
            node.open_state = False


# --- Chromium and Electron build their tree only when asked -------------------------------------

_CHROMIUM = (
    "com.google.chrome", "org.chromium.", "com.microsoft.edgemac", "com.brave.browser",
    "company.thebrowser.", "com.operasoftware.", "com.vivaldi.",
)


class WebAccess:
    """Switches accessibility on in Chromium-based apps, and back off for browsers, where the flag
    they listen to (AXEnhancedUserInterface) also makes window managers misbehave."""

    def __init__(self) -> None:
        self._seen: set[int] = set()
        self._changed: dict[int, Any] = {}

    def enable(self, pid: int, app: Any) -> bool:
        """True when it was just switched on, so the tree needs a moment to appear."""
        if pid in self._seen:
            return False
        self._seen.add(pid)
        running = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if running is None or running.bundleURL() is None:
            return False
        bundle_id = (running.bundleIdentifier() or "").lower()
        if bundle_id.startswith(_CHROMIUM):
            if ax.get(app, "AXEnhancedUserInterface"):
                return False
            # Chromium reports an error for this call although it takes effect.
            ax.put(app, "AXEnhancedUserInterface", True)
            self._changed[pid] = app
            return True
        frameworks = Path(running.bundleURL().path()) / "Contents/Frameworks"
        if (frameworks / "Electron Framework.framework").exists():
            return ax.put(app, "AXManualAccessibility", True) == ax.OK
        return False

    def restore(self) -> None:
        for app in self._changed.values():
            ax.put(app, "AXEnhancedUserInterface", False)
        self._changed.clear()
        self._seen.clear()


# Chrome's "Tab search" is a page of its own beside the website.
TAB_LIST = re.compile(
    r"(?:chrome|chromium|brave|edge|opera|vivaldi)://"
    r"(?:tab-search|organizer-panel|tab-strip)(?:\.top-chrome)?(?:[/?#]|$)",
    re.IGNORECASE,
)


def mark_tab_lists(roots: list[Node], address: Callable[[Any], str]) -> None:
    for page in (p for root in roots for p in pages(root)):
        if TAB_LIST.match(page.href or address(page.ref)):
            for node in page.walk():
                node.tab_list = True


# Safari's own name for it, in every language.
SAFARI_ADDRESS = "WEB_BROWSER_ADDRESS_AND_SEARCH_FIELD"


def pages(root: Node) -> list[Node]:
    """The web pages in view, without the frames inside them. Two when a browser shows them side
    by side."""
    if root.role == "AXWebArea" and root.visible:
        return [root]
    return [page for kid in root.kids for page in pages(kid)]


def find_pages(window: Any, deadline: float) -> tuple[list[Node], bool]:
    """Pages of a window that was read without any: a menu or sheet over it is read alone. Second,
    whether it is certain that there is none: Safari's start page isn't a page, and its address
    field is empty then."""
    if ax.get(window, "AXRole") == "AXSheet":
        window = ax.get(window, "AXParent")
    found: list[Node] = []
    empty = False
    clip = ax.frame(window) if window is not None else None
    queue = deque([window] if clip else [])
    while queue:
        if time.monotonic() > deadline:
            return found, False
        ref = queue.popleft()
        err, attrs = ax.get_many(
            ref, ["AXRole", "AXPosition", "AXSize", "AXChildren", "AXIdentifier"])
        if err:
            if err == ax.CANNOT_COMPLETE:
                return found, False
            continue
        role, rect = attrs.get("AXRole"), ax.rect_from(attrs)
        if role == "AXWebArea" and rect and (visible := intersect(rect, clip)):
            found.append(Node(role, rect, visible, ref=ref))
            continue
        if attrs.get("AXIdentifier") == SAFARI_ADDRESS:
            empty = ax.get(ref, "AXValue") == ""
        queue.extend(attrs.get("AXChildren") or [])
    return found, empty and not found


def web_area(root: Node) -> Node | None:
    areas = [n for n in root.walk() if n.role == "AXWebArea" and n.visible]
    return max(areas, key=lambda n: n.visible.w * n.visible.h, default=None)


def _main_page(roots: list[Node]) -> Node | None:
    found = (page for root in roots for page in pages(root))
    return max(found, key=lambda n: n.visible.w * n.visible.h, default=None)


def texts(roots: list[Node], deadline: float) -> int | None:
    """Pieces of text in the page, also out of view: how much of it there is. Exact only below `MANY_TEXTS`,
    and when there was time to ask the browser."""
    page = _main_page(roots)
    if page is None:
        return None
    count = sum(n.role == "AXStaticText" for n in page.walk())
    if count >= MANY_TEXTS or time.monotonic() > deadline:
        return count
    return max(count, len(ax.get_param(page.ref, "AXUIElementsForSearchPredicate", TEXTS) or []))


def _dom_classes(value: Any) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or value is None:
        return ()
    try:
        return tuple(text for item in value if (text := ax.text(item)))
    except TypeError:
        return ()


def _is_webui_reload(node: Node, in_webui: bool, in_reload: bool) -> tuple[bool, bool]:
    if node.web:
        return False, False
    webui = in_webui or (node.role == "AXGroup" and "WebUIToolbarWebView" in node.dom_classes)
    reload = in_reload or (webui and node.role == "AXGroup" and node.dom_id == "reload")
    return webui, reload


SAFARI_LOADING = "BrowserView?IsPageLoaded=false"  # followed by the web view process ID
STOPS = "stop loading"  # fallback for classic toolbars where the reload button's name stays "Reload"


def loading(roots: list[Node]) -> bool | None:
    """Whether a browser is still loading its page. None when it doesn't say. In Chrome's WebUI toolbar the reload
    control is an AXPopUpButton at rest and an AXButton while loading (including before the server answers), in every
    language. Safari says it in the identifier of the native group around the main page. Elsewhere, AXLoaded knows
    every language once the new page answers, and the English tooltip covers the gap before it where available."""
    page = _main_page(roots)
    waiting = [
        (node, False, False) for root in roots if root.role != "AXWebArea" and not root.web for node in root.kids
    ]
    while waiting:
        node, in_webui, in_reload = waiting.pop()
        if node.role == "AXWebArea" or node.web:
            continue
        in_webui, in_reload = _is_webui_reload(node, in_webui, in_reload)
        if in_reload and node.role == "AXButton" and node.enabled:
            return True
        if node.help.casefold().startswith(STOPS):
            return True
        # A read can find Safari's view before it has read the web area.
        if (node.role == "AXGroup" and node.identifier.partition("&")[0] == SAFARI_LOADING
                and (page in pages(node) or (page is None and node.visible is not None))):
            return True
        waiting.extend((kid, in_webui, in_reload) for kid in node.kids)
    loaded = ax.get(page.ref, "AXLoaded") if page else None
    return None if loaded is None else not loaded

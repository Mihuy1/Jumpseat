"""The nodes of an accessibility tree, and what can be told from them: roles, names, order, lists and tabs.

Pure code: no macOS imports, so all the judgement about them is testable anywhere. `macos_read`
produces the nodes, and `plain` makes the elements of the Screen list from them.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from ..types import PICTURE, Element, ListInfo, Rect, number

MAX_NAME = 120
MAX_VALUE = 2000
MAX_FULL = 4000  # characters of one long text of a page, see `Element.full`
READABLE = 8  # points; of a text in a page that shows less than this, nothing can be read

ROLES = {
    "AXButton": "button",
    "AXMenuButton": "button",
    "AXDisclosureTriangle": "button",
    "AXColorWell": "button",
    "AXDockItem": "button",
    "AXCheckBox": "checkbox",
    "AXSwitch": "checkbox",
    "AXRadioButton": "radio",
    "AXPopUpButton": "combobox",
    "AXComboBox": "combobox",
    "AXTextField": "textfield",
    "AXTextArea": "textarea",
    "AXDateTimeArea": "textfield",
    "AXLink": "link",
    "AXRow": "row",
    "AXMenuItem": "menuitem",
    "AXMenuBarItem": "menuitem",
    "AXSlider": "slider",
    "AXIncrementor": "slider",
}
INPUTS = {"textfield", "textarea", "combobox", "slider"}
# Those of web pages that may say open or closed. Not dropdowns: "closed" would make a model open one before
# `select_option`, or click a search field that has suggestions.
FOLDING_ROLES = {"button", "link", "row", "checkbox"}

TEXT_ROLES = {"AXStaticText", "AXHeading"}
# Scroll bars and window controls are noise in the list; keys and scrolling cover them.
IGNORED_ROLES = {
    "AXScrollBar", "AXSplitter", "AXValueIndicator", "AXGrowArea", "AXRuler", "AXMatte",
    "AXColumn", "AXBusyIndicator", "AXMenuBar",
}
IGNORED_SUBROLES = {
    "AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton",
    "AXToolbarButton",
}
SUBROLE_NAMES = {
    "AXIncrementArrow": "Increase",
    "AXDecrementArrow": "Decrease",
    "AXSearchField": "Search",
}
CONTAINER_NAMES = {
    "AXToolbar": "toolbar", "AXPopover": "popover", "AXMenu": "menu", "AXSheet": "dialog",
}
LIST_ROLES = {"AXTable", "AXOutline", "AXList", "AXGrid", "AXBrowser"}
DIALOG_SUBROLES = {
    "AXDialog", "AXSystemDialog", "AXApplicationDialog", "AXApplicationAlertDialog",
}


@dataclass(slots=True, eq=False)
class Node:
    role: str
    rect: Rect | None = None
    visible: Rect | None = None  # rect clipped to the window and enclosing scroll areas
    subrole: str = ""
    title: str = ""
    desc: str = ""
    value: Any = None
    label: str = ""  # text of the element the app declares as this one's label
    placeholder: str = ""
    help: str = ""
    identifier: str = ""
    dom_id: str = ""  # AXDOMIdentifier, populated for native browser chrome only
    dom_classes: tuple[str, ...] = ()  # AXDOMClassList, populated for native browser chrome only
    enabled: bool = True
    focused: bool = False
    selected: bool = False
    editable: bool = False
    low: float | None = None  # sliders, see `Element`
    high: float | None = None
    said: str = ""
    pressable: bool = False  # a group, image, text or generic element that has its own press action
    web: bool = False
    tab_list: bool = False  # in the browser's own list of tabs, which is made like a web page
    selected_count: int | None = None  # lists: selected rows in all, None when the app won't say
    row_count: int | None = None  # lists: rows in all
    places: dict[Any, int] | None = None  # children retained when thinning, or all cells of a wide row, see `row_cells`
    unread: bool = False  # something inside could not be read
    kids: list[Node] = field(default_factory=list)
    ref: Any = field(default=None, repr=False)
    href: str = ""
    expanded: bool | None = None
    open_state: bool | None = None  # see `Element`

    @property
    def secure(self) -> bool:
        return self.subrole == "AXSecureTextField"

    def walk(self) -> Iterator[Node]:
        yield self
        for kid in self.kids:
            yield from kid.walk()


@dataclass(slots=True, eq=False)
class Handle:
    """What the backend needs to find an element again and check it is still the same one."""

    ref: Any
    rect: Rect  # unclipped, as the app reports it
    point: tuple[float, float]  # where a mouse click should land
    name: str
    web: bool = False
    press: bool = True
    row_ref: Any = None
    row_name: str = ""
    row_text: str = ""  # of the row it is or is in, see `row_text`
    wide_rows: dict[Any, tuple[tuple[int, str], ...]] = field(default_factory=dict)  # web rows checked cell by cell, see `row_cells`
    window_key: str = ""
    text_refs: tuple[Any, ...] = ()  # source fragments of a joined text


def clean(text: Any, limit: int = MAX_NAME) -> str:
    text = " ".join(str(text or "").replace("\u200b", "").replace("\ufffc", "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def intersect(a: Rect, b: Rect) -> Rect | None:
    x, y = max(a.x, b.x), max(a.y, b.y)
    w, h = min(a.x + a.w, b.x + b.w) - x, min(a.y + a.h, b.y + b.h) - y
    return Rect(x, y, w, h) if w > 0 and h > 0 else None


def without_copies(ax: Any, ref: Any, role: str, kids: list[Any], rows: int | None = None) -> tuple[list[Any], Any]:
    """Children of something in a web page, and apart from them the group with a table's column headers. A browser gives the cells
    of a table by row, then the same ones again by column, and the headers once more in that group. With rows, those say
    nothing new. Not for native tables, whose header holds buttons that are nowhere else. `rows`: how many, when known."""
    if role not in ("AXTable", "AXOutline") or not kids:
        return kids, None
    if not (rows if rows is not None else ax.count(ref, "AXRows")):
        return kids, None
    _, got = ax.get_many(ref, ["AXColumns", "AXHeader"])
    header = got.get("AXHeader")
    copies = {*(got.get("AXColumns") or []), header}  # a set, as a table can have thousands of rows
    return [kid for kid in kids if kid not in copies], header


def role_of(node: Node, parent: Node | None = None) -> str:
    """Our role name, or "" for containers and decoration."""
    if node.role == "AXRadioButton" and (
        node.subrole == "AXTabButton" or (parent and parent.role == "AXTabGroup")
    ):
        return "tab"
    if node.role == "AXCell" and parent and parent.role not in ("AXRow", "AXTable", "AXOutline"):
        return "row"  # icon and collection views have cells without rows
    if node.role in ROLES:
        return ROLES[node.role]
    return "button" if node.pressable else ""


def in_page(node: Node) -> bool:
    return node.web and not node.tab_list


def _is_described(node: Node) -> bool:
    """A view an app drew itself, with nothing in it: only its own name says what it shows."""
    return node.role == "AXGenericElement" and not node.kids and bool(node.title or node.desc)


def is_text(node: Node) -> bool:
    return (node.role in TEXT_ROLES or _is_described(node)) and not node.pressable


def own_text(node: Node, limit: int = 300) -> str:
    if node.role in TEXT_ROLES:
        value = node.value if isinstance(node.value, str) else ""
        return clean(value or node.title or node.desc, limit)
    return clean(node.title or node.desc, limit)


def inner_text(node: Node, separator: str = " ", skip_controls: bool = False,
               pressable: bool = True, limit: int = 300) -> str:
    """Text shown inside a node, without repeats. `skip_controls` leaves out the buttons in a row,
    whose captions are not part of what the row is about. `pressable`: groups and texts with a press
    action are buttons too."""
    return separator.join(_texts_of(node.kids, skip_controls, pressable, limit))


def _texts_of(nodes: list[Node], skip_controls: bool, pressable: bool, limit: int = 300) -> list[str]:
    """See `inner_text`."""
    parts: list[str] = []

    def visit(n: Node) -> None:
        role = role_of(n) if pressable or n.role in ROLES else ""
        if n.secure or n.role in IGNORED_ROLES:
            return
        if skip_controls and role in ("button", "checkbox", "radio", "slider", "combobox"):
            return
        says = n.role in TEXT_ROLES or n.role in ("AXImage", "AXLink") or _is_described(n)
        text = own_text(n, limit) if says else ""
        if role == "textfield" and isinstance(n.value, str):
            text = clean(n.value)
        if role in ("button", "checkbox", "radio"):
            text = own_text(n, limit)
        if text:
            if text not in parts:
                parts.append(text)
            return
        for kid in n.kids:
            visit(kid)

    for node in nodes:
        visit(node)
    return parts


def name_of(node: Node, role: str) -> str:
    if role == "row":
        named = clean(node.title or node.desc)
        return clean(inner_text(node, ", ", skip_controls=True)) or named
    if node.role == "AXDisclosureTriangle" and not (node.title or node.desc):
        return "Collapse" if node.value else "Expand"
    name = clean(node.title) or clean(node.desc) or clean(node.label) or clean(node.placeholder)
    if not name and role not in INPUTS:
        name = own_text(node) if node.role in TEXT_ROLES else ""
        name = clean(name or inner_text(node))
    return name or SUBROLE_NAMES.get(node.subrole, "") or clean(node.help) or _from_id(node, role)


def row_text(row: Node) -> str:
    """To know a row again. Its name can't do that alone: only so many things on a screen are asked
    whether they can be pressed, so the same text may count as a button now and as the name later."""
    return clean(inner_text(row, ", ", skip_controls=True, pressable=False))


def row_cells(row: Node) -> tuple[tuple[int, str], ...]:
    """To know a wide row again: where each cell read is, and its text, chosen as in
    `row_text` but not shortened as a whole. Nothing if any of it is missing."""
    if not row.places or len(row.kids) != len(row.places) or any(n.unread for n in row.walk()):
        return ()
    return tuple((row.places[kid.ref], " ".join(_texts_of([kid], skip_controls=True, pressable=False))) for kid in row.kids)


def _from_id(node: Node, role: str) -> str:
    """Last resort for icon buttons: "composeButton" -> "compose"."""
    if role != "button" or not re.fullmatch(r"[A-Za-z][A-Za-z_\-]{3,40}", node.identifier):
        return ""
    words = re.sub(r"(?<=[a-z])(?=[A-Z])|[_\-]+", " ", node.identifier).lower().split()
    return " ".join(w for w in words if w not in ("button", "btn", "ns", "ax"))


def _public(node: Node) -> Iterator[Node]:
    if not node.secure:
        yield node
        for kid in node.kids:
            yield from _public(kid)


def _dialog_caption(node: Node) -> str:
    title = clean(node.title or node.desc)
    generic = title.lower() in ("", "alert", "dialog", "sheet")
    # The names of tabs are no message.
    texts = [t for n in _public(node) if is_text(n) and not n.tab_list and (t := own_text(n))]
    said = [] if generic else [title]  # a permission request is titled with the app's name only
    said += [t for t in texts if t != title][:3]
    return clean(" ".join(said) or title or "dialog", 300)


def find_dialog(roots: Sequence[Node]) -> tuple[str, bool]:
    """Title or first words of the dialog in `roots`, and whether it is an in-page web dialog.

    Window-blocking dialogs (native sheets, modal windows, and browser tab-list WebUI) take
    precedence over in-page web dialogs. Returns ("", False) when there is none.
    """
    for root in roots:
        for node in _public(root):
            # Chromium calls its main area and its info bars dialogs; inside a window, only sheets,
            # tab-list WebUI, and dialogs of a web page are.
            if node.role == "AXSheet" or (
                node.subrole in DIALOG_SUBROLES and (node.tab_list or (node is root and not in_page(node)))
            ):
                return _dialog_caption(node), False
    for root in roots:
        for node in _public(root):
            if node.subrole in DIALOG_SUBROLES and in_page(node):
                return _dialog_caption(node), True
    return "", False


def dialog_text(root: Node) -> str:
    """Title of the modal dialog in this tree, or its first words. "" when there is none."""
    return find_dialog((root,))[0]


def permission_question(root: Node) -> str:
    """Chrome's "a.example wants to: Know your location", in full, or "". It has a small window of its own, and the
    window with the page has a copy. What a page itself says doesn't count."""
    return next((n.title for n in root.walk() if not n.web and n.subrole == "AXApplicationAlertDialog"
                 and "wants to:" in n.title.lower()), "")


def in_reading_order(nodes: list[Node]) -> list[Node]:
    """Line by line, left to right. Two things share a line only if each one's middle lies within
    the other, so a sidebar comes out whole before the content beside it."""
    placed = [n for n in nodes if n.rect]
    left = sorted(placed, key=lambda n: (n.rect.y, n.rect.h, n.rect.x))
    out: list[Node] = [n for n in nodes if not n.rect]
    while left:
        first = left[0].rect
        line = [n for n in left if _same_line(first, n.rect)]
        out += sorted(line, key=lambda n: n.rect.x)
        chosen = {id(n) for n in line}
        left = [n for n in left if id(n) not in chosen]
    return out


def _same_line(a: Rect, b: Rect) -> bool:
    mid_a, mid_b = a.y + a.h / 2, b.y + b.h / 2
    return a.y <= mid_b <= a.y + a.h and b.y <= mid_a <= b.y + b.h


def container_name(node: Node, context: str) -> str:
    """Context for whatever is inside `node`."""
    if node.role == "AXSheet" or node.subrole in DIALOG_SUBROLES:
        return clean(dialog_text(node), 60)
    if node.role in ("AXWindow", "AXWebArea", "AXApplication"):
        return context
    named = clean(node.title or node.desc or node.label, 60)
    if named and node.role != "AXCell":
        return named
    if node.subrole.startswith("AXLandmark"):
        return node.subrole.removeprefix("AXLandmark").lower()
    return CONTAINER_NAMES.get(node.role, context)


def is_shown_rect(visible: Rect | None) -> bool:
    return visible is not None and visible.w >= 4 and visible.h >= 4


def is_shown(node: Node) -> bool:
    return is_shown_rect(node.visible)


def _is_ignored(node: Node) -> bool:
    return node.role in IGNORED_ROLES or node.subrole in IGNORED_SUBROLES


class _Builder:
    def __init__(self, window: Node | None, usable: Rect | None = None) -> None:
        self.usable = usable
        self.window_title = clean(window.title) if window else ""
        self.window_rect = window.rect if window else None
        self.elements: list[Element] = []
        self.paths: dict[int, tuple[Node, ...]] = {}  # id(element) -> ancestors, outermost first
        self.nodes: dict[int, Node] = {}  # id(element) -> the node it was made from
        self._row_cells: dict[Node, tuple[tuple[int, str], ...]] = {}

    def repeats_title(self, node: Node, name: str) -> bool:
        """Browsers repeat the page title on several containers around and in the page. A smaller
        one, such as the "Inbox" list in "Inbox - Mail", does say where something is."""
        title = self.window_title
        if not title:
            return False
        if clean(node.title).startswith(title):
            return True
        a, b = node.rect, self.window_rect
        return name in title and not (a and b and a.w * a.h < b.w * b.h / 2)

    def add(
        self, node: Node, role: str, name: str, path: tuple[Node, ...], context: str,
        row: Node | None,
    ) -> None:
        seen = node.visible
        if seen is None or seen.w < 4 or seen.h < 4:
            return
        if role == "text" and len(name) < 2:
            return
        if role == "text" and in_page(node):  # to be read it has to be seen; a control works without
            seen = intersect(seen, self.usable) if self.usable else seen
            if seen is None or seen.h < min(READABLE, node.rect.h if node.rect else READABLE):
                return
        element = Element(
            id=0, role=role, name=clean(name, 200 if role in ("text", PICTURE) else MAX_NAME), rect=seen,
            value=value_of(node, role), enabled=node.enabled, focused=node.focused,
            selected=node.selected or (role == "tab" and node.value == 1),
            checked=checked_of(node, role), editable=node.editable and not node.secure,
            search=any(n.subrole in ("AXLandmarkSearch", "AXSearchField") for n in (*path, node)),
            secure=node.secure, page=in_page(node), low=node.low, high=node.high, said=node.said, context=context if context != name else "",
            native_id=node.identifier, list=list_id(path) if role == "row" else "",
            href=node.href if role in ("link", "tab") else "", expanded=node.expanded,
            open_state=node.open_state if role in FOLDING_ROLES else None,
        )
        if role == "text" and element.page and not node.secure:
            whole = own_text(node, MAX_FULL) if node.role in TEXT_ROLES else clean(
                inner_text(node, limit=MAX_FULL), MAX_FULL)
            element.full = whole if len(whole) > len(element.name) else ""
        wide_rows = {}
        for r in (node if role == "row" else None, row):
            if r and r.places is not None:
                if r not in self._row_cells:
                    self._row_cells[r] = row_cells(r)
                wide_rows[r.ref] = self._row_cells[r]
        element.handle = Handle(
            ref=node.ref, rect=node.rect or seen, point=click_point(node, role), name=element.name,
            web=node.web, press=role not in ("row", "textfield", "textarea", "text", PICTURE),
            row_ref=row.ref if row else None, row_name=name_of(row, "row") if row else "",
            row_text=row_text(node if role == "row" else row) if role == "row" or row else "",
            wide_rows=wide_rows,
        )
        # Not on a page: there the frame can be the headline only, or go around lines that wrap.
        element.cut = element.handle.press and not node.web and not seen.contains(*element.handle.rect.center)
        self.elements.append(element)
        self.paths[id(element)] = path
        self.nodes[id(element)] = node


def _unwrapped(node: Node) -> Node:
    while node.role == "AXGroup" and len(node.kids) == 1 and not own_text(node):
        node = node.kids[0]
    return node


def only_links(row: Node) -> bool:
    """A row of a web table that is nothing but its links and a little text between them, such as
    "by" and "|". The links are listed; the row would only say them again."""
    if not row.web or any(n.selected or n.focused for n in row.walk()):
        return False
    linked = loose = 0
    stack = list(row.kids)
    while stack:
        n = stack.pop()
        role = role_of(n)
        if role == "link":
            linked += sum(c.isalnum() for c in name_of(n, role))
            continue
        if role:
            return False
        if n.role in TEXT_ROLES:
            loose += sum(c.isalnum() for c in own_text(n))
        stack += n.kids
    return 0 < linked and loose <= linked


def row_texts(row: Node) -> list[str]:
    """What is written in a table row, outside its buttons and boxes."""
    found: list[str] = []
    stack = [row]
    while stack:
        n = stack.pop()
        if n.secure or n.role in IGNORED_ROLES:
            continue
        if n is not row and role_of(n) in ("button", "checkbox", "radio", "slider", "combobox"):
            continue
        if n.role in TEXT_ROLES and (n.role == "AXStaticText" or not n.kids):
            text = own_text(n).lstrip("-–—:|· ")
            seen = n.visible
            if seen and seen.w >= 4 and seen.h >= 4 and any(c.isalnum() for c in text):
                found.append(text)
            continue
        stack += reversed(n.kids)
    return found


def full_label(node: Node) -> str:
    return clean(node.title or node.desc or node.label, 600) or inner_text(node)


def row_labels(row: Node) -> list[str]:
    """Names of controls in a row that say what the row says, such as a checkbox or link called by
    a whole mail. A cell's link or "Select Anna" names one thing only."""
    said = [t.casefold() for t in row_texts(row) if len(t) > 1]
    if not 2 <= len(said) <= 12:  # more columns are a table of data, to be read cell by cell
        return []
    labels = (
        full_label(n) for n in row.walk()
        if n is not row and role_of(n) in ("link", "button", "checkbox", "radio")
    )
    need = min(3, max(2, (len(said) + 1) // 2))  # labels and attachments are not part of the name
    return [label for label in labels if sum(t in label.casefold() for t in said) >= need]


def holds_control(node: Node) -> bool:
    return any(n is not node and role_of(n) for n in node.walk())


def value_of(node: Node, role: str) -> str | None:
    if node.secure or role not in INPUTS or node.value is None:
        return None
    if isinstance(node.value, float):
        return number(node.value)
    # Newlines matter when comparing what was typed, so only the length is limited.
    return str(node.value)[:MAX_VALUE]


def checked_of(node: Node, role: str) -> bool | None:
    if role in ("checkbox", "radio"):
        # Mixed (2) or unreadable is None: neither on nor off may be claimed.
        return {0: False, "0": False, 1: True, "1": True}.get(node.value)
    return True if role == "menuitem" and node.value == "✓" else None


def click_point(node: Node, role: str) -> tuple[float, float]:
    """The middle of a row may be a button that acts on it, so aim at the row's own text."""
    if role == "row":
        for n in node.walk():
            if n.visible and (is_text(n) or n.role == "AXTextField") and n.visible.w > 2:
                return n.visible.center
    return (node.visible or node.rect).center


def list_id(path: tuple[Node, ...]) -> str:
    """The list a row is in. Two lists without a name must not be taken for one."""
    around = [n for n in path if n.role in LIST_ROLES]
    # A collection may put its sections in lists of their own; the outer one knows the selection.
    known = [n for n in around if n.selected_count is not None]
    owner = (known or around or path)[-1:]
    return _node_id(owner[0]) if owner else ""


def _node_id(node: Node) -> str:
    return f"{node.role}:{hash(node.ref) if node.ref is not None else id(node)}"


def list_infos(roots: list[Node]) -> dict[str, ListInfo]:
    """Only lists that were read completely: for the others nothing may be concluded."""
    found = {}
    for root in roots:
        for node in root.walk():
            if node.role not in LIST_ROLES or any(n.unread for n in node.walk()):
                continue
            rows = [n for n in node.walk() if n is not node and role_of(n, node) == "row"]
            shown = sum(bool(n.visible and n.visible.w >= 4 and n.visible.h >= 4) for n in rows)
            # Children of a collection with sections are sections, so their number says nothing.
            counted = node.role in ("AXTable", "AXOutline") or all(r in node.kids for r in rows)
            total = node.row_count if counted else None
            found[_node_id(node)] = ListInfo(
                selected=node.selected_count,
                unseen=None if total is None else max(total - shown, 0),
                focused=any(n.focused for n in node.walk()),
            )
    return found


def tab_places(roots: list[Node]) -> tuple[tuple[str, Rect], ...] | None:
    """Names and places of the tabs and tab groups outside the page. A group shows its name, but isn't
    an element. None when there may be more."""
    found: list[tuple[str, Rect]] = []

    def visit(node: Node, parent: Node | None) -> bool:
        """False: something could not be read."""
        if in_page(node):
            return True
        group = node.role == "AXTabGroup"
        if group or role_of(node, parent) == "tab":
            name = clean(node.title or node.desc, 1000) or ("" if group else name_of(node, "tab"))
            if name and node.rect is None:
                return False
            if name and node.visible:
                found.append((name, node.visible))
        return not node.unread and all(visit(kid, node) for kid in node.kids)

    complete = all(visit(root, None) for root in roots)
    return tuple(found) if complete else None
# The app's own word for it. In another language a browser's tabs are closed with its shortcut instead.
CLOSE_NAME = re.compile(r"close\b", re.IGNORECASE)


def _label_from_neighbours(elements: list[Element]) -> list[Element]:
    """Forms often have a label that is only visually next to its field."""
    # The date above a note is not the name of the note's text.
    texts = [
        e for e in elements
        if e.role == "text" and len(e.name) <= 60 and not re.search(r"\d[:.]\d\d|\d{4}", e.name)
    ]
    for e in elements:
        if e.name or e.role not in (*INPUTS, "checkbox", "radio"):
            continue
        best: tuple[float, Element] | None = None
        for t in texts:
            distance = _label_distance(e, t)
            if distance is not None and (best is None or distance < best[0]):
                best = distance, t
        if best:
            e.name = best[1].name.rstrip(" :*")
            e.handle = replace(e.handle, name=e.name)
    return elements


def _label_distance(e: Element, label: Element) -> float | None:
    r, t = e.rect, label.rect
    if _same_line(r, t) or (e.role == "textarea" and r.y - 4 <= t.center[1] <= r.y + 30):
        gap = t.x - (r.x + r.w) if e.role in ("checkbox", "radio") else r.x - (t.x + t.w)
        return max(gap, 0) if -4 <= gap <= 150 else None
    above = r.y - (t.y + t.h)
    if e.role in INPUTS and -4 <= above <= 24 and abs(t.x - r.x) <= 40:
        return max(above, 0) + 10
    return None


def _near(a: Rect, b: Rect) -> bool:
    dx = max(a.x - (b.x + b.w), b.x - (a.x + a.w), 0)
    dy = max(a.y - (b.y + b.h), b.y - (a.y + a.h), 0)
    return dx <= 150 and dy <= 30


def by_itself(node: Node) -> Element | None:
    """What a click by sight lands on, as one element: a control is called by all that is written in it, also in the
    controls inside it, so that questions are about all of it. None for a container, and for what has no name."""
    if node.role in IGNORED_ROLES or node.subrole in IGNORED_SUBROLES:
        return None
    role = role_of(node)
    if is_text(node):  # a title is often a link inside a heading: then the link is meant, not the text
        role = "" if holds_control(node) and any(map(_named_inside, node.kids)) else "text"
        name = own_text(node)
    elif role == "row":
        name = name_of(node, role)
        controls = sum(1 for n in node.walk() if n is not node and role_of(n) not in ("", "row"))
        layout = node.web and (controls > 8 or len(name) >= MAX_NAME or only_links(node))
        # A row that one of its controls names in full is one thing, however long.
        role = "" if not name or layout and not row_labels(node) else role
    elif role:
        name = name_of(node, role)
    elif node.role == "AXImage" and (name := own_text(node)):
        role = PICTURE
    else:
        name = _paragraph(node) if node.web else ""
        role = "text" if name else ""
    if not role or not (name or role in INPUTS or node.focused):
        return None
    builder = _Builder(None)
    builder.add(node, role, name, (), "", None)
    return builder.elements[0] if builder.elements else None


def _named_inside(node: Node) -> bool:
    if node.role in IGNORED_ROLES or node.subrole in IGNORED_SUBROLES:
        return False
    role = role_of(node)
    if (role or is_text(node)) and is_shown(node) and name_of(node, role):
        return True
    return any(map(_named_inside, node.kids))


def _paragraph(node: Node) -> str:
    """Chromium splits one sentence into several text nodes."""
    inside = list(node.walk())[1:]
    if not inside or any(role_of(n) for n in inside):
        return ""
    if any(sum(_unwrapped(k).role == "AXImage" and bool(own_text(_unwrapped(k))) for k in n.kids) > 1 for n in inside):
        return ""  # pictures side by side that each say something
    tiles = [_unwrapped(n) for n in node.kids if n.visible]
    if len(tiles) > 1 and all(n.role == "AXImage" and n.visible and own_text(n) for n in tiles):
        return ""
    text = inner_text(node)
    return text if len(text) <= 300 else ""

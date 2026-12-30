"""Turns a raw accessibility tree into the short element list the model chooses from.

Pure code: no macOS imports, so all the judgement about names, duplicates and order is testable
anywhere. `macos_read` produces the nodes.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from itertools import islice
from typing import Any

from ..types import Element, ListInfo, Rect, number

# Far above what the model is shown (`listing` trims to its limit), so that a long sidebar can't push
# the content out before areas and items are known.
MAX_ELEMENTS = 600
MAX_UNNAMED = 32
MAX_TEXTS = 300  # more only where controls leave room
MAX_NAME = 120
MAX_VALUE = 2000
MAX_FULL = 4000  # characters of one long text of a page, see `Element.full`
READABLE = 8  # points; of a text in a page that shows less than this, nothing can be read
TILES = 150  # characters; what `listing` shows of a text without cutting it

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
EDITOR_ROLES = {"AXTextField", "AXTextArea", "AXComboBox"}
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
    window_key: str = ""
    text_refs: tuple[Any, ...] = ()  # source fragments of a joined Plain list text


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

    for kid in node.kids:
        visit(kid)
    return separator.join(parts)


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


def _from_id(node: Node, role: str) -> str:
    """Last resort for icon buttons: "composeButton" -> "compose"."""
    if role != "button" or not re.fullmatch(r"[A-Za-z][A-Za-z_\-]{3,40}", node.identifier):
        return ""
    words = re.sub(r"(?<=[a-z])(?=[A-Z])|[_\-]+", " ", node.identifier).lower().split()
    return " ".join(w for w in words if w not in ("button", "btn", "ns", "ax"))


def dialog_text(root: Node) -> str:
    """Title of the modal dialog in this tree, or its first words. "" when there is none."""
    def public(node: Node) -> Iterator[Node]:
        if not node.secure:
            yield node
            for kid in node.kids:
                yield from public(kid)

    for node in public(root):
        # Chromium calls its main area and its info bars dialogs; inside a window, only sheets
        # and dialogs of a web page are.
        nested = node is not root and not node.web
        if node.role == "AXSheet" or (node.subrole in DIALOG_SUBROLES and not nested):
            title = clean(node.title or node.desc)
            generic = title.lower() in ("", "alert", "dialog", "sheet")
            # The names of tabs are no message.
            texts = [t for n in public(node) if is_text(n) and not n.tab_list and (t := own_text(n))]
            said = [] if generic else [title]  # a permission request is titled with the app's name only
            said += [t for t in texts if t != title][:3]
            return clean(" ".join(said) or title or "dialog", 300)
    return ""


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


def _is_shown(node: Node) -> bool:
    return node.visible is not None and node.visible.w >= 4 and node.visible.h >= 4


def _is_ignored(node: Node) -> bool:
    return node.role in IGNORED_ROLES or node.subrole in IGNORED_SUBROLES


def _can_visit_in_editor(node: Node) -> bool:
    return not node.secure and not _is_ignored(node) and node.role != "AXMenu" and _is_shown(node)


def _is_editor(node: Node) -> bool:
    return _can_visit_in_editor(node) and node.editable and node.role in EDITOR_ROLES


def _wraps_editor(node: Node) -> bool:
    for kid in node.kids:
        if not _can_visit_in_editor(kid):
            continue
        if _is_editor(kid):
            return True
        if (kid.role == "AXButton" or kid.role not in ROLES) and _wraps_editor(kid):
            return True
    return False


class _Builder:
    def __init__(self, window: Node | None, usable: Rect | None = None, unnamed: bool = False) -> None:
        self.usable, self.unnamed = usable, unnamed
        self.window_title = clean(window.title) if window else ""
        self.window_rect = window.rect if window else None
        self.elements: list[Element] = []
        self.paths: dict[int, tuple[Node, ...]] = {}  # id(element) -> ancestors, outermost first
        self.nodes: dict[int, Node] = {}  # id(element) -> the node it was made from

    def visit(self, node: Node, path: tuple[Node, ...], context: str, row: Node | None) -> None:
        if node.role in IGNORED_ROLES or node.subrole in IGNORED_SUBROLES:
            return
        parent = path[-1] if path else None
        role = role_of(node, parent)
        if is_text(node):
            repeats_title = parent and parent.role == "AXWindow" and own_text(node) == parent.title
            # Titles are often links inside headings: then the link is the element, not the text.
            if holds_control(node):
                before = len(self.elements)
                self.visit_kids(node, path, context, row)
                if any(e.name for e in self.elements[before:]):
                    return
            if row is None and not repeats_title:
                self.add(node, "text", own_text(node), path, context, row)
            return
        if role == "row":
            self.visit_row(node, path, context, row)
            return
        if role:
            if not self.repeats_row(node, role, row):
                self.add(node, role, name_of(node, role), path, context, row)
            # A pressable block such as a post is one element and still holds its own controls.
            if node.pressable and node.role not in ROLES and holds_control(node):
                self.visit_kids(node, path, context, row)
            elif (
                node.role == "AXButton" and node.web and _can_visit_in_editor(node)
                and _wraps_editor(node)
            ):
                self.visit_editor_controls(node, path, context, row)
            return
        if node.web and row is None and self.add_tiles(node, path, context):
            return
        if node.web and row is None and self.add_paragraph(node, path, context):
            return
        inner = container_name(node, context)
        if node.role != "AXWindow" and self.repeats_title(node, inner):
            inner = context
        self.visit_kids(node, path, inner, row)

    def visit_editor_controls(
        self, node: Node, path: tuple[Node, ...], context: str, row: Node | None
    ) -> None:
        """A web composer can wrap the editor and its own action buttons in one button."""
        path = (*path, node)
        for kid in node.kids:
            if not _can_visit_in_editor(kid):
                continue
            if _is_editor(kid):
                self.visit(kid, path, context, row)
                continue
            if kid.role == "AXButton":
                if (name := name_of(kid, "button")) or self.unnamed:
                    self.add(kid, "button", name, path, context, row)
                if _wraps_editor(kid):
                    self.visit_editor_controls(kid, path, context, row)
                continue
            if kid.role in ROLES or (kid.pressable and not _wraps_editor(kid)):
                continue
            if kid.kids:
                self.visit_editor_controls(kid, path, context, row)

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

    def visit_kids(
        self, node: Node, path: tuple[Node, ...], context: str, row: Node | None
    ) -> None:
        # Web pages are already in reading order; native views often are not.
        for kid in node.kids if node.web else in_reading_order(node.kids):
            self.visit(kid, (*path, node), context, row)

    def visit_row(
        self, node: Node, path: tuple[Node, ...], context: str, outer: Node | None
    ) -> None:
        name = name_of(node, "row")
        controls = sum(1 for n in node.walk() if n is not node and role_of(n) not in ("", "row"))
        layout = node.web and (controls > 8 or len(name) >= MAX_NAME or only_links(node))
        # A row that one of its controls names in full is one thing, however long.
        if not name or outer is not None or layout and not (node.web and row_labels(node)):
            self.visit_kids(node, path, context, outer)
            return
        self.add(node, "row", name, path, context, None)
        self.visit_kids(node, path, clean(name, 60), node)

    def repeats_row(self, node: Node, role: str, row: Node | None) -> bool:
        """File lists show names as rename fields; the row itself already says the name."""
        return (
            row is not None and not node.web and role == "textfield"
            and not node.focused and not node.title and bool(node.value)
        )

    def add_tiles(self, node: Node, path: tuple[Node, ...], context: str) -> bool:
        """Pictures side by side that each say something, such as the letters on a game's board. Told line by
        line and with repeats, because the place of each one matters."""
        tiles = [_unwrapped(n) for n in node.kids if n.visible]
        if len(tiles) < 2 or not all(
                n.role == "AXImage" and n.visible and own_text(n) and not n.pressable and not holds_control(n)
                for n in tiles):
            return False
        while tiles:
            first = tiles[0]
            line = [n for n in tiles if _same_line(first.visible, n.visible)]
            tiles = [n for n in tiles if n not in line]
            while line:  # in pieces that are not cut short later
                size = 1
                while size < len(line) and len(_tiles(line[:size + 1])) <= TILES:
                    size += 1
                part, line = line[:size], line[size:]
                spot = part[0].visible
                end = part[-1].visible
                box = Rect(spot.x, spot.y, end.x + end.w - spot.x, spot.h)
                self.add(Node("AXStaticText", box, box, web=True, ref=part[0].ref), "text", _tiles(part),
                         path, context, None)
        return True

    def add_paragraph(self, node: Node, path: tuple[Node, ...], context: str) -> bool:
        """Chromium splits one sentence into several text nodes; join them back."""
        inside = list(node.walk())[1:]
        if not inside or any(role_of(n) for n in inside):
            return False
        if any(sum(_unwrapped(k).role == "AXImage" and bool(own_text(_unwrapped(k))) for k in n.kids) > 1
               for n in inside):
            return False  # rows of tiles, see `add_tiles`
        text = inner_text(node)
        if not text or len(text) > 300:
            return False
        self.add(node, "text", text, path, context, None)
        return True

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
            id=0, role=role, name=clean(name, 200 if role == "text" else MAX_NAME), rect=seen,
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
        element.handle = Handle(
            ref=node.ref, rect=node.rect or seen, point=click_point(node, role), name=element.name,
            web=node.web, press=role not in ("row", "textfield", "textarea", "text"),
            row_ref=row.ref if row else None, row_name=name_of(row, "row") if row else "",
            row_text=row_text(node if role == "row" else row) if role == "row" or row else "",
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


def _tiles(line: list[Node]) -> str:
    return "; ".join(own_text(n) for n in line)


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


def build(roots: list[Node]) -> tuple[list[Element], bool]:
    """Elements with ids from 1, and whether some were left out to keep the list short."""
    elements, shortened, _ = read_tree(roots, unnamed=False)
    return elements, shortened


# The app's own word for it. In another language a browser's tabs are closed with its shortcut instead.
CLOSE_NAME = re.compile(r"close\b", re.IGNORECASE)


def close_buttons(elements: list[Element], where: dict[int, tuple[tuple[Node, ...], Node]],
                  browser: bool) -> list[Element]:
    """The close button of each tab of the app's own, as further elements. The usual walk stops at the tab.
    A browser hides the buttons when its tabs get narrow: then one is made up,
    so that every tab can be picked for closing."""
    found: list[Element] = []
    for tab in elements:
        if tab.role != "tab" or tab.page:
            continue
        node = where[tab.id][1]
        button = next((
            n for n in node.walk() if n is not node and n.visible and role_of(n) == "button"
            and (n.subrole == "AXCloseButton" or CLOSE_NAME.match(name_of(n, "button")))), None)
        if button is None and not browser:
            continue
        rect, handle = tab.rect, replace(tab.handle)
        if button is not None:
            rect = button.visible
            handle = Handle(button.ref, button.rect or rect, rect.center, name_of(button, "button"))
        found.append(Element(
            id=len(elements) + len(found) + 1, role="button", name="Close", rect=rect, context=tab.name,
            handle=handle, closes=tab.id, unshown=button is None))
    return found


def read_tree(
    roots: list[Node], usable: Rect | None = None, *, unnamed: bool = True,
) -> tuple[list[Element], bool, dict[int, tuple[tuple[Node, ...], Node]]]:
    """Like `build`, plus where each element id came from: its ancestors and its node. `usable`: the part of the
    display that the Dock and the menu bar leave free. Holo leaves `unnamed` off to keep its list small."""
    builder = _Builder(next((r for r in roots if r.role == "AXWindow"), None), usable, unnamed)
    for root in roots:
        builder.visit(root, (), "", None)
    elements = _label_from_neighbours(builder.elements)
    elements = _without_link_preview(elements, builder.paths, roots)
    icons = _icons(elements, builder.nodes) if unnamed else set()
    elements = [e for e in elements if e.name or e.role in INPUTS or e.focused or id(e) in icons]
    elements = _without_repeats(elements, builder.nodes, builder.paths)
    _tell_twins_apart(elements, builder.paths, unnamed)
    kept = _cap(elements)
    for i, element in enumerate(kept, 1):
        element.id = i
    where = {e.id: (builder.paths[id(e)], builder.nodes[id(e)]) for e in kept}
    return kept, len(kept) < len(elements), where


def _icons(elements: list[Element], nodes: dict[int, Node]) -> set[int]:
    """The first buttons and links without a name that are worth listing. Not a picture that leads where a link with a name
    does, nor a box around a field."""
    told = {e.href for e in elements if e.name and e.role == "link" and e.href.startswith("http") and "#" not in e.href}
    found = [id(e) for e in elements if e.nameless and e.enabled and e.href not in told and not _wraps_editor(nodes[id(e)])]
    return set(found[:MAX_UNNAMED])


def _without_link_preview(
    elements: list[Element], paths: dict[int, tuple[Node, ...]], roots: list[Node]
) -> list[Element]:
    """A browser shows where a link leads in a small bubble over the bottom of the page. It is its
    own text, outside the page, written like an address."""
    pages = [n.visible for r in roots for n in r.walk() if n.role == "AXWebArea" and n.visible]

    def preview(e: Element) -> bool:
        if e.role != "text" or " " in e.name or not ("/" in e.name or "." in e.name):
            return False
        if any(n.role == "AXWebArea" for n in paths[id(e)]):
            return False
        x, y = e.rect.center
        return any(p.contains(x, y) and y > p.y + p.h - 40 for p in pages)

    return [e for e in elements if not preview(e)]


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


def _norm(name: str) -> str:
    return name.casefold().strip(" :*…")


def _without_repeats(
    elements: list[Element], nodes: dict[int, Node], paths: dict[int, tuple[Node, ...]]
) -> list[Element]:
    """Drop labels that only repeat a control's name, and the same control listed twice. A heading says what the things under
    it are, so it only goes when the control lies over it, not for one beside it, such as a tab or an entry of a menu."""
    by_name: dict[str, list[Element]] = defaultdict(list)
    for e in elements:
        if e.role != "text":
            by_name[_norm(e.name)].append(e)
    out: list[Element] = []
    seen: list[Element] = []
    for e in elements:
        if e.role == "text":
            near = intersect if any(n.role == "AXHeading" for n in nodes[id(e)].walk()) else _near
            if any(near(c.rect, e.rect) for c in by_name.get(_norm(e.name), ())):
                continue
        elif any(
            s.name == e.name and s.role != "row" and _overlap(s.rect, e.rect) > 0.8
            and (e.name or (s.nameless, s.href) == (e.nameless, e.href))
            and not _is_composer_editor(s, e, nodes, paths)
            for s in seen
        ):
            continue
        else:
            seen.append(e)
        out.append(e)
    return out


def _is_composer_editor(
    outer: Element, inner: Element, nodes: dict[int, Node], paths: dict[int, tuple[Node, ...]]
) -> bool:
    outer_node = nodes[id(outer)]
    return (
        inner.editable and not outer.editable
        and outer_node.role == "AXButton" and outer_node.web
        and nodes[id(inner)].role in EDITOR_ROLES
        and any(ancestor is outer_node for ancestor in paths[id(inner)])
    )


def _near(a: Rect, b: Rect) -> bool:
    dx = max(a.x - (b.x + b.w), b.x - (a.x + a.w), 0)
    dy = max(a.y - (b.y + b.h), b.y - (a.y + a.h), 0)
    return dx <= 150 and dy <= 30


def _overlap(a: Rect, b: Rect) -> float:
    both = intersect(a, b)
    return both.w * both.h / max(a.w * a.h, b.w * b.h, 1) if both else 0.0


def _tell_twins_apart(elements: list[Element], paths: dict[int, tuple[Node, ...]], unnamed: bool) -> None:
    """Five "Delete" buttons are useless without what each belongs to: use the text of the largest
    surrounding block that holds only one of them."""
    counts = Counter(e.key for e in elements if e.role != "text")
    for e in elements:
        icon = unnamed and e.nameless
        if e.role in ("text", "row") or (counts[e.key] < 2 and not (icon and not e.context)):
            continue
        for ancestor in reversed(paths[id(e)]):
            if icon and ancestor.role in ("AXWindow", "AXWebArea"):
                break
            twins = (
                n for n in ancestor.walk()
                if (role := role_of(n)) == e.role and name_of(n, role) == e.name
            )
            if len(list(islice(twins, 2))) > 1:
                break
            around = clean(inner_text(ancestor, skip_controls=True), 60)
            if around and around != e.name:
                e.context = around
                if icon:
                    break  # the nearest label, before a whole page gets taken for it


def _cap(elements: list[Element]) -> list[Element]:
    """Rows, fields and whatever is selected or focused always stay: a task is about them, and a
    missing one must mean that it isn't there."""

    def matters(e: Element) -> bool:
        if e.role == "tab" and not e.page:
            return True
        return e.role == "row" or e.editable or e.selected or e.focused

    keep = {id(e) for e in elements if matters(e)}
    texts = [e for e in elements if e.role == "text" and id(e) not in keep]
    controls = [e for e in elements if e.role != "text" and id(e) not in keep]
    room = max(MAX_ELEMENTS - len(keep), 0)
    keep |= {id(e) for e in controls[: max(room - min(len(texts), MAX_TEXTS), 0)]}
    keep |= {id(e) for e in texts[: max(MAX_ELEMENTS - len(keep), 0)]}
    return [e for e in elements if id(e) in keep]

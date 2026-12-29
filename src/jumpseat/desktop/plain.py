"""Read the Current window for the Plain list, with one element per control and an outline of its surroundings."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import cache
from sys import maxsize

from ..types import Area, Element, Line, Rect
from . import grouping
from .macos_tree import (
    CLOSE_NAME,
    DIALOG_SUBROLES,
    IGNORED_ROLES,
    IGNORED_SUBROLES,
    INPUTS,
    SUBROLE_NAMES,
    TEXT_ROLES,
    Node,
    _Builder,
    _from_id,
    _is_ignored,
    _is_shown,
    _label_from_neighbours,
    clean,
    container_name,
    in_page,
    in_reading_order,
    is_text,
    name_of,
    only_links,
    own_text,
    role_of,
)

# Containers that get a line also without a name: what they are says where something is.
KINDS = {"AXWebArea": "page", "AXSheet": "dialog", "AXMenu": "menu", "AXToolbar": "toolbar",
         "AXPopover": "popover", "AXHeading": "heading"}
SUBKINDS = {
    "AXLandmarkMain": "main", "AXLandmarkNavigation": "navigation", "AXLandmarkBanner": "banner",
    "AXLandmarkComplementary": "complementary", "AXLandmarkContentInfo": "footer", "AXLandmarkSearch": "search",
    "AXLandmarkForm": "form", "AXLandmarkRegion": "section", "AXDocumentArticle": "article",
}
# Those that get one only when the app or website names them.
NAMED_KINDS = {"AXList": "list", "AXTable": "table", "AXOutline": "outline"}
LAYOUT_TABLES = {"AXLayoutTable"}
LAYOUT_ROWS = {"AXLayoutRow", "AXLayoutTableRow"}


@dataclass(frozen=True, slots=True)
class Read:
    """What the Plain list is written from, with each real element's place in the source tree."""

    elements: list[Element]
    shortened: bool
    outline: tuple[Line, ...]
    areas: tuple[Area, ...]  # not written; for our own code. No Items
    where: grouping.Where
    omitted: dict[Node, str]  # intentional exclusions other than visibility, for offline coverage


def read(roots: list[Node], usable: Rect | None = None, *, browser: bool) -> Read:
    reader = _Reader(next((r for r in roots if r.role == "AXWindow"), None), usable)
    for root in roots:
        reader.visit(root, (), "", None)
    closers = reader.close_tabs(browser)
    ordinary = [e for e in reader.elements if not e.closes]
    # Reserve the late numbers for tab close buttons regardless of whether the browser shows them.
    elements = [*ordinary, *closers]
    tabs = {e.id: i for i, e in enumerate(ordinary, 1) if e.role == "tab"}
    for i, e in enumerate(elements, 1):
        e.id = i
        if e.closes:
            e.closes = tabs[e.closes]
    where = {e.id: (reader.paths[id(e)], reader.nodes[id(e)]) for e in reader.elements}
    controls = {where[e.id][1] for e in reader.elements if e.role not in ("row", "text")}
    _label_from_neighbours([e for e in reader.elements if e.role != "text" or controls.isdisjoint(where[e.id][0])])
    return Read(
        elements, False, _outline(reader, [e for e in closers if e.unshown], where),
        grouping.areas(roots, ordinary, where), where, reader.omitted,
    )


class _Reader(_Builder):
    def __init__(self, window: Node | None, usable: Rect | None) -> None:
        super().__init__(window, usable)
        self.omitted: dict[Node, str] = {}
        self.tab_buttons: dict[int, list[tuple[Node, Element]]] = {}

    def visit(
        self, node: Node, path: tuple[Node, ...], context: str, row: Node | None,
        direct: tuple[str, str, str] | None = None, tab: Element | None = None,
    ) -> None:
        parent = path[-1] if path else None
        role = _role(node, parent)
        if node.secure:  # no names or text from inside the field
            name = clean(node.title or node.desc or node.label or node.placeholder)
            self.record(node, role or "textfield", name, path, context, row)
            return

        signature = None
        scroll_arrow = node.subrole in ("AXIncrementArrow", "AXDecrementArrow") and any(
            n.role == "AXScrollBar" for n in path)
        if node.role in IGNORED_ROLES or scroll_arrow:
            self.omitted[node] = "accessibility-part"
        elif node.subrole in IGNORED_SUBROLES and not (in_page(node) or tab and node.subrole == "AXCloseButton"):
            self.omitted[node] = "window-control"
        elif role == "row" and _layout_row(node, path):
            self.omitted[node] = "layout-row"
        elif role and _is_shown(node):
            name = _name(node, role)
            if role == "row" and not (name or node.focused or node.selected or node.unread or _row_contents(node)):
                self.omitted[node] = "empty-row"
            else:
                signature = (role, name, node.href)
                if signature == direct:
                    self.omitted[node] = "exact-double"
                elif (e := self.record(node, role, name, path, context, row)) is not None:
                    if role == "row":
                        row, context = node, clean(name, 60) or context
                    if role == "tab":
                        tab = None if e.page else e
                    elif tab and role == "button" and (node.subrole == "AXCloseButton" or CLOSE_NAME.match(name)):
                        self.tab_buttons.setdefault(tab.id, []).append((node, e))
        elif role == "tab":
            tab = None
        elif is_text(node):
            name = own_text(node)
            if not (parent and parent.role == "AXWindow" and name == clean(parent.title)):
                self.record(node, "text", name, path, context, row)
        elif not role:
            inner = container_name(node, context)
            if node.role == "AXWindow" or not self.repeats_title(node, inner):
                context = inner

        # Web pages are already in reading order. An invisible or duplicate control can still hold visible ones.
        for kid in node.kids if node.web else in_reading_order(node.kids):
            self.visit(kid, (*path, node), context, row, signature, tab)

    def record(
        self, node: Node, role: str, name: str, path: tuple[Node, ...], context: str, row: Node | None,
    ) -> Element | None:
        before = len(self.elements)
        self.add(node, role, name, path, context, row)
        if len(self.elements) == before:
            return None
        e = self.elements[-1]
        e.id = len(self.elements)
        if role == "row":
            # The backend checks rows using their own name and text at the time of the Action.
            e.handle.name = name_of(node, role)
        return e

    def close_tabs(self, browser: bool) -> list[Element]:
        closers = []
        for tab in self.elements:
            if tab.role != "tab" or tab.page:
                continue
            buttons = self.tab_buttons.get(tab.id, [])
            if buttons:
                _, close = next((pair for pair in buttons if pair[0].subrole == "AXCloseButton"), buttons[0])
                close.name = close.name or "Close"
                close.context = tab.name
                close.closes = tab.id
                closers.append(close)
            elif browser:
                closers.append(Element(
                    0, "button", "Close", tab.rect,
                    enabled=tab.enabled, context=tab.name, handle=replace(tab.handle), closes=tab.id, unshown=True,
                ))
        return closers


def _role(node: Node, parent: Node | None) -> str:
    if node.role in LAYOUT_ROWS or node.subrole in LAYOUT_ROWS:
        return "row"
    if node.role == "AXCell" and parent and parent.role in LAYOUT_ROWS:
        return ""
    return role_of(node, parent)


def _name(node: Node, role: str) -> str:
    """A control's own name, or its caption when that contains no other controls."""
    name = next((label for text in (node.title, node.desc, node.label, node.placeholder)
                 if (label := clean(text, maxsize))), "")
    if node.role == "AXDisclosureTriangle" and not (node.title or node.desc):
        return name_of(node, role)
    if not name and role not in INPUTS:
        separator = ", " if role == "row" else " "
        name = own_text(node, maxsize) if node.role in TEXT_ROLES else ""
        name = name or separator.join(_captions(node))
    return name or SUBROLE_NAMES.get(node.subrole, "") or clean(node.help, maxsize) or _from_id(node, role)


def _captions(node: Node) -> Iterator[str]:
    for kid in node.kids:
        if kid.secure or _is_ignored(kid) or _role(kid, node):
            continue
        if _is_shown(kid) and (is_text(kid) or kid.role == "AXImage") and (name := own_text(kid, maxsize)):
            yield name
        else:
            yield from _captions(kid)


def _row_contents(node: Node) -> bool:
    for kid in node.kids:
        role = _role(kid, node)
        if _is_shown(kid) and not _is_ignored(kid) and (role and role != "row" or kid.secure):
            return True
        if not kid.secure and _row_contents(kid):
            return True
    return False


def _layout_row(node: Node, path: tuple[Node, ...]) -> bool:
    if node.role in LAYOUT_ROWS or node.subrole in LAYOUT_ROWS:
        return True
    table = next((n for n in reversed(path) if n.role == "AXTable" or n.role in LAYOUT_TABLES), None)
    if table is None or not node.web:
        return False
    if table.role in LAYOUT_TABLES or table.subrole in LAYOUT_TABLES:
        return True
    # The link-only shape also requires that there be no controls inside those links.
    if node.title or node.desc or node.label or node.pressable or not only_links(node):
        return False
    return all(n is node or role_of(n) in ("", "link") for n in node.walk())


@dataclass(slots=True)
class _Open:
    """A line that may still get others under it."""

    element: int | None
    kind: str
    name: str
    page: bool
    lines: list[_Open]

    def closed(self) -> Line:
        return Line(self.element, self.kind, self.name, self.page, tuple(line.closed() for line in self.lines))


def _outline(reader: _Reader, synthetic: list[Element], where: grouping.Where) -> tuple[Line, ...]:
    """From the elements up, so that a container with nothing in it never gets a line."""
    own = {id(node): i for i, (_, node) in where.items()}
    cards = _repeated_cards(reader, where)
    top: list[_Open] = []
    lines: dict[int, _Open | None] = {}  # id(node) -> its line, None when it has none
    under: dict[int, _Open] = {}  # element id -> its line
    for ancestors, node in where.values():
        path = (*ancestors, node)
        into = top
        for step in path:
            if id(step) not in lines:
                if (i := own.get(id(step))) is not None:
                    line = under[i] = _Open(i, "", "", False, [])
                else:
                    line = _container(step, step is path[0], reader)
                    if line is None and step in cards:
                        line = _Open(None, "group", "", in_page(step), [])
                lines[id(step)] = line
                if line:
                    into.append(line)
            if line := lines[id(step)]:
                into = line.lines
    for button in synthetic:
        under[button.closes].lines.insert(0, _Open(button.id, "", "", False, []))
    return tuple(line.closed() for line in top)


def _repeated_cards(reader: _Reader, where: grouping.Where) -> set[Node]:
    """Find unnamed sibling blocks with matching roles and kinds of contents."""

    @cache
    def contents(node: Node, parent: Node) -> tuple[int, int, frozenset[str]]:
        role = _role(node, parent)
        if node.secure:
            return 1, 1, frozenset({role or "textfield"})
        ignored = reader.omitted.get(node) in ("accessibility-part", "window-control", "layout-row")
        kind = "" if ignored else role or ("text" if is_text(node) and own_text(node) else "")
        kinds = {kind} if kind else set()
        count = entries = int(bool(kind))
        for kid in node.kids:
            size, child_entries, child_kinds = contents(kid, node)
            count += size
            entries += child_entries
            kinds.update(child_kinds)
        # A wrapper around just one control or section adds no boundary of its own.
        if entries > 1 and (kind or _container(node, False, reader) is not None):
            entries = 1
        return count, entries, frozenset(kinds)

    cards: set[Node] = set()
    # Only parents used in the outline matter, but all their children count, whether in view or not.
    for parent in {node for path, _ in where.values() for node in path}:
        siblings = [
            kid for kid in parent.kids
            if kid.kids and not kid.secure and not _role(kid, parent) and kid not in reader.omitted
            and not clean(kid.title or kid.desc or kid.label) and _container(kid, False, reader) is None
        ]
        if len(siblings) < 3:
            continue
        similar: dict[tuple[str, str, frozenset[str]], list[Node]] = defaultdict(list)
        for sibling in siblings:
            count, entries, kinds = contents(sibling, parent)
            if count >= 3 and entries > 1 and kinds - {"text"}:
                similar[sibling.role, sibling.subrole, kinds].append(sibling)
        for cohort in similar.values():
            if len(cohort) >= 3:
                cards.update(cohort)
    contents.cache_clear()
    return cards


def _container(node: Node, root: bool, reader: _Reader) -> _Open | None:
    """The line of something that holds elements and isn't one, if it gets one."""
    omitted = reader.omitted.get(node)
    # Chromium calls its main area and its info bars dialogs; inside a window, only sheets and dialogs of a page are.
    if omitted == "layout-row":
        kind = "row"
    elif omitted:
        return None
    elif node.subrole in DIALOG_SUBROLES and (node.web or root):
        kind = "dialog"
    elif node.role in ("AXWindow", "AXApplication", "AXCell"):
        return None
    else:
        kind = SUBKINDS.get(node.subrole) or KINDS.get(node.role, "")
    # A heading is named by what is in it.
    name = "" if kind == "heading" else clean(node.title or node.desc or node.label)
    if name and reader.repeats_title(node, name):
        name = ""
    if not kind:
        if not name:
            return None
        kind = NAMED_KINDS.get(node.role, "group")
    # A web area is named by the page's title, which is no text in it.
    return _Open(None, kind, name, in_page(node) and node.role != "AXWebArea", [])

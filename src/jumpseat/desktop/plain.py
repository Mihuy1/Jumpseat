"""Reads a window for the Plain list: every control stays by itself, and an outline says what each one is inside.

Pure code, like `macos_tree`, whose reading of roles and names it shares. None of that reader's filters, which drop
or rename one control because of another, is used here."""
from __future__ import annotations

from dataclasses import dataclass

from ..types import Area, Element, Line, Rect
from . import grouping
from .macos_tree import (
    DIALOG_SUBROLES,
    Node,
    _Builder,
    _cap,
    _is_ignored,
    _label_from_neighbours,
    _tell_twins_apart,
    _without_link_preview,
    clean,
    close_buttons,
    in_page,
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


@dataclass(frozen=True, slots=True)
class Read:
    """What the Plain list is written from. `elements` includes the close buttons of tabs."""

    elements: list[Element]
    shortened: bool
    outline: tuple[Line, ...]
    areas: tuple[Area, ...]  # not written; for our own code. No Items


def read(roots: list[Node], usable: Rect | None = None, *, browser: bool) -> Read:
    reader = _Reader(next((r for r in roots if r.role == "AXWindow"), None), usable, unnamed=True)
    for root in roots:
        reader.visit(root, (), "", None)
    found = _label_from_neighbours(reader.elements)
    found = _without_link_preview(found, reader.paths, roots)
    _tell_twins_apart(found, reader.paths, unnamed=True)
    elements = _cap(found)
    for i, element in enumerate(elements, 1):
        element.id = i
    where = {e.id: (reader.paths[id(e)], reader.nodes[id(e)]) for e in elements}
    closers = close_buttons(elements, where, browser=browser)
    return Read(
        [*elements, *closers], len(elements) < len(found), _outline(reader, elements, closers, where),
        grouping.areas(roots, elements, where),
    )


class _Reader(_Builder):
    def visit(self, node: Node, path: tuple[Node, ...], context: str, row: Node | None) -> None:
        if not node.secure:
            super().visit(node, path, context, row)
        elif not _is_ignored(node):  # a password field: nothing inside it is looked at
            name = clean(node.title or node.desc or node.label or node.placeholder)
            self.add(node, role_of(node, path[-1] if path else None) or "textfield", name, path, context, row)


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


def _outline(reader: _Reader, elements: list[Element], closers: list[Element],
             where: dict[int, tuple[tuple[Node, ...], Node]]) -> tuple[Line, ...]:
    """From the elements up, so that a container with nothing in it never gets a line."""
    own = {id(node): i for i, (_, node) in where.items()}
    top: list[_Open] = []
    lines: dict[int, _Open | None] = {}  # id(node) -> its line, None when it has none
    under: dict[int, _Open] = {}  # element id -> its line
    for element in elements:
        ancestors, node = where[element.id]
        into = top
        for step in (*ancestors, node):
            if id(step) not in lines:
                if (i := own.get(id(step))) is not None:
                    line = under[i] = _Open(i, "", "", False, [])
                else:
                    line = _container(step, step is ancestors[0], reader)
                lines[id(step)] = line
                if line:
                    into.append(line)
            if line := lines[id(step)]:
                into = line.lines
    for button in closers:
        under[button.closes].lines.insert(0, _Open(button.id, "", "", False, []))
    return tuple(line.closed() for line in top)


def _container(node: Node, root: bool, reader: _Reader) -> _Open | None:
    """The line of something that holds elements and isn't one, if it gets one."""
    # Chromium calls its main area and its info bars dialogs; inside a window, only sheets and dialogs of a page are.
    if node.subrole in DIALOG_SUBROLES and (node.web or root):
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

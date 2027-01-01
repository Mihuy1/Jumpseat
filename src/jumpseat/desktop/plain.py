"""Read the Current window for the Screen list, with one element per control and an outline of its surroundings."""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import cache
from itertools import count
from sys import maxsize

from ..listing import shown_value
from ..types import PICTURE, Area, Element, Line, Rect
from .areas import Where, areas
from .macos_tree import (
    CLOSE_NAME,
    DIALOG_SUBROLES,
    IGNORED_ROLES,
    IGNORED_SUBROLES,
    INPUTS,
    MAX_FULL,
    MAX_NAME,
    READABLE,
    SUBROLE_NAMES,
    TEXT_ROLES,
    Handle,
    Node,
    _Builder,
    _from_id,
    _is_ignored,
    _label_from_neighbours,
    _near,
    _unwrapped,
    clean,
    container_name,
    in_page,
    in_reading_order,
    inner_text,
    intersect,
    is_shown,
    is_text,
    name_of,
    only_links,
    own_text,
    role_of,
)

MAX_JOINED = 300
MAX_BESIDE = 60  # characters of the text that tells what a control without a name is
_Control = tuple[str, str, str | None, bool]  # (role, shown name, value, name was cut)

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
    """What the Screen list is written from, with each real element's place in the source tree."""

    elements: list[Element]
    outline: tuple[Line, ...]
    areas: tuple[Area, ...]  # not written; for our own code
    where: Where
    omitted: dict[Node, str]  # intentional exclusions other than visibility, for offline coverage


def read(roots: list[Node], usable: Rect | None = None, *, browser: bool) -> Read:
    reader = _Reader(next((r for r in roots if r.role == "AXWindow"), None), usable)
    for root in roots:
        reader.visit(root, (), "", None)
    reader.merge_texts()
    reader.add_pictures(_new_pictures(reader))
    closers = reader.close_tabs(browser)
    ordinary = sorted((e for e in reader.elements if not e.closes), key=lambda e: reader.met[id(e)])
    # Reserve the late numbers for tab close buttons regardless of whether the browser shows them.
    elements = [*ordinary, *closers]
    tabs = {e.id: i for i, e in enumerate(ordinary, 1) if e.role == "tab"}
    for i, e in enumerate(elements, 1):
        e.id = i
        if e.closes:
            e.closes = tabs[e.closes]
    where = {e.id: (reader.paths[id(e)], reader.nodes[id(e)]) for e in reader.elements}
    controls = {where[e.id][1] for e in reader.elements if e.role not in ("row", "text", PICTURE)}
    _label_from_neighbours([
        e for e in reader.elements if e.role not in ("text", PICTURE) or controls.isdisjoint(where[e.id][0])
    ])
    reader.tell_twins_apart()
    return Read(
        elements, _outline(reader, [e for e in closers if e.unshown], where),
        areas(roots, ordinary, where), where, reader.omitted,
    )


@dataclass(frozen=True, slots=True)
class _Picture:
    """A visible picture with a description, kept until nearby texts are merged so repeats can be dropped."""

    met: int  # its place in reading order, counted with the elements
    path: tuple[Node, ...]
    node: Node
    name: str
    rect: Rect  # what of it can be seen
    context: str = ""


class _Reader(_Builder):
    def __init__(self, window: Node | None, usable: Rect | None) -> None:
        super().__init__(window, usable)
        self.omitted: dict[Node, str] = {}
        self.tab_buttons: dict[int, list[tuple[Node, Element]]] = {}
        self.raw: dict[int, str] = {}
        self.controls = 0  # met so far, also those that aren't listed
        self.after: dict[int, int] = {}  # id(text element) -> how many controls came before it
        self.order = count()
        self.met: dict[int, int] = {}  # id(element) -> its place in reading order
        self.pictures: list[_Picture] = []

    def visit(
        self, node: Node, path: tuple[Node, ...], context: str, row: Node | None,
        direct: tuple[str, str, str] | None = None, tab: Element | None = None,
        control: _Control | None = None,
    ) -> None:
        parent = path[-1] if path else None
        role = _role(node, parent)
        self.controls += bool(role or node.secure)
        if node.secure:  # no names or text from inside the field
            name = clean(node.title or node.desc or node.label or node.placeholder)
            self.record(node, role or "textfield", name, path, context, row)
            return

        signature = None
        if node.role in IGNORED_ROLES or any(n.role == "AXScrollBar" for n in path):
            self.omitted[node] = "accessibility-part"
        elif node.subrole in IGNORED_SUBROLES and parent and parent.role == "AXWindow" and not in_page(node):
            self.omitted[node] = "window-control"
        elif role == "row" and _layout_row(node, path):
            self.omitted[node] = "layout-row"
        elif role and is_shown(node):
            name = _name(node, role)
            if role == "row" and not (name or node.focused or node.selected or node.unread or _row_contents(node)):
                self.omitted[node] = "empty-row"
            else:
                signature = (role, name, node.href)
                if (name or node.href) and signature == direct:  # else nothing says that they are the same
                    self.omitted[node] = "exact-double"
                elif (e := self.record(node, role, name, path, context, row)) is not None:
                    cut = len(name) > MAX_NAME and e.name.endswith("…")
                    control = (role, e.name, e.value, cut)
                    if role == "row":
                        row, context = node, clean(name, 60) or context
                    if role == "tab":
                        tab = None if e.page else e
                    elif tab and role == "button" and _is_tab_close(node, name):
                        self.tab_buttons.setdefault(tab.id, []).append((node, e))
        elif role == "tab":
            tab = None
        elif node.role == "AXHeading":
            before = len(self.elements)
            for kid in node.kids if node.web else in_reading_order(node.kids):
                self.visit(kid, (*path, node), context, row, signature, tab, control)
            if (not any(e.name for e in self.elements[before:]) and (name := own_text(node, maxsize))
                    and not (parent and parent.role == "AXWindow" and clean(name) == clean(parent.title))
                    and not _repeats_control(name, control)):
                leaf = Node("AXStaticText", node.rect, node.visible, value=_raw_text(node),
                            web=node.web, tab_list=node.tab_list, ref=node.ref)
                self._record_text(leaf, _raw_text(node), name, (*path, node), context, row)
            return
        elif is_text(node):
            name = own_text(node, maxsize)
            if (not (parent and parent.role == "AXWindow" and clean(name) == clean(parent.title))
                    and not _repeats_control(name, control)):
                self._record_text(node, _raw_text(node), name, path, context, row)
        elif not role:
            self._picture(node, path, context, control)
            inner = _container_name(node, context)
            if node.role == "AXWindow" or not self.repeats_title(node, inner):
                context = inner
            if (node.web and node.kids and _container(node, not path, self) is None
                    and self._join_paragraph(node, path, context, row, control)):
                return

        # Web pages are already in reading order. An invisible or duplicate control can still hold visible ones.
        for kid in node.kids if node.web else in_reading_order(node.kids):
            self.visit(kid, (*path, node), context, row, signature, tab, control)

    def _record_text(
        self, node: Node, raw: str, name: str, path: tuple[Node, ...], context: str, row: Node | None,
    ) -> Element | None:
        if not name:
            return None
        if len(name) >= 2:
            e = self.record(node, "text", name, path, context, row)
        else:
            seen = self._visible_text(node)
            if seen is None:
                return None
            e = Element(
                id=len(self.elements) + 1, role="text", name=name, rect=seen, enabled=node.enabled,
                focused=node.focused, selected=node.selected, page=in_page(node),
                context=context if context != name else "", native_id=node.identifier,
                handle=Handle(node.ref, node.rect or seen, seen.center, name, web=node.web, press=False),
            )
            self.elements.append(e)
            self.met[id(e)] = next(self.order)
            self.paths[id(e)] = path
            self.nodes[id(e)] = node
        if e is not None:
            self.raw[id(e)] = raw
            self.after[id(e)] = self.controls
        return e

    def _picture(self, node: Node, path: tuple[Node, ...], context: str, control: _Control | None) -> None:
        if (node.role == "AXImage" and (name := own_text(node, maxsize)) and not _repeats_control(name, control)
                and (seen := self._visible_text(node))):
            self.pictures.append(_Picture(next(self.order), path, node, clean(name, 200), seen, context))

    def add_pictures(self, pictures: list[_Picture]) -> None:
        for p in pictures:
            e = Element(
                id=0, role=PICTURE, name=p.name, rect=p.rect, enabled=p.node.enabled,
                focused=p.node.focused, selected=p.node.selected, page=in_page(p.node),
                context=p.context if p.context != p.name else "", native_id=p.node.identifier,
                handle=Handle(p.node.ref, p.node.rect or p.rect, p.rect.center, p.name, web=p.node.web, press=False),
            )
            self.elements.append(e)
            self.met[id(e)] = p.met
            self.paths[id(e)] = p.path
            self.nodes[id(e)] = p.node

    def _visible_text(self, node: Node) -> Rect | None:
        seen = node.visible
        if seen is None or seen.w < 4 or seen.h < 4:
            return None
        if in_page(node) and self.usable:
            seen = intersect(seen, self.usable)
            if seen is None or seen.h < min(READABLE, node.rect.h if node.rect else READABLE):
                return None
        return seen

    def _join_paragraph(
        self, node: Node, path: tuple[Node, ...], context: str, row: Node | None, control: _Control | None,
    ) -> bool:
        """Join an unnamed web container's split text when it holds no controls, containers or password fields."""
        if _has_control_or_container(node, self):
            return False
        leaves: list[tuple[Node, str, str, Rect]] = []
        images: list[Node] = []
        total_texts = 0
        stack = list(reversed(node.kids))
        while stack:
            n = stack.pop()
            if n.secure or _is_ignored(n):
                continue
            if is_text(n):
                text = own_text(n, maxsize)
                if text:
                    total_texts += 1
                    seen = self._visible_text(n)
                    if seen is not None and not _repeats_control(text, control):
                        leaves.append((n, _raw_text(n), text, seen))
                continue
            if sum(_unwrapped(k).role == "AXImage" and bool(own_text(_unwrapped(k))) for k in n.kids) > 1:
                return False
            if n.role == "AXImage":
                images.append(n)
            stack.extend(reversed(n.kids))
        if total_texts == 0:
            return False

        def add_images() -> None:  # the paragraph is not walked again, so its pictures are met here
            for image in images:
                self._picture(image, (*path, node), context, control)

        if not leaves:
            add_images()
            return True
        joined = _join_pieces([(raw, text) for _, raw, text, _ in leaves])
        if not joined or len(joined) > MAX_JOINED:
            return False
        box = _union([r for _, _, _, r in leaves])
        first = leaves[0][0]
        holder = Node("AXStaticText", box, box, value=joined, web=node.web, tab_list=node.tab_list, ref=first.ref)
        e = self._record_text(holder, joined, joined, (*path, node), context, row)
        if e is not None and len(leaves) > 1:
            e.handle.text_refs = tuple(n.ref for n, *_ in leaves)
        add_images()
        return True

    def merge_texts(self) -> None:
        """Join adjacent web text elements under the same parent when no control or container lies between them."""
        merged: list[Element] = []
        group: list[Element] = []

        def flush() -> None:
            if not group:
                return
            if len(group) == 1:
                e = group[0]
                if _says_something(e.name):
                    merged.append(e)
            else:
                pieces = [(self.raw.get(id(e), e.name), e.full or e.name) for e in group]
                joined = _join_pieces(pieces)
                if len(joined) <= MAX_JOINED:
                    first = group[0]
                    first.name = clean(joined, 200)
                    first.full = clean(joined, MAX_FULL) if len(joined) > len(first.name) else ""
                    first.rect = _union([e.rect for e in group])
                    first.handle.text_refs = tuple(
                        ref for e in group for ref in (e.handle.text_refs or (e.handle.ref,)))
                    if _says_something(first.name):
                        merged.append(first)
                else:
                    merged.extend(e for e in group if _says_something(e.name))
            group.clear()

        for e in self.elements:
            if e.role == "text" and e.page:
                if group and (self.paths[id(group[-1])] != self.paths[id(e)]
                              or self.after[id(group[-1])] != self.after[id(e)]):
                    flush()
                group.append(e)
            else:
                flush()
                merged.append(e)
        flush()
        self.elements = merged

    def record(
        self, node: Node, role: str, name: str, path: tuple[Node, ...], context: str, row: Node | None,
    ) -> Element | None:
        before = len(self.elements)
        self.add(node, role, name, path, context, row)
        if len(self.elements) == before:
            return None
        e = self.elements[-1]
        e.id = len(self.elements)
        self.met[id(e)] = next(self.order)
        if role == "row":
            # The backend checks rows using their own name and text at the time of the Action.
            e.handle.name = name_of(node, role)
        return e

    def tell_twins_apart(self) -> None:
        """The context of controls that are called the same is the text of the largest block that
        holds only one of them, and of a control without a name the nearest text. It is not written in the list, but
        confirmations, Serious actions and checking a control again go by it."""
        controls = [e for e in self.elements if e.role not in ("text", "row", PICTURE) and not e.closes]
        total = Counter(_called(e) for e in controls)
        held = Counter((id(n), _called(e)) for e in controls for n in self.paths[id(e)])

        @cache
        def around(node: Node) -> str:
            return clean(inner_text(node, skip_controls=True), 60)

        for e in controls:
            if total[_called(e)] < 2 and not (e.nameless and not e.context):
                continue
            for ancestor in reversed(self.paths[id(e)]):
                if held[id(ancestor), _called(e)] > 1 or ancestor.role in ("AXWindow", "AXWebArea"):
                    break
                if (text := around(ancestor)) and text != e.name:
                    e.context = text
                    if e.nameless:
                        break
        around.cache_clear()

    def close_tabs(self, browser: bool) -> list[Element]:
        closers = []
        for tab in self.elements:
            if tab.role != "tab" or tab.page:
                continue
            buttons = self.tab_buttons.get(tab.id, [])
            if buttons:
                _, close = next(
                    (pair for pair in buttons if pair[0].subrole == "AXCloseButton"),
                    next((pair for pair in buttons if _is_tab_close_class(pair[0])), buttons[0]),
                )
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


def _is_tab_close_class(node: Node) -> bool:
    return not in_page(node) and "TabCloseButton" in node.dom_classes


def _is_tab_close(node: Node, name: str) -> bool:
    return node.subrole == "AXCloseButton" or _is_tab_close_class(node) or bool(CLOSE_NAME.match(name))


def _called(e: Element) -> tuple[str, str]:
    return e.role, e.name


def _beside(node: Node, path: tuple[Node, ...]) -> str:
    """The text that a control without a name has a container of its own with, such as a folder's arrow and the folder's
    name. With another control in there, nothing says which of the two the text is about."""
    for i in range(len(path) - 1, -1, -1):
        ancestor = path[i]
        if ancestor.role in ("AXWindow", "AXWebArea") or _role(ancestor, path[i - 1] if i else None):
            return ""
        if any(n is not node for n in _controls_in(ancestor)):
            return ""
        if text := clean(inner_text(ancestor, skip_controls=True), maxsize):
            return text if len(text) <= MAX_BESIDE else ""
    return ""


def _controls_in(node: Node) -> Iterator[Node]:
    """Also those out of view."""
    for kid in node.kids:
        if kid.secure or _role(kid, node):
            yield kid
        yield from _controls_in(kid)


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
        if is_shown(kid) and (is_text(kid) or kid.role == "AXImage") and (name := own_text(kid, maxsize)):
            yield name
        else:
            yield from _captions(kid)


def _row_contents(node: Node) -> bool:
    for kid in node.kids:
        role = _role(kid, node)
        if is_shown(kid) and not _is_ignored(kid) and (role and role != "row" or kid.secure):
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


def _container_name(node: Node, context: str) -> str:
    """Context for what is inside `node`, without walking into password fields."""
    if node.role in ("AXWindow", "AXWebArea", "AXApplication"):
        return context
    if node.role == "AXSheet" or node.subrole in DIALOG_SUBROLES:
        return clean(node.title or node.desc or node.label, 60) or "dialog"
    return container_name(node, context)


def _raw_text(node: Node) -> str:
    if node.role in TEXT_ROLES:
        return node.value if isinstance(node.value, str) and node.value else (node.title or node.desc)
    return node.title or node.desc


def _norm_text(text: str) -> str:
    return " ".join(str(text).casefold().split())


def _says_something(text: str) -> bool:
    """Not a lone "·" or "|" between other texts. A lone digit can be a score."""
    return len(text) >= 2 or text.isalnum()


def _has_words(text: str, words: str) -> bool:
    """Whether `words` are in `text` as whole words and numbers: "3" is not in "Room 13" or "4.3"."""
    if words == text:
        return True
    if words not in text:
        return False
    before = r"(?<!\w)" if words[0].isalnum() else ""
    after = r"(?!\w)" if words[-1].isalnum() else ""
    before += r"(?<!\d[.,:])" if words[0].isdecimal() else ""
    after += r"(?![.,:]\d)" if words[-1].isdecimal() else ""
    return bool(re.search(before + re.escape(words) + after, text))


def _repeats_control(text: str, control: _Control | None) -> bool:
    if control is None:
        return False
    role, shown, value, cut = control
    needle = _norm_text(text)
    if not needle:
        return True
    if role in INPUTS and value and _has_words(_norm_text(shown_value(value).removesuffix("…")), needle):
        return True
    shown_part = shown[:-1].rstrip() if cut else shown
    return _has_words(_norm_text(shown_part), needle)


def _join_pieces(pieces: list[tuple[str, str]]) -> str:
    out = prev_raw = ""
    for raw, text in pieces:
        if not text:
            continue
        if not out:
            out = text
        elif (prev_raw and raw and not prev_raw[-1].isspace() and not raw[0].isspace()
              and (raw[0] in ".,:;!?)]}%" or prev_raw[-1] in "([{")):
            out += text
        else:
            out += " " + text
        prev_raw = raw
    return out


def _union(rects: list[Rect]) -> Rect:
    x0 = min(r.x for r in rects)
    y0 = min(r.y for r in rects)
    x1 = max(r.x + r.w for r in rects)
    y1 = max(r.y + r.h for r in rects)
    return Rect(x0, y0, x1 - x0, y1 - y0)


def _has_control_or_container(node: Node, reader: _Reader) -> bool:
    stack = [(node, kid) for kid in node.kids]
    while stack:
        parent, n = stack.pop()
        if n.secure or _is_ignored(n) or _role(n, parent) or _container(n, False, reader) is not None:
            return True
        stack.extend((n, kid) for kid in n.kids)
    return False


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


def _new_pictures(reader: _Reader) -> list[_Picture]:
    """Those that say more than the text beside them."""
    if not reader.pictures:
        return []
    band = 64
    buckets: dict[int, list[tuple[Rect, str]]] = defaultdict(list)
    for e in reader.elements:
        if e.role != "text":
            continue
        item = (e.rect, _norm_text(e.full or e.name))
        for b in range(math.floor(e.rect.y / band), math.floor((e.rect.y + e.rect.h) / band) + 1):
            buckets[b].append(item)

    def repeated(p: _Picture) -> bool:
        needle = _norm_text(p.name)
        lo = math.floor((p.rect.y - 30) / band)
        hi = math.floor((p.rect.y + p.rect.h + 30) / band)
        for b in range(lo, hi + 1):
            for rect, said in buckets.get(b, ()):
                if _near(rect, p.rect) and _has_words(said, needle):
                    return True
        return False

    return [p for p in reader.pictures if not repeated(p)]


def _outline(
    reader: _Reader, synthetic: list[Element], where: Where,
) -> tuple[Line, ...]:
    """From the elements up, so that a container with nothing in it never gets a line."""
    shown = {e.id: e for e in reader.elements}
    own = {id(node): i for i, (_, node) in where.items()}
    cards = _repeated_cards(reader, where)
    top: list[_Open] = []
    lines: dict[int, _Open | None] = {}  # id(node) -> its line, None when it has none
    under: dict[int, _Open] = {}  # element id -> its line
    met: list[tuple[int, tuple[Node, ...]]] = [
        (reader.met[id(e)], (*where[e.id][0], where[e.id][1])) for e in reader.elements
    ]
    for _, path in sorted(met, key=lambda m: m[0]):
        into = top
        for step in path:
            if id(step) not in lines:
                if (i := own.get(id(step))) is not None:
                    e = shown[i]
                    beside = _beside(step, where[i][0]) if e.nameless else ""
                    line = under[i] = _Open(i, "", beside, e.page, [])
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


def _repeated_cards(reader: _Reader, where: Where) -> set[Node]:
    """Find unnamed sibling blocks with the same role and at least half of the kinds of contents in common: one post can have
    a control that the next has not."""

    @cache
    def contents(node: Node, parent: Node) -> tuple[int, int, frozenset[str], bool]:
        role = _role(node, parent)
        if node.secure:
            return 1, 1, frozenset({role or "textfield"}), False
        ignored = reader.omitted.get(node) in ("accessibility-part", "window-control", "layout-row")
        kind = "" if ignored else role or ("text" if is_text(node) and own_text(node) else "")
        kinds = {kind} if kind else set()
        count = entries = int(bool(kind))
        container = None if kind else _container(node, False, reader)
        has_section = container is not None and container.kind != "heading"
        for kid in node.kids:
            size, child_entries, child_kinds, child_section = contents(kid, node)
            count += size
            entries += child_entries
            kinds.update(child_kinds)
            has_section |= child_section
        # A wrapper around just one control or section adds no boundary of its own.
        if entries > 1 and (kind or container is not None):
            entries = 1
        return count, entries, frozenset(kinds), has_section

    cards: set[Node] = set()
    # Only parents used in the outline matter, but all their children count, whether in view or not.
    for parent in {node for path, _ in where.values() for node in path}:
        siblings = [
            kid for kid in parent.kids
            if kid.kids and not kid.secure and not _role(kid, parent) and kid not in reader.omitted
            and not clean(kid.title or kid.desc or kid.label) and _container(kid, False, reader) is None
        ]
        if len(siblings) < 2:
            continue
        rich: dict[tuple[str, str], list[tuple[Node, int, frozenset[str], bool]]] = defaultdict(list)
        for sibling in siblings:
            count, entries, kinds, has_section = contents(sibling, parent)
            if count >= 3 and entries > 1 and kinds - {"text"}:
                rich[sibling.role, sibling.subrole].append((sibling, count, kinds, has_section))
        for cohort in rich.values():
            made = Counter(kinds for _, _, kinds, _ in cohort)
            like = {a: sum(n for b, n in made.items() if 2 * len(a & b) >= len(a | b)) for a in made}
            matched = [sibling for sibling, _, kinds, _ in cohort if like[kinds] >= 3]
            if matched:
                cards.update(matched)
            elif len(cohort) == 2 and _pair_of_cards(cohort[0], cohort[1]):
                cards.update(sibling for sibling, *_ in cohort)
    contents.cache_clear()
    return cards


def _pair_of_cards(
    first: tuple[Node, int, frozenset[str], bool], second: tuple[Node, int, frozenset[str], bool],
) -> bool:
    """Two unnamed siblings are cards (not header+body or two page columns) when they share the exact
    same kinds of contents, have similar small item counts, contain no nested sections, and match in size.
    They also need a control that is no link, such as Play: that one has to be told whose it is. Two runs of links are
    more often parts of one text or a list of tags."""
    (a, count_a, kinds_a, sec_a), (b, count_b, kinds_b, sec_b) = first, second
    if sec_a or sec_b or kinds_a != kinds_b or not kinds_a - {"text", "link"}:
        return False
    if max(count_a, count_b) > 16 or min(count_a, count_b) * 2 < max(count_a, count_b):
        return False
    if not (a.rect and b.rect and a.rect.w > 0 and a.rect.h > 0 and b.rect.w > 0 and b.rect.h > 0):
        return False
    same_width = min(a.rect.w, b.rect.w) >= 0.8 * max(a.rect.w, b.rect.w)
    similar_height = min(a.rect.h, b.rect.h) >= 0.4 * max(a.rect.h, b.rect.h)
    return same_width and similar_height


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

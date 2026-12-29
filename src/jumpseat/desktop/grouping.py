"""Groups the listed elements the way a person sees a window: areas, and items within them.

Pure code, from the same node trees as `macos_tree.build`. It looks only at structure (roles,
landmarks, headings, repeated blocks, position), never at site names, addresses or class names.

An item is a block with one main thing: a video with its channel and views, a post, a search result.
It is found five ways, in this order. First, a row of a web table that is one thing: a mail, a
file. Then:

0. a flat run of siblings that repeats itself, for items with no block of their own (`runs`);
1. a heading that is a link (or holds one, or sits in one): the largest block around it that holds
   no other such heading;
2. an article: what pages mark as one post;
3. three or more sibling blocks of much the same make-up, each with a link and something else.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable

from ..types import Area, Element, Item, Observation, Rect
from .macos_tree import (
    DIALOG_SUBROLES,
    IGNORED_ROLES,
    ROLES,
    Node,
    clean,
    full_label,
    own_text,
    row_labels,
    row_texts,
)
from .runs import Run

Where = dict[int, tuple[tuple[Node, ...], Node]]  # element id -> (ancestors, node)

OPENERS = ("link", "button", "row")
CAPTIONED = {"button", "checkbox", "radio", "combobox", "slider", "menuitem"}
MAX_CONTROLS = 16  # a block with more controls than this is a section, not one item
MAX_TEXT = 2000  # characters in one item
MAX_TITLE = 100
MAX_DETAIL = 80
MAX_DETAILS = 160  # all details of one item together
MAX_CELLS = 4  # a row no control names in full is one item only when it says this little
MAX_PREVIEW = 60  # a long text in a row, such as the start of a mail
ORDER = ("dialog", "menu", "main content", "top bar", "sidebar", "footer", "tabs", "toolbar")
LANDMARKS = {
    "AXLandmarkMain": "main content", "AXLandmarkBanner": "top bar",
    "AXLandmarkNavigation": "", "AXLandmarkComplementary": "sidebar",
    "AXLandmarkContentInfo": "footer",
}


def group(roots: list[Node], elements: list[Element], where: Where) -> tuple[Area, ...]:
    """Every element is in exactly one area: as an entry, as an item's `open` or one of its
    `parts`, or, for a text inside an item, as part of that item's title and details."""
    tree = _Tree(elements, where)
    items: list[tuple[Node, Item]] = []
    taken: set[int] = set()  # id(node) of every node inside an item
    for finder in (tree.by_row, tree.by_run, tree.by_heading, tree.by_article, tree.by_repetition):
        for root in roots:
            for block, heading in finder(root, taken):
                if item := tree.item(block, heading):
                    items.append((block, item))
                    taken.update(id(n) for n in block.walk())

    item_of: dict[int, Item] = {}  # element id -> the item that shows it
    for block, item in items:
        for element_id in (item.open, *item.parts, *tree.texts_in(block)):
            item_of[element_id] = item

    place = _Places(roots, where)
    areas: dict[str, list[int | Item]] = {}
    done: set[int] = set()
    for element in elements:
        item = item_of.get(element.id)
        if item is None:
            entry: int | Item = tree.lone_item(element) or element.id
            areas.setdefault(place.of(element.id), []).append(entry)
        elif item.open not in done:
            done.add(item.open)
            areas.setdefault(place.of(item.open), []).append(item)
    return _in_order(areas)


def areas(roots: list[Node], elements: list[Element], where: Where) -> tuple[Area, ...]:
    """The areas with every element by itself and no items, for the Plain list."""
    place = _Places(roots, where)
    found: dict[str, list[int | Item]] = {}
    for element in elements:
        found.setdefault(place.of(element.id), []).append(element.id)
    return _in_order(found)


def _in_order(areas: dict[str, list[int | Item]]) -> tuple[Area, ...]:
    order = sorted(areas, key=lambda name: ORDER.index(name) if name in ORDER else len(ORDER))
    return tuple(Area(name, tuple(areas[name])) for name in order)


def main_text(obs: Observation) -> Element | None:
    """A text in the column that has the most to read, such as the chosen job and not the list of jobs beside it. It stands
    for that column when it is scrolled or read further. In front of everything, a dialog counts alone."""
    area = next((a for a in obs.areas if a.name in ("dialog", "menu", "main content")), None)
    if area is None:
        return None
    ids = {i for entry in area.entries for i in ((entry.open, *entry.parts) if isinstance(entry, Item) else (entry,))}
    there = [e for e in obs.elements if e.id in ids and not e.secure and not e.editable]
    texts = [e for e in there if e.role == "text"] or there
    if not texts:
        return None
    spans: dict[tuple[float, float], int] = defaultdict(int)
    for e in texts:
        spans[e.rect.x, e.rect.w] += len(e.full or e.name)
    items = list(spans.items())

    def beside(ax: float, aw: float, bx: float, bw: float) -> bool:
        return min(ax + aw, bx + bw) - max(ax, bx) < min(aw, bw) / 2

    said = {
        (ax, aw): sum(weight for (bx, bw), weight in items if not beside(ax, aw, bx, bw))
        for (ax, aw), _ in items
    }
    # Of texts that share a column the longest: a narrow one could be in two.
    return max(texts, key=lambda e: (said[e.rect.x, e.rect.w], len(e.full or e.name)))


def _shown(node: Node) -> bool:
    return node.visible is not None and node.visible.w >= 4 and node.visible.h >= 4


def _texts(block: Node) -> list[str]:
    """What is written in a block, in order. Captions of buttons are not about the item, and text
    a pixel high is there for screen readers only."""
    found: list[str] = []

    def visit(node: Node) -> None:
        if node.secure or node.role in IGNORED_ROLES:
            return
        if node is not block and ROLES.get(node.role) in CAPTIONED:
            return
        if node.role == "AXStaticText" or (node.role == "AXHeading" and not node.kids):
            text = own_text(node) if _shown(node) else ""
            if any(c.isalnum() for c in text):
                found.append(text)
            return
        for kid in node.kids:
            visit(kid)

    visit(block)
    joined: list[str] = []
    for text in found:  # "2" and "upvotes" are one thing to a reader
        if joined and joined[-1][-1].isdigit() and text[0].islower():
            joined[-1] = f"{joined[-1]} {text}"
        else:
            joined.append(text)
    return joined


def _heading_text(heading: Node) -> str:
    return clean(" ".join(_texts(heading)) or heading.title or heading.desc, MAX_TITLE)


def _details(texts: Iterable[str], title: str) -> tuple[str, ...]:
    """Short, without repeats, and without what the title already says."""
    rest: list[str] = []
    said = title.casefold().rstrip("…")
    for text in texts:
        low = text.casefold()
        if low in said or (said and low.startswith(said)):
            continue
        if any(low in other.casefold() for other in rest):
            continue
        rest.append(text)
    if any(len(t) <= MAX_DETAIL for t in rest):  # a long summary only if there is nothing else
        rest = [t for t in rest if len(t) <= MAX_DETAIL]
    out: list[str] = []
    used = 0
    for text in rest:
        text = clean(text, MAX_DETAIL)
        if used + len(text) > MAX_DETAILS:
            continue
        out.append(text)
        used += len(text)
    return tuple(out)


class _Tree:
    def __init__(self, elements: list[Element], where: Where) -> None:
        self.elements = {e.id: e for e in elements}
        self.where = where
        self.at = {id(node): self.elements[i] for i, (_, node) in where.items()}
        self.made_up: set[int] = set()  # id(node) of blocks put together by `runs`

    def inside(self, block: Node) -> list[Element]:
        return [e for n in block.walk() if (e := self.at.get(id(n)))]

    def texts_in(self, block: Node) -> list[int]:
        return [e.id for e in self.inside(block) if e.role == "text"]

    def controls(self, block: Node) -> list[Element]:
        """Without those that have no name: they belong to an item, but say nothing about what is one."""
        return [e for e in self.inside(block) if e.role != "text" and (e.focused or not e.nameless)]

    def _parts(self, block: Node, open_: Element) -> tuple[int, ...]:
        return tuple(e.id for e in self.inside(block) if e.role != "text" and e is not open_)

    # --- the ways to find blocks ----------------------------------------------------------------

    def by_row(self, root: Node, taken: set[int]) -> list[tuple[Node, None]]:
        out: list[tuple[Node, None]] = []

        def visit(node: Node) -> None:
            if node.role == "AXRow" and node.web and self._one_thing(node):
                out.append((node, None))
                return
            for kid in node.kids:
                visit(kid)

        visit(root)
        return out

    def _one_thing(self, row: Node) -> bool:
        itself = self.at.get(id(row))
        controls = [e for e in self.controls(row) if e is not itself]
        texts = row_texts(row)
        if not controls or not texts or len(controls) > MAX_CONTROLS:
            return False
        length = sum(len(t) for t in texts)
        if length > MAX_TEXT or any(n.role == "AXHeading" for n in row.walk()):
            return False
        if row_labels(row):
            return True
        # Otherwise every cell has to fit in the item's line, and without a link there must be a
        # row to click.
        return itself is not None and len(texts) <= MAX_CELLS and length <= MAX_DETAILS

    def _row_item(self, row: Node) -> Item | None:
        itself = self.at.get(id(row))
        controls = self.controls(row)
        texts = row_texts(row)
        labels = row_labels(row)
        # Who and what: a short first cell, such as a sender, says too little by itself.
        head = 2 if labels and len(texts) > 2 and len(texts[0]) <= 40 else 1
        title = clean(", ".join(texts[:head]), MAX_TITLE)
        links = [e for e in controls if e.role == "link" and e.name]
        open_ = next(
            (e for e in links if full_label(self.where[e.id][1]) in labels),
            next((e for e in links if e.name in texts[:head]), itself),
        )
        if open_ is None:
            return None
        rest = texts[head:]
        last = [rest.pop()] if rest and len(rest[-1]) <= 20 else []  # a time, a date, a size
        # Words a full label has and the screen doesn't, such as "unread".
        written = " ".join(texts).casefold()
        marks = dict.fromkeys(
            piece for label in labels for piece in re.split(r"\s*(?:[,;|·]| - )\s*", label)
            if 1 < len(piece) <= 20 and any(c.isalpha() for c in piece)
            and piece.casefold() not in written
        )
        details = [*last, *list(marks)[:2], *(clean(t, MAX_PREVIEW) for t in rest)]
        return Item(title, tuple(details), open_.id, self._parts(row, open_), row.visible)

    def _headings(self, root: Node) -> list[tuple[Node, tuple[Node, ...]]]:
        """Headings that open something, with their ancestors."""
        found: list[tuple[Node, tuple[Node, ...]]] = []

        def visit(node: Node, path: tuple[Node, ...]) -> None:
            if node.role == "AXHeading" and _shown(node) and self._opener(node, path):
                if _heading_text(node):
                    found.append((node, path))
                return
            for kid in node.kids:
                visit(kid, (*path, node))

        visit(root, ())
        return found

    def _opener(self, heading: Node, path: tuple[Node, ...]) -> Element | None:
        inner = [e for e in self.controls(heading) if e.role in OPENERS]
        if inner:
            return max(inner, key=lambda e: len(e.name))
        for node in reversed(path):
            if (element := self.at.get(id(node))) and element.role in OPENERS:
                return element
        return None

    def by_run(self, root: Node, taken: set[int]) -> list[tuple[Node, Node | None]]:
        run = Run(self.controls, _texts, self._linked_heading)
        out: list[tuple[Node, Node | None]] = []

        def visit(node: Node) -> None:
            for kid in node.kids:
                visit(kid)
            if node.web and node.subrole != "AXDocumentArticle":
                inside = {id(n) for block, _ in out for n in block.walk()}
                for block in run.split(node, taken | inside):
                    self.made_up.add(id(block.node))
                    out.append((block.node, block.heading))

        visit(root)
        return out

    def _linked_heading(self, node: Node) -> Node | None:
        """The one linked heading in `node`, if it has exactly one."""
        found = self._headings(node)
        return found[0][0] if len(found) == 1 else None

    def by_heading(self, root: Node, taken: set[int]) -> list[tuple[Node, Node]]:
        headings = [
            (h, path) for h, path in self._headings(root) if id(h) not in taken
        ]
        count: dict[int, int] = {}
        for _, path in headings:
            for node in path:
                count[id(node)] = count.get(id(node), 0) + 1
        out = []
        for heading, path in headings:
            block, repeated = heading, False
            for node in reversed(path):
                if count[id(node)] > 1:
                    repeated = True
                    break
                if not self._may_be_item(node):
                    break
                block = node
            # One heading alone on a page says nothing about where its block ends.
            if repeated:
                out.append((block, heading))
        return out

    def by_article(self, root: Node, taken: set[int]) -> list[tuple[Node, None]]:
        out: list[tuple[Node, None]] = []

        def visit(node: Node) -> None:
            if node.subrole == "AXDocumentArticle" and id(node) not in taken:
                free = not any(id(n) in taken for n in node.walk())
                if free and self._may_be_item(node):
                    out.append((node, None))
                    return
            for kid in node.kids:
                visit(kid)

        visit(root)
        return out

    def by_repetition(self, root: Node, taken: set[int]) -> list[tuple[Node, None]]:
        out: list[tuple[Node, None]] = []

        def visit(node: Node) -> bool:
            """Whether there are items in here, which makes this block too big to be one."""
            if id(node) in taken:
                return True
            holds = [visit(kid) for kid in node.kids]
            if not node.web:
                return any(holds)
            alike: list[list[tuple[Node, frozenset[str]]]] = []
            for kid, has_items in zip(node.kids, holds, strict=True):
                if has_items or not self._may_repeat(kid):
                    continue
                shape = _shape(kid)
                for found in alike:
                    first = found[0][1]
                    if len(first & shape) >= 0.6 * len(first | shape):
                        found.append((kid, shape))
                        break
                else:
                    alike.append([(kid, shape)])
            blocks = [kid for found in alike if len(found) >= 3 for kid, _ in found]
            out.extend((kid, None) for kid in blocks)
            return bool(blocks) or any(holds)

        visit(root)
        return out

    def _may_be_item(self, block: Node) -> bool:
        if block.role in ("AXWindow", "AXWebArea", "AXApplication", "AXRow", "AXTable"):
            return False
        if block.subrole in LANDMARKS or block.subrole in DIALOG_SUBROLES:
            return False
        if len(self.controls(block)) > MAX_CONTROLS:
            return False
        return sum(len(t) for t in _texts(block)) <= MAX_TEXT

    def _may_repeat(self, block: Node) -> bool:
        if block.role in ROLES or not _shown(block) or block.visible.h < 24:
            return False  # a control is already one thing
        if not self._may_be_item(block):
            return False
        controls = self.controls(block)
        links = [e for e in controls if e.role == "link" and e.name]
        if not links:
            return False
        main = max(links, key=lambda e: len(e.name))
        rivals = {e.name for e in links if len(e.name) >= max(20, 0.6 * len(main.name))}
        if len(rivals - {main.name}) > 0:
            return False  # several headlines: a section, not one item
        low = main.name.casefold()
        others = [t for t in _texts(block) if t.casefold() not in low and len(t) > 1]
        return bool(others) or any(e.name and e.name != main.name for e in controls)

    # --- what a block says ----------------------------------------------------------------------

    def item(self, block: Node, heading: Node | None) -> Item | None:
        if block.role == "AXRow" and block.web:
            return self._row_item(block)
        controls = self.controls(block)
        openers = [e for e in controls if e.role in OPENERS and not _is_menu(self.where[e.id][1])]
        if not openers:
            return None
        texts = _texts(block)
        itself = self.at.get(id(block))
        whole = itself is not None and itself.role in OPENERS
        if heading is not None:
            path = _path_to(block, heading)
            open_ = self._opener(heading, path)
            if open_ not in openers:
                return None
            title = _heading_text(heading)
        elif whole:
            open_ = itself
            # A post's own words come before those of a post it quotes.
            title = next((t for t in texts if len(t) >= 40), max(texts, key=len, default=itself.name))
        elif id(block) in self.made_up:
            # Titles are written larger than what is said about them.
            open_ = max(openers, key=lambda e: (self._letter_height(e), len(e.name)))
            title = open_.name
        else:
            # A short button does something to the item ("Buy now", "Like") rather than open it.
            links = [e for e in openers if e.role == "link"] or [
                e for e in openers if e.role != "button" or len(e.name.split()) > 4
            ]
            if not links:
                return None
            # A name linked twice (a title and a sheet laid over the block) is the item itself.
            # Otherwise the longest name is the title rather than the author. Of two the same, the
            # smaller one is the title.
            names = Counter(e.name for e in links if e.name)
            open_ = max(links, key=lambda e: (names[e.name] > 1, len(e.name), -e.rect.w * e.rect.h))
            title = open_.name
            if len(title) < 12:
                title = max(texts, key=len, default=title) or title
        title = clean(title, MAX_TITLE)
        if not title:
            return None
        if heading is None and len(controls) == 1 and not _details(texts, title):
            return None  # nothing to group
        return Item(title, _details(texts, title), open_.id, self._parts(block, open_), block.visible)

    def _letter_height(self, element: Element) -> int:
        texts = [
            n.visible.h for n in self.where[element.id][1].walk()
            if n.role == "AXStaticText" and _shown(n)
        ]
        return round(min(texts)) if texts else 0

    def lone_item(self, element: Element) -> Item | None:
        """A single link that is a whole card: what it is called and what else it says."""
        if element.role not in ("link", "button"):
            return None
        node = self.where[element.id][1]
        headings = [n for n in node.walk() if n.role == "AXHeading" and _heading_text(n)]
        texts = _texts(node)
        if headings:
            title = _heading_text(headings[0])
        elif element.role == "link" and len(texts) > 1:
            # Only when its name begins with a headline that is also written in it; otherwise the
            # name says it all.
            name = element.name.casefold().rstrip("…")
            longest = max(texts, key=len).casefold()
            said = len(longest) >= 25 and (name.startswith(longest) or longest.startswith(name))
            title = clean(max(texts, key=len), MAX_TITLE) if said else ""
        else:
            return None
        details = _details(texts, title) if title else ()
        return Item(title, details, element.id, rect=element.rect) if details else None


def _is_menu(node: Node) -> bool:
    return node.role in ("AXPopUpButton", "AXMenuButton")


def _path_to(block: Node, target: Node) -> tuple[Node, ...]:
    """The ancestors of `target` from `block` down."""

    def find(node: Node) -> tuple[Node, ...] | None:
        if node is target:
            return ()
        for kid in node.kids:
            if (rest := find(kid)) is not None:
                return (node, *rest)
        return None

    return find(block) or ()


def _shape(block: Node) -> frozenset[str]:
    """Which kinds of things a block is made of, and roughly how wide it is."""
    kinds = {f"{n.role}/{n.subrole}" for n in block.walk() if _shown(n)}
    width = block.rect.w if block.rect else 0
    return frozenset(kinds | {f"width {round(width / 100)}"})


class _Places:
    """Which area an element is in."""

    def __init__(self, roots: list[Node], where: Where) -> None:
        self.where = where
        # Popovers and panels come before the window they are over.
        self.main_root = roots[-1] if roots else None
        self.web = {}  # id(web area) -> (its rect, the rect of its main landmark or None)
        self.has_web = set()  # id(root) of roots with a web page in them
        for root in roots:
            for node in root.walk():
                if node.role != "AXWebArea" or not node.visible:
                    continue
                mains = [
                    n.visible for n in node.walk()
                    if n.subrole == "AXLandmarkMain" and n.visible and n.visible.h > 100
                ]
                main = max(mains, key=lambda r: r.w * r.h, default=None)
                self.web[id(node)] = node.visible, main
                self.has_web.add(id(root))

    def of(self, element_id: int) -> str:
        ancestors, node = self.where[element_id]
        path = (*ancestors, node)
        root = path[0]
        if root.role in ("AXMenu", "AXList"):
            return "menu"
        if root is not self.main_root:
            return "dialog"
        for n in path:
            if n.role == "AXSheet" or (n.subrole in DIALOG_SUBROLES and (n.web or n is root)):
                return "dialog"
            if n.role == "AXMenu":
                return "menu"
        if any(n.role == "AXToolbar" for n in path):
            return "toolbar"
        web = next((n for n in path if id(n) in self.web), None)
        if web is None:
            if any(n.role == "AXTabGroup" for n in path):
                return "tabs"
            if id(root) in self.has_web:
                return "toolbar"  # the browser's own bars around the page
            listed = any(n.role in ("AXOutline", "AXTable", "AXList") for n in path)
            if listed and _is_side(node.visible, root.rect):
                return "sidebar"
            return "main content"
        page, main = self.web[id(web)]
        inside = path[path.index(web) + 1:]
        for n in inside:
            if n.subrole in LANDMARKS and n.visible:
                return LANDMARKS[n.subrole] or _by_position(n.visible, page, main)
        return _by_position(node.visible, page, main, inside)


def _is_side(rect: Rect | None, around: Rect | None) -> bool:
    if rect is None or around is None:
        return False
    x = rect.x + rect.w / 2
    return x < around.x + around.w * 0.25 or x > around.x + around.w * 0.8


def _by_position(
    rect: Rect | None, page: Rect, main: Rect | None, blocks: tuple[Node, ...] = ()
) -> str:
    if rect is None:
        return "main content"
    x, y = rect.x + rect.w / 2, rect.y + rect.h / 2
    if main is not None:
        if x < main.x or x > main.x + main.w:
            return "sidebar"
        if y < main.y:
            return "top bar"
        return "footer" if y > main.y + main.h else "main content"
    for block in blocks:  # no landmarks: a tall narrow column at an edge, or a low band on top
        r = block.visible
        if r is None:
            continue
        if r.w <= page.w * 0.25 and r.h >= page.h * 0.5 and _is_side(r, page):
            return "sidebar"
        if r.w >= page.w * 0.9 and r.h <= page.h * 0.12 and r.y <= page.y + 8:
            return "top bar"
    return "main content"

"""Which part of the window each element is in, such as the sidebar or a dialog, and the text that stands for the main part.

Pure code, from the same node trees as `macos_tree`. It looks only at structure (roles, landmarks, position), never at site
names, addresses or class names. The areas are not written in the Screen list: our own code goes by them.
"""
from __future__ import annotations

from collections import defaultdict

from ..types import Area, Element, Observation, Rect
from .macos_tree import DIALOG_SUBROLES, Node

Where = dict[int, tuple[tuple[Node, ...], Node]]  # element id -> (ancestors, node)

ORDER = ("dialog", "menu", "main content", "top bar", "sidebar", "footer", "tabs", "toolbar")
LANDMARKS = {
    "AXLandmarkMain": "main content", "AXLandmarkBanner": "top bar",
    "AXLandmarkNavigation": "", "AXLandmarkComplementary": "sidebar",
    "AXLandmarkContentInfo": "footer",
}


def areas(roots: list[Node], elements: list[Element], where: Where) -> tuple[Area, ...]:
    """Every element is in exactly one area."""
    place = _Places(roots, where)
    found: dict[str, list[int]] = {}
    for element in elements:
        found.setdefault(place.of(element.id), []).append(element.id)
    order = sorted(found, key=lambda name: ORDER.index(name) if name in ORDER else len(ORDER))
    return tuple(Area(name, tuple(found[name])) for name in order)


def main_text(obs: Observation) -> Element | None:
    """A text in the column that has the most to read, such as the chosen job and not the list of jobs beside it. It stands
    for that column when it is scrolled or read further. In front of everything, a dialog counts alone."""
    area = next((a for a in obs.areas if a.name in ("dialog", "menu", "main content")), None)
    if area is None:
        return None
    ids = set(area.entries)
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

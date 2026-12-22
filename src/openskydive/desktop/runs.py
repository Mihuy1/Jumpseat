"""Items that have no container of their own.

Browsers leave plain wrappers out of the accessibility tree, so a feed or grid often arrives as one
flat run of siblings: picture, title, author, views, menu, picture, title, ... This splits such a
run into blocks, one per item, in one of three ways:

- at empty siblings or separator lines that recur between them;
- around three or more bare linked headings, one per item;
- by a pattern of the same kinds of things repeating exactly.

Where the next item begins is decided by where things are: the parts of an item lie together. When
neither position nor the pattern settles it, nothing is grouped, since a wrong author is worse
than none.

Pure code. A `Run` is given what the node tree can't say by itself: the controls, texts and linked
heading inside a node.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from math import hypot

from ..types import Element, Rect
from .macos_tree import Node

MAX_BODY = 10  # things in one item besides its title
MAX_ITEM_TEXT = 400  # characters; more is a document section, not an item in a list
MAX_PERIOD = 6


@dataclass(frozen=True, slots=True)
class Block:
    node: Node  # made up here, around the siblings that belong together
    heading: Node | None


@dataclass(slots=True, eq=False)
class _Token:
    node: Node
    kind: str  # "" for an empty sibling or a separator line
    rect: Rect | None
    heading: Node | None  # set when the sibling is a linked heading and nothing else


class Run:
    def __init__(
        self,
        controls: Callable[[Node], list[Element]],
        texts: Callable[[Node], list[str]],
        heading: Callable[[Node], Node | None],
    ) -> None:
        self.controls, self.texts, self.heading = controls, texts, heading

    def split(self, parent: Node, taken: set[int]) -> list[Block]:
        """Blocks among the children of `parent`, [] when there is no clear pattern."""
        stretches: list[list[_Token]] = [[]]
        for kid in parent.kids:
            if any(id(n) in taken for n in kid.walk()):
                stretches.append([])
            else:
                stretches[-1].append(self._token(kid))
        out: list[Block] = []
        for tokens in stretches:
            if len(tokens) < 4:
                continue
            content = [t for t in tokens if t.kind and t.rect]
            out += (
                self._by_separator(tokens)
                or self._by_heading(content)
                or self._by_pattern(content)
            )
        return out

    def _token(self, node: Node) -> _Token:
        controls, texts = self.controls(node), self.texts(node)
        roles = sorted({e.role for e in controls})
        kind = "+".join(roles) or ("text" if texts else "")
        heading = self.heading(node)
        if heading is not None and (
            len(controls) != len(self.controls(heading)) or texts != self.texts(heading)
        ):
            heading = None
        return _Token(node, kind, node.visible, heading)

    def _block(self, tokens: list[_Token], heading: Node | None = None) -> Block:
        rect = _union([t.rect for t in tokens])
        node = Node("AXGroup", rect, rect, web=True, kids=[t.node for t in tokens])
        return Block(node, heading)

    def _plausible(self, block: Block) -> bool:
        """A link to open, something besides it, and not a whole list of headlines."""
        links = [e for e in self.controls(block.node) if e.role == "link" and e.name]
        if not links or sum(map(len, self.texts(block.node))) > MAX_ITEM_TEXT:
            return False
        longest = max(len(e.name) for e in links)
        rivals = {e.name for e in links if len(e.name) >= max(30, 0.7 * longest)}
        others = len(self.controls(block.node)) > 1 or len(self.texts(block.node)) > 1
        return len(rivals) <= 1 and others

    # --- the three ways -------------------------------------------------------------------------

    def _by_separator(self, tokens: list[_Token]) -> list[Block]:
        segments: list[list[_Token]] = [[]]
        separators = 0
        for token in tokens:
            if token.kind:
                segments[-1].append(token)
            else:
                separators += 1
                segments.append([])
        if separators < 3:
            return []
        found = [
            block for segment in segments
            if 2 <= len(segment) <= MAX_BODY and all(t.rect for t in segment)
            and self._plausible(block := self._block(segment))
        ]
        return found if len(found) >= 3 else []

    def _by_heading(self, tokens: list[_Token]) -> list[Block]:
        titles = [i for i, t in enumerate(tokens) if t.heading is not None]
        if len(titles) < 3:
            return []
        lead = tokens[: titles[0]]
        bodies = [tokens[a + 1: b] for a, b in pairwise(titles)]
        if not any(bodies):
            return []
        tail = tokens[titles[-1] + 1:]

        # How many of the things between two titles belong to the second one.
        leads: list[int] = []
        for body, (a, b) in zip(bodies, pairwise(titles), strict=True):
            if len(body) > MAX_BODY:
                return []
            split = _widest_break(tokens[a: b + 1])
            if split is None:
                # Position says nothing. They all follow their title only if the run does not
                # also begin with such a thing and does end with one.
                last = body[-1].kind if body else ""
                if last and ((lead and lead[-1].kind == last) or not tail
                             or last not in {t.kind for t in tail}):
                    return []
                split = len(body)
            leads.append(len(body) - split)

        starts = [titles[0]]
        usual = Counter(leads).most_common(1)[0][0]
        if 0 < usual <= len(lead):
            seen = {
                tuple(t.kind for t in body[len(body) - k:])
                for body, k in zip(bodies, leads, strict=True) if k
            }
            if tuple(t.kind for t in lead[-usual:]) in seen:
                starts = [titles[0] - usual]
        starts += [b - k for b, k in zip(titles[1:], leads, strict=True)]

        ends = starts[1:]
        # The last item has no next title to end it: take what the other items are made of.
        own = [
            tokens[title + 1: end]
            for title, end in zip(titles, ends, strict=False)
        ]
        kinds = {t.kind for body in own for t in body}
        longest = max(map(len, own))
        reach = max(
            (_distance(t.rect, _union([u.rect for u in tokens[start: title + 1 + i]]))
             for start, title, body in zip(starts, titles, own, strict=False)
             for i, t in enumerate(body)),
            default=0,
        )
        end = titles[-1] + 1
        while (
            end < len(tokens) and end - titles[-1] - 1 < longest and tokens[end].kind in kinds
            and _distance(tokens[end].rect, _union([t.rect for t in tokens[starts[-1]: end]]))
            <= reach + 4
        ):
            end += 1
        ends.append(end)

        blocks = [
            self._block(tokens[start: stop], tokens[title].heading)
            for start, title, stop in zip(starts, titles, ends, strict=True)
        ]
        if any(sum(map(len, self.texts(b.node))) > MAX_ITEM_TEXT for b in blocks):
            return []
        return blocks

    def _by_pattern(self, tokens: list[_Token]) -> list[Block]:
        kinds = [t.kind for t in tokens]
        single = [len(self.controls(t.node)) <= 1 for t in tokens]
        for period in range(2, MAX_PERIOD + 1):
            best: tuple[float, list[Block]] | None = None
            for start in range(len(tokens) - 3 * period + 1):
                unit = kinds[start: start + period]
                if "link" not in unit or "text" not in unit:
                    continue  # menus and toolbars are links and buttons only
                count = 1
                while kinds[start + count * period: start + (count + 1) * period] == unit:
                    count += 1
                stop = start + count * period
                if count < 3 or not all(single[start:stop]):
                    continue
                units = [tokens[i: i + period] for i in range(start, stop, period)]
                inside = max(
                    _distance(u[i].rect, _union([t.rect for t in u[:i]]))
                    for u in units for i in range(1, period)
                )
                between = min(
                    _distance(_union([t.rect for t in a]), _union([t.rect for t in b]))
                    for a, b in pairwise(units)
                )
                if between < inside * 1.3 + 4:
                    continue  # where one ends and the next begins isn't visible
                blocks = [self._block(u) for u in units]
                if all(map(self._plausible, blocks)) and (not best or between > best[0]):
                    best = between, blocks
            if best:
                return best[1]
        return []


def _widest_break(run: list[_Token]) -> int | None:
    """`run` is a title, what follows it, and the next title. Returns how many of the things in
    between go with the first: the split that leaves the widest space. None if none stands out."""
    spaces = [
        _distance(_union([t.rect for t in run[:i]]), _union([t.rect for t in run[i:]]))
        for i in range(1, len(run))
    ]
    if len(spaces) == 1:
        return 0
    best = max(range(len(spaces)), key=spaces.__getitem__)
    second = max(s for i, s in enumerate(spaces) if i != best)
    return best if spaces[best] >= second * 1.3 + 4 else None


def _union(rects: list[Rect | None]) -> Rect:
    real = [r for r in rects if r]
    if not real:
        return Rect(0, 0, 0, 0)
    x, y = min(r.x for r in real), min(r.y for r in real)
    return Rect(x, y, max(r.x + r.w for r in real) - x, max(r.y + r.h for r in real) - y)


def _distance(a: Rect | None, b: Rect | None) -> float:
    """The space between two rectangles, 0 when they touch or overlap."""
    if not a or not b:
        return 0
    dx = max(a.x - (b.x + b.w), b.x - (a.x + a.w), 0)
    dy = max(a.y - (b.y + b.h), b.y - (a.y + a.h), 0)
    return hypot(dx, dy)

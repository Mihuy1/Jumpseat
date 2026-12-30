"""From what the model names to places on the screen. The model gives numbers from the list, words and names of
areas, never coordinates."""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from .. import spans
from ..desktop.base import Desktop
from ..listing import BEYOND
from ..types import (
    PICTURE,
    Area,
    Column,
    DesktopError,
    Drawing,
    Element,
    Item,
    Line,
    Look,
    Mark,
    Observation,
    Passage,
    Rect,
)

SHAPES = ("circle", "box", "underline", "arrow")
MOST = 12  # marks
LONGEST_LABEL = 60
HELD = 24  # things looked at again for each marked place
LINE = 22  # points; a link up to this height is only a line of words, a taller one has room of its own
CONTROL = 60  # points; up to this height a button whose label isn't written in it is marked instead of the words
MOST_PIECES = 16  # texts that one mark's words may go over
GAP = 60  # points between two texts that are read as one
DRIFT = 1.0  # points a mark may shift before a batch is re-measured


@dataclass(slots=True)
class Part:
    """A thing, and the words that are meant in it."""

    element: Element
    words: str = ""  # "": all of it
    last: bool = False  # the words end it, so of several places in it the last one counts


@dataclass(slots=True)
class Place:
    """What one end of a mark is on, and where that is, in view or not."""

    parts: list[Part]
    lines: list[Rect] = field(default_factory=list)
    shown: bool = False
    folded: bool = False
    start: Rect | None = None  # before a tall passage is trimmed to the visible lines
    held: list[tuple[Element, Look]] | None = None  # Watch baseline captured during `measure()`; None if unmeasured
    trimmed: bool = False  # trimmed to the visible lines of a tall passage

    @property
    def rect(self) -> Rect:
        return around(self.lines)


@dataclass(slots=True)
class Found:
    """A mark whose place is known."""

    shape: str
    label: str
    places: list[Place]  # one, and for an arrow a second where it ends

    @property
    def rect(self) -> Rect:
        return around([p.rect for p in self.places])

    @property
    def shown(self) -> bool:
        return all(p.shown for p in self.places)

    @property
    def folded(self) -> bool:
        return any(p.folded for p in self.places)

    @property
    def said(self) -> str:
        """The words that are marked, or what the thing is called."""
        part = self.places[0].parts[0]
        return part.words or part.element.name


def find(marks: tuple[dict[str, Any], ...], ids: frozenset[int], seen: Observation, now: Observation,
         desktop: Desktop) -> tuple[list[Found], int]:
    """The marks with a place on the page as it is `now`, and how many have none. `ids` are the ones the model was shown, in
    `seen`."""
    places, found, lost = _Places(seen, now, ids, desktop), [], 0
    # First what is without doubt: it tells apart words that are on the screen more than once.
    anchored: dict[int, tuple[Place, Element | None]] = {}
    sure: list[Rect] = []
    for i, mark in enumerate(marks[:MOST]):
        if hit := places.anchor(mark):
            anchored[i] = hit
            sure.append(hit[0].rect)
    places.sure = sure
    for i, mark in enumerate(marks[:MOST]):
        try:
            shape = mark["shape"]
            places.shape = "" if shape == "arrow" else shape
            on = mark["on"]
            first = _reuse_anchor(anchored.get(i), on, places) or places.of(on)
            ends = [first] + ([places.of(mark["to"])] if shape == "arrow" else [])
            label = " ".join("".join(c if c.isprintable() else " " for c in str(mark.get("label", ""))).split())
        except (AttributeError, KeyError, TypeError, ValueError):  # the schema is enforced by the server, not trusted
            lost += 1
            continue
        if shape in SHAPES and all(ends):
            new = Found(shape, label[:LONGEST_LABEL], ends)
            if shape == "arrow" or not any((f.shape, f.label, f.places[0].lines) == (shape, new.label, ends[0].lines) for f in found):
                found.append(new)  # one mark over another is not two marks
            places.taken.append((shape, _letters(str(on.get("words", ""))), ends[0].parts[0].element))
        else:
            lost += 1
    return found, lost


def _reuse_anchor(hit: tuple[Place, Element | None] | None, on: dict[str, Any], places: _Places) -> Place | None:
    """Reuse an anchored Place unless an earlier mark with the same shape and words already took that element."""
    if hit is None:
        return None
    place, near = hit
    words = _letters(str(on.get("words", "")))
    element = place.parts[0].element
    if words and element is not near and any(
            (places.shape, words) == (s, w) and element is e for s, w, e in places.taken):
        return None
    return place


def draw(found: list[Found], now: Observation, desktop: Desktop) -> Drawing | None:
    """What to put on the screen. None when another window is in front."""
    window = desktop.look_at_window()
    if window is None or window[0] != now.window_key:
        return None
    marks = [Mark(f.shape, f.places[0].rect, f.places[1].rect if len(f.places) > 1 else None, f.label,
                  tuple(f.places[0].lines) if f.shape == "underline" and len(f.places[0].lines) > 1 else ())
             for f in found]
    held: list[list[tuple[Element, Look]]] = []
    owners: list[tuple[int, bool]] = []
    for mark_index, f in enumerate(found):
        for place_index, p in enumerate(f.places):
            group = _held([part.element for part in p.parts], desktop) if p.held is None else p.held
            if group:
                held.append(group)
                owners.append((mark_index, bool(place_index)))
    return Drawing(marks, now.elements, window, held, tuple(owners))


def measure(place: Place, desktop: Desktop, column: Column | None) -> bool:
    """Where it is now. False when it is gone, or can't be told exactly."""
    lines, shown, held = [], True, []
    keep = _sampled(place.parts)
    for i, part in enumerate(place.parts):
        e = part.element
        # A text spans its whole column, so the place of the words themselves is asked for.
        wordy = part.words or e.role == "text" or e.role == "link" and e.rect.h <= LINE
        try:
            if wordy and (written := desktop.written(e, part.words, part.last)):
                lines += written.lines
                shown &= written.shown
                if i in keep:
                    try:
                        if look := desktop.look_at(e):
                            held.append((e, look))
                    except DesktopError:
                        pass
                continue
            if part.words and (e.role in ("text", "link", "row") or e.rect.h > CONTROL):
                return False  # never something larger than the words
            look = desktop.look_at(e) if e.handle is not None else None
        except DesktopError:
            return False
        lines.append(look[0] if look else e.rect)
        if i in keep and look:
            held.append((e, look))
    if not lines:
        return False
    if shown and any(part.element.page for part in place.parts):
        first = place.parts[0].element
        shown = not desktop.covered(first, *lines[0].center)
    place.start = lines[0]
    place.lines, place.shown, place.held, place.trimmed = lines, shown, held, False
    place.folded = not shown and column is not None and any(
        (p.tucked or "folded" in (p.where, p.cut)) and written_in(p, part.element) for part in place.parts for p in column.passages)
    return True


def settle(found: list[Found], desktop: Desktop,
           column: Column | Callable[[Found], Column | None] | None = None,
           *, retries: int = 3,
           trim: Callable[[Place, Column], None] | None = None) -> tuple[list[Found], list[Found]]:
    """Re-verify a batch of measured marks so sequential reads cannot leave mixed coordinates.

    Re-measures when any mark shifts mid-batch. If a mark keeps moving across retries while
    others stay still, drops only the moving mark(s). Returns `(stable, dropped)`."""
    if sum(len(f.places) for f in found) <= 1:
        return found, []
    active, dropped = list(found), []
    for _ in range(retries):
        if sum(len(f.places) for f in active) <= 1:
            return active, dropped
        next_active: list[Found] = []
        moved: list[int] = []
        for f in active:
            col = column(f) if callable(column) else column
            old = [tuple(p.lines) for p in f.places]
            was_trimmed = [p.trimmed for p in f.places]
            if not all(_measure_one(p, desktop, col, trim if t else None) for p, t in zip(f.places, was_trimmed, strict=True)):
                dropped.append(f)
                continue
            new = [tuple(p.lines) for p in f.places]
            if any(not _same_lines(a, b) for a, b in zip(old, new, strict=True)):
                moved.append(len(next_active))
            next_active.append(f)
        active = next_active
        if not moved:
            return active, dropped
    unstable = set(moved)
    dropped.extend(f for i, f in enumerate(active) if i in unstable)
    return [f for i, f in enumerate(active) if i not in unstable], dropped


def _measure_one(place: Place, desktop: Desktop, column: Column | None,
                 trim: Callable[[Place, Column], None] | None) -> bool:
    if not measure(place, desktop, column):
        return False
    if trim is not None and column is not None:
        trim(place, column)
    return True


def _same_lines(a: tuple[Rect, ...], b: tuple[Rect, ...]) -> bool:
    return len(a) == len(b) and all(
        abs(x - y) <= DRIFT for ra, rb in zip(a, b, strict=True) for x, y in zip(ra, rb, strict=True)
    )


def _sampled(parts: list[Part]) -> set[int]:
    """Indices into `parts` whose elements are kept as the Watch baseline."""
    eligible = [i for i, part in enumerate(parts) if part.element.handle is not None and not part.element.secure]
    if not eligible:
        return set()
    return set(eligible[::max(1, math.ceil(len(eligible) / HELD))])


def written_in(passage: Passage, element: Element) -> bool:
    ref = getattr(element.handle, "ref", None)
    same = passage.element is element or ref is not None and passage.element.handle.ref == ref
    return same or not passage.where and element.page and element.rect.contains(*passage.element.rect.center)


def _held(things: list[Element], desktop: Desktop) -> list[tuple[Element, Look]]:
    """What shows later whether a marked place is still the same: all that is in it, or some of very much."""
    things = [e for e in things if e.handle is not None and not e.secure]
    out = []
    for e in things[::max(1, math.ceil(len(things) / HELD))]:
        try:
            if look := desktop.look_at(e):
                out.append((e, look))
        except DesktopError:
            pass
    return out


class _Places:
    def __init__(self, seen: Observation, now: Observation, ids: frozenset[int], desktop: Desktop) -> None:
        self.seen, self.now, self.ids, self.desktop = seen, now, ids, desktop
        self.items = {i.open: i for a in now.areas for i in a.entries if isinstance(i, Item)}
        self.sure: list[Rect] | None = None  # None while finding unambiguous anchors
        # Marks that have their place, as shape, words and thing. The same again means another place that says so.
        self.taken: list[tuple[str, str, Element]] = []
        self.shape = ""  # of the mark that is being placed; not for where an arrow ends, as several may end at one thing

    def anchor(self, mark: dict[str, Any]) -> tuple[Place, Element | None] | None:
        """The place of a mark on one thing, when there is no doubt about it, with the element named by its id."""
        try:
            said = mark["on"]
            id = int(said["id"])
            if said.get("words") or id in self.ids:
                place = self.of(said)
                return (place, self._again(id)) if place else None
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        return None

    def of(self, said: dict[str, Any]) -> Place | None:
        parts = self._find(said)
        place = Place(parts) if parts else None
        return place if place and measure(place, self.desktop, self.now.column) else None

    def _find(self, said: dict[str, Any]) -> list[Part] | None:
        id, area = int(said["id"]), str(said.get("area", "")).strip("# ").casefold()
        words = " ".join(str(said.get("words", "")).split())
        words = words.removesuffix("...").strip("… ")  # the list cuts long texts short
        thing = self._again(id)
        if words:  # they say what is meant; an area only says which of several
            if parts := self._words(thing, words, area):
                return parts
            if id not in self.ids or thing is None or not self._says(thing, words):
                return None  # never something else than what the words say
        elif area and id not in self.ids:  # with both, the thing is meant and the area is only where it is
            return self._area(area)
        if thing is None:
            return None
        if item := self.items.get(thing.id):
            return [Part(e) for e in self._inside(item)]
        return [Part(thing)]

    def _says(self, thing: Element, words: str) -> bool:
        """Whether these are the words the list has for it, such as an item's title and details in one. Punctuation and
        spaces don't count, and "…" stands for what was left out."""
        item = self.items.get(thing.id)
        listed = (item.title, *item.details) if item else ()
        for text in (" ".join(listed), thing.full or thing.name, thing.value or ""):
            have, at = _letters(text), 0
            pieces = [p for p in map(_letters, re.split(r"…|\.\.\.", words)) if p]
            for piece in pieces:
                at = have.find(piece, at)
                if at < 0:
                    break
                at += len(piece)
            else:
                if pieces:
                    return True
        return False

    def _again(self, id: int) -> Element | None:
        """The thing with that number, on the screen as it is now."""
        old = self.seen.by_id(id) if id in self.ids else None
        if old is None or self.seen is self.now:
            return old
        same = [e for e in self.now.elements if (e.role, e.name, e.secure) == (old.role, old.name, old.secure)]
        before = [e for e in self.seen.elements if (e.role, e.name, e.secure) == (old.role, old.name, old.secure)]
        if len(same) == len(before):  # "Add to cart" on every row: the third one is still the third
            return same[next(i for i, e in enumerate(before) if e is old)]
        return same[0] if len(same) == 1 else None

    def _inside(self, item: Item) -> list[Element]:
        """What is in it, without the empty rest of its column."""
        opener = self.now.by_id(item.open)
        return [e for e in self.now.elements if item.rect and item.rect.contains(*e.rect.center)
                and e.rect.w * e.rect.h < item.rect.w * item.rect.h] or [opener] * (opener is not None)

    def _named(self, name: str) -> Area | None:
        """The area called that, or else the only one whose name has these words or is among them."""
        said = set(name.split())
        if not said:
            return None
        if self.now.outline and (wanted := _letters(name)):
            sections = [line for line in _lines(self.now.outline) if line.element is None
                        and line.kind != PICTURE and wanted in (
                _letters(line.kind), _letters(line.name), _letters(f"{line.kind} {line.name}"))]
            if sections:
                if len(sections) != 1:
                    return None
                return Area(name, tuple(line.element for line in _lines(sections[0].lines) if line.element is not None))
        found = [a for a in self.now.areas if a.name.casefold() == name] or [
            a for a in self.now.areas
            if (has := set(a.name.casefold().split())) and (said <= has or has <= said)]
        return found[0] if len(found) == 1 else None

    def _area(self, name: str) -> list[Part] | None:
        if area := self._named(name):
            return [Part(e) for i in area.entries
                    for e in (self._inside(i) if isinstance(i, Item) else [self.now.by_id(i)])
                    if e and (not self.now.outline or not (e.secure or e.unshown))]
        return None

    def _in_area(self, found: list[Element], name: str) -> list[Element]:
        """Those in the area of that name. All of them if there is none such or none is in it."""
        if not (area := self._named(name)):
            return found
        ids = {i for entry in area.entries for i in
               ((entry.open, *entry.parts) if isinstance(entry, Item) else (entry,))}
        rects = [i.rect for i in area.entries if isinstance(i, Item) and i.rect]  # the texts in items
        return [e for e in found if e.id in ids or any(r.contains(*e.rect.center) for r in rects)] or found

    def _words(self, near: Element | None, words: str, area: str) -> list[Part] | None:
        """What says these words. First in one thing in view, then over several, then in the text out of view, or there at
        once if that is what the area says."""
        where = next((w for w, title in BEYOND.items() if area in (w, title.casefold())), "")
        if where:
            return self._read(words, where) or self._read(words, "")
        plain = bool(self.now.outline)
        hits = {id(e): spans.find([e.full or e.name], words) for e in self.now.elements
                if not e.secure and (not plain or not e.unshown)}
        whole = any(h.whole for found in hits.values() for h in found)
        found = [e for e in self.now.elements if any(h.whole or not whole for h in hits.get(id(e), ()))]
        if not any(_letters(e.full or e.name) == _letters(words) for e in found) and (heading := self._heading(words)):
            return heading  # called just this, while what is in view only mentions it
        if not plain:
            # A Grouped list row says what the link in it says: the innermost one counts.
            found = [e for e in found if not any(_holds(e.rect, o.rect) for o in found)]
        if not found:
            return self._over_several(words) or self._read(words, "")
        free = [e for e in found if e is near or not any((self.shape, _letters(words)) == (shape, said) and e is thing
                                            for shape, said, thing in self.taken)]
        e = self._chosen(free or found, near, area, words)
        if e is None:
            return None
        return [Part(e, "" if _letters(words) == _letters(e.full or e.name) else words)]

    def _chosen(self, found: list[Element], near: Element | None, area: str, words: str) -> Element | None:
        """A numbered thing or its nearest match. Without a number, a unique match in the area or near another mark."""
        plain = bool(self.now.outline)
        if near and not plain:
            if (item := self.items.get(near.id)) and (
                    inside := [e for e in found if any(e is o for o in self._inside(item))]):
                return min(inside, key=lambda e: (len(e.full or e.name), e.role != "text"))
            return min(found, key=lambda e: math.dist(e.rect.center, near.rect.center))
        if near is not None and any(e is near for e in found):
            return near
        found = self._in_area(found, area)
        if near:
            # In the same card or section first: the next one's price may be closer than its own.
            shared = {e.id: _shared(self.now.outline, near.id, e.id) for e in found}
            closest = max(shared.values())
            found = [e for e in found if shared[e.id] == closest]
        if plain and (near or self.sure == []):
            # A nearby mark can identify a longer caption. Only use exact names as a fallback without one.
            said = _letters(words)
            found = [e for e in found if _letters(e.full or e.name) == said] or found
        if near:
            def distance(e: Element) -> float:
                return math.dist(e.rect.center, near.rect.center)

            first, *rest = sorted(found, key=distance)
            return None if rest and math.isclose(distance(first), distance(rest[0])) else first
        if len(found) > 1:
            if not self.sure:
                return None
            off = sorted((min(math.dist(e.rect.center, p.center) for p in self.sure), n) for n, e in enumerate(found))
            if off[1][0] <= 2 * off[0][0]:  # no mark at all is better than a wrong one
                return None
            return found[off[0][1]]
        return found[0]

    def _over_several(self, words: str) -> list[Part] | None:
        """A quote that goes on from one text to the next, such as a heading and the lines under it. Never from one item or
        column into another."""
        owner = {i: n for n, area in enumerate(self.now.areas) for entry in area.entries for i in
                 ((entry.open, *entry.parts) if isinstance(entry, Item) else (entry,))}
        boxes = [i.rect for i in self.items.values() if i.rect]
        runs: list[list[Element]] = []
        last: tuple | None = None
        for e in self.now.elements:
            if e.secure or e.role not in ("text", "link"):
                last = None if e.editable else last
                continue
            card = next((n for n, r in enumerate(boxes) if r.contains(*e.rect.center)), None)
            group = card, owner.get(e.id) if card is None else None
            if runs and last == group and _follows(runs[-1][-1].rect, e.rect):
                runs[-1].append(e)
            else:
                runs.append([e])
            last = group
        found = [parts for run in runs if len(run) > 1 for parts in _quoted(
            [e.full or e.name for e in run], words, lambda i, run=run: run[i])]
        return found[0] if len(found) == 1 else None

    def _heading(self, words: str) -> list[Part] | None:
        """The one heading of the main column that says just this."""
        same = [p for p in (self.now.column.passages if self.now.column else ())
                if p.heading and _letters(p.text) == _letters(words) != ""]
        return [Part(same[0].element)] if len(same) == 1 else None

    def _read(self, words: str, where: str) -> list[Part] | None:
        """In the text of the page's main column, also what is out of view. `where`: only there."""
        column = self.now.column
        if column is None:
            return None
        passages = column.passages
        if where:
            passages = [p for p in passages if where in (p.where, p.cut) or p.cut == "edge" and where != "folded"]
        if heading := self._heading(words):
            return heading
        found = _quoted([p.text for p in passages], words, lambda i: passages[i].element,
                        lambda a, b: _joined(passages[a], passages[b]))
        return found[0] if len(found) == 1 else None


def _lines(lines: tuple[Line, ...]) -> Iterator[Line]:
    for line in lines:
        yield line
        yield from _lines(line.lines)


def _shared(lines: tuple[Line, ...], a: int, b: int) -> int:
    """How many lines the two are both under, or are themselves."""
    for line in lines:
        ids = {inner.element for inner in _lines((line,))}
        if a in ids and b in ids:
            return 1 + _shared(line.lines, a, b)
    return 0


def _quoted(texts: list[str], words: str, element: Callable[[int], Element],
            joined: Callable[[int, int], bool] = lambda a, b: True) -> list[list[Part]]:
    """Every place where the words are in consecutive texts, as parts of them."""
    out = []
    for hit in spans.best(spans.find(texts, words)):
        touched = [i for i, *_ in hit.parts]
        if len(touched) > MOST_PIECES or not all(joined(a, b) for a, b in pairwise(touched)):
            continue
        out.append([Part(element(i), "" if texts[i][a:b].strip() == texts[i].strip() else texts[i][a:b].strip(),
                         last=a > 0 and len(touched) > 1) for i, a, b in hit.parts])
    return out


def _joined(a: Passage, b: Passage) -> bool:
    return (a.where == "folded") == (b.where == "folded") and (a.block == b.block or _follows(a.place, b.place))


def _follows(a: Rect, b: Rect) -> bool:
    """Whether what is written at `b` goes on from `a`: on the same line, or under it without a gap."""
    if abs(a.y + a.h - b.y - b.h) < max(a.h, b.h) / 2:
        return -4 <= b.x - a.x - a.w <= 30
    beside = min(a.x + a.w, b.x + b.w) - max(a.x, b.x) < min(a.w, b.w) / 2
    return -30 <= b.y - a.y - a.h <= GAP and (not beside or b.x < a.x)


def _letters(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _holds(outer: Rect, inner: Rect) -> bool:
    """Whether `inner` lies in `outer` and is smaller."""
    return (outer.x <= inner.x and outer.y <= inner.y and inner.x + inner.w <= outer.x + outer.w
            and inner.y + inner.h <= outer.y + outer.h and inner.w * inner.h < outer.w * outer.h)


def around(rects: list[Rect]) -> Rect:
    x, y = min(r.x for r in rects), min(r.y for r in rects)
    return Rect(x, y, max(r.x + r.w for r in rects) - x, max(r.y + r.h for r in rects) - y)

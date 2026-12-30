"""The screen list: an observation written out for the model.

    ## main content
    48 item "China's Plan to Invade Taiwan" [fern, 910K views]
      of 48: 49 button "More actions"
    text "Latest from fern"
    ## sidebar
    12 link "History"

A number in front means it can be clicked or typed into. Screen text is always inside quotes or
brackets on a single line, so a page can't write lines or areas of its own.

That is the Grouped list. An observation with an outline is written as the Plain list instead: every
element by itself, indented under what it is inside.

    page
      navigation
        12 link "History"
      image "A bench in a workshop"

A picture's description has no number.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from itertools import groupby, product
from urllib.parse import urlsplit

from .types import PICTURE, Column, Element, Item, Line, Observation, number

LIMIT = 6000  # characters
PLAIN_LIMIT = 30_000  # characters of the Plain list; what `more` gives comes on top, as do addresses
LOCAL_PLAIN_LIMIT = 12_000  # characters of the Plain list for a local model, whose context is smaller
MAX_TEXT = 160
MAX_VALUE = 100
MAX_PART = 60  # names of controls inside items
ADDRESS_ROOM = 3000  # extra characters for all destinations together
MAX_LEADS = 80  # where a link leads
MORE = 8000  # characters on top of LIMIT, for reading long texts in full; only cloud models get them
READ = 30_000  # the same, once, after `read_page`
LEAST = 200  # characters of a paragraph out of view that are worth showing when not all of it fits
FIRST = ("dialog", "menu", "main content")  # shortened last
FRONT = {"menu": 1, "dialog": 2}  # of the Plain list: what is in these is shortened last, in this order
OUTLINE = 800  # characters kept for headings that are further away than what else fits
CUT = {"edge": "partly out of view", "folded": "partly folded away"}
BEYOND = {"above": "above, not on screen", "below": "below, not on screen", "folded": "folded, not on screen"}
OPEN_IT = '(to show any of this, first click "show more", or use click_by_sight for "show more" if it is not in the list)'
KEEP = 5  # entries an outer area keeps as long as others have more
NESTING = "A line indented under another is inside it, two spaces for each level."


@dataclass(frozen=True, slots=True)
class Listing:
    text: str
    ids: frozenset[int]  # the elements the model may name, because it can see them
    trimmed: bool = False  # something was left out to stay within the limit
    unread: bool = False  # the page has more text than `more` had room for, or than could be read in the time


@dataclass(slots=True)
class _Entry:
    """One line, or an item's line with the line of its controls."""

    line: str
    ids: tuple[int, ...]
    keep: bool = False  # focused, selected or a field: not left out
    text: bool = False  # nothing to act on
    parts: str = ""
    part_ids: tuple[int, ...] = ()
    close: Element | None = None  # of a tab: its close button, written under it
    full: str = ""  # a text that `line` cuts short
    led: str = ""  # `line` and `parts` with where their links lead; only a cloud model is told
    parts_led: str = ""
    extra: int = 0  # characters of controls without a name; only a cloud model is told of them
    note: str = ""  # what of a text can't be seen; only a cloud model is told


def describe(obs: Observation, limit: int | None = None, more: int = 0) -> Listing:
    """`limit`: by default LIMIT, for the Plain list PLAIN_LIMIT.
    `more`: characters on top of `limit` for long texts, then for the text out of view in `obs.column`. Only a cloud
    model gets them, and with them where links lead, which comes on top of `limit` too: what else can be clicked is the
    same with and without. The same goes for the close buttons of tabs in the Grouped list. In the Plain list they are
    controls like any other: every model gets them, and they count towards `limit`."""
    longer = _longer(obs) if more else {}
    if longer and more > MORE:
        obs = replace(obs, elements=[replace(e, full=longer.get(e.id, e.full)) for e in obs.elements])
        longer = {}
    found = _describe(obs, limit, more)
    return replace(found, unread=True) if longer else found


def _describe(obs: Observation, limit: int | None, more: int) -> Listing:
    if obs.outline:
        return _plain_list(obs, PLAIN_LIMIT if limit is None else limit, more)
    limit = LIMIT if limit is None else limit
    closers = {e.closes: e for e in obs.elements if e.closes} if more else {}
    elements = {e.id: e for e in obs.elements}
    areas = obs.areas or ()
    if areas:
        sections = [(a.name, list(a.entries)) for a in areas]
    else:
        sections = [("", [e.id for e in obs.elements if not e.closes])]
    cut = _cut(obs) if more else {}
    named = Counter(
        (e.role, e.name) for _, entries in sections for i in entries
        if isinstance(i, int) and (e := elements.get(i))
    )
    built: list[tuple[str, list[_Entry]]] = []
    for name, entries in sections:
        out = []
        for entry in entries:
            if isinstance(entry, Item):
                if entry.open in elements:
                    out.append(_item(entry, elements, cloud=bool(more)))
            elif e := elements.get(entry):
                out.append(_element(e, twin=named[e.role, e.name] > 1, cloud=bool(more)))
                out[-1].note = cut.get(e.id, "")
                out[-1].close = closers.get(e.id)
        built.append((name, out))
    limit += sum(entry.extra for _, entries in built for entry in entries)  # they push nothing else out
    found, left = _fit(built, limit, more, leads=bool(more))
    beyond, cut_off = _beyond(obs.column, left) if more and obs.column else ("", False)
    return replace(found, text=f"{found.text}\n{beyond}", unread=found.unread or cut_off) if beyond else found


# --- lines -----------------------------------------------------------------------------------------


def _plain(text: str, limit: int = MAX_TEXT) -> str:
    """One line, and nothing in it that closes a quote or a bracket."""
    text = "".join(c if c.isprintable() else " " for c in str(text))
    text = " ".join(text.split()).replace('"', "'").replace("[", "(").replace("]", ")")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _usable(e: Element) -> bool:
    return e.role != "text" and e.enabled and not e.secure


def _protected(e: Element) -> bool:
    return e.focused or e.selected or e.editable or e.secure or e.role in ("textfield", "textarea")


def shown_value(value: str) -> str:
    """The part of a field value that can replace a separate line of text."""
    return _plain(value, MAX_VALUE)


def _state(e: Element) -> str:
    words = []
    if e.secure:
        words.append("password, not to be touched")
    elif e.value and _plain(e.value) and _plain(e.value) != _plain(e.name):
        words.append(f'value "{shown_value(e.value)}"')
    if e.low is not None and e.high is not None:
        said = _plain(e.said, MAX_PART)
        words.append(f"range {number(e.low)} to {number(e.high)}")
        words += [f'reads "{said}"'] if said and said != e.value else []
    if e.checked is not None:
        words.append("on" if e.checked else "off")
    elif e.role in ("checkbox", "radio"):
        words.append("state unknown")
    if e.open_state is not None:
        words.append("open" if e.open_state else "closed")
    if e.selected:
        words.append("selected")
    if e.focused:
        words.append("focused")
    if not e.enabled:
        words.append("disabled")
    return "".join(f", {w}" for w in words)


def destination(href: str) -> str:
    """Only the host, port and path for the model. The full address stays on the element."""
    try:
        url = urlsplit(href)
        if url.scheme not in ("http", "https") or not url.hostname or "\\" in url.netloc:
            return ""
        host = url.hostname.removeprefix("www.")
        port = f":{url.port}" if url.port is not None else ""
    except ValueError:
        return ""
    return f' → "{_plain(host + port + url.path, MAX_LEADS)}"'


def _leads(e: Element) -> str:
    return destination(e.href) if e.role == "link" else ""


def _control(e: Element, name: str | None = None, limit: int = MAX_TEXT, leads: bool | str = False,
             cloud: bool = False, beside: str = "") -> str:
    head = f"{e.id} " if _usable(e) else ""
    name = e.name if name is None else name
    name = f' "{_plain(name, limit)}"' if name else " without a name" if cloud and e.nameless else ""
    name += f', beside "{_plain(beside)}"' if beside and e.nameless else ""
    lead = leads if isinstance(leads, str) else (_leads(e) if leads else "")
    return f"{head}{e.role}{name}{lead}{_state(e)}"


def _whole(e: Element) -> str:
    """All of a text that its line cuts short, else ""."""
    return e.full or (e.name if len(e.name) > MAX_TEXT else "")


def _in_full(line: str, full: str, more: int, kind: str = "text") -> tuple[str, int, bool]:
    """The line of a long text with up to `more` characters more, what is left of them, and whether that was too few."""
    if more <= 0:
        return line, more, True
    longer = f'{kind} "{_plain(full, MAX_TEXT + more)}"'
    return longer, more - (len(longer) - len(line)), len(_plain(full, len(full))) > MAX_TEXT + more


def _element(e: Element, twin: bool, cloud: bool) -> _Entry:
    if e.role == "text":
        line = f'text "{_plain(e.name)}"'
        return _Entry(line, (), keep=_protected(e), text=True, full=_whole(e))
    unnamed = cloud and e.nameless
    among = f' in "{_plain(e.context, 60)}"' if (twin or unnamed) and e.context else ""
    line = _control(e, cloud=cloud) + among
    return _Entry(line, (e.id,) if _usable(e) else (), keep=_protected(e),
                  led=_control(e, leads=True, cloud=cloud) + among, extra=len(line) + 1 if unnamed else 0)


def _item(item: Item, elements: dict[int, Element], *, cloud: bool) -> _Entry:
    main = elements[item.open]
    head = f"{main.id} " if _usable(main) else ""
    line = f'{head}item "{_plain(item.title)}"'
    details = f" [{', '.join(_plain(d) for d in item.details)}]" if item.details else ""
    ids = (main.id,) if _usable(main) else ()
    parts, led, part_ids, keep, extra = [], [], [], _protected(main), 0
    found = [e for i in item.parts if (e := elements.get(i))]
    state = _state(main)
    for e in found:
        if e.role == "row":  # the item is the row: only its state is news
            state += "".join(
                f", {word}" for word in ("selected", "focused")
                if getattr(e, word) and word not in state
            )
            if main.open_state is None and e.open_state is not None:
                state += ", open" if e.open_state else ", closed"
            keep |= _protected(e)
            continue
        name = _part_name(e, item.title, found, main if cloud else None)
        if name is None:
            continue
        parts.append(_control(e, name, MAX_PART, cloud=cloud))
        led.append(_control(e, name, MAX_PART, leads=True, cloud=cloud))
        extra += len(parts[-1]) + 2 if cloud and e.nameless else 0
        if _usable(e):
            part_ids.append(e.id)
        keep |= _protected(e)
    of = f"  of {main.id}: "
    return _Entry(
        line + details + state, ids, keep=keep, parts=of + "; ".join(parts) if parts else "",
        part_ids=tuple(part_ids), led=line + _leads(main) + details + state,
        parts_led=of + "; ".join(led) if led else "", extra=extra,
    )


def _part_name(e: Element, title: str, parts: list[Element], main: Element | None = None) -> str | None:
    """A control inside an item, without saying the item's title again. None: not worth listing."""
    # A second link can have the same words but open something else.
    spare = e.role == "link" and not _protected(e)
    if spare and _same(e.name, title):
        elsewhere = main and main.href and destination(e.href) and e.href != main.href
        return e.name if elsewhere else None
    # An address often spells out the title, and then reads like the way into the item. It leads somewhere else.
    if e.role == "link" and e.name.startswith(("http://", "https://")):
        try:
            site = urlsplit(e.name)
            return ((site.hostname if main else site.netloc) or "").removeprefix("www.")
        except ValueError:
            return ""
    name, said = e.name, title.rstrip("…")
    if len(said) < 12:
        return name
    low = name.casefold()
    if e.role in ("checkbox", "radio") and all(p in low for p in said.casefold().split(", ")):
        return ""  # named by the whole item
    at = low.find(said.casefold())
    if at < 0 or len(low) != len(name):
        return name
    end = at + len(said)
    if title.endswith("…"):  # the rest of a cut title
        end = len(name)
    rest = (name[:at] + name[end:]).strip(" -–—:|·,")
    # "Community - Title" next to a link "Community".
    if spare and any(p is not e and p.name == rest and (main is None or p.href == e.href) for p in parts):
        return None
    return f"{name[:at]}…{name[end:]}"


def _same(a: str, b: str) -> bool:
    a, b = a.casefold().rstrip("…"), b.casefold().rstrip("…")
    return bool(a) and (a.startswith(b) or b.startswith(a))


# --- the Plain list --------------------------------------------------------------------------------


CARD_KINDS = ("group", "article", "row")


@dataclass(slots=True, eq=False)
class _Row:
    """A line of the Plain list."""

    indent: str
    line: str
    element: Element | None  # None: a container, or a picture
    picture: bool
    outer: _Row | None  # the line it is indented under
    front: int  # see FRONT; 0: in neither
    inner: int = 0  # how many lines that are still there are indented under it
    heading: bool = False  # a collapsed single-child heading line
    card: _Row | None = None  # nearest enclosing card (group, article or row)

    @property
    def size(self) -> int:
        return len(self.indent) + len(self.line) + 1


def _plain_list(obs: Observation, limit: int, more: int) -> Listing:
    """`limit`: of the lines as they are written here first. A cloud model, told by `more`, gets addresses, long texts and
    text out of view on top, so that they never push a control out."""
    cloud = bool(more)
    elements = {e.id: e for e in obs.elements}
    # As the Grouped list sorts them, which also covers a popover or panel over the window.
    ranked = {i: FRONT[a.name] for a in obs.areas if a.name in FRONT for i in a.entries}
    rows: list[_Row] = []
    beside: dict[int, str] = {}

    def write(line: Line, indent: str, outer: _Row | None, card: _Row | None) -> None:
        e = None
        heading = False
        if (line.element is None and line.kind == "heading" and not line.name
                and len(line.lines) == 1 and line.lines[0].element is not None and not line.lines[0].lines
                and (sole := elements.get(line.lines[0].element)) is not None and sole.role in ("text", "link")):
            # Put a single childless heading link or text on one line, keeping the number first.
            e, heading = sole, True
            beside[e.id] = line.lines[0].name
            said = (f'heading "{_plain(e.name)}"' if e.role == "text"
                    else f"{_control(e, cloud=True, beside=line.lines[0].name)}, heading")
            front = max(outer.front if outer else 0, ranked.get(e.id, 0))
            row = _Row(indent, said, e, False, outer, front, heading=True, card=card)
            if outer:
                outer.inner += 1
            rows.append(row)
            return
        if line.element is None:
            said = line.kind + (f' "{_plain(line.name)}"' if line.name else "")
        else:
            e = elements.get(line.element)
            if e is None:
                return
            beside[e.id] = line.name
            said = f'text "{_plain(e.name)}"' if e.role == "text" else _control(e, cloud=True, beside=line.name)
        front = max(outer.front if outer else 0, FRONT.get(line.kind, 0), ranked.get(line.element, 0))
        row = _Row(indent, said, e, line.kind == PICTURE, outer, front, heading=heading, card=card)
        if outer:
            outer.inner += 1
        rows.append(row)
        inner_card = row if (line.element is None and line.kind in CARD_KINDS or e is not None and e.role == "row") else card
        for inner in line.lines:
            write(inner, indent + "  ", row, inner_card)

    for line in obs.outline:
        write(line, "", None, None)
    rows, told = _shorten(rows, limit)
    ids = frozenset(row.element.id for row in rows if row.element and _usable(row.element))

    unread = False
    if cloud:
        cut, room = _cut(obs), ADDRESS_ROOM
        seen_in_card: dict[_Row, set[str]] = {}
        for row in rows:  # in reading order
            if (e := row.element) is None:
                continue
            if e.role == "text":
                if full := _whole(e):
                    row.line, more, short = _in_full(row.line, full, more, "heading" if row.heading else "text")
                    unread |= short
                row.line += f", {cut[e.id]}" if e.id in cut else ""
            elif dest := _leads(e):
                suffix = ", heading" if row.heading else ""
                repeated = row.card is not None and dest in seen_in_card.get(row.card, ())
                lead: bool | str = " → same" if repeated else dest
                led = _control(e, leads=lead, cloud=True, beside=beside[e.id]) + suffix
                if len(led) - len(row.line) <= room:
                    room -= len(led) - len(row.line)
                    row.line = led
                    if not repeated and row.card is not None:
                        seen_in_card.setdefault(row.card, set()).add(dest)

    out = [NESTING, *(row.indent + row.line for row in rows), *([told] if told else [])]
    if cloud and obs.column:
        beyond, cut_off = _beyond(obs.column, more)
        out += [beyond] if beyond else []
        unread |= cut_off
    return Listing("\n".join(out), ids, bool(told), unread)


def _shorten(rows: list[_Row], limit: int) -> tuple[list[_Row], str]:
    """The lines that fit, and what to say about the others. Plain text and pictures go first, from the end, then controls
    from the end; what is in an open menu only after all of that, and what is in a dialog last. What is focused or
    selected and fields stay, and so does what they are inside, also over the limit. A container goes with the last line
    in it."""
    size = len(NESTING) + sum(row.size for row in rows)
    if size <= limit:
        return rows, ""
    gone: set[_Row] = set()
    texts = controls = 0

    def told() -> str:
        return (f"(too long, left out: {texts} text{'s' * (texts != 1)} "
                f"and {controls} control{'s' * (controls != 1)})")

    for front, words in product((0, *FRONT.values()), (True, False)):
        for row in reversed(rows):
            if size + 1 + len(told()) <= limit:
                break
            e = row.element
            if (row.front != front or words != (row.picture or e is not None and e.role == "text")
                    or e is None and not row.picture):
                continue
            if row in gone or row.inner or e is not None and _protected(e):
                continue
            texts, controls = texts + words, controls + (not words)
            while row:
                gone.add(row)
                size -= row.size
                row = row.outer
                if row:
                    row.inner -= 1
                    if row.inner or row.element is not None:
                        break
    return [row for row in rows if row not in gone], told() if texts or controls else ""


# --- out of view -----------------------------------------------------------------------------------


def _cut(obs: Observation) -> dict[int, str]:
    """The texts in view of which a part can't be seen, and why."""
    cut = [p for p in obs.column.passages if p.cut] if obs.column else []
    return {e.id: CUT[p.cut] for p in cut for e in obs.elements
            if e.role == "text" and e.page and e.rect.contains(*p.element.rect.center)}


def _longer(obs: Observation) -> dict[int, str]:
    """The texts in view that are longer than what was kept of them, `Element.full`."""
    long = [p for p in obs.column.passages if not p.where and len(p.text) > MORE // 2] if obs.column else []
    return {e.id: p.text for p in long for e in obs.elements
            if e.role == "text" and e.page and e.full.endswith("…") and e.rect.contains(*p.element.rect.center)
            and _plain(p.text, len(p.text)).startswith(_plain(e.full[:-1], len(e.full)))}


def _beyond(column: Column, room: int) -> tuple[str, bool]:
    """What a column says above and below its view and where it is folded: what is nearest, and then only headings. None of
    it has a number, as nothing out of view can be clicked. Also whether something had to be left out."""
    sides: dict[str, list[tuple[str, bool]]] = {where: [] for where in BEYOND}
    for (where, _), pieces in groupby(column.passages, key=lambda p: (p.where, p.block)):
        if where:
            pieces = list(pieces)
            line = f'text "{_plain(" ".join(p.text for p in pieces), READ)}"'
            sides[where].append((line, pieces[0].heading))
    waiting = {"folded": sides["folded"], "below": sides["below"], "above": sides["above"][::-1]}  # nearest first
    kept: dict[str, list[str]] = {where: [] for where in BEYOND}
    more = {"above": column.more_above, "below": column.more_below, "folded": False}
    room -= 300  # for the lines around it
    outline, turn = min(OUTLINE, room // 4), 0
    room -= outline
    at = dict.fromkeys(waiting, 0)
    while open_ := [w for w, lines in waiting.items() if at[w] < len(lines)]:
        where = open_[turn % len(open_)]
        turn += 1
        line, heading = waiting[where][at[where]]
        at[where] += 1
        if len(line) < room:
            room -= len(line) + 1
        elif heading and len(line) < outline:
            room = 0
            outline -= len(line) + 1
        else:
            more[where] = True
            if room < LEAST:
                room = 0
                continue
            line, room = f'{line[:room - 3].rstrip()}…"', 0
        kept[where].append(line)
    kept["above"].reverse()
    out = []
    for where, title in BEYOND.items():
        if kept[where] or more[where]:
            out += [f"## {title}", *([OPEN_IT] if where == "folded" else []), *kept[where]]
            out += ["(there is more)"] if more[where] else []
    return "\n".join(out), any(more.values())


def page_text(obs: Observation) -> str:
    """The text of a page to keep after it was read: at most READ characters, without numbers, as those are only good for
    the screen they were given with. Like the list with `more=READ`: what was in view, then what is nearest to it."""
    longer, room = _longer(obs), READ - 400  # for the rest of a line and the heading
    out = ["## on screen then"]
    for e in obs.elements:
        if e.page and e.role in ("text", "link") and e.name and not e.secure and room > 0:
            out.append(f'{e.role} "{_plain(longer.get(e.id) or e.full or e.name, room)}"')
            room -= len(out[-1]) + 1
    beyond = _beyond(obs.column, max(room, 0))[0] if obs.column else ""
    return "\n".join([*out, *([beyond.replace(f"{OPEN_IT}\n", "")] if beyond else [])])


# --- fitting ---------------------------------------------------------------------------------------


def _render(sections: list[tuple[str, list[_Entry]]], left_out: Counter[str]) -> str:
    lines = []
    for name, entries in sections:
        if not entries and not left_out[name]:
            continue
        if name:
            lines.append(f"## {name}")
        for entry in entries:
            lines.append(entry.line)
            if entry.parts:
                lines.append(entry.parts)
        if left_out[name]:
            lines.append(f"({left_out[name]} more left out)")
    return "\n".join(lines)


def _fit(sections: list[tuple[str, list[_Entry]]], limit: int, more: int,
         leads: bool = False) -> tuple[Listing, int]:
    """The list, and how much of `more` is left. Leaves out, in this order: controls inside items, the ends of sidebars, menus bars and
    toolbars, then texts and entries from the end of the main content."""
    left_out: Counter[str] = Counter()
    size = len(_render(sections, left_out))
    trimmed = False

    def over() -> int:
        return size - limit

    def drop(name: str, entries: list[_Entry], index: int) -> None:
        nonlocal size, trimmed
        entry = entries.pop(index)
        size -= len(entry.line) + 1 + (len(entry.parts) + 1 if entry.parts else 0)
        if not left_out[name]:
            size += len("(000 more left out)") + 1
        left_out[name] += 1
        trimmed = True

    def last(entries: list[_Entry], text: bool | None = None) -> int | None:
        return next((
            i for i in range(len(entries) - 1, -1, -1)
            if not entries[i].keep and (text is None or entries[i].text == text)
        ), None)

    for _, entries in reversed(sections):
        for entry in reversed(entries):
            if over() <= 0:
                break
            if entry.parts and not entry.keep:
                size -= len(entry.parts) + 1
                entry.parts, entry.part_ids = "", ()
                trimmed = True

    outer = [s for s in sections if s[0] and s[0] not in FIRST]
    for floor in (KEEP, 0):
        while over() > 0:
            open_ = [s for s in outer if len(s[1]) > floor and last(s[1]) is not None]
            if not open_:
                break
            name, entries = max(open_, key=lambda s: len(s[1]))
            drop(name, entries, last(entries))

    for wanted in (("main content", ""), ("menu",), ("dialog",)):
        for text in (True, False):
            for name, entries in sections:
                if name not in wanted:
                    continue
                while over() > 0 and (index := last(entries, text)) is not None:
                    drop(name, entries, index)

    room, unread = ADDRESS_ROOM, False
    for _, entries in sections:  # in reading order, the main content before the sidebar and the bars
        for entry in entries:
            if leads:
                if entry.led and len(entry.led) - len(entry.line) <= room:
                    room -= len(entry.led) - len(entry.line)
                    entry.line = entry.led
                if entry.parts and len(entry.parts_led) - len(entry.parts) <= room:
                    room -= len(entry.parts_led) - len(entry.parts)
                    entry.parts = entry.parts_led
            if entry.full and leads:
                entry.line, more, short = _in_full(entry.line, entry.full, more)
                unread |= short
            entry.line += f", {entry.note}" if entry.note else ""
            if entry.close and entry.ids:
                entry.parts = f"  of {entry.ids[0]}: {_control(entry.close)}"
                entry.part_ids = (entry.close.id,) if _usable(entry.close) else ()

    ids = frozenset(
        i for _, entries in sections for e in entries for i in (*e.ids, *e.part_ids)
    )
    return Listing(_render(sections, left_out), ids, trimmed, unread), more

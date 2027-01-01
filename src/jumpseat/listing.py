"""The Screen list: an observation written out for the model, every element by itself, indented under what it is inside.

    page
      navigation
        12 link "History"
      image "A bench in a workshop"

A number in front means it can be clicked or typed into. For a cloud model texts and named pictures have one too, only for
clicking. Screen text is always inside quotes on a single line, so a page can't write lines of its own.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import groupby, product
from urllib.parse import urlsplit

from .types import PICTURE, Column, Element, Line, Observation, number

LIMIT = 30_000  # characters; what `more` gives comes on top, as do addresses
LOCAL_LIMIT = 12_000  # for a local model, whose context is smaller
MAX_TEXT = 160
MAX_VALUE = 100
MAX_SAID = 60  # of a slider's value as the app words it
ADDRESS_ROOM = 3000  # extra characters for all destinations together
MAX_LEADS = 80  # where a link leads
MORE = 8000  # characters on top of the limit, for reading long texts in full; only cloud models get them
READ = 30_000  # the same, once, after `read_page`
LEAST = 200  # characters of a paragraph out of view that are worth showing when not all of it fits
FRONT = {"menu": 1, "dialog": 2}  # what is in these is shortened last, in this order
OUTLINE = 800  # characters kept for headings that are further away than what else fits
CUT = {"edge": "partly out of view", "folded": "partly folded away"}
BEYOND = {"above": "above, not on screen", "below": "below, not on screen", "folded": "folded, not on screen"}
OPEN_IT = '(to show any of this, first click "show more", or use click_by_sight for "show more" if it is not in the list)'
LABELLED = {"textfield", "textarea", "combobox", "slider", "checkbox", "radio"}  # often named by a text beside them
NESTING = "A line indented under another is inside it, two spaces for each level."


@dataclass(frozen=True, slots=True)
class Listing:
    text: str
    ids: frozenset[int]  # the numbered controls
    trimmed: bool = False  # something was left out to stay within the limit
    unread: bool = False  # the page has more text than `more` had room for, or than could be read in the time
    texts: frozenset[int] = frozenset()  # the numbered texts and pictures, which can only be clicked
    kept: frozenset[int] = frozenset()  # every element ID still in the Screen list after shortening


def describe(obs: Observation, limit: int = LIMIT, more: int = 0) -> Listing:
    """`limit`: of the lines as they are written here first. `more`: characters on top of `limit` for long texts, then for
    the text out of view in `obs.column`. Only a cloud model gets them, and with them where links lead, which comes on top
    of `limit` too: what else can be clicked is the same with and without. The close buttons of tabs are controls like any
    other: every model gets them, and they count towards `limit`."""
    longer = _longer(obs) if more else {}
    if longer and more > MORE:
        obs = replace(obs, elements=[replace(e, full=longer.get(e.id, e.full)) for e in obs.elements])
        longer = {}
    found = _describe(obs, limit, more)
    return replace(found, unread=True) if longer else found


# --- lines -----------------------------------------------------------------------------------------


def _plain(text: str, limit: int = MAX_TEXT) -> str:
    """One line, and nothing in it that closes a quote or a bracket."""
    text = "".join(c if c.isprintable() else " " for c in str(text))
    text = " ".join(text.split()).replace('"', "'").replace("[", "(").replace("]", ")")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _usable(e: Element) -> bool:
    return e.role not in ("text", PICTURE) and e.enabled and not e.secure


def _label(e: Element) -> str:
    return _plain(e.name).rstrip(" :*")


def _clicked_by_itself(e: Element, outer: _Row | None, controls: set[str]) -> bool:
    """Skip likely labels and text or pictures inside numbered controls. A row can hold several separate targets."""
    if _label(e) in controls:
        return False
    while outer:
        if outer.element and _usable(outer.element) and outer.element.role != "row":
            return False
        outer = outer.outer
    return e.role in ("text", PICTURE) and e.enabled and not e.secure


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
        said = _plain(e.said, MAX_SAID)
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


def _control(e: Element, lead: str = "", beside: str = "") -> str:
    head = f"{e.id} " if _usable(e) else ""
    name = f' "{_plain(e.name)}"' if e.name else " without a name" if e.nameless else ""
    name += f', beside "{_plain(beside)}"' if beside and e.nameless else ""
    return f"{head}{e.role}{name}{lead}{_state(e)}"


def _whole(e: Element) -> str:
    """All of a text that its line cuts short, else ""."""
    return e.full or (e.name if len(e.name) > MAX_TEXT else "")


def _in_full(line: str, full: str, more: int, kind: str) -> tuple[str, int, bool]:
    """The line of a long text with up to `more` characters more, what is left of them, and whether that was too few."""
    if more <= 0:
        return line, more, True
    longer = f'{kind} "{_plain(full, MAX_TEXT + more)}"'
    return longer, more - (len(longer) - len(line)), len(_plain(full, len(full))) > MAX_TEXT + more


# --- rows ------------------------------------------------------------------------------------------


CARD_KINDS = ("group", "article", "row")


@dataclass(slots=True, eq=False)
class _Row:
    """A line of the Screen list."""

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


def _describe(obs: Observation, limit: int, more: int) -> Listing:
    cloud = bool(more)
    elements = {e.id: e for e in obs.elements}
    # The areas also cover a popover or panel over the window.
    ranked = {i: FRONT[a.name] for a in obs.areas if a.name in FRONT for i in a.entries}
    rows: list[_Row] = []
    beside: dict[int, str] = {}
    texts: set[int] = set()

    def text_kind(e: Element, kind: str) -> str:
        return f"{e.id} {kind}" if e.id in texts else kind

    def controls_in(lines: tuple[Line, ...]) -> set[str]:
        return {_label(e) for line in lines if (e := elements.get(line.element)) and _usable(e) and e.role in LABELLED}

    def text_line(e: Element, kind: str, outer: _Row | None, controls: set[str]) -> str:
        if cloud and _clicked_by_itself(e, outer, controls):
            texts.add(e.id)
        return f'{text_kind(e, kind)} "{_plain(e.name)}"'

    def write(line: Line, indent: str, outer: _Row | None, card: _Row | None, controls: set[str]) -> None:
        e = None
        heading = False
        if (line.element is None and line.kind == "heading" and not line.name
                and len(line.lines) == 1 and line.lines[0].element is not None and not line.lines[0].lines
                and (sole := elements.get(line.lines[0].element)) is not None and sole.role in ("text", "link")):
            # Put a single childless heading link or text on one line, keeping the number first.
            e, heading = sole, True
            beside[e.id] = line.lines[0].name
            said = (text_line(e, "heading", outer, controls) if e.role == "text"
                    else f"{_control(e, beside=line.lines[0].name)}, heading")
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
            said = (text_line(e, e.role, outer, controls) if e.role in ("text", PICTURE)
                    else _control(e, beside=line.name))
            if cloud and e.role == "button" and e.open_state and _usable(e):
                said += ", click to collapse"
        front = max(outer.front if outer else 0, FRONT.get(line.kind, 0), ranked.get(line.element, 0))
        picture = line.kind == PICTURE or e is not None and e.role == PICTURE
        row = _Row(indent, said, e, picture, outer, front, heading=heading, card=card)
        if outer:
            outer.inner += 1
        rows.append(row)
        inner_card = row if (line.element is None and line.kind in CARD_KINDS or e is not None and e.role == "row") else card
        controls = controls_in(line.lines)
        for inner in line.lines:
            write(inner, indent + "  ", row, inner_card, controls)

    controls = controls_in(obs.outline)
    for line in obs.outline:
        write(line, "", None, None, controls)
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
                    row.line, more, short = _in_full(row.line, full, more, text_kind(e, "heading" if row.heading else "text"))
                    unread |= short
                row.line += f", {cut[e.id]}" if e.id in cut else ""
            elif dest := _leads(e):
                suffix = ", heading" if row.heading else ""
                repeated = row.card is not None and dest in seen_in_card.get(row.card, ())
                led = _control(e, " → same" if repeated else dest, beside[e.id]) + suffix
                if len(led) - len(row.line) <= room:
                    room -= len(led) - len(row.line)
                    row.line = led
                    if not repeated and row.card is not None:
                        seen_in_card.setdefault(row.card, set()).add(dest)

    # Without anything to list there is only the text out of view.
    out = [NESTING, *(row.indent + row.line for row in rows), *([told] if told else [])] if obs.outline else [""]
    if cloud and obs.column:
        beyond, cut_off = _beyond(obs.column, more)
        out += [beyond] if beyond else []
        unread |= cut_off
    kept = frozenset(row.element.id for row in rows if row.element)
    return Listing("\n".join(out), ids, bool(told), unread, frozenset(texts & kept), kept)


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

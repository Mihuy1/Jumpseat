"""Decides from the screen and from what was done whether a step is finished. No model involved.

SATISFIED needs positive evidence. An element that isn't listed proves nothing by itself, so steps
that leave no visible state (archive, send, save) end up SATISFIED only when the right control was
used on the right item and something about that item or command changed, and UNKNOWN when one of
those can't be shown. Something else changing at the same moment proves nothing.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from ..types import Action, AppRef, Element, Kind, Observation
from .addresses import SITES, host, open_target
from .effects import (
    ANSWERS,
    BULK,
    COMMITTING,
    DECLINING,
    NUMBERS,
    RECIPIENTS,
    chips,
    dialog_text,
    is_bulk,
    messaging,
)
from .match import (
    OPENING,
    START,
    alike,
    coverage,
    fit,
    is_place,
    is_search,
    is_toggle,
    items_named,
    key_words,
    label,
    mark_asked,
    matches,
    names_mark,
    norm,
    option_names,
    own_name,
    own_row,
    same_name,
    words,
)
from .steps import Step, combo

MAKING = ("new", "add", "duplicate", "copy", "paste", "import", "schedule", "book", "insert")
ARRANGING = {"sort", "order", "arrange", "group", "move", "reorder"}


class Status(StrEnum):
    SATISFIED = "satisfied"
    UNSATISFIED = "unsatisfied"
    UNKNOWN = "unknown"


@dataclass(slots=True)
class Record:
    """One action that was sent, with what was known when it was sent."""

    step: Step
    action: Action
    element: Element | None = None
    items: tuple[str, ...] = ()  # what the control itself says it is about
    rows: tuple[str, ...] = ()  # the rows it acted on: its own, or the selected ones
    dialog: str = ""  # what the open dialog said
    changes: tuple[str, ...] = ()  # everything that looked different afterwards
    evidence: tuple[str, ...] = ()  # those changes that have to do with this action
    deed: frozenset[str] = frozenset()  # see `effects.deed`
    uncertain: bool = False  # it may not have arrived
    ambiguous: bool = False  # another control had the same name
    failed: bool = False  # refused by the desktop, nothing was sent

    @property
    def text(self) -> str:
        name = label(self.element) if self.element else self.action.text
        what = {
            Kind.TYPE: f'typed "{self.action.text}" into "{name}"',
            Kind.MENU: "chose " + " > ".join(self.action.path),
            Kind.KEY: f"pressed {self.action.text}",
            Kind.OPEN: f"opened {self.action.text}",
            Kind.SCROLL: f"scrolled {self.action.direction}",
        }.get(self.action.kind, f'clicked "{name}"')
        return f"{what} -> {'; '.join(self.changes[:3]) or 'nothing visible changed'}"


def evaluate(
    step: Step, obs: Observation, records: list[Record] = (), app: AppRef | None = None
) -> Status:
    """`records` are the actions taken for this very step, oldest first; `app` is what the name in
    an open step means on this computer."""
    records = [r for r in records if not r.failed]
    match step.kind:
        case "fill":
            return _fill(step, obs, records)
        case "search":
            return _search(records)
        case "toggle":
            return _toggle(step, obs, records)
        case "choose":
            return _choose(step, obs, records)
        case "open":
            return _open(step, obs, records, app)
        case "go":
            return _go(step, obs, records)
        case "do":
            return _do(step, obs, records)
        case "menu":
            return _used(records, lambda r: r.action.path == step.path)
    return _sent(step, records)


# -- finding what a step talks about ---------------------------------------------------------


def typed_text(step: Step, field: Element) -> str:
    """What goes into the field: a `fill` that adds keeps what is there."""
    held = (field.value or "").rstrip()
    if not step.add or not held:
        return step.text
    return f"{held}{chr(10) if field.role == 'textarea' else ' '}{step.text}"


def field_elements(target: str, obs: Observation) -> list[Element]:
    """Editable elements that could be the field called `target`, exact names first."""
    fields = [e for e in obs.elements if e.editable and not e.secure and e.enabled]
    if not target:
        return [e for e in fields if e.focused]
    exact = [e for e in fields if same_name(target, e.name)]
    return exact or [e for e in fields if matches(target, e.name)] or _unnamed(target, fields)


BODY = {"note", "notes", "body", "message", "text", "content", "contents", "document", "page"}


def _unnamed(target: str, fields: list[Element]) -> list[Element]:
    """A field that has no name can still be told by its kind: the text of a note, or the name that
    is being edited in place. Any other one is for the model to choose."""
    role = "textarea" if BODY & set(words(target)) else "textfield"
    found = [e for e in fields if not e.name and e.role == role]
    if role == "textfield" and not {"name", "title"} & set(words(target)):
        return []
    return [e for e in found if e.focused] or (found if role == "textarea" else [])


def options_named(step: Step, obs: Observation) -> list[Element]:
    """Things to pick for a `choose` step: "express" is "Express delivery" if nothing is closer.
    Those that belong to the setting, if any say so."""
    pool = [
        e
        for e in obs.elements
        if e.enabled and e.role not in {"text", "combobox"} and not e.editable
    ]
    found = [e for e in pool if any(same_name(o, e.name) for o in option_names(step.text))] or [
        e for e in pool if e.checked is not None and matches(step.text, e.name)
    ]
    return [e for e in found if belongs(e, step)] or found


def belongs(option: Element, step: Step) -> bool:
    """ "Medium" may be a text size or a priority."""
    return bool(step.target) and matches(step.target, f"{option.context} {option.name}")


def toggle_elements(target: str, obs: Observation) -> list[Element]:
    toggles = [e for e in obs.elements if is_toggle(e)]
    exact = [e for e in toggles if same_name(target, e.name)]
    return exact or [e for e in toggles if matches(target, e.name)]


def opens_item(step: Step) -> bool:
    """ "open the report": the item itself is used, not a control applied to it."""
    return bool(step.target) and words(step.text)[:1] != [] and words(step.text)[0] in OPENING


def wants_all(step: Step) -> bool:
    """ "archive all emails", "delete 3 files"; not "archive invoice 2291" or "the 3 pm meeting"."""
    of = [w for w in words(step.target) if w not in {"the", "my", "of"}]
    counted = of[:1] and (of[0] in NUMBERS or of[0].isdigit()) and of[-1].endswith("s")
    return is_bulk(step.text) or bool(of[:1] and of[0] in BULK) or bool(counted)


def is_command(step: Step, name: str) -> bool:
    """Whether a control with this name carries out a `do` step's verb."""
    if is_bulk(name) and not wants_all(step):
        return False  # "Archive all" is not a way to archive one of them
    if same_name(step.text, name):
        return True
    if step.target and (mark := mark_asked(step.text)) and names_mark(mark[0], name):
        return True
    verb = [w for w in words(step.text) if w not in {"a", "an", "the", "as", "it", "to"}]
    present = words(name)
    if not verb or not present:
        return False
    if all(any(alike(v, p) for p in present) for v in verb):
        return True
    # "Add" for "add to cart". Without an item, what is left over may name one.
    return bool(step.target) and alike(present[0], verb[0]) and all(any(alike(p, v) for v in verb) for p in present)


# -- one check per kind of step --------------------------------------------------------------


def _fill(step: Step, obs: Observation, records: list[Record]) -> Status:
    fields = field_elements(step.target, obs)
    typed = _typed(records)
    sent = typed[-1].action.text if typed else ""
    if step.target and len(fields) == 1 and _holds(step, fields[0], obs, sent):
        return Status.SATISFIED
    if not typed:
        return Status.UNSATISFIED
    used = typed[-1].element
    field = _now(used, obs) if used else obs.focused
    if field is None or field.value is None:
        return Status.UNKNOWN
    if _holds(step, field, obs, sent) or _completed(step, field, used, obs):
        others = [
            e for e in obs.elements if e.editable and e.key != field.key and not is_search(e)
        ]
        right = (
            not step.target
            or coverage(step.target, field.name) > 0
            or not others
            or [e.key for e in fields] == [field.key]
        )
        return Status.SATISFIED if right else Status.UNKNOWN
    empty = not norm(field.value) and _addressed(field)
    return Status.UNKNOWN if empty else Status.UNSATISFIED


def _holds(step: Step, field: Element, obs: Observation, typed: str = "") -> bool:
    if step.add:  # once it was typed, all of what was there must still be there too
        there = norm(field.value)
        return there == norm(typed) if typed else norm(step.text) in there
    if _addressed(field):
        return [norm(n) for n in _addressees(field, obs)] == [norm(step.text)]
    return field.value is not None and norm(field.value) == norm(step.text)


def _addressed(field: Element) -> bool:
    return bool(RECIPIENTS & set(words(label(field))))


def _addressees(field: Element, obs: Observation) -> list[str]:
    """Everyone in an address field: what is typed in it and the names that became buttons."""
    names = [(field.value or "").strip(" ,;"), *(c.name for c in chips(field, obs))]
    return list({norm(n): n for n in names if norm(n)}.values())


def _completed(step: Step, field: Element, before: Element | None, obs: Observation) -> bool:
    """An address field may add to a name, "Anna" -> "Anna Berg". Not to one that was there, and
    nobody else may be in it."""
    names = _addressees(field, obs) if _addressed(field) else []
    if len(names) != 1 or re.search(r"[,;]", names[0]) or not _extends(step.text, names[0]):
        return False
    added = set(words(names[0])) - set(words(step.text))
    return not added & set(words((before.value if before else "") or ""))


def _extends(text: str, longer: str) -> bool:
    said, shown = words(text), words(longer)
    return bool(said) and shown[: len(said)] == said


def _search(records: list[Record]) -> Status:
    typed = _typed(records)
    if not typed:
        return Status.UNSATISFIED
    last = typed[-1]
    proven = last.evidence and not last.uncertain and last.element and is_search(last.element)
    return Status.SATISFIED if proven else Status.UNKNOWN


def _toggle(step: Step, obs: Observation, records: list[Record]) -> Status:
    """Mixed or unreadable is neither on nor off."""
    toggles = toggle_elements(step.target, obs)
    if len(toggles) == 1 and toggles[0].checked is not None:
        return Status.SATISFIED if toggles[0].checked == step.on else Status.UNSATISFIED
    used = [r for r in records if r.element is not None and is_toggle(r.element)]
    if used and (now := _now(used[-1].element, obs)) and now.checked is step.on:
        # The model chose this switch; without a shared word nothing proves it was the right one.
        sure = coverage(step.target, now.name) >= 0.5 and not used[-1].ambiguous
        return Status.SATISFIED if sure else Status.UNKNOWN
    return Status.UNKNOWN if used else Status.UNSATISFIED


def _choose(step: Step, obs: Observation, records: list[Record]) -> Status:
    options = [e for e in options_named(step, obs) if e.checked is not None or e.selected]
    if len(options) == 1 and belongs(options[0], step):
        on = options[0].checked or options[0].selected
        return Status.SATISFIED if on else Status.UNSATISFIED
    settings = [
        e
        for e in obs.elements
        if e.value
        and (e.role in {"combobox", "slider"} or e.editable)
        and matches(step.target, e.name)
    ]
    if len(settings) == 1:
        met = any(same_name(o, settings[0].value) for o in option_names(step.text))
        return Status.SATISFIED if met else Status.UNSATISFIED
    return Status.UNKNOWN if carried_out(step, records) else Status.UNSATISFIED


def _open(step: Step, obs: Observation, records: list[Record], app: AppRef | None) -> Status:
    try:
        target = open_target(step.target)
    except ValueError:
        return Status.UNSATISFIED
    is_url = "://" in target
    site = host(target) if is_url else SITES.get(target.casefold(), "")
    here = host(obs.url)
    if (
        site
        and here
        and (here == site or here.endswith("." + site))
        and (not is_url or _path(target) in ("", _path(obs.url)))
    ):
        return Status.SATISFIED
    if not is_url and in_front(target, obs, app):
        return Status.SATISFIED
    sent = [r for r in records if r.action.kind == Kind.OPEN]
    if sent and (is_url or site) and not obs.url:
        return Status.UNKNOWN
    return Status.UNSATISFIED


def in_front(name: str, obs: Observation, app: AppRef | None) -> bool:
    if app is not None:
        return obs.app_id.casefold() == app.app_id.casefold()
    wanted, shown = words(name), words(obs.app)
    makers = {"google", "microsoft", "apple", "adobe", "mozilla"}  # but not "Sticky Notes"
    return bool(wanted) and (shown == wanted or shown[1:] == wanted and shown[0] in makers)


def _path(url: str) -> str:
    return url.partition("://")[2].partition("/")[2].rstrip("/")


def _went(r: Record) -> bool:
    return r.element is not None and f"'{label(r.element)[:60]}' is selected" in r.changes


def places(target: str, obs: Observation) -> list[Element]:
    """Where "go to X" leads: what has that name, or else the rows that begin with it, such as
    "Anna Berg, See you tomorrow"."""
    named = [e for e in obs.elements if same_name(target, e.name) and e.role != "text"]
    rows = [e for e in obs.elements if e.role == "row" and fit(target, e.name) == START]
    if messaging(obs):  # "Annas Pizza" is not Anna
        rows = [e for e in rows if set(key_words(target)) <= set(words(e.name))]
    return named or rows


def _go(step: Step, obs: Observation, records: list[Record]) -> Status:
    found = places(step.target, obs)
    if any(e.selected and (len(found) == 1 or e.role != "row") for e in found):
        return Status.SATISFIED
    # "Priya & Tom" in the title is not "Priya" while there is a Priya to go to.
    parts = _title_parts(obs)
    if any(same_name(step.target, p) for p in parts) or (
        matches(step.target, obs.window) and not found
    ):
        return Status.SATISFIED
    went = [r for r in records if _acted_on(step.target, r) and not r.ambiguous]
    status = _used(went, lambda r: True)
    if went and went[-1].element is not None and went[-1].element.role == "row":
        row = went[-1].element
        beside = any(o.selected and o.list == row.list and o.role == "row" for o in obs.elements)
        if beside or fit(step.target, row.name) != START:
            return Status.UNKNOWN  # another one is open, or this one only mentions the name
    return status


@dataclass(frozen=True, slots=True)
class Place:
    """Where a step led: the row, tab or folder that is selected there, or else the window."""

    marker: tuple[str, str, str] | None  # role, list, group
    name: str
    window: tuple[str, ...]
    titles: tuple[str, ...]  # the parts of the window's title that name it
    url: str


def place(step: Step, obs: Observation, records: list[Record]) -> Place:
    used = {r.element.key for r in records if r.element is not None}
    here = [
        e for e in obs.elements
        if e.selected and (e in places(step.target, obs) or e.key in used)
    ]
    e = here[0] if len(here) == 1 else None
    marker = (e.role, e.list, "" if e.list else e.context) if e else None
    name = _heading(e.name) if e else step.target
    titles = tuple(p for p in _title_parts(obs) if matches(name, p))
    return Place(marker, name, _title(obs), titles, obs.url)


def still_at(there: Place, obs: Observation) -> bool | None:
    """None when nothing on this screen tells. The rest of a row's text, such as the last message,
    may change."""
    if obs.dialog:
        return True
    named = any(same_name(there.name, p) for p in _title_parts(obs)) or (
        any(p in _title_parts(obs) for p in there.titles)
    )
    if there.marker is not None:
        role, group, context = there.marker
        beside = [
            o for o in obs.elements
            if o.role == role and o.list == group and (group or o.context == context)
        ]
        if marked := [o for o in beside if o.selected]:
            return len(marked) == 1 and _heading(marked[0].name) == there.name
        if beside:  # the list is there, but nothing in view is selected
            return True if named else None
    same = _title(obs) == there.window and obs.url == there.url
    if not same:
        return named
    return True if named or there.marker is None and not messaging(obs) else None


def _heading(name: str) -> str:
    return name.split(", ")[0]


def _title_parts(obs: Observation) -> list[str]:
    return re.split(r"\s[—–|·-]\s|: ", obs.window)


def _title(obs: Observation) -> tuple[str, ...]:
    return tuple(w for w in words(obs.window) if not w.isdigit())


def _do(step: Step, obs: Observation, records: list[Record]) -> Status:
    if (state := _marked(step, obs)) is not None:
        return Status.SATISFIED if state else Status.UNSATISFIED
    if opens_item(step):
        return _used(records, lambda r: _acted_on(step.target, r))
    # A folder called Archive lights up when used; the Archive command does not.
    fits = [r for r in records if _commanded(step, r) and not (r.ambiguous and _went(r))]
    status = _used(fits, lambda r: True)
    if (fits or any(map(_by_another_name, records))) and pending(step, obs):
        return Status.UNSATISFIED
    if status == Status.UNSATISFIED and carried_out(step, records):
        return Status.UNKNOWN
    if status == Status.SATISFIED and step.target and not wants_all(step):
        # A yes to "Delete this mail?" is about the rows that Delete was used on.
        rows = next((r.rows for r in reversed(fits) if r.rows), ())
        said = [i for r in fits for i in (*r.items, r.dialog)]
        right = (
            all(matches(step.target, r) for r in rows)
            if rows
            else any(matches(step.target, i) for i in said)
        )
        return Status.SATISFIED if right else Status.UNKNOWN
    return status


def _commanded(step: Step, r: Record) -> bool:
    """The command itself, or a yes to the app asking whether it should."""
    name = _name(r)
    return is_command(step, name) or (
        bool(r.dialog and ANSWERS & set(words(name))) and _asks_about(step, r.dialog)
    )


def _by_another_name(r: Record) -> bool:
    """A button of the item itself that does something lasting, chosen although its name is not the
    user's word. It may well have been the command, so it isn't used twice, but it proves nothing."""
    e = r.element
    return bool(r.deed and e is not None and e.context and e.context in r.rows)


def _asks_about(step: Step, question: str) -> bool:
    return (
        any(alike(words(step.text)[0], w) for w in words(question)) if words(step.text) else False
    )


def pending(step: Step, obs: Observation) -> bool:
    """ "Delete report.pdf?" after using Delete: nothing has been deleted yet. A dialog with
    fields, such as the one Rename opens, is the command's result instead."""
    if not obs.dialog or any(e.editable for e in obs.elements):
        return False
    return "?" in dialog_text(obs) or any(
        e.role == "button"
        and e.enabled
        and is_command(step, e.name)
        and e.context
        and e.context in obs.dialog
        for e in obs.elements
    )


def affirmative(step: Step, obs: Observation) -> list[Element]:
    """The buttons of the open dialog that let the step's own command go ahead."""
    buttons = [e for e in obs.elements if e.enabled and e.role == "button" and words(e.name)]
    buttons = [e for e in buttons if words(e.name)[0] not in DECLINING]
    if own := [e for e in buttons if is_command(step, e.name)]:
        return own
    if not _asks_about(step, dialog_text(obs)):
        return []
    return [e for e in buttons if ANSWERS & set(words(e.name))]


def wanted_mark(step: Step) -> bool | None:
    """The state "star X" or "unstar X" asks for; None for other commands."""
    if step.kind != "do" or not step.target:
        return None
    asked = mark_asked(step.text)
    return asked[1] if asked else None


def mark_of(step: Step, obs: Observation) -> tuple[Element, bool] | None:
    """ "star the lunch email": that row's star, and the state it should be in."""
    if (wanted := wanted_mark(step)) is None or len(items := items_named(step.target, obs)) != 1:
        return None
    name = mark_asked(step.text)[0]
    marks = [
        e
        for e in obs.elements
        if e.checked is not None
        and own_row(e, obs) is items[0]
        and names_mark(name, e.name, items[0].name)
    ]
    return (marks[0], wanted) if len(marks) == 1 else None


def for_this_mark(step: Step, e: Element, obs: Observation) -> bool:
    """Whether a box may be used for a `do` step. In the row of an item every box is "about" that
    item, so what the box itself is called has to fit the command: "urgent" is not "Done"."""
    row = own_row(e, obs)
    own = own_name(e) if row else e.name
    if row is None or not own:
        return True
    mark = mark_asked(step.text)
    return bool(mark and names_mark(mark[0], e.name, row.name)) or coverage(step.text, own) > 0


def _marked(step: Step, obs: Observation) -> bool | None:
    mark = mark_of(step, obs)
    return None if mark is None else mark[0].checked == mark[1]


def _sent(step: Step, records: list[Record]) -> Status:
    if not records:
        return Status.UNSATISFIED
    if step.kind == "press" and combo(records[-1].action.text) != combo(step.target):
        return Status.UNSATISFIED
    # The request was the keystroke or scroll itself, so sending it is enough.
    return Status.UNKNOWN if records[-1].uncertain else Status.SATISFIED


# -- reading the records ---------------------------------------------------------------------


def _typed(records: list[Record]) -> list[Record]:
    return [r for r in records if r.action.kind == Kind.TYPE]


def _now(e: Element, obs: Observation) -> Element | None:
    """The same element in a later observation, or None when that can't be told."""
    same = [o for o in obs.elements if o.key == e.key]
    if len(same) > 1:
        same = [o for o in same if o.rect == e.rect]
    return same[0] if len(same) == 1 else None


def _name(r: Record) -> str:
    if r.action.kind == Kind.MENU:
        return r.action.path[-1]
    return label(r.element) if r.element and r.action.kind == Kind.CLICK else ""


def _acted_on(target: str, r: Record) -> bool:
    return r.action.kind in (Kind.CLICK, Kind.MENU) and matches(target, _name(r))


def creates(step: Step, name: str) -> bool:
    """ "new appointment" and a button called "New booking": probably the same, not surely."""
    verb, control = words(step.text)[:1], words(name)[:1]
    return (
        step.kind == "do"
        and not step.target
        and bool(verb and control)
        and alike(verb[0], "new")
        and alike(control[0], "new")
    )


def _used(records: list[Record], fits: Callable[[Record], bool]) -> Status:
    used = [r for r in records if fits(r)]
    if not used:
        return Status.UNSATISFIED
    last = used[-1]
    proven = last.evidence and not last.uncertain
    return Status.SATISFIED if proven else Status.UNKNOWN


def carried_out(step: Step, records: list[Record]) -> bool:
    """The step's own command was sent, so sending it again could do it twice."""
    records = [r for r in records if not r.failed]
    match step.kind:
        case "do" if not opens_item(step):
            return any(
                (_commanded(step, r) or creates(step, _name(r)) or _by_another_name(r))
                and not (r.ambiguous and _went(r))
                for r in records
            )
        case "do" | "go":
            return any(_acted_on(step.target, r) for r in records)
        case "toggle":
            return any(r.element is not None and is_toggle(r.element) for r in records)
        case "choose":
            return bool(_typed(records)) or any(matches(step.text, _name(r)) for r in records)
        case "fill" | "search":
            return bool(_typed(records))
    return bool(records)


# -- comparing two observations --------------------------------------------------------------


def signature(obs: Observation) -> tuple:
    """Equal for two observations that show the same thing, whatever ids they use."""
    return (
        obs.app_id,
        obs.window_key,
        obs.window,
        obs.dialog,
        obs.url,
        tuple((e.key, e.value, e.checked, e.selected, e.enabled) for e in obs.elements),
        tuple(sorted(obs.lists.items(), key=lambda kv: kv[0])),
    )


@dataclass(frozen=True, slots=True)
class Change:
    kind: str  # app, dialog, url, window, state, selected, value, enabled, order, gone, new
    text: str
    element: Element | None = None


def changes(before: Observation, after: Observation) -> tuple[str, ...]:
    """What a person would notice. Focus alone doesn't count."""
    return tuple(c.text for c in compare(before, after))


def compare(before: Observation, after: Observation) -> list[Change]:
    found = []
    if before.app != after.app:
        found.append(Change("app", f"{after.app} is in front"))
    if before.dialog != after.dialog:
        text = f"dialog '{after.dialog[:60]}' opened" if after.dialog else "dialog closed"
        found.append(Change("dialog", text))
    if before.url != after.url:
        found.append(Change("url", f"address is {after.url}"))
    if before.window != after.window:
        found.append(Change("window", f"window is '{after.window}'"))
    old, new = _numbered(before), _numbered(after)
    for k, e in new.items():
        if (o := old.get(k)) is None:
            continue
        name = label(e)[:60]
        if o.checked != e.checked:
            state = {True: "on", False: "off", None: "neither on nor off"}[e.checked]
            found.append(Change("state", f"'{name}' is {state}", e))
        if e.selected and not o.selected:
            found.append(Change("selected", f"'{name}' is selected", e))
        if o.value != e.value:
            found.append(Change("value", f"value of '{name}' changed", e))
        if o.enabled != e.enabled:
            state = "enabled" if e.enabled else "disabled"
            found.append(Change("enabled", f"'{name}' is {state}", e))
    if [k for k in old if k in new] != [k for k in new if k in old]:
        found.append(Change("order", "the order changed"))
    for k, e in old.items():
        if k not in new and _would_be_listed(e, after):
            found.append(Change("gone", f"'{label(e)[:60]}' disappeared", e))
    for k, e in new.items():
        if k not in old and _would_be_listed(e, before):
            found.append(Change("new", f"'{label(e)[:60]}' appeared", e))
    return found


def _would_be_listed(e: Element, obs: Observation) -> bool:
    """Whether not finding `e` in this observation means anything."""
    if obs.truncated:
        return e.role == "row" and e.list in obs.lists  # that list was read completely
    return not obs.shortened or e.role == "row" or e.editable


def removed(row: Element, before: Observation, after: Observation) -> bool:
    """The row left its list, rather than being scrolled or pushed out of view."""
    was, now = before.lists.get(row.list), after.lists.get(row.list)
    if was is None or now is None or was.unseen is None or now.unseen is None:
        return False
    return now.unseen <= was.unseen


def _numbered(obs: Observation) -> dict[tuple[str, int], Element]:
    seen: dict[str, int] = {}
    numbered = {}
    for e in obs.elements:
        seen[e.key] = seen.get(e.key, 0) + 1
        numbered[e.key, seen[e.key]] = e
    return numbered


# -- which changes are evidence --------------------------------------------------------------


def evidence(
    r: Record, origin: Observation, before: Observation, after: Observation
) -> tuple[str, ...]:
    """The changes that this action explains. `origin` is the screen when the step began, before any
    dialog covered the row whose disappearance is the proof."""
    if r.step.kind == "search":
        shows = _shows_results
    elif r.step.kind == "go" or r.step.kind == "do" and (opens_item(r.step) or _is_row(r)):
        shows = _shows_opening
    elif r.step.kind == "do" and r.step.target:
        shows = _shows_item_command
    else:
        shows = _shows_command
    if before.dialog and not after.dialog and not origin.dialog:
        before = origin  # what the dialog had covered has not just appeared
    return tuple(c.text for c in compare(before, after) if shows(c, r, before, after))


def _is_row(r: Record) -> bool:
    """The click that selects the row, before the command itself."""
    return r.element is not None and r.element.role == "row"


def _own(c: Change, r: Record) -> bool:
    return c.element is not None and r.element is not None and c.element.key == r.element.key


def _dialog_fits(c: Change, r: Record, after: Observation) -> bool:
    """A dialog with fields or about the command is its effect; any other just came up."""
    asked = f"{r.step.text} {r.step.target} {_name(r)}"
    return bool(after.dialog) and (
        coverage(asked, after.dialog) > 0 or any(e.editable for e in after.elements)
    )


def _shows_results(c: Change, r: Record, before: Observation, after: Observation) -> bool:
    if c.kind in ("url", "window"):
        return c.kind == "url" or coverage(r.step.text, after.window) > 0
    if c.element is None or c.element.editable:
        return False
    if c.kind == "gone":
        return c.element.role in {"row", "listitem"}
    found = {"result", "results", "found", "match", "matches"} & set(words(c.element.name))
    return c.kind == "new" and (coverage(r.step.text, c.element.name) > 0 or bool(found))


def _shows_opening(c: Change, r: Record, before: Observation, after: Observation) -> bool:
    e = c.element
    match c.kind:
        case "app" | "url" | "window":
            return True
        case "dialog":
            return _dialog_fits(c, r, after)
        case "selected":
            return _own(c, r) or matches(r.step.target, e.name)
        case "value":
            return e.role == "text" or coverage(r.step.target, e.value or "") > 0
        case "gone":
            return not is_toggle(e)
        case "new":  # a row by itself may just have arrived
            return not is_toggle(e) and e.role != "row"
    return False


def _shows_command(c: Change, r: Record, before: Observation, after: Observation) -> bool:
    """For a command without an item: new note, sort by size, save, send."""
    e, name = c.element, r.step.text or _name(r)
    verb = (words(name) or [""])[0]
    commits = bool(r.deed & {"send", "pay", "delete", "replace"} or COMMITTING & set(words(name)))
    making = any(alike(verb, w) for w in MAKING)
    if making:
        commits = False
    match c.kind:
        case "url":
            return True
        case "window":
            return re.sub(r"\d", "", before.window) != re.sub(r"\d", "", after.window)
        case "dialog":
            return _dialog_fits(c, r, after)
        case "order":
            return bool(ARRANGING & set(words(name)))
        case "state" | "value" | "enabled":
            return _own(c, r) or coverage(name, e.name) > 0 or (verb in {"undo", "redo", "paste"})
        case "selected":
            return _own(c, r) and not is_place(e)
        case "gone":
            if after.dialog and not before.dialog:
                return False  # merely covered
            if _own(c, r):
                return e.role != "menuitem"
            return e.selected or (not commits and e.role not in {"row", "menuitem", "text"})
        case "new":
            if e.role == "row":
                return making
            if commits or e.role == "text":
                return coverage(name, e.name) > 0
            return True
    return False


def _shows_item_command(c: Change, r: Record, before: Observation, after: Observation) -> bool:
    """For "archive the invoice": something about the invoice, or a message about archiving."""
    e = c.element
    items = r.rows or (r.step.target,)

    def names_it(text: str) -> bool:
        return any(norm(i) == norm(text) for i in r.rows) or any(matches(i, text) for i in items)

    match c.kind:
        case "url":
            return True
        case "window":
            return names_it(before.window) or names_it(after.window)
        case "dialog":
            return _dialog_fits(c, r, after)
        case "order":
            return bool(ARRANGING & set(words(r.step.text)))
        case "state" | "value":
            return _own(c, r) or names_it(e.name) or names_it(e.context)
        case "gone":
            if after.dialog and not before.dialog:
                return False
            return names_it(e.name) and (e.role != "row" or removed(e, before, after))
        case "new":
            if e.editable:
                return True
            if e.role == "row":
                verb = (words(r.step.text) or [""])[0]
                return any(alike(verb, w) for w in MAKING) and names_it(e.name)
            return coverage(r.step.text, e.name) > 0
    return False


def opened_as(item: Element, obs: Observation) -> bool:
    """The window or a heading in it shows this item."""
    return coverage(item.name, obs.window) >= 0.5 or any(
        e.role == "text" and not own_row(e, obs) and e.context != item.name and _heads(e.name, item)
        for e in obs.elements
    )


def _heads(text: str, item: Element) -> bool:
    """A heading that repeats the item's name, not a passing mention."""
    said = words(text)
    return len(said) > 1 and all(w in words(item.name) for w in said)

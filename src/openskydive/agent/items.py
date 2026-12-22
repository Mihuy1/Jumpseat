"""Which row a request means, and whether a command would act on that row and nothing else.

Not seeing is not evidence: rows out of view, and selected rows out of view, are reported by the
desktop in `Observation.lists`. What it doesn't report counts as unknown, never as none.
"""

from __future__ import annotations

import re

from ..types import Action, Element, Kind, ListInfo, Observation
from .checks import Record, carried_out, is_command, opened_as, opens_item, pending, wants_all
from .effects import NUMBERS, dialog_text, effects, is_bulk
from .match import (
    LATER,
    NONE,
    TOGGLING,
    fit,
    is_place,
    items_named,
    keyboard_list,
    matches,
    own_card,
    own_row,
    same_name,
    words,
)
from .steps import DO, Step


def needs_item(step: Step) -> bool:
    """A command for one particular item, as opposed to "send", "open X" or "delete everything"."""
    return step.kind == DO and bool(step.target) and not opens_item(step) and not wants_all(step)


SEVERAL = re.compile(
    rf"\b(?:all|every|everything|both)\b|\b(?:{'|'.join(NUMBERS)}|[2-9]|\d{{2,}}) (?:\w+ )?\w+s\b",
    re.IGNORECASE,
)


def asks_about_several(obs: Observation) -> bool:
    """ "Delete 3 messages?" The explanation below a question may well say "all"."""
    asked = re.findall(r"[^.!?]*\?", dialog_text(obs))
    return any(SEVERAL.search(q) for q in asked)


def doubt(step: Step, item: Element | None, obs: Observation) -> str:
    """Why the user should confirm that this is the item, "" when there is no reason to."""
    if item is None:
        return ""
    where = fit(step.target, item.name)
    if where == NONE:
        return f"I'm not sure this is “{step.target}”"
    if where == LATER:
        return f"“{step.target}” is only mentioned in it"
    if same_name(step.target, item.name):
        return ""
    unseen = obs.lists.get(item.list, ListInfo()).unseen
    if unseen is None:
        return "I can't tell whether the list has more rows that fit"
    return "the list goes on out of view, where others may fit too" if unseen else ""


def chosen(item: Element, obs: Observation, records: list[Record]) -> bool:
    """Whether a toolbar command would act on this row and nothing else."""
    info = obs.lists.get(item.list, ListInfo())
    clicks = [r for r in records if r.element is not None and r.element.role == "row"]
    clicked = bool(clicks) and clicks[-1].element.key == item.key and not clicks[-1].uncertain
    here = keyboard_list(obs)
    if here and here != item.list:
        return False  # the command is for the other list, also when its selection is out of view
    elsewhere = [
        o for o in obs.elements
        if o.selected and o.role == "row" and o.list != item.list and not is_place(o)
    ]
    if elsewhere and not here and not clicked:
        return False  # the command may be for the other list; a click on the row settles it
    if any(o.selected and o is not item and o.role == "row" and o.list == item.list
           for o in obs.elements):
        return False
    if _ticked_elsewhere(item, obs):  # some apps report 0 selected and go by the boxes
        return False
    if item.selected:
        # Without a count from the app, only our own click has made it the only one.
        return info.selected == 1 or (info.selected is None and clicked)
    twins = sum(o.key == item.key for o in obs.elements) > 1
    if twins or info.selected or not clicked or not clicks[-1].evidence:
        return False
    # Some apps don't report a selection. Then the item has to be open or have the cursor.
    return item.focused or opened_as(item, obs)


def _ticked_elsewhere(item: Element, obs: Observation) -> bool:
    """Web lists often select with a box in each row and say nothing else about it."""
    for e in obs.elements:
        if e.role == "checkbox" and e.checked and not set(words(e.name)[:1]) & TOGGLING:
            row = own_row(e, obs)
            if row is not None and row is not item and row.list == item.list:
                return True
    return False


def belongs_to(e: Element, step: Step, obs: Observation) -> bool:
    """A control inside the item's own row or box. Its name proves nothing: "Archive invoice" in a
    toolbar archives whatever is selected."""
    row = own_row(e, obs)
    around = row.name if row else own_card(e, obs)
    return bool(around) and matches(step.target, around)


def applies_to(e: Element | None, step: Step, obs: Observation, records: list[Record]) -> bool:
    """Whether using this command now (None: a menu item or shortcut) would hit the item the step is
    about, and only that."""
    if carried_out(step, records) and pending(step, obs):
        return not asks_about_several(obs)  # the app asking about the command just used
    items = items_named(step.target, obs)
    if len(items) > 1:
        return False
    if e is not None:
        if own_row(e, obs) is not None:
            row = own_row(e, obs)
            return row in items if items else _picked(records) == row.key
        if belongs_to(e, step, obs):
            return True
    rows = [o for o in obs.elements if o.role == "row"]
    if items and items[0].role == "row":
        return chosen(items[0], obs, records)
    # The model picked a row whose name shares no word with the request.
    if picked := _picked(records):
        return any(o.key == picked and chosen(o, obs, records) for o in rows)
    shown = [obs.window, obs.dialog, *(o.name for o in obs.elements if o.role == "text")]
    return not rows and any(matches(step.target, n) for n in shown if n)


def reaches_others(
    e: Element | None, name: str, step: Step, obs: Observation, records: list[Record]
) -> bool:
    """A command with consequences, in a step about one item, that isn't proven to hit just that.
    It need not be the step's own command: "Junk" for "archive X" reaches the selection too."""
    if e is not None and e.role not in COMMANDS:
        return False
    if wants_all(step) and step.target:  # "Archive" reaches what is selected, not all of them
        return is_command(step, name) and not is_bulk(name) and not obs.dialog
    if not needs_item(step):
        return False
    action = Action(Kind.CLICK) if e is not None else Action(Kind.MENU, path=("", name))
    own = is_command(step, name)
    if not own and (obs.dialog or not any(f.commits for f in effects(action, obs, e))):
        return False
    return not applies_to(e, step, obs, records)


COMMANDS = {"button", "link", "menuitem", "checkbox"}


def _picked(records: list[Record]) -> str:
    rows = [r.element.key for r in records if r.element is not None and r.element.role == "row"]
    return rows[-1] if rows else ""


def acts_on(step: Step, e: Element | None, obs: Observation, records: list[Record]) -> Element | None:
    """The one row that a command, already found to apply, is about to act on."""
    if row := own_row(e, obs):
        return row
    items = [i for i in items_named(step.target, obs) if i.role == "row"]
    if len(items) == 1:
        return items[0]
    return next((o for o in obs.elements if o.role == "row" and o.key == _picked(records)), None)


"""Plain requests that need no model, and the obvious next action for a step.

`route` turns a whole request into steps by pattern; `resolve` finds the action for one step when
there is exactly one sensible candidate on screen. Both return None at the slightest doubt.
"""

from __future__ import annotations

import re

from ..types import Action, Element, Kind, Observation
from .checks import (
    Record,
    affirmative,
    belongs,
    carried_out,
    field_elements,
    is_command,
    mark_of,
    opens_item,
    options_named,
    pending,
    places,
    toggle_elements,
    typed_text,
    wanted_mark,
)
from .effects import is_bulk
from .items import belongs_to, chosen, items_named, wants_all
from .match import (
    about_search,
    is_place,
    is_search,
    matches,
    option_names,
    own_row,
    same_name,
    words,
)
from .safety import SITES, open_target
from .steps import DO, FILL, MENU, OPEN, PRESS, SCROLL, SEARCH, TOGGLE, Step, combo

APPS = set(
    """safari|chrome|google chrome|firefox|arc|edge|microsoft edge|brave|mail|calendar|notes
|reminders|messages|facetime|music|spotify|podcasts|photos|maps|finder|preview|textedit|calculator
|system settings|activity monitor|app store|slack|discord|zoom|teams|microsoft teams|outlook
|word|microsoft word|excel|microsoft excel|powerpoint|pages|numbers|keynote|notion|obsidian|figma
|linear|whatsapp|telegram|signal|vs code|visual studio code|xcode|cursor|steam|vlc|weather|clock
|contacts|freeform|books|stocks|notepad|paint|file explorer""".replace("\n", "").split("|")
)

POLITE = re.compile(
    r"^(?:(?:please|hey|ok|okay|now|just|can you|could you|would you)[ ,]+)+|"
    r"[ ,]+please$|[.!?]+$",
    re.IGNORECASE,
)
SEVERAL = re.compile(
    r",|;|\b(and|then|but|don'?t|do not|never|without|after|before|until)\b", re.IGNORECASE
)


def route(request: str, obs: Observation, menus: list[tuple[str, ...]]) -> list[Step] | None:
    text = POLITE.sub("", POLITE.sub("", " ".join(request.split()))).strip()
    if m := re.fullmatch(r"type (.+)", " ".join(request.split()), re.IGNORECASE):
        focused = obs.focused
        plain = not re.search(
            r"\b(into|in the|and (then )?(press|hit|send|click))\b", m[1], re.IGNORECASE
        )
        if focused and focused.editable and not focused.secure and plain:
            return [Step(FILL, text=m[1])]
        return None
    if SEVERAL.search(text):
        return None
    if m := re.fullmatch(r"scroll (up|down)(?: a (?:bit|little))?", text, re.IGNORECASE):
        return [Step(SCROLL, m[1].lower())]
    if m := re.fullmatch(r"(?:open|go to|visit|launch|start|switch to) (.+)", text, re.IGNORECASE):
        return _open(m[1], obs)
    if m := re.fullmatch(r"(?:press|hit) (?:the )?(.+?)(?: key)?", text, re.IGNORECASE):
        try:
            return [Step(PRESS, combo(m[1]))]
        except ValueError:
            pass
    if m := re.fullmatch(r"(?:turn|switch) (on|off) (.+)", text, re.IGNORECASE) or re.fullmatch(
        r"(?:turn|switch) (.+) (on|off)", text, re.IGNORECASE
    ):
        state, name = sorted(m.groups(), key=lambda g: g.casefold() not in ("on", "off"))
        if len(name.split()) <= 4:
            return [Step(TOGGLE, re.sub(r"^(the|my) ", "", name), on=state.casefold() == "on")]
    if m := re.fullmatch(
        r"make sure (?:that )?(?:the |my )?(.{1,40}) (?:is|are) (on|off)", text, re.IGNORECASE
    ):
        return [Step(TOGGLE, m[1], on=m[2].casefold() == "on")]
    if path := _menu_path(
        re.sub(r"^(select|choose|click|open|pick) ", "", text, flags=re.IGNORECASE), obs, menus
    ):
        return [Step(MENU, path=path)]
    m = re.fullmatch(r"(?:click|press|tap|hit|select|choose)(?: on)? (.+)", text, re.IGNORECASE)
    if m and len(found := named(m[1], obs)) == 1:
        return [Step(DO, text=found[0].name)]
    return None


def _open(name: str, obs: Observation) -> list[Step] | None:
    try:
        target = open_target(name)
    except ValueError:
        return None
    if "://" in target:
        return [Step(OPEN, target)]
    known = target.casefold() in APPS or target.casefold() in SITES
    return [Step(OPEN, target)] if known and not named(name, obs) else None


def _menu_path(text: str, obs: Observation, menus: list[tuple[str, ...]]) -> tuple[str, ...] | None:
    parts = [p for p in re.split(r"\s*(?:>|→)\s*", text) if p]
    if len(parts) > 1:
        fits = [m for m in menus if len(m) == len(parts) and all(map(same_name, parts, m))]
    else:
        fits = [m for m in menus if words(m[-1]) == words(text)]
        if named(text, obs):
            return None
    return fits[0] if len(fits) == 1 else None


def named(name: str, obs: Observation) -> list[Element]:
    return [e for e in obs.elements if e.role != "text" and e.enabled and same_name(name, e.name)]


def resolve(
    step: Step, obs: Observation, menus: list[tuple[str, ...]], records: list[Record]
) -> tuple[Action, Element | None] | None:
    match step.kind:
        case "open":
            return _opening(step, records), None
        case "press":
            return Action(Kind.KEY, text=step.target), None
        case "scroll":
            return Action(Kind.SCROLL, direction=step.target), None
        case "menu":
            return Action(Kind.MENU, path=step.path), None
        case "fill" if not step.target:
            return Action(Kind.TYPE, text=step.text), None
        case "fill" | "search":
            if (
                records
                and records[-1].action.point
                and records[-1].element is None
                and not records[-1].failed
            ):
                return Action(Kind.TYPE, text=step.text, submit=step.kind == SEARCH), None
            return _typing(step, obs)
        case "toggle":
            switches = toggle_elements(step.target, obs)
            # Taken only to be refused with the reason, rather than looked for elsewhere.
            sliders = [e for e in obs.elements if e.role == "slider" and same_name(step.target, e.name)]
            return _click([e for e in switches or sliders if e.checked is not step.on])
        case "choose":
            return _choosing(step, obs, records)
        case "go":
            found = places(step.target, obs)
            return _click(found if len(found) == 1 else [e for e in found if is_place(e)])
        case "do":
            return _doing(step, obs, menus, records)
    return None


def _click(found: list[Element], count: int = 1) -> tuple[Action, Element] | None:
    if len(found) != 1 or not found[0].enabled:
        return None
    return Action(Kind.CLICK, id=found[0].id, count=count), found[0]


def _opening(step: Step, records: list[Record]) -> Action:
    site = SITES.get(step.target.casefold())
    failed_as_app = any(r.action.kind == Kind.OPEN for r in records)
    return Action(Kind.OPEN, text=f"https://{site}" if site and failed_as_app else step.target)


def _typing(step: Step, obs: Observation) -> tuple[Action, Element] | None:
    if step.kind == SEARCH:
        fields = [e for e in obs.elements if is_search(e) and e.enabled and not e.secure]
    else:
        finding = about_search(step.target)
        fields = [e for e in field_elements(step.target, obs) if finding or not is_search(e)]
    if len(fields) != 1:
        return None
    text = typed_text(step, fields[0])
    action = Action(Kind.TYPE, id=fields[0].id, text=text, submit=step.kind == SEARCH)
    return action, fields[0]


def _choosing(
    step: Step, obs: Observation, records: list[Record]
) -> tuple[Action, Element | None] | None:
    options = option_names(step.text)
    # Clicking a ticked checkbox would untick it.
    found = [e for e in options_named(step, obs) if not (e.role == "checkbox" and e.checked)]
    free = [e for e in found if belongs(e, step) or not e.context or e.role == "menuitem"]
    if option := _click(free):
        return option
    settings = [
        e
        for e in obs.elements
        if (e.role in {"combobox", "slider"} or e.editable)
        and not e.secure
        and matches(step.target, e.name)
    ]
    if (
        len(settings) == 1
        and not settings[0].editable
        and not any(r.element is not None and r.element.key == settings[0].key for r in records)
    ):
        return _click(settings)
    tried = [r.action.text for r in records if r.action.kind == Kind.TYPE]
    left = [o for o in options if o not in tried]
    if len(settings) == 1 and left:
        return Action(Kind.TYPE, id=settings[0].id, text=left[0]), settings[0]
    return None


def commands(step: Step, obs: Observation) -> list[Element]:
    """Controls that carry out a `do` step, without folders that share the name."""
    found = [
        e
        for e in obs.elements
        if e.enabled and e.role not in {"text", "row"} and is_command(step, e.name)
    ]
    exact = [e for e in found if same_name(step.text, e.name)] or found
    return [e for e in exact if not is_place(e)] or exact


def _doing(
    step: Step, obs: Observation, menus: list[tuple[str, ...]], records: list[Record]
) -> tuple[Action, Element | None] | None:
    if mark := mark_of(step, obs):
        return _click([mark[0]])
    if not step.target:
        exact = [e for e in named(step.text, obs) if e.role != "row"]
        if one := _click(exact or named(step.text, obs)) or _click(commands(step, obs)):
            return one
        paths = [m for m in menus if same_name(step.text, m[-1])]
        return (Action(Kind.MENU, path=paths[0]), None) if len(paths) == 1 else None
    if carried_out(step, records) and pending(step, obs):
        return _click(affirmative(step, obs))
    done = wanted_mark(step)
    available = [e for e in commands(step, obs) if done is None or e.checked is not done]
    if wants_all(step):
        return _click([e for e in available if is_bulk(e.name)])
    items = items_named(step.target, obs)
    if opens_item(step):
        double = words(step.text)[0] == "open" and items and items[0].role == "row"
        return _click(items, 2 if double else 1)
    if len(items) > 1:
        return None
    own = [e for e in available if belongs_to(e, step, obs)]
    if len(own) == 1:
        return _click(own)
    if not items:
        return None
    if items[0].role == "row" and not chosen(items[0], obs, records):
        return _click(items)
    return _click([e for e in available if own_row(e, obs) is None])

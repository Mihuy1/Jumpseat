"""What an action amounts to, whatever it is called and however it is triggered.

Three questions, answered from the screen without the model: what does it do (`effects`), what does
it do that to (`concerns`), and what does all of that depend on (`basis`)? The policy judges the
first, the user is told the second, and the loop compares the third right before it acts.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ..types import Action, AppRef, Element, Kind, Observation
from .addresses import host
from .match import (
    FINISHED,
    TOGGLING,
    alike,
    applied_to,
    is_place,
    is_search,
    is_toggle,
    label,
    leads_to,
    own_row,
    selected_rows,
    stem,
    words,
)
from .steps import combo

# -- what may be done without asking ----------------------------------------------------------
# A short list on purpose. A command that isn't on it costs a question, not a deleted mail.

# First words. What follows says of what: "New folder", "Sort by size", "Show deleted messages".
HARMLESS_FIRST = {
    *("open", "show", "view", "see", "search", "find", "filter", "sort", "select"),
    *("new", "compose", "edit", "rename", "reply", "forward", "copy", "duplicate", "zoom", "play", "pause"),
    *("star", "unstar", "favorite", "favourite", "bookmark", "flag", "unflag", "pin", "unpin"),
}
# Whole names, apart from words that only say where to: "Next month", "Close window".
HARMLESS_ALONE = {
    *("back", "forward", "next", "previous", "up", "down", "home", "top", "today", "more"),
    *("menu", "settings", "preferences", "help", "details", "info", "options"),
    *("close", "cancel", "dismiss", "later", "undo", "redo", "refresh", "reload", "resume"),
}
# Commands whose submenu only says of what: "Sort By > Name", "New > Folder".
OF_WHAT = {"show", "view", "find", "search", "filter", "sort", "select", "new", "zoom",
           "play", "flag"}
# Whatever the command is, others may see the result or somebody gets reported.
SENSITIVE = {"password", "everyone", "public", "publicly", "spam", "inappropriate"}
# "Open in Terminal", "Open attachment", "Open anyway", "Open with": something may start running.
RUNS = {"terminal", "iterm", "console", "shell", "powershell", "attachment", "attachments",
        "installer", "script", "anyway", "with"}
WHERE_TO = {"a", "the", "to", "go", "page", "day", "week", "month", "year", "track", "song", "tab",
            "window", "not", "now", "maybe", "remind", "ask", "me"}
# In a form these are as good as Submit.
ALSO_SUBMITS = {"reply", "rename", "next", "forward", "post"}
ANSWERING = {"reply", "forward"}
JOINED = re.compile(r"[&+]|\b(and|then)\b", re.IGNORECASE)
HARMLESS_KEYS = {
    *("escape", "tab", "shift+tab", "up", "down", "left", "right", "home", "end", "pageup"),
    *("pagedown", "shift+up", "shift+down", "shift+left", "shift+right", "cmd+up", "cmd+down"),
    *("cmd+left", "cmd+right", "cmd+a", "ctrl+a", "cmd+f", "ctrl+f", "cmd+g", "cmd+o", "ctrl+o"),
    *("cmd+t", "ctrl+t", "cmd+z", "ctrl+z", "shift+cmd+z", "ctrl+y", "cmd+=", "cmd+-", "cmd+0"),
    *("ctrl+=", "ctrl+-", "ctrl+0", "cmd+,", "space"),
}
# One use reaches every item, whatever is selected.
BULK = {"all", "every", "everything", "entire", "everyone", "both"}
NUMBERS = {"two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}
BULK_FIRST = {"empty", "clear", "wipe", "purge"}
# Bulk, but nothing happens to the items: "Show all", "Select all".
LOOKING = {"show", "view", "see", "select", "expand", "collapse", "search", "find"}

# -- words for the question, and for what the user ruled out -----------------------------------

# Exact words: "Sender" is harmless.
RISKY = {
    *("send", "resend", "post", "publish", "tweet", "submit"),
    *("delete", "remove", "erase", "discard", "trash", "bin", "wipe", "empty", "purge", "destroy"),
    *("scrap", "ditch", "toss"),
    *("replace", "overwrite", "revert", "restore", "merge", "reset", "forget"),
    *("pay", "buy", "purchase", "order", "checkout", "subscribe", "donate", "transfer", "refund"),
    *("install", "uninstall", "quit", "logout", "shutdown", "restart"),
    *("allow", "authorize", "authorise", "grant", "approve", "deactivate", "unsubscribe"),
}
# Risky only as the command itself: "Leave group", but not "Annual leave".
RISKY_FIRST = {"clear", "block", "leave", "cancel", "call"}
COMMAND_ROWS = {"delete", "erase", "remove", "reset", "logout", "shutdown", "restart", "uninstall"}
CLEARED = {"search", "filter", "filters", "selection", "formatting", "field", "find"}
# These make something take effect without being dangerous.
COMMITTING = {"save", "ok", "done", "apply", "create", "add", "set", "update", "confirm", "finish"}
# Buttons that only mean something together with the question they answer.
ANSWERS = {
    *("ok", "yes", "confirm", "continue", "proceed", "agree", "accept", "sure", "done", "apply"),
    *("go", "next", "finish"),
}
DECLINING = {
    *("cancel", "no", "not", "never", "dont", "keep", "later", "back", "close", "dismiss", "skip"),
    *("stay", "undo", "abort"),
}
CONTROLS = {"button", "menuitem", "link", "checkbox", "radio", "combobox", "tab"}
FORM_ROLES = {"checkbox", "radio", "combobox"}
SENDING = {"send", "resend", "post", "publish", "tweet", "submit", "pay", "buy", "order",
           "purchase", "checkout", "subscribe", "replace"}
RECIPIENTS = {"to", "cc", "bcc", "recipient", "recipients", "attendees", "invitees", "guests"}

MESSAGING = re.compile(
    r"\bmail\b|apple\.mail|outlook|thunderbird|airmail|superhuman|spark\b|messages|mobilesms|slack"
    r"|discord|whatsapp|telegram|signal|teams|messenger|wechat|\bline\b|zulip|\belement\b",
    re.IGNORECASE,
)
MESSAGING_SITES = re.compile(
    r"(^|\.)(mail\.google|outlook|mail\.yahoo|slack|discord|whatsapp|messenger|telegram|teams"
    r"|instagram|facebook|linkedin|x|twitter|reddit|chatgpt|claude)\.",
    re.IGNORECASE,
)

SHORTCUTS = {
    "alt+f4": "quit",
    "ctrl+q": "quit",
    "alt+cmd+escape": "quit",
    "alt+cmd+w": "close all",
    "ctrl+cmd+q": "lock the screen",
    "win+l": "lock the screen",
    "ctrl+d": "delete",
    "shift+cmd+d": "send",
    "cmd+space": "open launcher",
    "alt+cmd+space": "open launcher",
    "win+r": "open launcher",
    "cmd+r": "reload",
    "ctrl+r": "reload",
}
# The same letter with cmd or ctrl means the same, whatever other modifier is held.
LETTERS = {
    "w": "close",
    "s": "save",
    "p": "print",
    "n": "new",
    "x": "cut",
    "v": "paste",
    "c": "copy",
}
RISKY_SHORTCUTS = {"quit", "logout", "lock the screen", "delete", "send", "open launcher"}


@dataclass(frozen=True, slots=True)
class Effect:
    kind: str  # command, answer (to a dialog), toggle, write or open
    text: str  # what is used, or for `write` and `toggle` the field or switch
    risky: frozenset[str] = frozenset()  # words that say what is at stake
    on: bool | None = None  # toggle: the state it leads to, None when that can't be told
    harmless: bool = False  # known to be; anything else asks first

    @property
    def commits(self) -> bool:
        """Something takes effect, so what it builds on has to be right."""
        return not self.harmless and self.kind in ("command", "answer")


# -- what it does ----------------------------------------------------------------------------


def effects(
    action: Action, obs: Observation, e: Element | None = None, app: AppRef | None = None
) -> list[Effect]:
    match action.kind:
        case Kind.CLICK | Kind.LOOK:
            return _using(e, obs) if e else []
        case Kind.MENU:
            return _choosing(action.path)
        case Kind.OPEN:
            names = {action.text, *((app.name, app.app_id) if app else ())}
            return [Effect("open", f"open {n}") for n in sorted(names)]
        case Kind.KEY:
            return _pressing(combo(action.text), obs)
        case Kind.TYPE:
            field = e or obs.focused
            if field is not None and field.role == "combobox" and not field.editable:
                risky = _risky_name(action.text)
                return [
                    Effect("write", label(field), harmless=True),
                    Effect("command", action.text, risky, harmless=not risky),
                ]
            found = [Effect("write", label(field) if field else "", harmless=True)]
            sends = action.submit or ("\n" in action.text and messaging(obs))
            return found + (_return(obs, field) if sends else [])
    return []


def risky_control(e: Element, obs: Observation) -> frozenset[str]:
    if e.role not in CONTROLS:
        return frozenset()
    return frozenset().union(*(f.risky for f in _using(e, obs)))


def harmless(name: str) -> bool:
    """Whether a command with this name is known to change nothing that matters."""
    found = words(name)
    if not found or len(found) > 6 or JOINED.search(name) or is_bulk(name) or SENSITIVE & set(found):
        return False
    if "/" in name and RISKY & set(found):  # "View/Delete"
        return False
    if found[0] == "open" and RUNS & set(found):
        return False
    if found[0] == "duplicate" and (RISKY | {"payment"}) & set(found):
        return False
    if found[0] in HARMLESS_FIRST:
        return True
    if found == ["never", "mind"]:
        return True
    if found[0] in {"no", "dont", "not"}:  # declines; "Don't save" is read as "discard"
        return len(found) <= 3
    return bool(HARMLESS_ALONE & set(found)) and set(found) <= HARMLESS_ALONE | WHERE_TO


def is_bulk(name: str) -> bool:
    """ "Archive all", "Empty Trash", "Delete 12 messages"."""
    found = words(name)
    if not found or found[0] in LOOKING:
        return False
    return (
        bool(BULK & set(found))
        or (found[0] in BULK_FIRST and not CLEARED & set(found))
        or any(w in NUMBERS or (w.isdigit() and int(w) > 1) for w in found[1:-1])
    )


def _using(e: Element, obs: Observation) -> list[Effect]:
    name = label(e)
    if e.role not in CONTROLS:
        # Rows, tabs and fields are selected or opened by a click; loose text might do anything, and
        # settings have rows such as "Log Out" that are commands.
        said = words(name)
        command = e.role in {"row", "listitem"} and said[:1] and said[0] in COMMAND_ROWS
        risky = _risky_name(name) if command and "," not in name and not is_place(e) else frozenset()
        free = e.role != "text" and not risky
        return [Effect("command", name, risky, harmless=free)] if name else []
    risky = _risky_name(name, e.role)
    if leads_to(e) and not is_bulk(name) and (not risky or words(name) in (["trash"], ["bin"])):
        free = e.role == "tab" or not in_form(e, obs)
        return [Effect("command", name, harmless=free)]  # going there
    if is_toggle(e):
        on = None if e.checked is None else not e.checked
        if _only_marks(e, obs):
            risky = frozenset()  # "Done: Post the parcel" posts nothing
        return [Effect("toggle", name, risky, on, harmless=not risky)]
    submits = bool(ALSO_SUBMITS & set(words(name)[:1])) and in_form(e, obs)
    # The button that sends an answer is often in another box than the answer.
    submits = submits or bool(ANSWERING & set(words(name)[:1])) and _written(obs)
    free = harmless(name) and not submits or e.role == "combobox"
    found = [Effect("command", name, risky, harmless=free)]
    if (question := asked(e, obs)) and answers(name, question):
        found.append(Effect("answer", question, frozenset(words(question)) & RISKY))
    return found


def _only_marks(e: Element, obs: Observation) -> bool:
    """A box in an item's row called "Done", "Star" and the like, apart from the item's own name."""
    row = own_row(e, obs)
    if row is None or not row.name or not label(e).endswith(row.name):
        return False
    own = label(e)[: -len(row.name)]
    said = set(words(own))
    marks = bool(set(words(own)[:1]) & (FINISHED | TOGGLING))
    return marks and not said & (RISKY | SENSITIVE) and not is_bulk(own)


def _written(obs: Observation) -> bool:
    return any(o.editable and not is_search(o) and o.value for o in obs.elements)


def in_form(e: Element, obs: Observation) -> bool:
    """Next to a field that has something in it."""
    return any(
        o.editable and not is_search(o) and o.value and o.context == e.context
        for o in obs.elements
    )


def _choosing(path: tuple[str, ...]) -> list[Effect]:
    """ "Move To > Trash": what counts can be on any level below the menu's own name, and "Sort By >
    Name" is as harmless as its parent. "More > Archive" is not."""
    path = path[1:] or path
    risky = [_risky_name(p) for p in path]
    says = harmless(path[0]) and words(path[0])[0] in OF_WHAT
    free = not any(risky) and not any(map(is_bulk, path))
    free = free and (says or all(map(harmless, path)))
    return [
        Effect("command", p, r, harmless=free)
        for p, r in zip(reversed(path), reversed(risky), strict=True)
    ]


def _risky_name(name: str, role: str = "button") -> frozenset[str]:
    found = words(name)
    if harmless(name) or found[:1] in (["dont"], ["never"]):
        return frozenset()
    risky = {w for w in found if w in RISKY}
    # A long link is content ("How to delete your account") unless it starts with the command.
    if role == "link" and len(found) > 6:
        risky &= set(found[:1])
    if len(found) > 1 and found[0] in RISKY_FIRST and not CLEARED & set(found):
        risky.add(found[0])
    return frozenset(risky)


def dialog_text(obs: Observation) -> str:
    """Everything the open dialog says. Its title alone may be no more than the app's name."""
    if not obs.dialog:
        return ""
    inside = [
        e.name
        for e in obs.elements
        if e.role == "text"
        and e.name
        and e.name not in obs.dialog
        and (e.context and e.context in obs.dialog or not e.context and "?" in e.name)
    ]
    return " ".join([obs.dialog, *inside])


def asked(e: Element | None, obs: Observation) -> str:
    """The question a button answers: that of the dialog, or of the group it is in."""
    if obs.dialog:
        return dialog_text(obs)
    if e is None or not e.context:
        return ""
    near = [o.name for o in obs.elements if o.role == "text" and o.context == e.context]
    return " ".join(t for t in [e.context, *near] if "?" in t)


def answers(name: str, question: str) -> bool:
    """Whether a button says yes. For a question, anything that isn't clearly a no might."""
    found = words(name)
    if not found or found[0] in DECLINING:
        return False
    return bool(ANSWERS & set(found)) or "?" in question


def _pressing(keys: str, obs: Observation) -> list[Effect]:
    *held, key = keys.split("+")
    main = {"cmd", "ctrl", "win"} & set(held)
    focused = obs.focused
    name = SHORTCUTS.get(keys, "")
    if name or not held:
        pass  # listed by itself, or a single key
    elif key in {"delete", "backspace"} and set(held) != {"alt"}:
        name = "delete"
    elif key == "return" and set(held) != {"shift"}:
        name = "send"
    elif key == "q" and main:
        name = "logout" if "shift" in held else "quit"
    elif key in LETTERS and main:
        name = LETTERS[key]
    if name:
        risky = frozenset({name} & RISKY_SHORTCUTS)
        return [Effect("command", name, risky, harmless=not risky and harmless(name))]
    if key == "return":
        return _return(obs, focused)
    if key == "space" and focused and not focused.editable:
        return _using(focused, obs)
    if key in {"delete", "backspace"}:
        if focused and focused.editable:
            return []
        return [Effect("command", "delete", frozenset({"delete"}))]
    if key == "space" and focused is None and (obs.dialog or obs.truncated or obs.shortened):
        return [Effect("command", "press whatever has the focus")]
    if keys in {"cmd+o", "ctrl+o"} and selected_rows(obs):
        return [Effect("command", "open what is selected")]  # which may be an installer
    if keys in HARMLESS_KEYS:
        return []
    return [Effect("command", f"use the shortcut {keys}")]


def _return(obs: Observation, field: Element | None) -> list[Effect]:
    """Return presses the default button and nothing says which that is, so every button that it
    could be counts. Only a search field, a new line in a text, or a button that has the focus
    itself, is certain."""
    if field and not field.editable and field.role in CONTROLS:
        return _using(field, obs)
    if field and is_search(field) and not obs.dialog:
        return []
    newline = field is not None and field.role == "textarea"
    found = [] if newline else [Effect("command", CONFIRMS)]
    for e in obs.elements:
        if not e.enabled or e.role != "button" or not label(e):
            continue
        used = _using(e, obs)
        near = obs.dialog or (field and e.context and e.context == field.context)
        said_no = words(label(e))[0] in DECLINING if words(label(e)) else False
        if any(f.risky for f in used) or (not newline and near and not said_no):
            found += used
    if messaging(obs):
        found.append(Effect("command", "send", frozenset({"send"})))
    if obs.truncated or obs.shortened:
        found.append(Effect("command", "press a button I can't see", frozenset({"unknown"})))
    return found


CONFIRMS = "confirm what is in the field"


def messaging(obs: Observation) -> bool:
    return bool(
        MESSAGING.search(obs.app_id)
        or MESSAGING.search(obs.app)
        or (obs.url and MESSAGING_SITES.search(host(obs.url)))
    )


# -- what it does that to --------------------------------------------------------------------


def _is_field(e: Element) -> bool:
    return (e.editable and not is_search(e)) or e.role in FORM_ROLES


def form(e: Element | None, obs: Observation) -> list[Element]:
    """Everything in the form a control belongs to; every field on screen when that is unclear."""
    if e is not None and e.context:
        near = [o for o in obs.elements if o.context == e.context]
        if any(o.editable and not is_search(o) for o in near):
            return near
    fields = [o for o in obs.elements if _is_field(o)]
    around = [c for f in fields if words(f.name)[:1] and _recipient(f) for c in chips(f, obs)]
    return fields + around


def _recipient(e: Element) -> bool:
    return e.editable and bool(RECIPIENTS & set(words(label(e))))


def chips(field: Element, obs: Observation) -> list[Element]:
    """Names next to an address field that were turned into buttons and left the field itself."""
    top, bottom = field.rect.y, field.rect.y + field.rect.h
    return [
        o
        for o in obs.elements
        if o is not field
        and o.role in {"text", "button", "menuitem"}
        and not o.selected
        and top <= o.rect.center[1] <= bottom
        and o.context == field.context
        and o.name
        and not RECIPIENTS & set(words(o.name))
        and not set(words(o.name)) & {"add", "contact", "contacts", "from", "subject", "remove"}
    ]


def uses_form(e: Element | None, obs: Observation, does: list[Effect]) -> bool:
    if e is not None and e.context:
        near = [o for o in obs.elements if o.context == e.context and _is_field(o)]
        if any(o.editable for o in near):
            return True
    if own_row(e, obs) is not None:
        return False
    submits = any((COMMITTING | SENDING) & set(words(f.text)) for f in does if f.commits)
    return submits and any(o.editable and not is_search(o) for o in obs.elements)


def recipients(obs: Observation) -> list[str] | None:
    """Who a message would go to, as far as the screen shows. None when nothing here says that, as in
    a chat. A mail (it has a subject) goes to somebody, so there it counts as unreadable: []."""
    fields = [o for o in obs.elements if _recipient(o)]
    if not fields:
        mail = any(o.editable and "subject" in words(label(o)) for o in obs.elements)
        return [] if mail else None
    return [n for f in fields for n in (f.value or "", *(c.name for c in chips(f, obs))) if n]


def concerns(e: Element | None, obs: Observation, does: list[Effect], within: str = "") -> str:
    """The recipient, the text, the rows: what the user has to know before saying yes."""
    if any(is_bulk(f.text) for f in does if f.commits):
        return f"for everything there, not one item{f' (in “{obs.window}”)' if obs.window else ''}"
    if uses_form(e, obs, does):
        parts = [p for o in form(e, obs) if (p := _filled(o, obs))]
        where = ""
        if recipients(obs) is None and messaging(obs):
            # Nothing says who it goes to but the open conversation.
            open_now = [f"“{r.name}”" for r in selected_rows(obs) if r.name]
            where = " ".join(["in", f"“{obs.window}”", *open_now[:3]]) + (" " if parts else "")
        partly = obs.truncated or obs.shortened
        unseen = " (I can't see the whole window)" if partly else ""
        return where + ("with " + ", ".join(parts[:10]) if parts else "") + unseen
    if obs.dialog:
        return f"in “{_short(dialog_text(obs), 160)}”"
    if e is not None and e.role not in CONTROLS:
        return ""
    if does and all(f.harmless for f in does) and not own_row(e, obs):
        return ""
    rows = applied_to(e, obs, within)
    names = [f"“{r.name}”" if r.name else "an unnamed row" for r in rows]
    hidden = selected_out_of_view(e, obs, within)
    if not rows:
        unknown = "(I can't tell what is selected)" if hidden is None else ""
        return f"for {hidden} selected, out of view" if hidden else unknown
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    if hidden:
        more += f" and {hidden} more that {'is' if hidden == 1 else 'are'} out of view"
    elif hidden is None:
        more += " (the app doesn't say how many are selected)"
    return "for " + ", ".join(names[:3]) + more


def selected_out_of_view(e: Element | None, obs: Observation, within: str = "") -> int | None:
    """How many rows a command would reach that aren't listed. None when the app doesn't say."""
    if own_row(e, obs) is not None:
        return 0
    rows = applied_to(e, obs, within)
    lists = {within} if within else {r.list for r in rows} or {
        k for k, info in obs.lists.items() if info.focused or info.selected != 0
    }
    hidden = 0
    for key in lists:
        info = obs.lists.get(key)
        if info is None or info.selected is None:
            return None
        hidden += max(info.selected - sum(r.list == key and r.selected for r in obs.elements), 0)
    return hidden


def _filled(e: Element, obs: Observation) -> str:
    if e.editable and not is_search(e):
        shown = " ".join([*(c.name for c in chips(e, obs) if _recipient(e)), e.value or ""]).strip()
        return f"{label(e) or 'an unnamed field'} “{_short(shown, 200)}”" if shown else ""
    if e.role == "combobox" and e.value:
        return f"{label(e)} “{_short(e.value, 60)}”"
    return f"“{label(e)}” chosen" if e.role in {"radio", "checkbox"} and e.checked else ""


def _short(text: str, size: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= size else f"{text[: size - 1]}… ({len(text)} characters)"


# -- what it depends on ----------------------------------------------------------------------

CLOCK = re.compile(r"\b(sav(ed|ing)|draft saved|ago|just now)\b|^\d{1,2}[:.]\d\d", re.IGNORECASE)


def basis(
    action: Action, obs: Observation, e: Element | None, does: list[Effect]
) -> dict[str, object]:
    """Everything that has to be the same when the action is sent as when it was decided on, and
    approved. Keys are words for the user."""
    if action.kind == Kind.OPEN:
        return {}
    title = re.sub(r"\d+|\W+|\bedited\b", " ", obs.window.casefold()).split()
    held: dict[str, object] = {
        "window": (obs.app_id, obs.window_key, obs.url, title),
        "dialog": dialog_text(obs),
    }
    if action.kind == Kind.SCROLL:
        return held
    if e is not None:
        value = e.value if e.editable or e.role == "combobox" else None
        held["target"] = (_identity(e, obs), e.checked, e.selected, e.enabled, e.secure, value)
    if action.kind == Kind.KEY or (action.kind == Kind.TYPE and e is None):
        f = obs.focused
        held["cursor"] = f and (_identity(f, obs), f.value, f.checked, f.secure)
    held["selection"] = (
        [_identity(r, obs) for r in applied_to(e, obs, action.within)],
        selected_out_of_view(e, obs, action.within),
    )
    held["effect"] = does
    if uses_form(e, obs, does):
        held["form"] = [
            (o.key, o.value, o.checked, o.selected)
            for o in form(e, obs)
            if not (o.role == "text" and CLOCK.search(o.name))
        ]
    return held


def _identity(e: Element, obs: Observation) -> tuple:
    """Rows that read the same can only be told apart by their place."""
    twins = [o.rect for o in obs.elements if o.key == e.key]
    return (e.key, e.native_id, e.rect if len(twins) > 1 else None, tuple(twins[1:]))


def find_again(e: Element, before: Observation, now: Observation) -> Element | None:
    """The same element on a new screen. None when it is gone or can't be told from another."""
    was = [o.rect for o in before.elements if o.key == e.key]
    found = [o for o in now.elements if o.key == e.key and o.native_id == e.native_id]
    if len(found) == 1 and len(was) <= 1:
        return found[0]
    if [o.rect for o in now.elements if o.key == e.key] != was:
        return None
    here = [o for o in found if o.rect == e.rect]
    return here[0] if len(here) == 1 else None


def deed(does: Iterable[Effect]) -> frozenset[str]:
    """What was done in one word per command, the same for a button, a menu item and a shortcut."""
    found = set()
    for f in does:
        if f.kind in ("write", "toggle", "open"):
            continue
        found |= {_canonical(w) for w in (f.risky or words(f.text)[:1])}
    return frozenset(found)


_NAMES = ("delete", "send", "replace", "new", "close", "pay", "quit")


def _canonical(word: str) -> str:
    return next((n for n in _NAMES if alike(word, n)), stem(word))

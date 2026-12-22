"""Comparing what people say with what controls are called. Shared by every part of the agent."""

from __future__ import annotations

import re

from ..types import Element, Observation

PHRASES = {
    "log out": "logout",
    "sign out": "logout",
    "log off": "logout",
    "sign off": "logout",
    "check out": "checkout",
    "shut down": "shutdown",
    "e mail": "email",
    "get rid of": "delete",
    "throw away": "delete",
    "throw out": "delete",
    "don t save": "discard",
    "dont save": "discard",
    "new message": "compose",
    "new email": "compose",
    "new mail": "compose",
    "wi fi": "wifi",
    "back up": "backup",
    "log in": "login",
    "sign in": "login",
    "log on": "login",
}
SYNONYMS = [
    {"delete", "remove", "trash", "bin", "erase", "discard", "wipe", "empty", "purge", "destroy",
     "scrap", "ditch", "toss"},
    {"send", "resend", "submit", "post", "publish", "tweet"},
    {"replace", "overwrite"},
    {"compose", "new", "create", "write", "add"},
    {"search", "find"},
    {"settings", "preferences", "options"},
    {"close", "dismiss"},
    {"buy", "purchase", "order", "pay", "checkout"},
    {"star", "favorite", "favourite", "bookmark"},
    {"quit", "exit"},
    {"body", "message", "content", "text"},
    {"recipient", "to"},
    {"photo", "picture", "image"},
    {"mute", "silence"},
    {"large", "big"},
    {"title", "name"},
    {"basket", "cart"},
    {"event", "appointment", "meeting"},
    {"analytics", "statistics", "diagnostics"},
]
# Words that say what kind of thing something is rather than which one.
GENERIC = {
    "a",
    "an",
    "the",
    "my",
    "this",
    "that",
    "it",
    "at",
    "of",
    "from",
    "to",
    "in",
    "on",
    "for",
    "with",
    "and",
    "or",
    "about",
    "called",
    "named",
    "please",
    "email",
    "mail",
    "message",
    "item",
    "file",
    "note",
    "row",
    "button",
    "icon",
    "tab",
    "folder",
    "page",
    "field",
    "box",
    "checkbox",
    "switch",
    "toggle",
    "option",
    "menu",
    "link",
    "entry",
    "one",
    "ones",
    "thing",
    "things",
    "list",
    "conversation",
    "chat",
}
# Doing one of these to an item means using the item itself, not a control applied to it.
OPENING = {"open", "select", "click", "show", "view", "read", "choose", "pick", "press", "tap"}
TOGGLING = {
    "star",
    "favorite",
    "favourite",
    "bookmark",
    "flag",
    "pin",
    "mute",
    "like",
    "follow",
    "check",
    "tick",
    "enable",
}


# Ways to say that something on a list is done, and what such a box is called.
FINISHED = {"tick", "done", "complete", "completed", "finished", "finish"}
_LISTS_OF_MARKED = {"favorites", "favourites", "favorite", "favourite", "bookmarks", "starred"}
_LINKING = {"a", "an", "the", "it", "my", "to", "in", "from", "as", "of", "your", "them", "list"}


def mark_asked(command: str) -> tuple[str, bool] | None:
    """The mark a command is about and whether it should be on: "star", "untick", "mark as urgent",
    "add to favourites", "mark as not done". None for other commands."""
    said = [w for w in words(command) if w not in _LINKING]
    if not said:
        return None
    verb, rest = said[0], said[1:]
    if verb in {"mark", "set", "unmark"} and rest:
        off = verb == "unmark" or rest[0] == "not"
        name = " ".join(rest[1:] if rest[0] == "not" else rest)
        return (name, not off) if name else None
    if verb in {"add", "put", "remove", "take", "delete"}:
        if rest and _LISTS_OF_MARKED >= set(rest) - {"out", "off"}:
            return "favourite", verb in {"add", "put"}
        return None
    if verb in {"cross", "check"} and rest == ["off"]:
        return "tick", True
    if verb in TOGGLING or verb in FINISHED:
        return verb, True
    bare = verb.removeprefix("un")
    if bare != verb and (bare in TOGGLING or bare in FINISHED):
        return bare, False
    return None


def own_name(e: Element) -> str:
    """What a control in a row says besides which row it is in: "Done" of "Done: Post the parcel"."""
    row = words(e.context)
    return " ".join(w for w in words(e.name) if w not in row)


def names_mark(mark: str, control: str, item: str = "") -> bool:
    """Whether a box in the row of `item` is that mark: "Done: Post the parcel", "Star", or a plain
    box that has the item's own name, when it is to be ticked."""
    name, wanted = words(control), words(mark)
    if not wanted:
        return False
    if name[:1] in (["mark"], ["toggle"]):
        name = [w for w in name[1:] if w not in _LINKING]
    if any(w in FINISHED for w in wanted):
        return name[:1] != [] and name[0] in FINISHED | {"check"} or bool(name) and name == words(item)
    return len(name) >= len(wanted) and all(map(alike, wanted, name))


def words(text: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)  # deleteButton
    text = re.sub(r"[^\w]+|_", " ", text.casefold().replace("'", "").replace("’", ""))
    text = " ".join(text.split())
    for phrase, word in PHRASES.items():
        text = re.sub(rf"\b{phrase}\b", word, text)
    return text.split()


def stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s", "e"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            root = word[: -len(suffix)]
            doubled = suffix in ("ing", "ed") and len(root) > 3 and root[-1] == root[-2]
            return root[:-1] if doubled and root[-1] in "bgnprt" else root  # flagged, pinned
    return word


_GROUPS = [frozenset(stem(w) for w in group) for group in SYNONYMS]


_GENERIC_STEMS = {stem(w) for w in GENERIC if len(w) > 3}


def alike(a: str, b: str) -> bool:
    a, b = stem(a), stem(b)
    return a == b or any(a in g and b in g for g in _GROUPS)


def key_words(text: str) -> list[str]:
    """The words that identify something; all of them when every word is generic ("To")."""
    found = words(text)
    return [w for w in found if w not in GENERIC and stem(w) not in _GENERIC_STEMS] or found


def coverage(query: str, text: str) -> float:
    """How much of the query's meaning the text contains, 0 to 1."""
    wanted, present = key_words(query), words(text)
    if not wanted:
        return 0.0
    return sum(any(alike(w, p) for p in present) for w in wanted) / len(wanted)


def matches(query: str, text: str) -> bool:
    return coverage(query, text) == 1.0


NONE, LATER, TITLE, START = range(4)


def fit(query: str, row: str) -> int:
    """Where a row says what was asked for: at the START (the sender, the file's name), in the TITLE
    that follows, or only LATER, in text that somebody else may have written."""
    parts = [words(p) for p in row.split(", ")]
    if len(parts) == 1:  # no separators: a long name is split by length instead
        parts = [parts[0][:5], parts[0][5:10], parts[0][10:]]
    worst = START
    people = {w for m in PERSON.finditer(query) for w in words(m[1] or m[2])}
    for w in key_words(query):
        at = next((i for i, p in enumerate(parts) if any(alike(w, x) for x in p)), None)
        if at is None:
            return NONE
        level = START if at == 0 else TITLE if at == 1 and w not in people else LATER
        worst = min(worst, level)
    return worst if key_words(query) else NONE


# "from Oskar", "Oskar's message": he has to be the sender, not somebody it mentions.
PERSON = re.compile(r"\b(?:from|by|(?:chat|conversation|thread) with)\s+(?:the\s+|my\s+)?([\w-]+)|([\w-]+['’]s)\b", re.IGNORECASE)


def same_name(query: str, name: str) -> bool:
    """Equal apart from case, punctuation, articles, a counter, and a spoken "button" or "tab"."""
    q, n = words(query), words(name)
    while len(q) > 1 and q[0] in {"the", "my"}:
        q = q[1:]
    if q == n:
        return bool(q)
    if len(q) > 1 and q[-1] in GENERIC:
        q = q[:-1]
    if len(n) > 1 and n[-1].isdigit() and q[-1:] != n[-1:]:
        n = n[:-1]
    return bool(q) and q == n


def items_named(target: str, obs: Observation) -> list[Element]:
    """The rows that a request calls `target`, those that say so nearest to their start. Failing
    any, other controls with that name."""
    rows = [e for e in obs.elements if e.role == "row"]
    if not {"folder", "mailbox"} & set(words(target)):
        rows = [e for e in rows if not is_place(e)]
    pool = rows or [e for e in obs.elements if e.role in {"button", "link"}]
    if exact := [e for e in pool if same_name(target, e.name)]:
        return exact
    fits = [(fit(target, e.name), e) for e in pool]
    best = max((f for f, _ in fits), default=NONE)
    return [e for f, e in fits if f == best] if best else []


def label(e: Element) -> str:
    """What a control is called; its native id says something when it has no name."""
    return e.name or e.native_id


# Language pickers list languages in their own language.
AUTONYMS = {
    "swedish": "Svenska",
    "finnish": "Suomi",
    "german": "Deutsch",
    "french": "Français",
    "spanish": "Español",
    "italian": "Italiano",
    "norwegian": "Norsk",
    "danish": "Dansk",
    "dutch": "Nederlands",
    "polish": "Polski",
    "portuguese": "Português",
    "japanese": "日本語",
    "chinese": "中文",
    "korean": "한국어",
}


def option_names(option: str) -> list[str]:
    return [option, *filter(None, [AUTONYMS.get(option.casefold().strip())])]


PLACES = re.compile(
    r"folder|sidebar|navigation|mailbox|\bpages\b|\btabs?\b|source list", re.IGNORECASE
)


def is_place(e: Element) -> bool:
    """Something one goes to, such as the Archive folder as opposed to the Archive button."""
    return e.role == "tab" or bool(PLACES.search(e.context))


def leads_to(e: Element) -> bool:
    """A place by what it is, not only by where it is: a button in a sidebar may just as well be
    "Move to Junk"."""
    return is_place(e) and e.role in {"tab", "link", "row"}


def about_search(name: str) -> bool:
    """A field that is for finding things. "Email address" and "Address" are not."""
    found = words(name)
    return bool({"search", "find", "filter", "url"} & set(found)) and not (
        {"replace", "send", "add"} & set(found)
    )


def is_search(e: Element) -> bool:
    return e.editable and about_search(label(e))


def is_toggle(e: Element) -> bool:
    """`checked` is None for a mixed or unreadable checkbox, which is still a checkbox."""
    return e.checked is not None or e.role == "checkbox"


def norm(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()


def own_row(e: Element | None, obs: Observation) -> Element | None:
    """The row or card a control sits in, not counting itself."""
    if e is None or e.role in {"row", "listitem"}:
        return None
    x, y = e.rect.center
    rows = [o for o in obs.elements if o is not e and o.role in {"row", "listitem"}]
    inside = e.context.removesuffix("…")  # long row names are cut short in the context
    # A toolbar may float over the rows; then it says that it is in something else.
    around = [
        o for o in rows if o.rect.contains(x, y) and o.rect.w * o.rect.h > e.rect.w * e.rect.h
        and (not inside or not o.name or inside in o.name or o.name in inside)
    ]
    if around:
        return min(around, key=lambda o: o.rect.w * o.rect.h)
    named = [o for o in rows if o.name and o.name == e.context]
    if not named and inside != e.context:
        named = [o for o in rows if o.name.startswith(inside)]
        return named[0] if len(named) == 1 else None
    return named[0] if named else None


def own_card(e: Element, obs: Observation) -> str:
    """The text around one of several controls that are otherwise the same: five "Add to basket"
    buttons, each in its product's box. The backend gives each the text of its own box."""
    twins = [o for o in obs.elements if (o.role, o.name) == (e.role, e.name) and o is not e]
    apart = e.context and twins and all(o.context != e.context for o in twins)
    return e.context if apart else ""


def selected_rows(obs: Observation) -> list[Element]:
    """Selected items. The current folder in a sidebar is a selected row too, but not an item."""
    return [o for o in obs.elements if o.selected and o.role == "row" and not is_place(o)]


def keyboard_list(obs: Observation) -> str:
    """The list that menu commands and shortcuts act on, "" when the app doesn't say."""
    focused = obs.focused
    if focused and focused.list:
        return focused.list
    # Lists can be nested, such as the columns of a file browser; the innermost one with rows counts.
    having = [key for key, info in obs.lists.items() if info.focused]
    rows = {o.list for o in obs.elements if o.role == "row"}
    return ([key for key in having if key in rows] or having or [""])[-1]


def applied_to(e: Element | None, obs: Observation, within: str = "") -> list[Element]:
    """The rows in view that using this control (None: a menu item or shortcut) would act on.
    `within` is the list it is meant for, when that was proven."""
    if e is not None and (e.role == "row" or leads_to(e)):
        return []
    if row := own_row(e, obs):
        return [row]
    if key := within or keyboard_list(obs):
        # With the keyboard in the sidebar it is the folder that a shortcut would delete.
        return [o for o in obs.elements if o.selected and o.role == "row" and o.list == key]
    return selected_rows(obs)

"""Corrections made while speaking: "purple, er, no, green", "scratch that, open Notes".

The small model often plans the version that was taken back, so this is settled before it sees the
request. Either the correction can be applied by code, or `sure` is False and the user has to say yes
to the plan. An ordinary "no" or "actually" is left alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .effects import HARMLESS_FIRST, RISKY
from .match import AUTONYMS, TOGGLING


@dataclass(frozen=True, slots=True)
class Revision:
    text: str  # what is left of the request, "" when all of it was taken back
    sure: bool = True


_UM = r"(?:e+r+m*|u+h+m*|u+m+|h+m+|a+h+|oh|eh|oops|whoops|wait|sorry|actually|hang on|hold on)"
_GAP = r"[\s,.;:…–-]+"
CUE = re.compile(
    rf"""(?:{_UM}{_GAP})*(?:
      \b(?:scratch|strike)\ that\b
    | \b(?:cancel|forget|ignore)\ that(?=\s*[,.;]|\s*$)
    | \bnever\ ?mind\b(?!\ the\b)
    | \bon\ second\ thoughts?\b | \b(?:i(?:'ve)?\ )?changed\ my\ mind\b
    | (?<!\ba\ )(?<!\bis\ )(?<!'s\ )(?<!\bthe\ )\bno{_GAP}wait\b(?!\ (?:for|until|till|times?)\b)
    | \bwait{_GAP}no\b
    | (?<!\bwhat\ )(?<!\bthat\ )(?<!\bthink\ )(?<!\bhow\ )\bi\ mean(?:t)?\b(?!\ (?:it|that|this|by|to)\b)(?=\W*\w)
    | \bor\ rather\b
    | [,.;]\s*correction\b
    | \b{_UM}{_GAP}no\b(?!\ (?:one|need|problem|longer|more)\b)
    | \bno{_GAP}(?!wait){_UM}(?!\w)
    | \bno(?=\ (?:turn|switch|make|set|put|change|open|use|delete|archive|send|star|move)
        \ (?:it|that|the|my|on|off)\b)
    | (?<!\byou\ )(?<!\bto\ )(?<!\bplease\ )\bactually(?=\ (?:make|change|set)\ (?:it|that)\b)
    | [,.;]\s*no\s*[,.;]
    | [,.;]\s*make\ that\b
    | [,.;]\s*(?:actually|sorry)\b(?!\ (?:also|and|too|about|for|that)\b)
    )(?:{_GAP}{_UM}(?!\w))*""",
    re.IGNORECASE | re.VERBOSE,
)
# "purple no green", "Monday, no Tuesday": a bare "no" counts only between two of a kind.
BARE = re.compile(r"([\w']+),?\s+(no)\s+(?:(?:the|to|at|on)\s+)?([\w']+)", re.IGNORECASE)
LEAD = re.compile(
    rf"^(?:[\s,.;:…–-]+|(?:{_UM}|no|i mean(?:t)?|(?:make|change|set) (?:it|that)(?: to)?|instead)(?!\w))+",
    re.IGNORECASE,
)
TRAIL = re.compile(r"(?:,?\s+not (?:the |to |on )?[\w']+|\s+(?:instead|please)|[\s,.;!?])+$", re.IGNORECASE)
# What follows one of these may be text to write down, in which a "no, wait" is only words.
DICTATING = re.compile(
    r"\b(?:say(?:s|ing)?|tell|type|write|reads?|text|message|reply|search|note|subject|ask|answer)\b",
    re.IGNORECASE,
)
FORBIDS = re.compile(r"\b(?:not|never|without)\b|n['’]?t\b", re.IGNORECASE)

KINDS = [
    set(kind.split())
    for kind in (
        "red orange yellow green blue purple violet pink brown black white grey gray teal cyan",
        "tiny small medium large huge big smaller larger bigger",
        "monday tuesday wednesday thursday friday saturday sunday today tomorrow",
        "january february march april may june july august september october november december",
        "one two three four five six seven eight nine ten eleven twelve noon midnight",
        "on off",
        "up down",
        "left right",
        "light dark",
        "english " + " ".join(AUTONYMS),
    )
]
KINDS[0] |= {"magenta", "turquoise", "indigo", "graphite", "silver", "gold"}
NUMBER = 4  # which of them also covers figures
# "On my home list no work list": the same kind of thing, by name.
PARALLEL = re.compile(r"([\w']+) ([\w']+),? (no) (?!\1 )([\w']+) \2\b", re.IGNORECASE)
ARTICLES = {"the", "my", "a", "an", "that", "this"}
PREPOSITIONS = {"to", "for", "from", "in", "into", "on", "onto", "at", "with", "by", "about", "as",
                "under", "called", "named"}
COMMANDS = HARMLESS_FIRST | RISKY | TOGGLING | {
    *("turn", "switch", "set", "make", "put", "go", "archive", "move", "mark", "add", "change"),
    *("create", "close", "start", "stop", "save", "share", "print", "call", "tick", "untick"),
    *("scroll", "press", "click", "type", "write", "choose", "pick", "take", "update", "use"),
}
POINTING = {"it", "that", "them", "this", "him", "her"}


def revise(request: str) -> Revision:
    """The request as finally meant."""
    text = " ".join(request.replace("’", "'").split())
    if re.fullmatch(r"\W*(?:never ?mind|(?:scratch|strike|forget|cancel) that)\W*", text, re.IGNORECASE):
        return Revision("")
    changed = False
    for _ in range(4):
        if (found := _cue(text)) is None:
            return Revision(text if changed else request)
        before, after = text[: found[0]].strip(" ,.;:-–…"), text[found[1] :]
        after = LEAD.sub("", after)
        if re.fullmatch(r"(?:do(?:n'?t| not))?\W*", TRAIL.sub("", after), re.IGNORECASE):
            return Revision("")  # "delete it, no wait, don't"
        weak = re.fullmatch(r"\W*(?:sorry|actually)\W*", text[slice(*found)], re.IGNORECASE)
        merged = None if weak and _may_be_added(before, after) else _merge(before, after)
        if merged is None:
            return Revision(request, sure=False)
        text, changed = merged, True
    return Revision(request, sure=False)


def _cue(text: str) -> tuple[int, int] | None:
    for m in CUE.finditer(text):
        before = text[: m.start()].strip(" ,.;:-–…")
        # Nothing to correct yet: "no wait, open Mail", "oh no, turn it off", "sorry, open Mail".
        if not re.search(r"\w", LEAD.sub("", before)):
            continue
        weak = re.fullmatch(r"\W*(?:sorry|actually)\W*", m[0], re.IGNORECASE)
        rest = TRAIL.sub("", LEAD.sub("", text[m.end() :]))
        if weak and not (0 < len(rest.split()) <= 3 or _starts_command(rest)):
            continue
        return m.start(), m.end()
    for m in BARE.finditer(text):
        if _kind(m[1]) is not None and _kind(m[1]) == _kind(m[3]):
            return m.start(2), m.end(2)
        # "Send it to Bo, no Lars": two names, as speech recognition writes them.
        if "," in m[0] and m[3][:1].isupper() and m[1][:1].isupper() and m.start():
            return m.start(2), m.end(2)
    if (m := PARALLEL.search(text)) and m.start():
        return m.start(3), m.end(3)
    return None


def _merge(before: str, after: str) -> str | None:
    """The request with the correction in place of what it corrects, None when that is a guess."""
    link = re.search(r"\s*(?:[,.;]\s|\b(?:and|then|but)\b)", after)
    tail = TRAIL.sub("", after[: link.start()] if link else after)
    rest = after[link.start() :] if link else ""
    if not tail:
        return None
    if one := _same_kind(before, tail):
        return one + rest
    if DICTATING.search(before):
        return None
    links = list(re.finditer(r"[,.;]\s|\b(?:and|then|but)\b", before))
    if _starts_command(tail):
        whole = not links and not FORBIDS.search(before)
        pointing = POINTING & set(_words(after))
        return after if whole and not pointing else None
    start = links[-1].end() if links else 0
    clause = _in_place(before[start:].split(), tail.split())
    return None if clause is None else before[:start] + " ".join(clause) + rest


def _may_be_added(before: str, after: str) -> bool:
    """ "Turn on wifi. Actually, open Mail": in place of the first, or as well?"""
    was, now = _words(before), _words(after)
    if not _starts_command(after) or POINTING & set(now):
        return False
    verb = 2 if now[1:2] in (["on"], ["off"]) else 1
    return was[:verb] != now[:verb] and not set(was[1:]) & set(now[1:]) - PREPOSITIONS - ARTICLES


def _in_place(said: list[str], new: list[str]) -> list[str] | None:
    low = [w.casefold() for w in said]
    first = new[0].casefold()
    family = ARTICLES if first in ARTICLES else {first}
    small = [i for i, w in enumerate(low) if w in ARTICLES | PREPOSITIONS]
    if first in ARTICLES | PREPOSITIONS:  # "to Bo ... to Lars", "the inbox ... the archive"
        at = [i for i, w in enumerate(low) if w in family]
        if not at:
            return None
        lost = {w for w in low[at[-1] + 1 :] if w in PREPOSITIONS}
        return said[: at[-1]] + new if lost <= {w.casefold() for w in new} else None
    if len(new) > 2:
        return None
    if len(said) == 2 and low[0] in COMMANDS:  # "open Mail ... Notes"
        return [said[0], *new]
    if not small or sum(w in PREPOSITIONS for w in low) > 1:
        return None  # "the mail from Bo about lunch ... Lars": which of them?
    old = said[small[-1] + 1 :]
    name = all(w[:1].isupper() for w in old)
    parallel = len(old) == len(new) and old and old[-1].casefold() == new[-1].casefold()
    return said[: small[-1] + 1] + new if len(old) == 1 or (old and name) or parallel else None


def _same_kind(before: str, tail: str) -> str | None:
    said, new = before.split(), tail.split()
    if new[0].casefold() in PREPOSITIONS and len(new) > 1 and _kind(new[0]) is None:
        new = new[1:]
    kinds = [_kind(w) for w in new]
    if len(new) > 3 or sum(k is not None for k in kinds) != 1:
        return None
    kind = next(k for k in kinds if k is not None)
    same = [i for i, w in enumerate(said) if _kind(w) == kind]
    # "On" is mostly a preposition.
    if not same or (len(same) > 1 and same[-1] != len(said) - 1):
        return None
    at = same[-1]
    if len(new) == 1:
        return " ".join([*said[:at], *new, *said[at + 1 :]])
    after = said[at + 1 :]
    if [w.casefold() for w in after] == [w.casefold() for w in new[len(new) - len(after) :]]:
        return " ".join([*said[:at], *new])  # "5 pm ... 6 pm"
    return None


def _kind(word: str) -> int | None:
    word = word.strip(".,;:!?'").casefold()
    if re.fullmatch(r"\d{1,4}(?:[:.]\d\d)?(?:st|nd|rd|th|am|pm|%)?", word):
        return NUMBER
    return next((i for i, kind in enumerate(KINDS) if word in kind), None)


def _starts_command(text: str) -> bool:
    return bool(text) and _words(text)[:1] != [] and _words(text)[0] in COMMANDS


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.casefold())

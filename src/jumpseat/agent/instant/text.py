"""A copy of a Request to match on. The Request itself stays as it was, for history and the planning model."""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

_FILLERS = Path(__file__).with_name("fillers.json")
# Commas and periods where the speaker paused. Those inside "1,5" or "example.com" have no space after them.
_PAUSE = re.compile(r"[,.…]+(?=\s|$)")
_END = re.compile(r"[\s!?;:]+$")
_SLOT = re.compile(r"\{([a-z|]+)(\?)?\}")


def strings(value: object) -> list[str]:
    """A list of phrases from a vocabulary file. A single string would be taken letter by letter."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"Not a list of phrases: {value!r}")
    return value


def marked(request: str) -> str:
    """In one case with single spaces, the punctuation still in it."""
    return " ".join(unicodedata.normalize("NFC", request).casefold().split())


def clean(request: str) -> str:
    """As `marked`, with pauses as plain spaces and without the punctuation at the end. Never joins words."""
    return " ".join(_END.sub("", _PAUSE.sub(" ", marked(request))).split())


@lru_cache(maxsize=1)
def _fillers() -> tuple[tuple[tuple[str, ...], ...], frozenset[str]]:
    """What may come before a Request, longest first, and the sounds of hesitation."""
    data = json.loads(_FILLERS.read_text(encoding="utf-8")).values()
    hesitations = frozenset(marked(h) for language in data for h in language["hesitations"])
    leading = {tuple(marked(p).split()) for language in data for p in language["prefixes"]}
    leading |= {(h,) for h in hesitations}
    return tuple(sorted(leading, key=len, reverse=True)), hesitations


def variants(request: str) -> tuple[str, ...]:
    """What to match, in the order to try: without the fillers in front, then also without hesitations further
    on. A name may be such a sound, so the first one keeps them."""
    leading, hesitations = _fillers()
    words = clean(request).split()
    while found := next((f for f in leading if tuple(words[:len(f)]) == f), None):
        words = words[len(found):]
    without = [w for w in words if w not in hesitations]
    return tuple(dict.fromkeys(filter(None, (" ".join(words), " ".join(without)))))


def choices(phrases: list[str]) -> str:
    """A regular expression for any of these, longest first."""
    return "|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True))


def pattern(row: str, words: dict[str, list[str]], special: dict[str, str] | None = None) -> re.Pattern[str]:
    """A row of words. "{down}" stands for any phrase of that list, "{down|up}" for one of either, and a "?"
    makes it optional. `special`: lists that are a regular expression of their own. Matched against the
    Request with a space in front, so that every part brings its own."""
    parts = []
    for token in row.split():
        if not (slot := _SLOT.fullmatch(token)):
            parts.append(" " + re.escape(token))
            continue
        either = [(special or {}).get(name) or f"(?P<{name}>{choices(words[name])})" for name in slot[1].split("|")]
        parts.append(f"(?: (?:{'|'.join(either)})){slot[2] or ''}")
    return re.compile("".join(parts))


def bare(text: str, before: tuple[str, ...], after: tuple[str, ...]) -> list[str]:
    """The text as it is and without one polite phrase in front, behind, or both."""
    found = [text]
    found += [text[len(p) + 1:] for p in before if text.startswith(p + " ")]
    found += [body[:-len(p) - 1] for body in list(found) for p in after if body.endswith(" " + p)]
    return found

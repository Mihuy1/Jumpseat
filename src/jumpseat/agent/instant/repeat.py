"""“Again” and “a little more”: which of the two a Request is. The words are in repeat.json."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_WORDS = Path(__file__).with_name("repeat.json")
KINDS = ("again", "scroll_again", "more", "scroll_more")


@lru_cache(maxsize=1)
def _words() -> tuple[dict[str, str], tuple[str, ...], tuple[str, ...]]:
    data = json.loads(_WORDS.read_text(encoding="utf-8"))
    phrases = {phrase: kind for kind in KINDS for listed in data[kind].values() for phrase in listed}
    return phrases, tuple(data["polite_before"]), tuple(data["polite_after"])


def recognize(text: str) -> str:
    """One of KINDS when the whole Request asks for more of the same, else ""."""
    phrases, before, after = _words()
    found = [text]
    found += [text[len(p) + 1:] for p in before if text.startswith(p + " ")]
    found += [body[:-len(p) - 1] for body in list(found) for p in after if body.endswith(" " + p)]
    kinds = {phrases[body] for body in found if body in phrases}
    return kinds.pop() if len(kinds) == 1 else ""

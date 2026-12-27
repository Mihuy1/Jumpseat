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

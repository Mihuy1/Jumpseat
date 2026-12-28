"""Scrolling Requests in English, Finnish and Swedish. The words and patterns are in scroll.json.

A pattern is a row of words. "{down}" stands for any phrase of that list, "{down|up}" for one of either,
and a "?" makes it optional. The names of the lists say what they mean for the Action. The whole Request
has to match."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from ...types import Action, Kind, Observation
from ..prompt import MOST_SCREENS
from .text import bare, choices, pattern

_GRAMMAR = Path(__file__).with_name("scroll.json")
NORMAL = 0.7  # screens when the Request names no amount
AMOUNTS = {"little": 0.25, "half": 0.5, "full": 1.0}
PLACES = {"top": 0.0, "middle": 50.0, "bottom": 100.0}


class _Language(NamedTuple):
    before: tuple[str, ...]  # polite words
    after: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...]
    numbers: dict[str, float]


def _compile(row: str, words: dict[str, list[str]], numbers: dict[str, float]) -> re.Pattern[str]:
    return pattern(row, words, {"count": rf"(?P<count>\d+(?:[.,]\d+)?|{choices(list(numbers))})"})


@lru_cache(maxsize=1)
def _grammar() -> tuple[tuple[_Language, ...], dict[str, dict], tuple[str, ...], tuple[str, ...]]:
    """The languages, the listed mixed phrases, and the polite words those may have around them."""
    data = json.loads(_GRAMMAR.read_text(encoding="utf-8"))
    languages = tuple(
        _Language(tuple(rules["before"]), tuple(rules["after"]),
                  tuple(_compile(p, rules["words"], rules["numbers"]) for p in rules["patterns"]),
                  rules["numbers"])
        for name, rules in data.items() if name != "mixed"
    )
    before = tuple(p for language in languages for p in language.before)
    after = tuple(p for language in languages for p in language.after)
    return languages, data["mixed"], before, after


def _action(groups: dict[str, str | None], numbers: dict[str, float]) -> Action | None:
    said = {name: value for name, value in groups.items() if value}
    if places := [PLACES[name] for name in said if name in PLACES]:
        return Action(Kind.SCROLL, percent=places[0], last=True)
    if count := said.get("count"):
        screens = numbers.get(count) or float(count.replace(",", "."))
        if not 0.1 <= screens <= MOST_SCREENS:  # not quietly something else
            return None
    else:
        screens = next((AMOUNTS[name] for name in said if name in AMOUNTS), NORMAL)
    return Action(Kind.SCROLL, direction="down" if "down" in said else "up", screens=screens, last=True)


def recognize(text: str, obs: Observation) -> Action | None:
    """`text`: cleaned, without fillers. None when in doubt, or when nothing is there to scroll."""
    if not obs.elements:
        return None
    languages, mixed, any_before, any_after = _grammar()
    found = [Action(Kind.SCROLL, **mixed[body], last=True)
             for body in bare(text, any_before, any_after) if body in mixed]
    for language in languages:
        for body in bare(text, language.before, language.after):
            for row in language.patterns:
                if match := row.fullmatch(" " + body):
                    found.append(_action(match.groupdict(), language.numbers))
    if not found or None in found or any(action != found[0] for action in found):
        return None
    return found[0]

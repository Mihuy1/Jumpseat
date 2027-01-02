"""Recognize multilingual browser navigation and tab-switching Instant Actions.

Covers Back, Forward, Refresh/Reload, Next tab, and Previous tab in English, Finnish,
and Swedish (plus explicitly listed mixed phrases), verifying Current window control
and tab-strip reliability before returning an Action.
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from ...types import PICTURE, Action, Address, Element, Kind, Observation, Rect
from .text import strings

_VOCAB_PATH = Path(__file__).with_name("navigation.json")
_TRAILING_PUNCT = re.compile(r"[.!?…]+$")
_BREAK_PUNCT = re.compile(r"[,;:.!?…]\s|[;\n\r\t]")
_PAGE_ACTIONS = frozenset(("back", "forward", "refresh"))
_TAB_DELTAS = {"next_tab": 1, "previous_tab": -1}
_NON_TAB_AREAS = frozenset(("main content", "sidebar", "footer", "dialog", "menu"))


class _Vocabulary(NamedTuple):
    """navigation.json."""
    phrases: dict[str, str]  # a whole Request without polite words, and the intent it means
    labels: dict[str, frozenset[str]]  # what the toolbar button of each page action may be called
    prefixes: tuple[str, ...]  # polite words, longest first
    suffixes: tuple[str, ...]


@lru_cache(maxsize=1)
def _vocab() -> _Vocabulary:
    data = json.loads(_VOCAB_PATH.read_text(encoding="utf-8"))
    if set(data["actions"]) != _PAGE_ACTIONS | _TAB_DELTAS.keys():
        raise ValueError(f"Not the navigation intents: {sorted(data['actions'])}")
    phrases: dict[str, str] = {}
    for intent, spec in data["actions"].items():
        for lang_phrases in spec["phrases"].values():
            for phrase in strings(lang_phrases):
                key = _compact(phrase)
                if key in phrases and phrases[key] != intent:
                    raise ValueError(f"Ambiguous navigation phrase {phrase!r}")
                phrases[key] = intent
    labels = {intent: frozenset(map(_compact, strings(data["actions"][intent]["labels"])))
              for intent in _PAGE_ACTIONS}

    def by_len(key: str) -> tuple[str, ...]:
        return tuple(sorted({_compact(p) for p in strings(data[key])}, key=len, reverse=True))

    return _Vocabulary(phrases, labels, by_len("polite_prefixes"), by_len("polite_suffixes"))


def recognize(text: str, obs: Observation) -> Action | None:
    """Match a whole navigation Request against reliable Current window state.

    Expects normalized text (casefolded, whitespace and pauses cleaned, leading fillers
    stripped with meaningful punctuation preserved). Returns None whenever the wording
    or Current window context is missing, disabled, blocked, or ambiguous.
    """
    intent = _match_intent(text)
    if intent is None:
        return None
    if obs.secure_input or (obs.focused and obs.focused.secure) or obs.window_dialog:
        return None
    if intent in _PAGE_ACTIONS:
        return _page_button_action(intent, obs)
    if delta := _TAB_DELTAS.get(intent):
        return _tab_action(delta, obs)
    return None


def _compact(value: str) -> str:
    return " ".join(value.casefold().split())


def _match_intent(text: str) -> str | None:
    cleaned = _compact(text)
    if not cleaned:
        return None
    cleaned = _TRAILING_PUNCT.sub("", cleaned).strip()
    if not cleaned:
        return None
    vocab = _vocab()

    candidates = [cleaned]
    without_suffix = _strip_polite_suffix(cleaned, vocab.suffixes)
    if without_suffix != cleaned:
        candidates.append(without_suffix)
    for base in list(candidates):
        without_prefix = _strip_polite_prefix(base, vocab.prefixes)
        if without_prefix != base:
            candidates.append(without_prefix)
            nested = _strip_polite_suffix(without_prefix, vocab.suffixes)
            if nested != without_prefix:
                candidates.append(nested)

    matched = {vocab.phrases[c] for c in candidates
               if not _BREAK_PUNCT.search(c) and c in vocab.phrases}
    return next(iter(matched)) if len(matched) == 1 else None


def _strip_polite_prefix(text: str, prefixes: tuple[str, ...]) -> str:
    for prefix in prefixes:
        if text.startswith(prefix + " "):
            return text[len(prefix) + 1 :].strip()
    return text


def _strip_polite_suffix(text: str, suffixes: tuple[str, ...]) -> str:
    for suffix in suffixes:
        for sep in (", ", " "):
            tail = sep + suffix
            if text.endswith(tail):
                return text[: -len(tail)].strip()
    return text


def _area_map(obs: Observation) -> dict[int, str]:
    return {i: area.name for area in obs.areas for i in area.entries}


def _valid_rect(rect: Rect) -> bool:
    return (
        all(map(math.isfinite, (rect.x, rect.y, rect.w, rect.h)))
        and rect.w > 0
        and rect.h > 0
    )


def _page_button_action(intent: str, obs: Observation) -> Action | None:
    # A web page button labelled "Back" is never evidence of browser navigation.
    if obs.dialog or obs.address is Address.NONE or obs.tabs is None or obs.hidden is None:
        return None
    wanted = _vocab().labels[intent]
    areas = _area_map(obs)
    matches: list[Element] = []
    for element in obs.elements:
        if element.role != "button" or element.page or element.closes or element.secure:
            continue
        if areas.get(element.id) != "toolbar":
            continue
        label = _TRAILING_PUNCT.sub("", _compact(element.name)).strip()
        if label in wanted:
            matches.append(element)
    if len(matches) != 1:
        return None
    button = matches[0]
    if not button.enabled or not _valid_rect(button.rect):
        return None
    return Action(Kind.CLICK, id=button.id, last=True)


def _tab_action(delta: int, obs: Observation) -> Action | None:
    # Defer when tab visibility is incomplete or a blocked-site tab is hidden.
    if obs.tabs is None or obs.hidden != () or obs.shortened:
        return None
    areas = _area_map(obs)
    has_tabs_area = any(a.name == "tabs" for a in obs.areas)
    tabs: list[Element] = []
    for element in obs.elements:
        if element.role != "tab" or element.page or element.secure:
            continue
        if obs.areas:
            area = areas.get(element.id, "")
            if has_tabs_area and area not in ("tabs", "toolbar"):
                continue
            if not has_tabs_area and area in _NON_TAB_AREAS:
                continue
        tabs.append(element)
    if (len(tabs) < 2 or any(not _valid_rect(t.rect) or t.closes or t.unshown for t in tabs)
            or len({t.rect.center for t in tabs}) != len(tabs)):
        return None
    # The independent macOS tab list can include a collapsed group or an
    # additional tab absent from the controls. Do not silently skip over it.
    places = {t.rect for t in tabs}
    if any(rect not in places for _, rect in obs.tabs):
        return None
    selected = [t for t in tabs if t.selected]
    if len(selected) != 1:
        return None
    ordered = _order_tabs(tabs)
    current = ordered.index(selected[0])
    target = ordered[(current + delta) % len(ordered)]
    if not target.enabled or not _valid_rect(target.rect):
        return None
    return Action(Kind.CLICK, id=target.id, last=True)


def _order_tabs(tabs: list[Element]) -> list[Element]:
    xs = [t.rect.x for t in tabs if _valid_rect(t.rect)]
    ys = [t.rect.y for t in tabs if _valid_rect(t.rect)]
    vertical = bool(xs and ys and (max(ys) - min(ys) > max(xs) - min(xs)))
    if vertical:
        return sorted(tabs, key=lambda t: (t.rect.y, t.rect.x, t.id))
    return sorted(tabs, key=lambda t: (t.rect.x, t.rect.y, t.id))


def verified(phrase: str, before: Observation, after: Observation) -> bool:
    """An unrelated toolbar change or a newly focused window cannot confirm navigation."""
    if (before.window_key, before.app_id) != (after.window_key, after.app_id) or after.loading:
        return False
    if before.url and after.url and before.url != after.url:
        return True
    if _match_intent(phrase) != "refresh":
        return False

    def controls(obs: Observation) -> list[tuple[str, str]]:
        return [(e.role, e.name) for e in obs.elements if e.page and e.role not in ("text", PICTURE)]

    return bool(controls(after)) and controls(before) != controls(after)

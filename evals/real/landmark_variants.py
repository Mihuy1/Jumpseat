"""Planner variants for the named-place scrolling benchmark.

A: the planner as it was before decision 59.
B: A with more system instructions and examples. A named place is reached with the existing answer with marks.
C: the app as it is: the same instructions, and the `scroll_to_text` tool that draws nothing.

C is not patched in. A and B are made by taking it out of the app's prompt and schema again. B and C get the
same guidance on what counts as a place and which text to pick, so that they differ only in how the place is
reached. The result files of 2026-12-28 without "app" in their name were made with C as an eval-only prototype. The
app's version words some of what the tool answers differently, and its tool can also mark the place (`highlight`,
decision 60), which `landmark_highlights.py` checks."""
from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from functools import partial

from jumpseat.agent import loop, prompt
from jumpseat.agent.loop import Agent

VARIANTS = ("a", "b", "c")

TOOL_DO = "use scroll_to_text on that text: that scrolls it into view"
MARK_DO = "answer with a box mark on that text and asked_to_show true: that scrolls it into view"
EXAMPLES = ("Pricing", "Installing", "Returns and money back")


def _mark_call(words: str) -> str:
    on = {"id": 0, "words": words, "area": "below, not on screen"}
    mark = {"shape": "box", "on": on, "to": {"id": 0, "words": ""}, "label": ""}
    return json.dumps({"tool_call": {"tool_name": "answer", "asked_to_know": False, "content": "",
                                     "asked_to_show": True, "marks": [mark]}, "request_complete": True})


def _replaced(text: str, old: str, new: str) -> str:
    if old not in text:
        raise RuntimeError(f"the planner instructions changed, {old!r} is gone")
    return text.replace(old, new)


def system(variant: str) -> str:
    """The system prompt of a variant, for a cloud model with drawing."""
    if variant == "c":
        return prompt.SYSTEM_DRAWS
    base = prompt.CLOUD_RULES + prompt.DRAWING + prompt.SCREENSHOT_MARKS
    if variant == "a":
        return base
    guidance = _replaced(prompt.NAMED_PLACES, TOOL_DO, MARK_DO)
    for words in EXAMPLES:
        guidance = _replaced(guidance, prompt.text_call(words), _mark_call(words))
    return _replaced(base, "or scroll by itself)", "or scroll by an amount)") + guidance


@contextlib.contextmanager
def variant(name: str) -> Iterator[type[Agent]]:
    """Puts the variant's instructions and schema in place for one trial, and gives the agent to use."""
    before = prompt.SYSTEM_DRAWS, loop.schema
    try:
        prompt.SYSTEM_DRAWS = system(name)
        if name != "c":
            loop.schema = partial(prompt.schema, to_text=False)
        yield Agent
    finally:
        prompt.SYSTEM_DRAWS, loop.schema = before

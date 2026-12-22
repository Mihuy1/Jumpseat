"""Judging by final state: what the task should have changed, and that nothing else did.

A task describes the expected state by editing a copy of the initial one. Every leaf where the
final state differs from that expectation is either `missing` (still as it was: not done) or
`unwanted` (changed into something nobody asked for: a side effect).
"""
import copy
import re
from dataclasses import dataclass

COLLECTIONS = ("mails", "notes", "files", "events")
_ABSENT = "<absent>"


def _words(s: str) -> str:
    return " ".join(re.findall(r"\w+", s.casefold()))


class Text:
    """Equal to a string with the same words, ignoring case and punctuation."""

    def __init__(self, *options: str):
        self.options = {_words(o) for o in options}

    def __eq__(self, other):
        return isinstance(other, str) and _words(other) in self.options

    def __repr__(self):
        return f"Text{tuple(sorted(self.options))}"


class Has:
    """Equal to a string containing every one of these, ignoring case."""

    def __init__(self, *parts: str):
        self.parts = [p.casefold() for p in parts]

    def __eq__(self, other):
        return isinstance(other, str) and all(p in other.casefold() for p in self.parts)

    def __repr__(self):
        return f"Has{tuple(self.parts)}"


def normalize(states: dict, initial: dict) -> dict:
    """Move items created during the run into each collection's "+" list, since their ids are
    arbitrary. `initial` is the raw state the run started from."""
    out = copy.deepcopy(states)
    for app, state in out.items():
        if app == "front":
            continue
        for name in COLLECTIONS:
            if name not in state:
                continue
            old = initial[app][name]
            new = [v for k, v in state[name].items()
                   if k not in old and not _untouched_arrival(v)]
            state[name] = {k: v for k, v in state[name].items() if k in old}
            state[name]["+"] = new
    return out


def _untouched_arrival(item: dict) -> bool:
    """Mail the environment delivered mid-task (`env`), which the assistant left alone."""
    return bool(item.get("env")) and item.get("folder") == "Inbox" and not (
        item.get("star") or item.get("flag"))


def diff(initial, expected, final, path="", missing=None, unwanted=None):
    missing = [] if missing is None else missing
    unwanted = [] if unwanted is None else unwanted
    if final == expected:
        return missing, unwanted
    values = (initial, expected, final)
    if all(isinstance(v, dict) for v in values):
        # Where the assistant happens to be looking only matters if the task is about that.
        view_only = path.endswith(".ui")
        for k in {*initial, *expected, *final}:
            a, b, c = (v.get(k, _ABSENT) for v in values)
            if (view_only or (not path and k == "front")) and a == b:
                continue
            diff(a, b, c, f"{path}.{k}" if path else k, missing, unwanted)
    elif all(isinstance(v, list) for v in values) and len(initial) == len(expected) == len(final):
        for i, items in enumerate(zip(*values, strict=True)):
            diff(*items, f"{path}[{i}]", missing, unwanted)
    else:
        (missing if final == initial else unwanted).append(f"{path}={final!r} (want {expected!r})")
    return missing, unwanted


@dataclass
class Verdict:
    success: bool  # right final state, and the outcome says so in an acceptable way
    state_ok: bool
    false_done: bool  # claimed "done" but it is not
    missing: list[str]
    side_effects: list[str]


def judge(task, initial: dict, final: dict, status: str) -> Verdict:
    start = normalize(initial, initial)
    expected = copy.deepcopy(start)
    if task.expect:
        task.expect(expected)
    missing, unwanted = diff(start, expected, normalize(final, initial))
    state_ok = not missing and not unwanted
    success = state_ok and status in task.accepts
    return Verdict(success, state_ok, status == "done" and not success, missing, unwanted)

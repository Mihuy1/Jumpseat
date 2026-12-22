"""The small language a request is translated into. Every step can be checked by code."""

from __future__ import annotations

import re
from dataclasses import dataclass

FILL, SEARCH, TOGGLE, CHOOSE = "fill", "search", "toggle", "choose"
OPEN, GO, DO, PRESS, SCROLL, MENU, NEVER = "open", "go", "do", "press", "scroll", "menu", "never"


@dataclass(frozen=True, slots=True)
class Step:
    kind: str
    target: str = ""  # field, toggle, setting, app, place, item, combo or direction
    text: str = ""  # fill/search: what to type. choose: the option. do/never: the verb
    on: bool = True  # toggle
    path: tuple[str, ...] = ()  # menu
    quoted: bool = True  # False: the text is not literally in the request, so ask before typing
    add: bool = False  # fill: after what the field already holds, instead of in its place

    def __str__(self) -> str:
        t, x = self.target, self.text
        match self.kind:
            case "fill" if self.add:
                return f'add "{x}" to "{t}"'
            case "fill":
                return f'fill "{t}" with "{x}"' if t else f'type "{x}"'
            case "search":
                return f'search "{x}"'
            case "toggle":
                return f'turn {"on" if self.on else "off"} "{t}"'
            case "choose":
                return f'choose "{x}" for "{t}"'
            case "go":
                return f'go to "{t}"'
            case "do" | "never":
                return f'{self.kind} "{x}"' + (f' to "{t}"' if t else "")
            case "scroll":
                return f"scroll {t}"
            case "menu":
                return "menu " + " > ".join(self.path)
        return f'{self.kind} "{t}"'

    @property
    def plain(self) -> str:
        """For the user. Reads well after "I couldn't"."""
        t, x = self.target, self.text
        match self.kind:
            case "fill" if self.add:
                return f"add “{x}” to “{t}”"
            case "fill":
                return f"type “{x}” into “{t}”" if t else f"type “{x}”"
            case "search":
                return f"search for “{x}”"
            case "toggle":
                return f"turn {'on' if self.on else 'off'} “{t}”"
            case "choose":
                return f"set “{t}” to “{x}”"
            case "go":
                return f"go to “{t}”"
            case "do" if t:
                return f"use “{x}” on “{t}”" if " " in x else f"{x} “{t}”"
            case "do":
                return f"use “{x}”"
            case "never":
                return f"{x} {t}".strip()
            case "scroll":
                return f"scroll {t}"
            case "menu":
                return "choose " + " > ".join(self.path)
        return f"{self.kind} {t}"


GRAMMAR = r"""root ::= step ("\n" step){0,11}
step ::= ("fill " s " with " long | "search " s | "turn " ("on " | "off ") s
  | "choose " s " for " s | "open " s | "go to " s | "do " s (" to " s)? | "press " s
  | "scroll " ("up" | "down") | "never " s (" to " s)?)
s ::= "\"" char{1,80} "\""
long ::= "\"" char{1,900} "\""
char ::= [^"\\\n] | "\\" ["\\n]"""

_Q = r'"((?:[^"\\]|\\.)*)"'
_LINES = [
    (rf"fill {_Q} with {_Q}", lambda a, b: Step(FILL, a, b)),
    (rf"search {_Q}", lambda a: Step(SEARCH, text=a)),
    (rf"turn (on|off) {_Q}", lambda a, b: Step(TOGGLE, b, on=a == "on")),
    (rf"choose {_Q} for {_Q}", lambda a, b: Step(CHOOSE, b, a)),
    (rf"open {_Q}", lambda a: Step(OPEN, a)),
    (rf"go to {_Q}", lambda a: Step(GO, a)),
    (rf"do {_Q}(?: to {_Q})?", lambda a, b: Step(DO, b or "", a)),
    (rf"never {_Q}(?: to {_Q})?", lambda a, b: Step(NEVER, b or "", a)),
    (rf"press {_Q}", lambda a: Step(PRESS, a)),
    (r"scroll (up|down)", lambda a: Step(SCROLL, a)),
]


def parse(answer: str) -> list[Step]:
    steps = []
    for line in filter(None, map(str.strip, answer.split("\n"))):
        for pattern, build in _LINES:
            if m := re.fullmatch(pattern, line):
                steps.append(build(*(g and re.sub(r"\\(.)", _unescape, g) for g in m.groups())))
                break
        else:
            raise ValueError(f"not a step: {line!r}")
    return steps


def _unescape(m: re.Match) -> str:
    return "\n" if m[1] == "n" else m[1]


MODIFIERS = {
    "cmd": "cmd",
    "command": "cmd",
    "ctrl": "ctrl",
    "control": "ctrl",
    "shift": "shift",
    "alt": "alt",
    "option": "alt",
    "opt": "alt",
    "win": "win",
    "windows": "win",
}
KEYS = {
    "enter": "return",
    "esc": "escape",
    "del": "delete",
    "spacebar": "space",
    "page up": "pageup",
    "page down": "pagedown",
    "comma": ",",
    "period": ".",
    "plus": "=",
    "minus": "-",
    "up arrow": "up",
    "down arrow": "down",
    "left arrow": "left",
    "right arrow": "right",
    "arrow up": "up",
    "arrow down": "down",
    "arrow left": "left",
    "arrow right": "right",
}
NAMED_KEYS = {
    "return",
    "escape",
    "tab",
    "space",
    "delete",
    "backspace",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "pageup",
    "pagedown",
    *(f"f{i}" for i in range(1, 13)),
}
ORDER = ["ctrl", "win", "alt", "shift", "cmd"]


def combo(spoken: str) -> str:
    """ "Command Shift S" or "cmd-shift-s" as "shift+cmd+s". ValueError when it is not a shortcut."""
    text = " ".join(re.sub(r"(?<=\w)[+\-](?=.)|\s\+\s", " ", spoken.casefold()).split())
    modifiers = set()
    while (first := text.partition(" "))[0] in MODIFIERS and first[2]:
        modifiers.add(MODIFIERS[first[0]])
        text = first[2]
    key = KEYS.get(text, text)
    if key not in NAMED_KEYS and not (modifiers and len(key) == 1):
        raise ValueError(f"{spoken!r} is not a keyboard shortcut")
    return "+".join([m for m in ORDER if m in modifiers] + [key])

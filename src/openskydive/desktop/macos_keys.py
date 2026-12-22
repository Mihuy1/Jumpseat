"""Key names and typing chunks. Pure code; the numbers are macOS virtual key codes."""
from __future__ import annotations

import unicodedata
from typing import NamedTuple

SHIFT, CONTROL, OPTION, COMMAND, FN = 1 << 17, 1 << 18, 1 << 19, 1 << 20, 1 << 23

MODIFIERS = {
    "cmd": COMMAND, "command": COMMAND, "meta": COMMAND, "super": COMMAND, "⌘": COMMAND,
    "ctrl": CONTROL, "control": CONTROL, "⌃": CONTROL,
    "alt": OPTION, "option": OPTION, "opt": OPTION, "⌥": OPTION,
    "shift": SHIFT, "⇧": SHIFT, "fn": FN,
}
NAMED = {
    "return": 36, "enter": 36, "tab": 48, "space": 49, "backspace": 51, "delete": 51,
    "escape": 53, "esc": 53, "forwarddelete": 117, "home": 115, "end": 119,
    "pageup": 116, "pagedown": 121, "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}
WORDS = {"plus": "+", "minus": "-", "comma": ",", "period": ".", "slash": "/"}

# Characters in key-code order from 0; a space marks a code without a character.
_US = "asdfhgzxcv bqweryt123465=97-80]ou[ip lj'k;\\,/nm.  `"
_US_SHIFTED = 'ASDFHGZXCV BQWERYT!@#$^%+(&_*)}OU{IP LJ"K:|<?NM>  ~'
# character -> (key code, needs shift). `macos_input` swaps in the user's own layout.
US_LAYOUT = {c: (i, True) for i, c in enumerate(_US_SHIFTED) if c != " "} | {
    c: (i, False) for i, c in enumerate(_US) if c != " "
}


class Press(NamedTuple):
    code: int
    flags: int


def parse_combo(combo: str, layout: dict[str, tuple[int, bool]] = US_LAYOUT) -> Press:
    """ "cmd+shift+n" -> key code and modifier flags. ValueError when it makes no sense."""
    text = combo.strip()
    if text.endswith("++") or text == "+":
        text = text[:-1] + "plus"
    parts = [p.strip().lower() for p in text.split("+")]
    flags = 0
    for part in parts[:-1]:
        if part not in MODIFIERS:
            raise ValueError(f"unknown modifier {part!r} in {combo!r}")
        flags |= MODIFIERS[part]
    name = parts[-1].replace(" ", "").replace("arrow", "")
    if name in NAMED:
        return Press(NAMED[name], flags)
    name = WORDS.get(name, name)
    if name not in layout:
        raise ValueError(f"unknown key {parts[-1]!r} in {combo!r}")
    code, shifted = layout[name]
    return Press(code, flags | (SHIFT if shifted else 0))


def clusters(text: str) -> list[str]:
    """Characters as people see them, so an emoji is never typed in two halves."""
    out: list[str] = []
    for ch in text:
        joins = out and out[-1] not in "\n\t" and (
            unicodedata.category(ch).startswith("M")
            or ch == "\u200d"
            or out[-1].endswith("\u200d")
            or "\U0001f3fb" <= ch <= "\U0001f3ff"
            or (_flag_half(ch) and len(out[-1]) == 1 and _flag_half(out[-1]))
        )
        if joins:
            out[-1] += ch
        else:
            out.append(ch)
    return out


def _flag_half(ch: str) -> bool:
    return "\U0001f1e6" <= ch <= "\U0001f1ff"


def utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def typing_chunks(text: str, limit: int = 16) -> list[str]:
    """Pieces to send as one key event each. Newlines are pieces of their own because they are
    typed with a real key. Control characters are dropped."""
    out: list[str] = []
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for cluster in clusters(text):
        if cluster == "\n":
            out.append(cluster)
        elif cluster != "\t" and unicodedata.category(cluster[0]) == "Cc":
            continue
        elif out and out[-1] != "\n" and utf16_len(out[-1] + cluster) <= limit:
            out[-1] += cluster
        else:
            out.append(cluster)
    return out


def clean_single_line(text: str) -> str:
    """In a one-line field Return would submit and Tab would leave it."""
    return " ".join(text.replace("\t", " ").splitlines())

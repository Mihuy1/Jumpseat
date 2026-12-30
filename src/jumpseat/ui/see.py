"""What the agent can read in the front window, as text. Useful when a request goes wrong."""
from __future__ import annotations

from ..types import Element, Observation
from .panel_text import clean


def describe(seen: Observation) -> str:
    lines = [f"\n{clean(seen.app, 80)}: {clean(seen.window, 120) or 'no window title'}"]
    if seen.address:
        lines.append(f"  address: {seen.address}")
    if seen.dialog:
        lines.append(f"  dialog: {clean(seen.dialog, 200)}")
    lines += [f"  {line(e)}" for e in seen.elements]
    unnamed = sum(not e.name for e in seen.elements)
    lines.append(f"\n{len(seen.elements)} things, {unnamed} without a name"
                 + (", and there is more that could not be read" if seen.truncated else "") + ".")
    if not seen.elements:
        lines.append("This app shows nothing to read, so only clicking by sight could work.")
    return "\n".join(lines)


def line(e: Element) -> str:
    states = [
        "password, never read" if e.secure else "",
        f'contains "{clean(e.value, 60)}"' if e.value and not e.secure else "",
        {True: "on", False: "off"}.get(e.checked, ""),
        {True: "open", False: "closed"}.get(e.open_state, ""),
        "selected" if e.selected else "",
        "has the cursor" if e.focused else "",
        "" if e.enabled else "not available",
        f"in {clean(e.context, 60)}" if e.context else "",
    ]
    return ", ".join([f"{e.role:<10} {clean(e.name, 90) or '(no name)'}", *filter(None, states)])

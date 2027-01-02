"""What the first Decision needs of the Current window, read before there is a Request."""
from __future__ import annotations

from dataclasses import replace

from ..desktop.areas import main_text
from ..desktop.base import DesktopView
from ..never import Never
from ..types import Address, Column, Element, Observation, Precaptured
from . import scrolling
from .approval import blocked_place
from .tabs import hide


def unfit(obs: Observation, never: Never) -> str:
    """Why the window has to be read anew for the Request, as a fixed code for the trace, or ""."""
    if obs.secure_input or any(e.secure and e.focused for e in obs.elements):
        return "secure"
    if obs.address is Address.UNREADABLE:  # before the rules, which don't let such a page through either
        return "unreadable"
    if blocked_place(obs, never):
        return "blocked"
    return "loading" if obs.loading or obs.browser_loading else ""


def column(desktop: DesktopView, obs: Observation, element: Element | None = None, seconds: float = 0.25) -> Column | None:
    """The column of a page that an element is in, by default the one with the main text."""
    element = element or main_text(obs)
    return desktop.column(element, seconds) if element is not None and element.page else None


def with_rest(desktop: DesktopView, captured: Precaptured, never: Never) -> Precaptured:
    """Also with what only a cloud model is told: the text out of view and the scroll position. A new one, as the Request
    may already use the other."""
    obs = hide(captured.observation, never)  # as the agent looks at it
    main = main_text(obs)
    text = column(desktop, obs, main)
    obs = replace(obs, column=text)
    position = scrolling.where(desktop, obs, main=main)
    return replace(captured, observation=replace(captured.observation, column=text, position=position),
                   has_column=True, has_position=True)

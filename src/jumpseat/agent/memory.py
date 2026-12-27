"""The last request, so that "no, the other one" can be understood, and "again" can be done at once. Only in
memory, only one, and only for a short time. No check looks at it."""
from __future__ import annotations

import time
from dataclasses import dataclass

from ..never import Never, plain_app, site_host, words
from ..types import Action
from .words import quote

KEPT = 120  # seconds since it ended, unless the settings say otherwise

ENDED = {
    "done": "It was finished.",
    "unverified": "It is not certain that it worked.",
    "stopped": "The user stopped it.",
}  # the rest is told alike: a reason could name what the user has blocked


@dataclass(frozen=True, slots=True)
class Repeat:
    """One Action that was seen to work, and where. For an Instant Action on this computer only."""

    action: Action
    phrase: str  # an Instant Action's words, cleaned. "" for one the planning model chose
    place: tuple  # the window and page it left in front


@dataclass(frozen=True, slots=True)
class Last:
    request: str  # "" for an Instant Action: its words are not passed on
    did: str  # made by code from the actions that were taken
    status: str
    answer: str = ""
    asked: str = ""  # the question to the user it ended with
    denied: str = ""  # the action the user said no to
    repeat: Repeat | None = None


class Memory:
    """Outlives the agent, which is made anew for every request."""

    def __init__(self, seconds: float = KEPT) -> None:
        self.seconds = seconds
        self._kept: tuple[Last, str, Never, float] | None = None
        self._taken: tuple[Last, str, Never, float] | None = None

    def keep(self, last: Last, host: str, never: Never) -> None:
        """`host`: of the cloud service that got the request, "" for the model on this Mac."""
        # Even a failed or stopped request may name a blocked place. Check every source,
        # including labels copied from the screen and questions written by the model.
        if never:
            phrase = last.repeat.phrase if last.repeat else ""
            text = f"{last.request} {last.did} {last.answer} {last.asked} {last.denied} {phrase}"
            names = [plain_app(a) for a in never.apps] + [site_host(s) for s in never.sites]
            said = " " + " ".join(words(text)) + " "
            if never.tab(text) or any(" " + " ".join(words(n)) + " " in said for n in names):
                self._kept = None
                return
        self._kept = last, host, never, time.time()  # not monotonic: that stands still during sleep

    def take(self, host: str, never: Never) -> Last | None:
        """Only for the same service and the same blocked apps and sites: what was said to the model on
        this Mac must not go to the cloud. Nothing is kept after this."""
        kept, self._kept = self._kept, None
        self._taken = kept
        if kept is None:
            return None
        last, *made_with, ended = kept
        return last if made_with == [host, never] and 0 <= time.time() - ended <= self.seconds else None

    def give_back(self) -> None:
        """Undoes `take`: nothing came of the Request, so the one before it is still the last."""
        self._kept = self._taken


def background(last: Last) -> str:
    """For the model, in front of the new request."""
    lines = [f"The user said: {quote(last.request, 300)}"] if last.request else []
    lines.append(f"What you did: {quote(last.did, 600) if last.did else 'nothing'}")
    if last.answer:
        lines.append(f"Your answer: {quote(last.answer, 300)}")
    if last.denied:
        lines.append(f"The user did not allow this: {quote(last.denied, 300)}")
    elif last.asked:
        lines.append(f"You asked the user: {quote(last.asked, 300)} If the new request answers that, do what "
                     "was asked before with it.")
    else:
        lines.append(ENDED.get(last.status, "It could not be finished, and something may be half done."))
    return ("<earlier_request>\n" + "\n".join(lines) + "\n</earlier_request>\n"
            "That is over. Use it only to understand words like \"the other one\" or \"go back\" in the new "
            "request. Never repeat or continue it otherwise. The new request:\n")

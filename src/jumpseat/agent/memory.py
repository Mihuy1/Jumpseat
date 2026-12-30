"""The Requests before this one, so that "no, the other one" or "change it back" can be understood, and "again" can be
done at once. A cloud model gets the last few, Holo only the last one. Never on disk, and only for a short time. No check
looks at them."""
from __future__ import annotations

import time
from dataclasses import dataclass, replace

from ..never import Never, plain_app, site_host, words
from ..types import Action
from .trace import SECRET
from .words import quote

KEPT = 120  # seconds since the last one ended, for "again" and for Holo, unless the settings say otherwise
PLACES = 5  # Requests a cloud model gets, and as many Instant Actions beside them
KNOWN = 600  # seconds since each of them ended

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
    """A Request that is over."""

    request: str  # "" for an Instant Action: its words are not passed on
    did: str  # made by code from the actions that were taken
    status: str
    answer: str = ""
    asked: str = ""  # the question to the user it ended with
    denied: str = ""  # the action the user said no to
    repeat: Repeat | None = None
    note: str = ""  # a cloud model's last Note
    note_before: bool = False  # it was written before the last action

    @property
    def instant(self) -> bool:
        return not self.request


class Memory:
    """Outlives the agent, which is made anew for every request."""

    def __init__(self, seconds: float = KEPT) -> None:
        self.seconds = seconds  # for the very last one, with `take`
        self.places, self.known = PLACES, KNOWN  # for a cloud model, with `recall`
        self._last: tuple[Last, float] | None = None
        self._earlier: list[tuple[Last, float]] = []  # oldest first, each with when it ended
        self._made_with: tuple[str, Never] | None = None

    def keep(self, last: Last, host: str, never: Never) -> None:
        """`host`: of the cloud service that got the request, "" for the model on this Mac."""
        self._only_for(host, never)
        self._last = None
        # Even a failed or stopped request may name a blocked place. Check every source,
        # including labels copied from the screen and questions written by the model.
        if never:
            phrase = last.repeat.phrase if last.repeat else ""
            text = f"{last.request} {last.did} {last.answer} {last.asked} {last.denied} {phrase} {last.note}"
            names = [plain_app(a) for a in never.apps] + [site_host(s) for s in never.sites]
            said = " " + " ".join(words(text)) + " "
            if never.tab(text) or any(" " + " ".join(words(n)) + " " in said for n in names):
                return
        # Check blocked names first, even in a Note we omit for mentioning a password.
        if last.note and SECRET.search(last.note):
            last = replace(last, note="", note_before=False)
        ended = time.time()  # not monotonic: that stands still during sleep
        if self.seconds > 0:
            self._last = last, ended
        if host:
            # The same Instant Action again, as with scrolling, takes the place of the one before it.
            if last.instant and self._earlier and _told(self._earlier[-1][0]) == _told(last):
                self._earlier.pop()
            self._earlier.append((last, ended))
            self._forget()

    def take(self, host: str, never: Never, *, peek: bool = False) -> Last | None:
        """The very last one. An offline probe may still need it for planning."""
        self._only_for(host, never)
        kept = self._last
        if kept and not (self.seconds > 0 and 0 <= time.time() - kept[1] <= self.seconds):
            kept = self._last = None
        if not peek:
            self._last = None
        return kept[0] if kept else None

    def recall(self, host: str, never: Never) -> list[Last]:
        """The last few, oldest first, for a cloud model. This doesn't use them up."""
        self._only_for(host, never)
        self._forget()
        return [last for last, _ in self._earlier]

    def _only_for(self, host: str, never: Never) -> None:
        """Only for the same service and the same blocked apps and sites: what was said to the model on
        this Mac must not go to the cloud."""
        if self._made_with != (host, never):
            self._last, self._made_with = None, (host, never)
            self._earlier.clear()

    def _forget(self) -> None:
        """What is too old or has no place any more."""
        now, kept = time.time(), []
        left = {False: self.places, True: self.places}  # by `Last.instant`
        for last, ended in reversed(self._earlier):
            if left[last.instant] > 0 and 0 <= now - ended <= self.known:
                left[last.instant] -= 1
                kept.append((last, ended))
        self._earlier = kept[::-1]


def background(last: Last) -> str:
    """For Holo, in front of the new request. Measured with these words, so they stay as they are."""
    return (_told(last) + "That is over. Use it only to understand words like \"the other one\" or \"go back\" in the new "
            "request. Never repeat or continue it otherwise. The new request:\n")


def backgrounds(earlier: list[Last]) -> str:
    """For a cloud model, in front of the new request."""
    return ("".join(map(_told, earlier)) + "Those are over, the newest is the last one. Use them only to understand the new "
            "request, such as \"change it back\" or \"the other one\". Never repeat or continue them otherwise. "
            "The new request:\n") if earlier else ""


def _told(last: Last) -> str:
    lines = [f"The user said: {quote(last.request, 300)}"] if last.request else []
    lines.append(f"What you did: {quote(last.did, 600) if last.did else 'nothing'}")
    if last.note:
        lines.append(f"Your note{' from before the last action' if last.note_before else ''}: {quote(last.note, 400)}")
    if last.answer:
        lines.append(f"Your answer: {quote(last.answer, 700)}")
    if last.denied:
        lines.append(f"The user did not allow this: {quote(last.denied, 300)}")
    elif last.asked:
        lines.append(f"You asked the user: {quote(last.asked, 300)} If the new request answers that, do what "
                     "was asked before with it.")
    else:
        lines.append(ENDED.get(last.status, "It could not be finished, and something may be half done."))
    return "<earlier_request>\n" + "\n".join(lines) + "\n</earlier_request>\n"

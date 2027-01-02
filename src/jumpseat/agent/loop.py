"""Look, let the model pick one action, check it, do it, look again."""
from __future__ import annotations

import inspect
import math
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import nullcontext, suppress
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import NamedTuple

from .. import listing, spans
from ..desktop.areas import main_text
from ..desktop.base import PAGE_PATIENCE, Desktop, DesktopView, observe_page
from ..model.client import (
    CUT_OFF_RETRY_TOKENS,
    CutOff,
    Garbled,
    Model,
    ModelError,
    encode_png,
    observe_streams,
)
from ..never import Never
from ..types import (
    MANY_TEXTS,
    PICTURE,
    Action,
    Address,
    AppRef,
    Capture,
    Column,
    DesktopError,
    Discarded,
    Element,
    Event,
    InvalidKeyCombo,
    Kind,
    Observation,
    Outcome,
    Paused,
    Precaptured,
    Rect,
    Stopped,
    Uncertain,
    number,
)
from ..ui.panel_text import clean
from . import addresses, ahead, approval, drawing, instant, scrolling, several, special
from .actions import click_all, controls, marking, search_web
from .addresses import app_name, host, open_tab, open_target, plain, website
from .gate import Gate, Judged, Refused, read_only
from .memory import Last, Memory, Repeat, background, backgrounds
from .pages import Page, keep
from .prompt import LONGEST_ANSWER, last_note, messages, not_complete, observation, parse, schema
from .tabs import hide
from .trace import SECRET, Trace, runs_dir
from .words import (
    NOT_ITEM_NAMES,
    NOT_NAMES,
    Phrase,
    Surroundings,
    name_of,
    named_around,
    phrase,
    quote,
    surround_of,
)

CLOSING = {"cmd+w", "cmd+q", "cmd+shift+w", "cmd+alt+w", "ctrl+w", "alt+f4"}
SAME_SPOT = 12  # points a target may drift while a question is open
FRESH_LOOK = 0.3  # seconds a just-verified observation can be reused when no confirmation was asked
RECHECK_DRIFT = 36  # points a uniquely matched button may drift on one bounded recheck
STABLE_SPOT = 2  # points a rechecked button may shift between fresh and settled reads
STUCK = 5  # tries in a row that changed nothing visible, then the request ends
PATIENCE = 3.0  # seconds for a first answer; normal ones take up to 2.5, lost in thought it is 4 to 8
LONGEST_KEYS = 30  # characters typed without a field
QUITTING = 5.0  # seconds an app gets to close
SEARCH = 1.5  # seconds to look through the rest of a long page for words to be shown
CALM = 0.6  # seconds without a change after keys without a field: games turn tiles over one by one
BUSY = 2.0  # seconds a clicked button that turned itself off gets; a pop-up came 1.0 to 1.2 after the click
LOADING = 5.0  # seconds a new page gets to load; of 22 real ones the slowest took 3.3
PART = 1.5  # seconds without a change after which a page that is still loading will do; real ones paused for up to 1.2
FILLING = 1.0  # the same for one that says it is loaded and shows hardly anything; X was empty for 0.9. Also the longest wait for
# the main content of a new page while it is empty or still the old one; YouTube's results came 0.4 to 0.6 after the address
THIN = 15  # things in view on a page; with fewer it may be only its header. Google's had 10
BESIDE = ("top bar", "sidebar", "footer")


class HalfTyped(Exception):
    """Text was added in part. Nobody can tell how much, so the request ends."""


class Did(NamedTuple):
    """One thing that was done."""

    kind: str
    text: str
    clear: bool = True  # False: interrupted, or it did not work out as asked
    model: str = ""  # for a cloud model when it carries more than the user sees: an old value, or which tab was closed


class Unproven(NamedTuple):
    """The last Action, when it could not be seen to work. The proof may still come."""

    actions: int  # done by then, this one included
    did: Did  # how it is told once it is proven
    proven: Callable[[Observation], bool]


class Handed(NamedTuple):
    """What a Request was given of the window as it was read before, for its first look."""

    captured: Precaptured | None
    waited: float  # seconds the Request waited for that reading to end
    miss: str  # a fixed code for why it can't be used; "" when that is still to be checked
    rest: Callable[[], Precaptured] | None  # waits for what is still being read


class First(NamedTuple):
    """The first look, when it is what was read before the Request."""

    obs: Observation
    captured: Precaptured
    age: int  # milliseconds
    waited: float  # seconds
    rest: Callable[[], Precaptured] | None


class NoReturn(Uncertain):
    """Return was not sent after typing. `verified`: False if replacement wasn't confirmed."""

    def __init__(self, message: str, *, verified: bool = True) -> None:
        super().__init__(message)
        self.verified = verified


class NotTyped(Uncertain):
    """The field was clicked, but nothing was typed into it."""


class Halt(Exception):
    """How a request ends when a multi-step action cannot continue, and why."""

    def __init__(self, status: str, why: str) -> None:
        super().__init__(why)
        self.status, self.why = status, why


class Unseen(Halt):
    """A click was sent, but its result could not be confirmed. The model may look and go on, unless this was the last action."""

    def __init__(self, why: str) -> None:
        super().__init__("unverified", why)


class Agent:
    def __init__(self, desktop: Desktop, model: Model | None, *, on_event: Callable[[Event], None],
                 confirm: Callable[[str], bool], dry_run: bool = False, mode: str = approval.SOME,
                 max_actions: int = 40, max_seconds: float = 300,
                 runs: Path | None = None, never: Never = approval.NO_LIST,
                 memory: Memory | None = None, draws: bool = False, host: str | None = None) -> None:
        """`model`: None when there is no planning model, and then only Instant Actions are done."""
        self.desktop, self.model, self.host = read_only(desktop), model, host  # `host`: of the service, when there is no model
        self.on_event, self.confirm, self.dry_run = on_event, confirm, dry_run
        self.mode = mode  # may be changed while a request runs
        self.max_actions, self.max_seconds = max_actions, max_seconds
        self.runs = runs or runs_dir()
        self.never = never  # apps and sites the user blocked
        self.memory = memory  # of the Requests before this one
        self.draws = draws  # somebody puts `Outcome.drawing` on the screen
        # Seconds the user should still see the Assistant pointer before the input. The UI sets it; without one there is none.
        self.pointer_left: Callable[[], float] = lambda: 0.0
        self._gate = Gate(desktop, dry_run=dry_run, blocked=self._blocked_input, question=self._question)
        self._trace = Trace(None)
        self._sent: float | None = None  # when carrying out the last action began, until its wait was written down
        self._last_observed: tuple[Observation, float] | None = None
        self._handed: Handed | None = None  # until the first look
        self._first: First | None = None  # from then until the first Decision or Instant Action
        observe = getattr(desktop, "observe", None)
        try:
            self._observe_takes_loading = observe is not None and "loading" in inspect.signature(observe).parameters
        except (TypeError, ValueError):
            self._observe_takes_loading = False
        self._reset_instant()

    def _reset_instant(self) -> None:
        self._instant = False  # an Instant Action is being carried out
        self._found: instant.Found | None = None
        self._acted: list[Action] = []  # what was sent, to tell whether it may be done once more
        self._after: Observation | None = None  # the screen the last of them left

    def run(self, request: str, *, instant_actions: bool = True, precaptured: Precaptured | None = None,
            precapture_wait: float = 0.0, precapture_miss: str = "",
            precapture_rest: Callable[[], Precaptured] | None = None) -> Outcome:
        """Blocks until the request has ended. Stops through `desktop.stop`. `precaptured`: the window as it was read before
        the Request, used for the first look if it still holds. `precapture_wait`: seconds the Request waited for it.
        `precapture_miss`: why it can't be used, if that is known already. `precapture_rest`: waits for what is still being
        read for a cloud model, and gives all of it. Raises Stopped, Paused or Discarded."""
        self._request = request
        self._handed = Handed(precaptured, precapture_wait, precapture_miss or ("" if precaptured else "none"),
                              precapture_rest)
        self._first = None
        self._turns: list[tuple[str, str]] = []  # the model's answers and what came of them
        self._answer = ""  # latest Decision's JSON (with request_complete set to false)
        self._did: list[Did] = []  # what was done, for the user
        self._idle = 0  # tries in a row that changed nothing visible
        self._tried: list[tuple[tuple, tuple]] = []  # each action and the screen it was done on
        self._restless: list[tuple[tuple, list]] = []  # per page and time looked: what changed by itself, as role and place
        self._awaiting_spotlight = False
        self._unverified_doubles: set[tuple] = set()  # a double-click may already have taken effect
        self._unverified_edits: list[tuple[tuple, Element]] = []  # unconfirmed replacements
        self._letters: set[tuple] = set()  # where the user allowed letters without a field
        self._hint = ""  # for the next note
        self._sure = True  # the last action visibly did something
        self._late: Unproven | None = None
        self._doubt = ""  # why it may not be what was asked for; nothing later takes it back
        self._last: tuple[Action, tuple] | None = None  # changed nothing on this screen
        self._refused: tuple[Action, tuple] | None = None  # could not be done on this screen
        self._screen: Observation | None = None  # still fresh, from after the last action
        self._closing: str | None = None  # after closing a tab or window: the dialog that was there before
        self._silent = ""  # a window whose page stayed unreadable: waited for once
        self._why_not = CHANGED  # what the model is told when `_still` finds that nothing may be sent
        self._asked = self._denied = ""  # the question or the action it ended with
        self._marked = ""  # what was drawn, for the next request
        self._unfold = False  # the model was told that what it marked is folded away
        # A failed search stays unresolved until a place is reached or marked.
        self._missed: str | None = None
        self._highlights: list[tuple[drawing.Found, tuple, tuple[str, ...] | None]] = []  # to be marked at the end, and the page it is on
        self._pending_image = ""  # encoded PNG data URL for the single next decision turn
        self._pending_place: tuple | None = None  # Current window/page identity for `_pending_image`
        self._pictured = False  # the last decision was made with a screenshot
        self._reading: tuple | None = None  # the page whose text the next decision gets more of
        self._pages: list[Page] = []  # what was read of pages, for all later decisions
        self._read: Page | None = None  # the one this decision gets, kept once something came of it
        self._unread = False  # the last Screen list left text of the page out, and `read_page` was offered
        self._last_observed = None
        self._reset_instant()
        host = getattr(self.model, "host", "") if self.model is not None or self.host is None else self.host
        self._cloud = bool(host)  # also for an Instant Action without the model, which a cloud model is told of later
        self._before = self.memory.take(host, self.never, peek=self.model is None) if self.memory else None
        if host:  # a cloud model is told of several, Holo of the last one
            self._background = backgrounds(self.memory.recall(host, self.never) if self.memory else [])
        else:
            self._background = background(self._before) if self._before else ""
        self._start = time.monotonic()
        self._deadline = self._start + self.max_seconds
        self._trace = Trace(self.runs)
        if SECRET.search(request):
            self._trace.conceal()
        self._trace.write("request", request=request, mode=self.mode, remembers=bool(self._background))
        try:
            outcome = self._try_instantly() if instant_actions else None
            if outcome is None and self.model is None:
                outcome = Outcome("needs_planner", "")
            elif outcome is None:
                connections = getattr(self.model, "connection_scope", nullcontext)
                with connections(), observe_streams(self._stream_event):
                    outcome = self._loop()
        except Stopped as stopped:
            outcome = Outcome("stopped", str(stopped))
        except ModelError as error:
            outcome = self._told("failed", str(error), "Then I had to stop. ")
        except (DesktopError, Uncertain, HalfTyped) as error:
            why = str(error)
            outcome = self._told("failed", why[:1].upper() + why[1:], "Then I had to stop. ")
        self._take_first()
        outcome.steps, outcome.seconds = len(self._did), time.monotonic() - self._start
        outcome.instant = self._instant
        self._trace.write("outcome", status=outcome.status, message=outcome.message, reason=outcome.reason,
                          answer=outcome.answer, instant=outcome.instant)
        self._trace.close()
        self._tried.clear()
        self._pages, self._read = [], None
        self._remember(outcome, host)
        return outcome

    def _remember(self, outcome: Outcome, host: str) -> None:
        """Not the message: it may name what the user has blocked. Nothing of a refused request, as its
        words may name it too, and nothing when a password may be in it. Not the words of an Instant Action
        either: what it did is enough for the planning model."""
        if not self.memory:
            return
        if outcome.status == "needs_planner":
            return
        if self.model is None:
            self.memory.take(host, self.never)  # consume the offline probe's previous Request
        if outcome.status != "refused" and not self._trace.concealed:
            did = " ".join(filter(None, [self._told_did(4, for_model=self._cloud), self._marked]))
            request = "" if outcome.instant else self._request
            note, before = last_note(self._answer) if host else ("", False)
            last = Last(request, did, outcome.status, outcome.answer, self._asked, self._denied,
                        self._to_repeat() if outcome.status == "done" else None, note, before)
            self.memory.keep(last, host, self.never)

    def _to_repeat(self) -> Repeat | None:
        """An Instant Action, or a scroll of the main part that was all the planning model did."""
        if len(self._did) != 1 or not self._did[0].clear or len(self._acted) > 1 or self._after is None:
            return None
        if self._instant:
            action, phrase = self._found
        elif self._acted and self._acted[0].kind == Kind.SCROLL and self._acted[0].id is None:
            action, phrase = self._acted[0], ""
        else:
            return None
        place = instant.place(self._after)
        return Repeat(action, phrase, place) if place else None

    # --- Instant Actions --------------------------------------------------------------------------

    def _try_instantly(self) -> Outcome | None:
        """The whole Request as one Instant Action. None: nothing was sent, so the planning model decides."""
        while True:
            try:
                return self._instantly()
            except Paused:
                if self._did:  # sent once is enough
                    self._sure = False
                    return self._ended("unverified", "You interrupted it, so please check what is there.")
                self._instant = False
                self._wait_for_user()

    def _instantly(self) -> Outcome | None:
        self.desktop.stop.check()
        obs = self._look()
        began = time.monotonic()
        last = self._before.repeat if self._before else None
        self._found = found = instant.find(self._request, obs, self.desktop, last)
        if found is None:
            self._screen = obs  # still fresh for the planning model
            return None
        self._instant = True
        self._take_first()
        self._trace.write("instant", tool=found.action.kind, recognition_seconds=round(time.monotonic() - began, 4))
        self._event("instant")
        self._answer, self._shown, self._texts, self._listed, self._special_ids = "", frozenset(), frozenset(), frozenset(), {}
        try:
            outcome = self._perform(found.action, obs)
        except DesktopError as error:
            self._trace.write("result", text=str(error))
            outcome = None
        if outcome is None and self._did:  # sent, but not seen to work: no second try by the planning model
            after = self._after
            if self._closing is not None and after and after.dialog and after.dialog != self._closing:
                return self._ended("unverified", _asks(after.dialog))
            unclear = not self._did[-1].clear or not self._sure
            return self._ended("unverified", "" if unclear else "I could not confirm that it worked.")
        if outcome is None:  # the window changed or it can't be done this way: the planning model looks
            self._instant, self._found = False, None
            self._turns.clear()
            self._tried.clear()
            self._last = self._refused = self._screen = self._sent = self._closing = None
        return outcome

    def _loop(self) -> Outcome:
        if self._background:
            self._trace.write("earlier", text=self._background)
        return marking.highlighted(self, self._turns_to_the_end())

    def _turns_to_the_end(self) -> Outcome:
        tries = 0
        while tries < self.max_actions + 10:  # some may fail before anything is sent
            try:
                if outcome := self._turn():
                    return outcome
                tries, self._idle = tries + 1, self._idle + 1  # `_act` puts it back when something changed
                if self._idle >= STUCK:
                    return self._ended("unverified", "I stopped here because nothing changed any more.")
            except Paused:
                self._wait_for_user()
        return self._ended("unverified", "I stopped here because it took too many tries.")

    def _wait_for_user(self) -> None:
        self._screen = self._late = None  # what changes now may be the user's doing
        if self._handed is not None and self._handed.captured is not None:
            self._handed = self._handed._replace(miss="paused")
        self._drop_screenshot()
        self._trace.write("paused")
        self._event("paused")
        since = time.monotonic()
        self.desktop.stop.wait_for_quiet()
        self._deadline += time.monotonic() - since

    def _drop_screenshot(self) -> None:
        """What was captured may no longer be what is on screen, so another one may be taken. When no decision came of
        it, the model is told so: else it would take the image for something it has seen."""
        self._pending_image, self._pending_place = "", None
        if self._last is not None and self._last[0].kind == Kind.SCREENSHOT:
            self._last = None
        self._take_back(Kind.SCREENSHOT, ATTACHED, NOT_ATTACHED)

    def _take_back(self, kind: Kind, said: str, instead: str) -> None:
        """What the last step promised for the next screen won't come."""
        if self._turns and self._turns[-1][1].startswith(said):
            self._turns[-1] = self._turns[-1][0], instead
            self._trace.write("result", text=instead)
            taken = max(i for i, (step, _) in enumerate(self._tried) if step[0] == kind)
            del self._tried[taken]

    def _event(self, kind: str, text: str = "", **data: object) -> None:
        if self._instant and kind == "highlight":
            data["instant"] = True
        self.on_event(Event(kind, text, data))

    def _await_pointer(self) -> None:
        """Right before an input: what is left of the time the pointer is shown, after the checks made meanwhile. Up to
        here a Stop or Pause means that nothing was sent."""
        if (left := self.pointer_left()) > 0:
            self.desktop.stop.wait(left)
        self.desktop.stop.check()

    def _stream_event(self, kind: str, **data: object) -> None:
        if kind == "status":
            self._event("status", str(data["text"]))
        else:
            self._trace.write(kind, **data)

    def _look(self) -> Observation:
        """The window before a decision. The first time in a Request that is what was read while the user spoke or typed
        it, if it still holds. Nothing is sent on that alone: every Action looks at its target again."""
        if self._handed is None:
            return self._observe()
        captured, waited, _, rest = self._handed
        age = round((time.monotonic() - captured.captured_at) * 1000) if captured else None
        miss = self._miss(self._handed)
        if captured is None or age is None or miss:
            obs = self._observe()
            # After the look, as one that conceals the trace empties it.
            self._trace_ahead(captured, age, waited, miss)
        else:
            # Not noted in `_last_observed`, which is for what was seen a moment ago. What only a cloud model is told is
            # added by `_decide`.
            obs = replace(hide(captured.observation, self.never), column=None, position=None)
            self._first = First(obs, captured, age, waited, rest)
        self._handed = None
        return obs

    def _take_first(self, obs: Observation | None = None) -> Precaptured | None:
        """What was read before the Request, if `obs` is still that look, and then also what is still being read of it.
        Given once, and it writes the line in the trace, which says how much there was. Raises Discarded."""
        first, self._first = self._first, None
        if first is None:
            return None
        captured, waited, since, miss = first.captured, first.waited, time.monotonic(), ""
        try:
            if first.obs is not obs:
                return None
            if first.rest is not None:
                captured = first.rest()
            return captured
        except Discarded as discarded:
            miss = discarded.why
            raise
        except Paused:
            miss = "paused"
            raise
        except Stopped:
            miss = "stopped"
            raise
        finally:
            self._trace_ahead(captured, first.age, waited + time.monotonic() - since, miss)

    def _trace_ahead(self, captured: Precaptured | None, age: int | None, waited: float, miss: str) -> None:
        stage = None if captured is None else "full" if captured.has_column and captured.has_position else "obs"
        self._trace.write("precapture", hit=not miss, stage=stage, age_ms=age, wait_ms=round(waited * 1000),
                          miss_reason=miss or None)

    def _miss(self, handed: Handed) -> str:
        """Why what was read before the Request can't be used, as a fixed code for the trace. "": it can."""
        captured = handed.captured
        unfit = ahead.unfit(captured.observation, self.never) if captured else handed.miss
        if unfit == "secure":  # also when it can't be used for another reason: the Request may be about the password
            self._trace.conceal()
        if captured is None or handed.miss:
            return handed.miss
        if captured.expired(time.monotonic()):
            return "expired"
        if unfit:
            return unfit
        obs = captured.observation
        front_window = getattr(self.desktop, "front_window", None)
        now = front_window() if front_window else None
        if now is None:
            return "unverified"
        return "" if now == (obs.window_key, obs.window) else "window_changed"

    def _observe(self, patient: bool = True, *, loading: bool = True) -> Observation:
        """The only way to the screen as it is now: without the tabs of blocked sites. A page that can't be read yet
        gets a moment: asking the model about a browser without its page costs more."""
        obs = self.desktop.observe(loading=loading) if not loading and self._observe_takes_loading else self.desktop.observe()
        if (patient and obs.address is Address.UNREADABLE
                and (self.never.sites or obs.window_key != self._silent)):
            obs = observe_page(self.desktop, obs)
            if obs.address is Address.UNREADABLE:
                self._silent = obs.window_key
        if obs.secure_input or (obs.focused and obs.focused.secure):
            self._trace.conceal()
        result = hide(obs, self.never)
        self._last_observed = (result, time.monotonic())
        return result

    def _blocked_place(self, obs: Observation) -> str:
        return approval.blocked_place(obs, self.never)

    # --- one action -------------------------------------------------------------------------------

    def _turn(self) -> Outcome | None:
        """None: go on."""
        self.desktop.stop.check()
        obs = self._screen or self._look()
        self._screen = None
        cloud = bool(getattr(self.model, "host", ""))
        try:
            before = self._take_first(obs if cloud else None)
        except Discarded:  # the window may have changed since, and a click soon after the start makes no pause
            obs, before = self._observe(), None
        self._catch_up(obs)
        if time.monotonic() > self._deadline:
            return self._ended("unverified", "I stopped here because it took too long.")
        why = self._blocked_place(obs)
        if self._awaiting_spotlight:
            if not _spotlight_ready(obs):
                return self._ended("unverified", "I could not verify the Spotlight search field.")
            self._awaiting_spotlight = False
        # Whether to leave and lose what is there is the user's to answer, whatever its words are.
        if self._closing is not None and not why and obs.dialog and obs.dialog != self._closing:
            return self._ended("unverified", _asks(obs.dialog))
        self._event("status", f"Looking at {obs.app}" if obs.app else "Looking")
        action = self._decide(obs, why, before)
        self.desktop.stop.check()
        if action.kind == Kind.ASK:
            text = self._asked = action.text or "I’m not sure what you mean."
            return Outcome("needs_user", f"{why} {text}" if why else text)
        if action.kind == Kind.DONE:
            if self._late:
                with suppress(DesktopError):
                    self._catch_up(self._observe(patient=False))
            answer = action.text
            if why:
                return (self._ended("unverified", why, answer) if self._did
                        else Outcome("done" if answer else "refused", why, answer=answer))
            if action.marks and self.draws and not self.dry_run:
                return marking.drawn(self, action, obs, answer)
            # A terminal call cannot supply evidence for an Action.
            sure = self._sure and (not cloud or self._did[-1].clear) if self._did else bool(answer)
            return self._ended("done" if sure else "unverified", answer=answer)
        if len(self._did) >= self.max_actions:
            return self._ended("unverified", f"I stopped after {self.max_actions} actions.")
        if self._last == (action, _signature(obs)):
            double = action.kind == Kind.DOUBLE_CLICK and bool(self._unverified_doubles)
            repeated = DOUBLE_CLICKED if double else REPEATED
            if cloud and not double:
                repeated = REPEATED_CLOUD
            if self._turns[-1][1] == repeated:
                return self._ended("unverified", self._missed or ("" if double else "Nothing changed after that."))
            self._note(repeated)
            self._screen = obs
            return None
        step = _step(action, _target(action, obs))
        before = sum(a == step and self._same_screen(seen, _things(obs)) for a, seen in self._tried)
        if before > 1:
            return self._ended("unverified", "I stopped because I was going in circles.")
        self._hint = AGAIN if before else ""
        try:
            return self._perform(action, obs)
        except DesktopError as error:
            why = str(error)
            self._late = None  # proof of the one before must not count for this one
            if cloud:
                self._sure = False
            if isinstance(error, InvalidKeyCombo):
                # A backend doesn't know which model asks, so format typing guidance here.
                advice = "For a word, use type_in_field or type_without_field" if cloud else "For a word, use type"
                why = f"{why.rstrip('. ')}. {advice}" if why.strip() else advice
            self._note(f"Tried to {phrase(action, obs, _target(action, obs)).ask}. "
                       f"Not possible, nothing was done: {why}")
            tried = action, _signature(obs)
            if self._refused == tried:  # once more may help, a third time doesn't
                self._last = tried
            self._refused = tried
            return None

    def _catch_up(self, obs: Observation) -> None:
        """Tells an unproven Action as done once its proof is there."""
        if (late := self._late) is None:
            return
        self.desktop.stop.check()
        if len(self._did) != late.actions:
            self._late = None
        elif late.proven(obs):
            self._did[-1], self._sure, self._late = late.did, True, None

    def _column(self, obs: Observation, element: Element | None = None, seconds: float = 0.25) -> Column | None:
        """The column of a page that an element is in, by default the one with the main text."""
        try:
            return ahead.column(self.desktop, obs, element, seconds)
        except DesktopError:
            return None

    def _may_scroll(self, now: Observation) -> bool:
        """What goes for every other action."""
        self.desktop.stop.check()
        return not (len(self._did) >= self.max_actions or time.monotonic() > self._deadline
                    or approval.blocked(Action(Kind.SCROLL), now, never=self.never))

    def _decide(self, obs: Observation, why: str, before: Precaptured | None) -> Action:
        """`why`: nothing in this window may be touched, so the model doesn't see it either. `before`: what was read of it
        before the Request."""
        cloud = bool(getattr(self.model, "host", ""))
        more = listing.MORE if cloud else 0  # long texts in full, for a cloud model
        reading = self._reading  # until something came of the decision: after a pause it is made again
        if reading and (why or reading != _screenshot_place(obs)):
            reading = self._reading = None
            self._take_back(Kind.READ, READING, NOT_READ)
        if reading:  # read anew, so it is what the page says now
            more = listing.READ
        main = main_text(obs) if more and not why else None
        if more and not why:
            obs.column = (before.observation.column if before and before.has_column
                          else self._column(obs, main, SEARCH if reading else 0.25))
        limit = listing.LIMIT if cloud else listing.LOCAL_LIMIT
        shown = listing.Listing("", frozenset()) if why else listing.describe(obs, limit, more)
        self._shown, self._texts, self._listed = shown.ids, shown.texts, shown.kept
        self._unread = shown.unread and not reading
        self._read = (Page(len(self._turns), reading, obs.window, obs.url, listing.page_text(obs)) if reading else None)
        pages = keep(self._pages, self._read) if self._read else self._pages  # as they will be after this decision
        self._special_ids = special.offered(obs, shown.ids) if cloud and not why else {}
        targets = special.targets(obs, shown.ids | shown.texts) if cloud and not why else None
        tab_closers = special.tab_closers(obs, shown.ids, targets[Kind.CLOSE_TABS]) if targets else frozenset()
        private = bool(self.never.place(obs))
        if more and not why:  # only a cloud model has the tools for it
            obs.position = (before.observation.position if before and before.has_position
                            else scrolling.where(self.desktop, obs, main=main))
        seen = observation(obs, shown.text, why, private, scrolling.line(obs.position, scrolling.in_dialog(obs)),
                           cloud)
        began = time.monotonic()
        sliders = frozenset(e.id for e in obs.elements if e.role == "slider" and e.id in shown.ids)
        if self._pending_image and (self._pending_place != _screenshot_place(obs)
                                    or approval.blocked(Action(Kind.SCREENSHOT), obs, never=self.never)):
            self._drop_screenshot()
        image_url, self._pending_image, self._pending_place = self._pending_image, "", None
        self._pictured = bool(image_url)
        cut, can_finish = False, bool(self._did)
        for again in (False, True):  # one bad answer must not end a long request; nothing is done by asking
            # At "minimal" Flash-Lite sometimes gets lost in thought until it is cut off, also twice in a row. At "low"
            # that was not seen. The second time it may take as long as it needs: the connection may just be slow.
            how = {"thinking": "low"} if again else {"patience": PATIENCE}
            if cut and cloud:
                how["max_tokens"] = CUT_OFF_RETRY_TOKENS
            if again:
                self.desktop.stop.check()  # paused or stopped meanwhile: no second call that would be thrown away
            try:
                answer = self.model.complete(
                    messages(self._request, self._turns, seen, self._background, self.draws, cloud, image_url=image_url,
                             listed=bool(obs.outline) and not why, pages={p.turn: p.told() for p in pages},
                             can_finish=can_finish),
                    schema(shown.ids, bool(why), sliders, self.draws, cloud, specialized=self._special_ids,
                           targets=targets, reads=self._unread, texts=shown.texts, can_finish=can_finish,
                           tab_closers=tab_closers),
                    stop=self.desktop.stop, **how)
                if cloud:
                    self._trace.check_legacy_summary(answer)
                action = parse(answer, cloud=cloud)
                if action.kind == Kind.DONE:
                    action = replace(action, text=_answer_text(action.text))
                break
            except (Garbled, ValueError) as error:
                bad = answer if isinstance(error, ValueError) else ""
                cut = isinstance(error, CutOff)
                self._trace.write("decision", screen=seen, answer=bad, error=str(error),
                                  model_seconds=round(time.monotonic() - began, 2),
                                  screenshot=bool(image_url))
                if again:
                    if isinstance(error, Garbled):
                        raise
                    raise ModelError("The model gave an answer I can’t use.") from error
        seconds = round(time.monotonic() - began, 2)
        self._answer = not_complete(answer)
        target = _target(action, obs)
        numbered = action.kind == Kind.CLICK or action.kind == Kind.DOUBLE_CLICK and action.id is not None
        if action.kind == Kind.CLICK and target is not None and target.closes:
            # By the tab's name, as all are called "Close". One that was not on the list is refused below.
            if target.id in shown.ids and (named := several.meant(action.text, target, obs, shown.ids)):
                action, target = replace(action, id=named.id), named
        elif numbered and (meant := means_named(action.text, target, obs, shown.ids)
                           or means_named(action.text, target, obs, shown.texts)):
            action, target = replace(action, id=meant.id), meant
        if action.kind == Kind.CLICK and action.id in shown.texts:  # what a click there presses is only known on the spot
            action = replace(action, kind=Kind.LOOK)
        pressable = shown.ids | shown.texts if action.kind in (Kind.LOOK, Kind.DOUBLE_CLICK) else shown.ids
        chosen = [e for i, _ in action.picks if (e := obs.by_id(i))]
        secret = any(e.secure for e in (target, *chosen) if e is not None)
        # Words on the screen are no sign of a password: a "Pin" button or "Forgot password?" is common.
        if secret or SECRET.search(action.text):
            self._trace.conceal()
        facts = {"app": "" if private else obs.app, "screen": seen, "answer": answer, "model_seconds": seconds,
                 "tries": getattr(self.model, "tried", 1), "blocked": why, "screenshot": bool(image_url),
                 "read_page": self._unread}
        self._trace.write("decision", **(_usage(self.model) | facts))
        if action.id is not None and action.id not in pressable and not secret:  # refused later
            raise ModelError("The model chose something that is not on the list.")
        return action

    def _perform(self, action: Action, obs: Observation) -> Outcome | None:
        """Every Action goes through here. Only the scrolling for marks at the end doesn't, see `marking.drawn`."""
        if action.kind == Kind.SCROLL_TO_TEXT:
            return marking.scroll_to_text(self, action, obs)
        if action.kind == Kind.READ:
            return self._read_page(action, obs)
        if action.kind == Kind.SEARCH_WEB:
            return search_web.run(self, action, obs)
        if action.kind == Kind.QUIT:
            return self._quit_app(action, obs)
        if action.kind in special.KINDS:
            return controls.run_special(self, action, obs)
        if action.kind == Kind.SET_CHECKED_MANY:
            return controls.run_set_checked_many(self, action, obs)
        if action.kind in (Kind.CLICK_ALL, Kind.CLOSE_TABS):
            return click_all.run(self, action, obs)
        if action.kind == Kind.SCREENSHOT:
            words = phrase(action, obs)
            if why := approval.blocked(action, obs, never=self.never):
                self._trace.write("blocked", action=words.ask, why=why)
                return self._told("refused", why)
            if self.dry_run:
                return Outcome("unverified", f"Dry run, nothing was done. First action: {words.ask}.")
            try:
                capture = self._picture(action, obs)
            except DesktopError as error:
                why = str(error) or "Could not take a screenshot."
                return self._told("failed", why[:1].upper() + why[1:], "Then I had to stop. ")
            if capture is None:
                self._note(CHANGED)
                return None
            self._pending_image = encode_png(capture.image)
            self._pending_place = _screenshot_place(obs)
            self._last = (action, _signature(obs))
            self._tried.append((_step(action, None), _things(obs)))
            self._note(ATTACHED)
            return None
        element, point, goal = _target(action, obs), None, ""
        chosen = action
        words = phrase(action, obs, element)
        double = action.kind == Kind.DOUBLE_CLICK
        if double and not getattr(self.model, "host", ""):
            raise DesktopError("this planning model has no double-click Action")
        if (action.kind == Kind.CLICK and element is not None and element.closes
                and several.meant(action.text, element, obs, self._shown) is None):
            raise DesktopError(f"number {element.id} closes {several.said(element, obs)}, which is not "
                               f"{quote(action.text, several.NAME)}. Give the tab's name as it is listed")
        if action.kind == Kind.TYPE and element is None:
            _check_keys(action.text, obs)
        elif action.kind == Kind.SLIDE:
            slider_goal(action.text, element)
        if action.kind == Kind.OPEN:
            element, goal = self._destination(action, obs)
            words = phrase(action, obs, place=_place(action, element, goal))
        elif action.kind == Kind.LOOK or double and (action.id is None or action.id in self._texts):
            # Asked first, as no picture may be taken of a blocked window.
            if why := approval.blocked(action, obs, element, never=self.never):
                return self._told("refused", why)
            if double and self.dry_run:
                return Outcome("unverified", f"Dry run, nothing was done. First action: {words.ask}.")
            point = self._written(action, obs)
            listed = point is not None
            if point is None:
                action = replace(action, id=None)
                capture = self._picture(action, obs)
                if capture is None:
                    self._note(CHANGED)
                    return None
                point = self.model.point(capture, action.text, stop=self.desktop.stop)
            element = self.desktop.element_at(*point)
            if self.never:
                # By sight, the model took its time after the last look.
                seen = self._same_place_lately(obs) if listed else self._same_place(obs)
                if seen is None:  # the name found may be from there
                    self._note(CHANGED)
                    return None
                element = self._no_tab(element, point, seen)
            element = several.on_list(self.desktop, element, obs)
            if element and element.secure:
                self._trace.conceal()
            if side := _out_of_view(action.text, element, obs):
                self._note(f"{quote(action.text)} is further {side} on the page, so it was not on the picture and nothing was "
                           "clicked. Scroll there first")
                return None
            words = phrase(action, obs, element)
        browser = self._browser(action, obs) if isinstance(goal, str) and goal else None
        if why := self._blocked(action, obs, element, goal) or self._blocked_default(goal, browser):
            self._trace.write("blocked", action=words.ask, why=why)
            return self._told("refused", why)
        if double:
            if element is None or not _valid_rect(element.rect) or point and not element.rect.contains(*point):
                raise DesktopError("I couldn’t identify the double-click target. Choose its number or visible label")
            if not _matches_double_click(action, element):
                raise DesktopError("the double-click target doesn’t match the name. Choose its number or visible label")
            if why := self._blocked_double_click_destination(element, obs):
                self._trace.write("blocked", action=words.ask, why=why)
                return self._told("refused", why)
        if self.dry_run:
            return Outcome("unverified", f"Dry run, nothing was done. First action: {words.ask}.")
        # A model decision can take seconds. Check again before skipping the launch.
        if (action.kind == Kind.OPEN and (element is not None or isinstance(goal, AppRef) and action.last)
                and addresses.arrived(goal, element, obs) and not self._blocked_place(obs)):
            fresh = self._same_place(obs)
            if fresh and addresses.arrived(goal, element, fresh):
                self._sure, self._screen, self._after = True, fresh, fresh
                self._note(f"{quote(action.text)} was open already")
                self._did.append(Did(Kind.OPEN, f"{quote(action.text)} was open already"))
                if action.last:
                    return self._ended("done")
                return None
        if action.kind == Kind.CLICK and element is not None and element.cut and not self._instant:
            if (found := self._uncover(obs, element)) is None:
                self._note(CHANGED)
                return None
            obs, element = found
            chosen = action = replace(action, id=element.id)
            words = phrase(action, obs, element)
            if why := self._blocked(action, obs, element, goal):
                self._trace.write("blocked", action=words.ask, why=why)
                return self._told("refused", why)
        if (question := self._question(action, obs, element)) and not self._allowed(question):
            self._denied = words.ask
            return Outcome("stopped", f"You didn’t allow it: {words.ask}")
        return self._act(action, chosen, obs, element, point, goal, browser, words, question)

    def _written(self, action: Action, obs: Observation) -> tuple[float, float] | None:
        """Where the words of a text or picture with a number are now, or a uniquely listed unnumbered double-click
        target. None when that can't be told, or it has no unique listed match."""
        if (now := self._same_place(obs)) is None:
            return None
        if action.id is None:
            if action.kind != Kind.DOUBLE_CLICK or not action.text.strip():
                return None
            listed = [
                e for e in obs.elements
                if e.id in self._listed and e.enabled and not e.secure and not e.unshown and not e.closes
                and _matches_double_click(action, e)
            ]
            if len(listed) > 1:
                wanted = plain(action.text)
                exact = [e for e in listed if wanted in (plain(e.name), plain(_double_click_name(e)))]
                listed = exact or listed
            if len(listed) != 1 or listed[0].id in self._shown:
                return None
            target = several.find(self.desktop, listed[0], obs, now)
            if target is None:
                return None
            words = (action.text if target.role == "text"
                     and any(h.whole for h in spans.find([action.text], target.full or target.name))
                     else target.name)
            place = drawing.written(target, words, self.desktop)
            return place.center if place else None
        text = drawing.again(action.id, self._texts, obs, now, self.desktop)
        place = drawing.written(text, action.text, self.desktop) if text else None
        return place.center if place else None

    def _quit_app(self, action: instant.quit_app.QuitApp, obs: Observation) -> Outcome | None:
        """Only an Instant Action. As a planned cmd+q, it is not asked about. Nothing is pointed at, and no key is
        pressed: the app is asked to quit, wherever it is."""
        app, words = action.app, phrase(action, obs)

        def refused(now: Observation) -> str:
            if why := approval.blocked(action, now, target=app, never=self.never):
                self._trace.write("blocked", action=words.ask, why=why)
            return why

        if why := refused(obs):
            return self._told("refused", why)
        if self.dry_run:
            return Outcome("unverified", f"Dry run, nothing was done. First action: {words.ask}.")
        self._event("action", words.doing)
        self.desktop.stop.check()
        # Not the same window: what is in front may change. But by now it must still mean this app, with no tab of its name.
        now = self._observe()
        if instant.find(self._request, now, self.desktop) != self._found:
            self._revalidation_failed("instant_target_changed", obs, now)
            return None
        if why := refused(now):
            return self._told("refused", why)
        dialog = now.dialog if now.app_id == app.app_id else ""
        self._trace.write("action", action=words.ask)
        try:
            self._gate.quit(Judged(action, now, goal=app), app)
        except Paused:
            self._did.append(Did(action.kind, f"Tried to close {app.name} (interrupted)", False))
            self._sure = False
            raise
        except Uncertain:
            pass  # whether it still runs tells
        self._did.append(Did(action.kind, f"Tried to close {app.name}", False))
        self._sure = False
        end = time.monotonic() + QUITTING
        while (running := self.desktop.running(app)) and time.monotonic() < end:
            self.desktop.stop.wait(0.1)
        if not running:
            self._did[-1], self._sure = Did(action.kind, words.did), True
            return self._ended("done")
        why = f"{app.name} is still open. It may be asking you something."
        with suppress(DesktopError):
            now = self._observe(patient=False)
            if (now.app_id == app.app_id and now.dialog and now.dialog != dialog
                    and not self._blocked_place(now)):
                why = _asks(now.dialog)
        return self._ended("unverified", why)

    def _read_page(self, action: Action, obs: Observation) -> Outcome | None:
        """Only notes that the next decision gets more text: `_decide` reads it then, and `_note` keeps it."""
        if not self._unread:
            raise DesktopError("there is no more text to get from here. Scroll if you need what is further on")
        if self.dry_run:
            return Outcome("unverified", f"Dry run, nothing was done. First action: {phrase(action, obs).ask}.")
        self._event("status", phrase(action, obs).doing)
        self._tried.append((_step(action, None), _things(obs)))
        self._note(READING)
        self._reading = _screenshot_place(obs)
        return None

    def _uncover(self, obs: Observation, element: Element) -> tuple[Observation, Element] | None:
        """Scrolls once to a control whose middle is out of view, before it is asked about, pointed at and pressed. The
        screen and the control as they are then, or as they were when it can't be scrolled or didn't move. None when it
        can't be told for sure which one it is now."""
        if not self._may_scroll(obs):
            return obs, element
        self._event("action", "Scrolling to it")
        try:
            if (look := self.desktop.look_at(element)) is None:
                return obs, element
            old = last = look[0]
            self._gate.reveal(Judged(Action(Kind.SCROLL), obs), element)
        except DesktopError:
            return obs, element
        start = time.monotonic()
        with suppress(DesktopError):  # the app may have made it anew
            while (took := time.monotonic() - start) < 1.5:
                self.desktop.stop.wait(0.07)
                now = look[0] if (look := self.desktop.look_at(element)) else last
                if now == last and (now != old or took > 0.5):
                    break
                last = now
            if last == old:
                return obs, element
        self._trace.write("action", action="Scroll to it")
        fresh = self._same_place(obs)
        found = special.same_control(self.desktop, element, obs, fresh) if fresh else None
        return (fresh, found) if found else None

    def _allowed(self, question: str) -> bool:
        began = time.monotonic()
        allowed = self.confirm(question)
        self._deadline += time.monotonic() - began
        self._trace.write("question", question=question, allowed=allowed)
        self.desktop.stop.check()
        return allowed

    def _question(self, action: Action, obs: Observation, element: Element | None) -> str:
        if self.mode == approval.NOTHING:
            return ""
        return approval.question(action, obs, element, _place_of(obs) in self._letters)

    def _destination(self, action: Action, obs: Observation) -> tuple[Element | None, AppRef | str]:
        """An open tab, a running app, an installed app, a website, in that order."""
        if isinstance(action, instant.apps.OpenApp):
            return None, action.app
        if isinstance(action, instant.apps.OpenSite):
            return None, action.url
        name = app_name(action.text)
        tab = None if self._blocked_place(obs) else open_tab(name, obs)
        if tab is not None:
            return tab, ""
        if self._instant:
            raise DesktopError("the tab is no longer available")
        try:
            app = self.desktop.resolve_app(name)
            if not _only_the_way_there(app, name, action.url, self.never):
                return None, app
        except DesktopError:
            pass
        try:
            return None, website(name, action.url)
        except ValueError as error:
            raise DesktopError(str(error)) from None

    def _browser(self, action: Action, obs: Observation) -> AppRef | None:
        """Where a website opens: the browser that was named, else the one in front. None: the default."""
        for name in (app_name(action.text), obs.app):
            with suppress(DesktopError):
                if _is_browser(app := self.desktop.resolve_app(name), self.never):
                    return app
        return None

    def _blocked_default(self, goal: AppRef | str, browser: AppRef | None) -> str:
        """Why a website can't be opened: no other browser was found, and the user blocked the default."""
        if self.never.apps and goal and isinstance(goal, str) and browser is None:
            with suppress(DesktopError):
                return approval.blocked_app(self.desktop.resolve_app("default browser"), self.never)
        return ""

    def _on_link(self, action: Action, element: Element | None) -> bool:
        """Whether a cloud model's click lands on a link."""
        return (action.kind in (Kind.CLICK, Kind.LOOK) and element is not None and element.role == "link"
                and not self._instant and bool(getattr(self.model, "host", "")))

    def _blocked(self, action: Action, obs: Observation, element: Element | None, goal: AppRef | str = "") -> str:
        """`approval.blocked`, and for a link also where it leads. A redirect can only be seen after the press."""
        if (why := approval.blocked(action, obs, element, goal, self.never)) or not self._on_link(action, element):
            return why
        href = special.warning_address(element).strip()
        if why := approval.blocked_destination(href, self.never):
            return why
        if not href.lower().startswith(("http://", "https://")):
            return approval.blocked_app(AppRef(href.partition(":")[0], ""), self.never)
        # A press can't choose the browser: it is the one in front, or else the default one.
        why = self._blocked_default(href, None)
        return why if why and self._browser(Action(Kind.CLICK), obs) is None else ""

    def _blocked_input(self, judged: Judged) -> str:
        """Everything that may block an input, for the gate."""
        action, obs, element, goal = judged.action, judged.obs, judged.element, judged.goal
        why = self._blocked(action, obs, element, goal) or self._blocked_default(goal, judged.browser)
        if not why and action.kind == Kind.DOUBLE_CLICK and element is not None:
            return self._blocked_double_click_destination(element, obs)
        return why

    def _blocked_double_click_destination(self, element: Element, obs: Observation) -> str:
        """Known destinations of a double-click need the same checks as open."""
        if element.role == "link" and not element.href and (address := special.warning_address(element)):
            return approval.blocked(Action(Kind.OPEN), obs, target=address, never=self.never)
        if obs.app_id.casefold() not in {"com.apple.finder", "com.apple.spotlight"}:
            return ""
        label = _double_click_name(element)
        if why := approval.blocked_app(AppRef(label, ""), self.never):
            return why
        with suppress(DesktopError):
            return approval.blocked_app(self.desktop.resolve_app(label), self.never)
        return ""

    def _picture(self, action: Action, obs: Observation) -> Capture | None:
        """The window with the tabs of blocked sites covered. None when it changed meanwhile: it may
        show something else then, or the tabs moved, so nobody sees it."""
        before = self._same_place(obs)  # deciding took a while
        if before is None or approval.blocked(action, before, never=self.never):
            return None
        if before.hidden is None:
            raise DesktopError(NO_SCREENSHOT if action.kind == Kind.SCREENSHOT else NO_PICTURE)
        alone = action.kind == Kind.SCREENSHOT or bool(self.never)
        status = "Taking a screenshot" if action.kind == Kind.SCREENSHOT else f"Searching for {quote(action.text)} by sight"
        self._event("status", status)
        try:
            capture = self.desktop.capture(alone=True) if alone else self.desktop.capture()
        except DesktopError:
            if action.kind == Kind.SCREENSHOT:  # it ends the request, unless only the window went away meanwhile
                with suppress(DesktopError):
                    if self._same_place(obs) is None:
                        return None
            raise
        after = self._same_place(obs)
        if (after is None or approval.blocked(action, after, never=self.never)
                or not obs.hidden == before.hidden == after.hidden):
            return None
        return capture.covered(before.hidden)

    def _no_tab(self, element: Element | None, point: tuple[float, float],
                obs: Observation) -> Element | None:
        """What is at a point, unless it is or belongs to a tab that was left out of `obs`."""
        if any(place.contains(*point) for place in obs.hidden or ()):
            raise DesktopError(OFF_LIMITS)
        if element is None:
            return None
        alone = hide(replace(obs, elements=[element], areas=(), hidden=()), self.never)
        if not alone.elements:
            raise DesktopError(OFF_LIMITS)
        return alone.elements[0]

    def _same_place(self, obs: Observation, scrolled: bool = False) -> Observation | None:
        """The screen now, if it is still the same window and page. `scrolled`: by us, and then some pages put the chapter
        that is in view behind the "#" of their address."""
        now = self._observe()
        was, here = ((o if not scrolled else replace(o, url=o.url.partition("#")[0])) for o in (obs, now))
        return now if _place_of(here) == _place_of(was) and not self._blocked_place(now) else None

    def _same_place_lately(self, obs: Observation) -> Observation | None:
        """`_same_place`, by a look made a moment ago, such as the one that found where a text is written."""
        if (self._last_observed is not None and self._last_observed[0] is not obs
                and time.monotonic() - self._last_observed[1] < FRESH_LOOK):
            now = self._last_observed[0]
            return now if _place_of(now) == _place_of(obs) and not self._blocked_place(now) else None
        return self._same_place(obs)

    def _still(self, action: Action, obs: Observation, element: Element | None,
               point: tuple[float, float] | None, goal: AppRef | str,
               question: str) -> tuple[Observation, Element | None] | None:
        """The screen and the target as they are right before input, or None when something the action
        depends on is different from what was decided and, with a `question`, approved."""
        if action.kind == Kind.OPEN and element is None and not self._instant:
            return obs, None  # a planned launch doesn't depend on what is in front
        try:
            fresh = self._observe(loading=bool(obs.browser_loading))
        except DesktopError:
            self._revalidation_failed("observation_failed", obs)
            raise
        double = action.kind == Kind.DOUBLE_CLICK
        if _place_of(fresh) != _place_of(obs) or double and fresh.window != obs.window:
            self._revalidation_failed(
                "place_changed", obs, fresh, window_key_changed=fresh.window_key != obs.window_key,
                app_changed=fresh.app_id != obs.app_id, url_changed=fresh.url != obs.url,
                dialog_changed=fresh.dialog != obs.dialog or fresh.window_dialog != obs.window_dialog,
            )
            return None
        if self._instant:
            # A second matching button, a changed tab selection or a new page link can
            # invalidate the decision even when the old target is still in place.
            last = self._before.repeat if self._before else None
            if (instant.place(obs) != instant.place(fresh)
                    or instant.find(self._request, fresh, self.desktop, last) != self._found):
                self._revalidation_failed("instant_target_changed", obs, fresh)
                return None
            if action.kind == Kind.OPEN:
                tab, app = self._destination(action, fresh)
                if app != goal or _name(tab) != _name(element):
                    self._revalidation_failed("instant_destination_changed", obs, fresh)
                    return None
                if element is None:
                    return fresh, None
        self._watch(obs, fresh)
        if action.kind == Kind.KEY or action.kind == Kind.TYPE and element is None or double:
            was_focused, focused = obs.focused, fresh.focused
            if _name(focused) != _name(was_focused):
                self._revalidation_failed("focus_changed", obs, fresh, had_focus=was_focused is not None,
                                          has_focus=focused is not None)
                return None
        if point:
            try:
                hit = self.desktop.element_at(*point)
            except DesktopError:
                self._revalidation_failed("point_lookup_failed", obs, fresh)
                raise
            try:
                now = several.on_list(self.desktop, self._no_tab(hit, point, fresh), fresh)
            except DesktopError:
                self._revalidation_failed("point_blocked", obs, fresh)
                raise
            if _name(now) != _name(element):
                self._revalidation_failed("point_target_changed", obs, fresh, hit_found=now is not None)
                return None
            if double and (now.key != element.key or now.href != element.href or now.page != element.page
                           or now.native_id != element.native_id or not _near(element, now)
                           or not now.rect.contains(*point)
                           or element.handle is not None and not self.desktop.same(element, now)):
                self._revalidation_failed("point_target_changed", obs, fresh, hit_found=True)
                return None
        elif self._instant and element is not None:
            now = fresh.by_id(element.id)
            if (not now or not now.enabled or now.page or now.closes or now.unshown
                    or _name(now) != _name(element) or not _near(element, now)
                    or now.native_id != element.native_id):
                self._revalidation_failed("instant_control_changed", obs, fresh)
                return None
        elif double or element is not None and element.nameless:  # nothing but the app can tell it from another
            now = special.same_control(self.desktop, element, obs, fresh)
            if (now is None or not now.enabled or not _near(element, now) or double
                    and (not _valid_rect(now.rect) or element.handle is not None and not self.desktop.same(element, now))):
                self._revalidation_failed("target_not_near", obs, fresh, **_target_drift(element, fresh))
                return None
        elif element is not None and element.closes:  # they are all called the same: by its tab
            now = several.find(self.desktop, element, obs, fresh)
            if now is None:
                self._revalidation_failed("tab_close_target_unmatched", obs, fresh)
                return None
        elif element is not None:
            nearby = [e for e in fresh.elements if _name(e) == _name(element) and _near(e, element)]
            if not nearby:
                return self._recheck_moved_button(action, obs, fresh, element, goal, question)
            # Nested links can share both their name and their rectangle. A re-render may replace the handle, and the app may
            # change what follows the "?", as adverts and counted links do by themselves.
            matches = [e for e in nearby if e.href == element.href]
            if len(nearby) > 1 or not matches:
                same = [e for e in nearby if self.desktop.same(element, e)]
                matches = [e for e in same if e.href.partition("?")[0] == element.href.partition("?")[0]] if same else matches
            if len(matches) > 1 and all(self.desktop.same(matches[0], e) for e in matches[1:]):  # one thing, listed twice
                matches = [next((e for e in matches if e.id == element.id), matches[0])]
            if len(matches) != 1:
                if matches:
                    self._why_not = SEVERAL_FIT
                self._revalidation_failed("target_unmatched", obs, fresh, matches=len(matches))
                return None
            now = matches[0]
        else:
            now = None
        if self._blocked(action, fresh, now, goal):
            self._revalidation_failed("blocked", obs, fresh)
            return None  # the next look says why
        if question:
            fields, previous = _fields(fresh), _fields(obs)
            window_changed = fresh.window != obs.window
            if fields != previous or window_changed:
                self._revalidation_failed(
                    "approved_context_changed", obs, fresh, window_title_changed=window_changed,
                    editable_fields_before=len(previous), editable_fields_fresh=len(fields),
                    field_names_changed=[name for name, _ in previous] != [name for name, _ in fields],
                    field_values_changed=[value for _, value in previous] != [value for _, value in fields],
                )
                return None
        next_question = self._question(action, fresh, now)
        if next_question != question:
            self._revalidation_failed("question_changed", obs, fresh, had_question=bool(question),
                                      needs_question=bool(next_question))
            return None  # it has to be asked about now, or about something else
        return fresh, now

    def _recheck_moved_button(
        self, action: Action, obs: Observation, fresh: Observation,
        element: Element, goal: AppRef | str, question: str,
    ) -> tuple[Observation, Element] | None:
        """Confirm a nearby move with one more read before sending an ordinary button click."""
        if not (action.kind == Kind.CLICK and action.id == element.id and element.role == "button"
                and not element.closes and not element.unshown and not element.secure
                and element.enabled and element.name.strip()):
            self._revalidation_failed("target_not_near", obs, fresh, **_target_drift(element, fresh))
            return None

        def conceal_if_secure(seen: Observation) -> bool:
            if seen.secure_input or any(e.secure and e.focused for e in seen.elements):
                self._trace.conceal()
                return True
            return False

        if (conceal_if_secure(fresh) or conceal_if_secure(obs)
                or obs.truncated or obs.shortened or fresh.truncated or fresh.shortened
                or not _readable_for_recheck(element, obs) or not _readable_for_recheck(element, fresh)):
            self._revalidation_failed("target_not_near", obs, fresh, **_target_drift(element, fresh))
            return None

        candidate = settled = None
        recheck = None
        attempted = False

        def record(reason: str = "") -> None:
            details: dict[str, bool | float | str] = {"recheck_attempted": attempted, "recovered": not reason}
            if reason:
                details.update(_target_drift(element, fresh), reason=reason)
            for previous, current, prefix in ((element, candidate, "center"),
                                              (element, settled, "final_center"),
                                              (candidate, settled, "settle")):
                if previous is not None and current is not None:
                    dx, dy = _center_offsets(previous, current)
                    if math.isfinite(dx) and math.isfinite(dy):
                        details.update({f"{prefix}_dx": round(dx, 2), f"{prefix}_dy": round(dy, 2)})
            rule = "target_moved_fallback" if reason else "target_moved_recovered"
            self._revalidation_failed(rule, obs, fresh, recheck=recheck, **details)

        if not _valid_rect(element.rect):
            return record("invalid_geometry")
        name = _name(element)
        original_peers = [e for e in obs.elements if _name(e) == name]
        original_places = _button_places(obs, original_peers)
        memberships = original_places.get(element.id, [])
        if len(memberships) > 1:
            return record("ambiguous_original")
        owner = memberships[0] if memberships else None
        fields = _recheck_fields(obs)
        state = _button_state(element)

        def match_in(seen: Observation, peers: list[Element],
                     places: dict[int, list[tuple]]) -> tuple[Element | None, str]:
            # Native IDs help detect a change, but cannot distinguish otherwise identical buttons.
            same = None
            for other in seen.elements:
                if self.desktop.same(element, other):
                    if same is not None:
                        return None, "ambiguous_target"
                    same = other
            if same is None:
                return None, "identity_mismatch"
            memberships = places.get(same.id, [])
            if len(memberships) > 1:
                return None, "ambiguous_target"
            place = memberships[0] if memberships else None
            if _name(same) != name or same.context != element.context or place != owner:
                return None, "context_changed"
            others = (e for e in peers if e is not same and e.context == element.context)
            if (len(original_peers) == 1 and len(peers) != 1
                    or any(owner in (places.get(e.id) or [None]) for e in others)):
                return None, "ambiguous_target"
            if (same.native_id, same.page, same.closes, same.unshown) != (
                    element.native_id, element.page, element.closes, element.unshown):
                return None, "context_changed"
            if _button_state(same) != state:
                return None, "target_state_changed"
            if not _valid_rect(same.rect):
                return None, "invalid_geometry"
            return same, ""

        original, reason = match_in(obs, original_peers, original_places)
        if original is not element:
            return record("identity_mismatch" if reason == "identity_mismatch" else "ambiguous_original")

        def check(seen: Observation) -> tuple[Element | None, str]:
            if seen.truncated or seen.shortened:
                return None, "recheck_incomplete"
            if (_place_of(seen) != _place_of(obs) or seen.app != obs.app or seen.address != obs.address
                    or not _readable_for_recheck(element, seen)):
                return None, "place_changed"
            if seen.window != obs.window:
                return None, "window_title_changed"
            if _recheck_fields(seen) != fields:
                return None, "fields_changed"
            peers = [e for e in seen.elements if _name(e) == name]
            button, reason = match_in(seen, peers, _button_places(seen, peers))
            if button is None:
                return None, reason
            if max(_center_offsets(element, button)) > RECHECK_DRIFT:
                return button, "drift_too_large"
            if approval.blocked(action, seen, button, goal, self.never):
                return button, "blocked"
            if seen.addresses != obs.addresses:
                return button, "place_changed"
            if self._question(action, seen, button) != question:
                return button, "question_changed"
            return button, ""

        candidate, reason = check(fresh)
        if reason:
            return record(reason)
        assert candidate is not None
        self.desktop.stop.check()
        attempted = True
        try:
            recheck = self._observe(patient=False)
        except DesktopError:
            self.desktop.stop.check()
            record("observation_failed")
            raise
        secure_recheck = conceal_if_secure(recheck)
        self.desktop.stop.check()
        if secure_recheck:
            return record("recheck_secure")
        settled, reason = check(recheck)
        self.desktop.stop.check()
        if reason:
            return record(reason)
        assert settled is not None
        if not self.desktop.same(candidate, settled):
            return record("identity_mismatch")
        if max(_center_offsets(candidate, settled)) > STABLE_SPOT:
            return record("location_unstable")
        self.desktop.stop.check()
        record()
        return recheck, settled

    def _revalidation_failed(self, rule: str, obs: Observation, fresh: Observation | None = None,
                             recheck: Observation | None = None, **details: bool | float | str) -> None:
        """Record a fixed rule and non-content diagnostics from the reads already made."""
        reads = {
            key: {"truncated": bool(seen.truncated), "shortened": bool(seen.shortened),
                  "address_unreadable": seen.address is Address.UNREADABLE}
            for key, seen in (("before", obs), ("fresh", fresh), ("recheck", recheck)) if seen is not None
        }
        # Concealment keeps the fixed rule and drops the entire details object.
        with suppress(OSError):
            self._trace.write("revalidation", rule=rule, details={**reads, **details})

    def _act(self, action: Action, chosen: Action, obs: Observation, element: Element | None,
             point: tuple[float, float] | None, goal: AppRef | str,
             browser: AppRef | None, words: Phrase, question: str) -> Outcome | None:
        """`chosen`: the Action as the model gave it, to notice when it gives the same again."""
        self._event("action", words.doing)
        meta = _highlight_meta(action, obs)
        if point:
            self._event("highlight", point=point, **meta)
        elif (target := _highlight_rect(action, obs, element)) is not None:
            self._event("highlight", rect=tuple(target), **meta)
        self.desktop.stop.check()  # up to here a pause means that nothing was sent
        self._why_not = CHANGED
        found = self._still(action, obs, element, point, goal, question)
        if found is None:
            self._note(self._why_not)
            return None
        double = action.kind == Kind.DOUBLE_CLICK
        double_target = None
        fresh, current = found
        if double:
            assert current is not None  # both double-click routes require an identified target
            double_target = (_place_of(fresh), _double_click_name(current).casefold())
            if double_target in self._unverified_doubles:
                self._note(DOUBLE_CLICKED)
                return None
        if (action.kind == Kind.TYPE and current is not None
                and self._has_unverified_edit(fresh, current)
                or action.kind == Kind.KEY and approval.combo(action.text) in ("return", "enter")
                and fresh.focused is not None and self._has_unverified_edit(fresh, fresh.focused)):
            if self._turns and self._turns[-1][1] == UNVERIFIED_EDIT:
                return self._ended("unverified", UNVERIFIED_EDIT)
            self._note(UNVERIFIED_EDIT)
            return None
        self._await_pointer()
        sent = action
        if action.kind == Kind.LOOK and action.id is not None:  # from here on like a click on what is there
            action = replace(action, kind=Kind.CLICK)
        link = action.kind == Kind.CLICK and self._on_link(action, found[1])
        if self._instant or link:
            self.desktop.stop.check()
            if time.monotonic() > self._deadline:
                return self._ended("unverified", "I stopped here because it took too long.")
            if self._instant and len(self._did) >= self.max_actions:
                return self._ended("unverified", f"I stopped after {self.max_actions} actions.")
        self._tried.append((_step(chosen, _target(chosen, obs)), _things(obs)))
        # Judged by what was at the point when it was chosen, not by the fresh look.
        missed = sent.kind == Kind.LOOK and missed_words(action.text, element, obs, point)
        obs, element = found
        if approval.LETTERS in question:  # only when that is what the user was asked
            self._letters.add(_place_of(obs))
        judged = Judged(sent, obs, element, goal, browser, question)
        if self._by_shortcut(action, obs, element):
            sent = Action(Kind.KEY, text="cmd+w")
            words = phrase(sent, obs)
        closer = element if element is not None and element.closes else None
        if action.kind == Kind.KEY and approval.combo(action.text) == "cmd+w" and obs.address is not Address.NONE:
            selected = [e for e in obs.elements if several.is_tab(e) and e.selected]
            if len(selected) == 1:
                closer = next((e for e in obs.elements if e.closes == selected[0].id), None)
        closes = (closer is not None or sent.kind == Kind.KEY and approval.combo(sent.text) in CLOSING
                  or point and element is not None and not element.page and element.name.casefold().startswith("close"))
        self._closing = obs.dialog if closes else None
        self._trace.write("action", action=words.ask)
        self._sent = time.monotonic()
        self._acted.append(action)
        self._after = obs  # until the screen that followed is read
        unclear, stays, model_did = "", False, ""  # `stays`: the tab was to close and has not yet
        if self._cloud and closer is not None and sent.kind == Kind.KEY:  # the key doesn't say which tab
            model_did = f"{words.did} to close the tab {several.said(closer, obs)}"
        went: scrolling.Went | None = None  # to a place: whether it got there is the check, not whether the screen changed
        spotlight = sent.kind == Kind.KEY and approval.combo(sent.text) == "cmd+space"
        searching = sent.kind == Kind.TYPE and obs.app_id == "com.apple.Spotlight"
        self._awaiting_spotlight = spotlight
        if double_target is not None:
            self._unverified_doubles.add(double_target)
        try:
            if action.kind == Kind.SLIDE:
                did, unclear = self._slide(judged, element, words.did)
                words = words._replace(did=did)
                if (self._cloud and not unclear and element is not None and not element.secure
                        and (old := _old_value(element.value))):
                    model_did = f"{did} from {old}"
            elif action.kind == Kind.SCROLL and (went := self._scroll(judged)) is not None:
                said = scrolling.told_by if isinstance(went, scrolling.Moved) else scrolling.told
                did, unclear = said(went, element, scrolling.in_dialog(obs))
                words = words._replace(did=did)
            else:
                self._send(sent, judged, point)
        except DesktopError:
            if double_target is not None:
                self._unverified_doubles.discard(double_target)  # the desktop rejected the input before sending it
            raise
        except Paused:
            self._did.append(Did(sent.kind, f"{words.did} (interrupted)", False, model_did and f"{model_did} (interrupted)"))
            self._sure = False
            if searching:
                return self._ended("unverified", "Spotlight typing was interrupted. Please check the search field.")
            self._doubt = self._doubt or missed
            self._note(f"{model_did or words.did}, but the user interrupted it, so it may be half done")
            raise
        except NoReturn as error:
            unclear = str(error)
            if not error.verified:
                if element is not None:
                    self._record_unverified_edit(obs, element)
                tried = f"Tried to {words.ask[:1].lower()}{words.ask[1:]}"
                did = tried.removesuffix(" and press Return")
            else:
                did = words.did.removesuffix(" and pressed Return")
            words = words._replace(did=f"{did}, but did not press Return")
        except NotTyped as error:
            unclear = str(error)
            words = words._replace(did=f"Clicked {name_of(element, obs)}, but did not type into it")
        except Uncertain as error:
            unclear = str(error)
            if sent.kind == Kind.TYPE and element is not None and approval.replaces(sent, element):
                self._record_unverified_edit(obs, element)
                words = words._replace(did=f"Tried to {words.ask[:1].lower()}{words.ask[1:]}")
            elif double:
                words = words._replace(did=f"Tried to {words.ask[:1].lower()}{words.ask[1:]}")
        self._did.append(Did(sent.kind, words.did, not unclear, model_did))
        worked = Did(sent.kind, words.did, True, model_did)
        self._doubt = self._doubt or missed
        loose = approval.without_field(action, obs) or action.kind == Kind.KEY and approval.combo(action.text) == "return"
        opening = action.kind == Kind.OPEN
        final = action.last and not unclear
        website = final and opening and element is None and isinstance(goal, str)

        def landed(now: Observation) -> bool:
            """Whether the browser went to the exact address while it still loads the page. The same address as before may
            be the old page, and another one of the site may lead on."""
            return ((now.url, now.window_key) != (obs.url, obs.window_key)
                    and addresses.arrived(goal, None, replace(now, loading=False)))

        def navigated(now: Observation) -> bool:
            """Another address is evidence enough for a link, wherever a redirect went."""
            return (link and bool(now.url) and now.url != obs.url
                    and Address.UNREADABLE not in (obs.address, now.address) and not self._blocked_place(now))

        checkbox = (not self._instant and action.kind == Kind.CLICK and element is not None
                    and element.role == "checkbox" and element.checked is not None)
        toggled = turned_off = False

        def reacted(now: Observation) -> bool | None:
            nonlocal turned_off
            result = self._reacted(element, quick or self._instant, obs, now)
            turned_off = turned_off or result is None
            return result

        tab_switch = (opening or action.kind == Kind.CLICK) and element is not None and several.is_tab(element)

        def verified(now: Observation, late: bool = False) -> bool:
            """`late`: after the wait only what this action alone brings about counts, not just any change."""
            if now.address is Address.UNREADABLE or self._blocked_place(now):
                return False
            if navigated(now):
                return True
            if closer is not None:  # first: the page that came to the front may have a dialog of its own
                if isinstance(action, instant.tab_actions.CloseTab):
                    return self._front_closed(closer, obs, now)
                return click_all.gone(self, closer, obs, obs, now, [closer])
            if tab_switch:
                return ((obs.window_key, obs.app_id) == (now.window_key, now.app_id)
                        and addresses.arrived(goal, element, now))
            if isinstance(action, instant.tab_actions.NewTab):
                return instant.tab_actions.added(obs, now, self.desktop)
            if now.dialog:
                return False
            if website and landed(now):
                return True
            if spotlight:
                return _spotlight_ready(now)
            if searching:
                expected = ("" if approval.replaces(action, element) else element.value or "") + action.text
                return (not unclear and now.window_key == obs.window_key and _spotlight_ready(now)
                        and now.focused.value == expected)
            if double:
                if element.role == "link" and not element.href:
                    return False  # where it leads is unknown, and its name is no evidence of that
                target = replace(element, name=_double_click_name(element))
                href = element.href if element.role == "link" else ""
                return not unclear and special.link_arrived(self.desktop, target, obs, now, href)
            if isinstance(action, instant.apps.OpenSite):
                return instant.websites.arrived(goal, obs, now, self.desktop)
            if opening:
                return addresses.arrived(goal, element, now)
            if self._instant and action.kind == Kind.CLICK:
                return instant.navigation.verified(self._found.phrase, obs, now)
            if isinstance(action, instant.tab_actions.CloseTab):
                return False  # which one was closed can't be told
            if action.kind == Kind.CLICK and element is not None and element.checked is not None:
                return toggled if checkbox and not late else self._toggled(element, obs, now)
            if late:
                return False
            if action.kind == Kind.CLICK and element is not None and (turned_off or self._disabled(element, obs, now)):
                return True
            return self._filled_in(action, element, obs, now) or _finished(action, element, obs, now)

        try:
            checking = time.monotonic()
            if checkbox:
                after, toggled = controls.wait_checked(self, action, obs, element, direct=final)
            # An Instant Action reads the screen after a tab too: "again" needs the page it led to.
            if final and (checkbox and toggled and after is obs
                          or went is not None and went.reached or action.kind == Kind.SLIDE
                          or not checkbox and not self._instant and action.kind in (Kind.CLICK, Kind.OPEN)
                          and self._confirmed_control(element, obs)):
                if not model_did and self._cloud and action.kind == Kind.CLICK and element is not None:
                    model_did = _clicked_change(element, obs, self.desktop)
                    if model_did:
                        self._did[-1] = self._did[-1]._replace(model=model_did)
                self._sure = True
                self._note(f"{model_did or words.did}.")
                return self._ended("done")
            if went is not None:
                after = self._observe()  # scrolling already waited for the part to stand still
            elif closer is not None and final:  # with more to do, the next Decision needs a screen that has settled
                after = click_all.closed(self, closer, obs, obs, verified)
            elif not checkbox:
                quick = final and not (self._instant or loose or action.submit or closes and closer is None
                                       or action.kind == Kind.LOOK or element is not None and element.editable)
                after = self._settle(obs, opening or double, CALM if loose else 0,
                                     enough=verified if quick or double or spotlight or searching else None,
                                     checked_for=time.monotonic() - checking,
                                     navigated=navigated if link and action.last else verified if website else None,
                                     reacted=reacted if sent.kind in (Kind.CLICK, Kind.LOOK) else None)
            if closer is not None and not after.dialog and not click_all.gone(self, closer, obs, obs, after, [closer]):
                after = self._settle(after, False, enough=verified)  # a question may take a moment to come up
                if stays := not click_all.gone(self, closer, obs, obs, after, [closer]):
                    words = words._replace(did=f"Tried to close the tab {several.said(closer, obs)}, but did not see it close")
                    self._did[-1], model_did = Did(sent.kind, words.did, False), ""
        except Paused:
            if searching:
                self._did[-1] = Did(sent.kind, "Could not verify the search text in Spotlight", False)
                return self._ended("unverified")
            self._sure = not double  # a double-click needs to be seen to have worked
            if double:
                self._did[-1] = Did(sent.kind, f"{words.did}, but couldn’t confirm the result", False)
            self._note(f"{model_did or words.did}. Result: see the screen")
            raise
        scrolled = action.kind == Kind.SCROLL and _moved(obs, after)
        if unclear and navigated(after):
            unclear, final = "", action.last
            self._did[-1] = self._did[-1]._replace(clear=True)
        same = _signature(after) == _signature(obs) and not scrolled and not turned_off
        finished = went.reached if went is not None else verified(after)
        if spotlight or searching:
            self._awaiting_spotlight = False
            if not finished:
                reason = "the search text" if searching else "the search field"
                self._did[-1] = Did(sent.kind, f"Could not verify {reason} in Spotlight", False)
                return self._ended("unverified")
        if closer is not None and finished:
            self._closing = None  # a dialog that is there now is not about what was closed
        self._last = (chosen, _signature(after)) if same or double and not finished else None
        if double_target is not None and finished:
            self._unverified_doubles.discard(double_target)
        if action.kind == Kind.SLIDE:
            self._sure = not unclear  # the slider reported its own value
        elif (went is not None or opening or double or spotlight or searching or closer is not None or isinstance(action, instant.tab_actions.NewTab)
              or action.kind == Kind.CLICK and not (element and element.editable)):
            self._sure = finished
        else:
            self._sure = not same and not stays and not unclear
        if not self._sure and not double:
            self._late = Unproven(len(self._did), worked, navigated if unclear else partial(verified, late=True))
        if not self._same_screen(_things(obs), _things(after)):
            self._idle = -1  # `_turns_to_the_end` adds one
        changed = changes(obs, after, self.never)
        if scrolled and _signature(after) == _signature(obs):
            changed = "it moved a little, and the same things are in view"
        elif turned_off and _signature(after) == _signature(obs):
            changed = "it was disabled for a moment, and nothing else visible changed"
        elif _unfilled(obs, after):
            changed += ". The main content may still be loading"
        changed += (f" (unclear: {unclear})" if unclear else "")
        if double and not finished:
            self._did[-1] = Did(sent.kind, f"{words.did}, but couldn’t confirm the result", False)
            changed += ". I couldn’t confirm the result of the double-click"
        if action.kind == Kind.CLICK and element is not None and element.editable:
            tool = "type_in_field" if getattr(self.model, "host", "") else "type"
            changed += f". It is a field: to write in it, use {tool}"
        if (not model_did and self._cloud and not unclear and action.kind in (Kind.CLICK, Kind.LOOK)
                and element is not None):
            if not checkbox or toggled:
                model_did = _clicked_change(element, obs, self.desktop, None if checkbox else after)
            if model_did:
                self._did[-1] = self._did[-1]._replace(model=model_did)
        self._note(f"{model_did or words.did}. Result: {changed}")
        self._screen = self._after = after
        if final and not stays and finished:
            return self._ended("done")
        return None

    def _front_closed(self, closer: Element, before: Observation, now: Observation) -> bool:
        """For "close this tab": `click_all.gone`, but only with all tabs read. A window goes with its only tab, never
        with one of several."""
        hidden, hidden_now = map(instant.tab_actions.hidden_tabs, (before, now))
        if now.window_key == before.window_key:
            if now.tabs is None or hidden_now is None or hidden_now != hidden:
                return False
            tabs, left = (sum(map(several.is_tab, seen.elements)) for seen in (before, now))
            if not (left == tabs - 1 or tabs == 2 and left == 0 and not hidden):
                return False
        elif hidden or sum(map(several.is_tab, before.elements)) > 1:
            return False
        return click_all.gone(self, closer, before, before, now, [closer])

    def _filled_in(self, action: Action, element: Element | None, before: Observation, now: Observation) -> bool:
        """Whether typing into a field was all there was to do, so that a cloud model's word for it holds. Only when the
        field holds exactly the text and nothing came up that may want an answer: a suggestion, a message, a button."""
        if (not self._cloud or action.kind != Kind.TYPE or element is None or action.submit or not action.text
                or _offers(element) or now.truncated or now.shortened or now.menu_items is not None
                or _place_of(before) != _place_of(now) or before.window != now.window):
            return False
        written = action.text if approval.replaces(action, element) else (element.value or "") + action.text
        fields = [e for e in now.elements if e.editable and (self.desktop.same(element, e) or _same_field(element, e))]
        fields = [e for e in fields if self.desktop.same(element, e)] or fields
        if len(fields) != 1 or fields[0].secure or fields[0].value != written or _offers(fields[0]):
            return False
        field = fields[0]
        old = {(e.role, _said(e.name)) for e in before.elements}
        return not any((e.role, _said(e.name)) not in old for e in now.elements
                       if e is not field and not field.rect.contains(*e.rect.center))

    def _toggled(self, element: Element, before: Observation, now: Observation, *,
                 held: bool | None = None) -> bool:
        if _place_of(before) != _place_of(now):
            return False
        if element.role == "checkbox":
            if (now.address is Address.UNREADABLE and before.address is not Address.UNREADABLE
                    or now.window != before.window):
                return False
            wanted = not element.checked
            found = next((e for e in now.elements if not e.closes and self.desktop.same(element, e)), None)
            if found is None:
                if held is wanted:
                    return True
                found = special.same_control(self.desktop, element, before, now)
            if (found is None or found.checked is not wanted or not _near(found, element)
                    or (found.role, found.native_id, found.page) != (element.role, element.native_id, element.page)):
                return False
            if found.name == element.name:
                return held is wanted or found.key == element.key
            return (not now.truncated and special.stable_checkbox_peers(self.desktop, element, before, now)
                    and self._read_control(found) is wanted)
        found = several.find(self.desktop, element, before, now)
        return found is not None and found.checked is not None and found.checked != element.checked

    def _read_control(self, element: Element) -> bool | None:
        with suppress(DesktopError, Uncertain):
            return self.desktop.control_state(element)
        return None

    def _disabled(self, element: Element, before: Observation, now: Observation) -> bool:
        """Whether the clicked control itself became disabled in the same place."""
        if not element.enabled or _place_of(before) != _place_of(now) or before.window != now.window:
            return False
        found = several.find(self.desktop, element, before, now)
        return found is not None and not found.enabled

    def _confirmed_control(self, element: Element | None, obs: Observation) -> bool:
        """Only for the final action. Earlier ones need the next screen anyway."""
        if (element is None or self.never or obs.dialog or obs.secure_input or obs.address is Address.UNREADABLE
                or element.closes or element.secure):
            return False
        if several.is_tab(element) and not element.selected:
            expected = True
        elif element.checked is not None:
            expected = not element.checked
        else:
            return False
        start = time.monotonic()
        for looks, at in enumerate((0.03, 0.09, 0.2, 0.4, 0.6, 0.8), 1):
            if time.monotonic() - start > 0.8:
                break
            self.desktop.stop.wait(max(0, start + at - time.monotonic()))
            self.desktop.stop.check()
            try:
                state = self.desktop.control_state(element)
            except (DesktopError, Uncertain):
                return False
            if state is None:
                return False
            if state == expected:
                self._trace.write("control", seconds=round(time.monotonic() - start, 3), looks=looks)
                return True
        return False

    def _by_shortcut(self, action: Action, obs: Observation, element: Element | None) -> bool:
        """The close button of the tab in front is pressed as cmd+w, which is as sure and needs no aim. Not where
        keys are not sent."""
        return (action.kind == Kind.CLICK and element is not None and bool(element.closes)
                and obs.address is not Address.NONE and several.alone_in_front(obs.by_id(element.closes), obs)
                and not approval.blocked(Action(Kind.KEY, text="cmd+w"), obs, never=self.never))

    def _send(self, action: Action, judged: Judged, point: tuple[float, float] | None) -> None:
        """`action`: a click on the close button of a tab may be sent as a key, and is still judged as the click."""
        gate, obs, element = self._gate, judged.obs, judged.element
        match action.kind:
            case Kind.LOOK:
                gate.click_at(judged, point)
            case Kind.DOUBLE_CLICK:
                gate.double_click(judged, element, point)
            case Kind.OPEN if element is None:
                gate.open(judged, judged.goal, judged.browser)
            case Kind.CLICK if element.unshown:
                click_all.select_and_close(self, judged)
            case Kind.CLICK | Kind.OPEN:
                gate.click(judged, element)
            case Kind.KEY:
                gate.key(judged, action.text)
            case Kind.SCROLL:
                by = scrolling.distance(self.desktop, obs, element, action.screens)
                gate.scroll(judged, action.direction, element or main_text(obs), by)
            case Kind.TYPE if element is None:
                self._press_letters(judged)
            case Kind.TYPE:
                self._type(judged)

    def _scroll(self, judged: Judged) -> scrolling.Went | None:
        """To a place, or by a distance, in the part that `element` is in, or in the main part: the dialog when one is in
        front. None, with nothing sent, for a distance where it can't be read how far the part is scrolled: then it goes
        by the wheel as before, in `_send`."""
        action, obs, element = judged.action, judged.obs, judged.element
        part = element or scrolling.anchor(obs)
        if part is None and action.percent is None:
            return None
        if part is None:
            raise DesktopError("there is no page here that can be scrolled to a place. Use scroll instead")
        main = element is None and scrolling.is_main(obs, part)

        def may() -> bool:
            return self.desktop.window_key() == obs.window_key and self._may_scroll(obs)

        move = partial(self._gate.move, judged)

        if action.percent is not None:
            went = scrolling.go_to(self.desktop, move, part, action.percent / 100, main, may)
        elif (went := scrolling.go_by(self.desktop, move, part, action.screens, action.direction == "down", main,
                                       may)) is None:
            return None
        goal = action.percent if action.percent is not None else f"{action.direction} {action.screens or 'usual'}"
        self._trace.write("scroll", goal=goal, ways=went.ways, seconds=round(went.seconds, 2),
                          before=round(went.before.share * 100, 1),
                          after=None if went.after is None else round(went.after.share * 100, 1), rounds=went.rounds,
                          grows=went.grows)
        return went

    def _slide(self, judged: Judged, element: Element, did: str) -> tuple[str, str]:
        """What to say was done, by the value the slider has afterwards, and what is unclear about it."""
        to, share = slider_goal(judged.action.text, element)
        what = did.removeprefix("Set ")
        try:
            now = self._gate.set_slider(judged, element, to, share)
        except Uncertain as error:
            return f"Tried to set {what}", str(error)
        if now is None:
            return f"Set {what}, but could not check it", "its value can't be read"
        if share:
            return f"{did} (it says {number(now)})", "it doesn't tell its range"
        whole = element.high - element.low if element.low is not None else 0
        if abs(now - to) <= whole / 1000 + 1e-3:
            return did, ""
        if abs(now - to) <= whole / 100:
            return f"{did} (it is at {number(now)})", ""
        return f"Tried to set {what}, but it is at {number(now)}", f"it is at {number(now)}, not {judged.action.text}"

    def _press_letters(self, judged: Judged) -> None:
        obs, enter = judged.obs, Action(Kind.KEY, text="return")
        # A yes to the letters with Return covers what Return would do there now, not what the letters may open.
        covered = self._question(enter, obs, None)
        self._gate.type_keys(judged, judged.action.text)
        if not judged.action.submit:
            return
        now = self._observe()
        if (_place_of(now) != _place_of(obs) or now.focused and now.focused.editable
                or _name(now.focused) != _name(obs.focused)):
            raise NoReturn("the letters opened something, so look first")
        try:
            self._gate.key(Judged(enter, now, approved=covered), "return")
        except (DesktopError, Uncertain) as error:
            raise NoReturn(str(error)) from error

    def _type(self, judged: Judged) -> None:
        action, obs, element, gate = judged.action, judged.obs, judged.element, self._gate
        written = action.text
        if not approval.replaces(action, element):
            written = (element.value or "") + action.text
            typing = judged
            try:
                if not element.focused:
                    gate.click(judged, element)
                    # Return is judged on its own, once the text is there.
                    typing = replace(judged, action=replace(action, submit=False), obs=self._has_keyboard(element, obs))
                    gate.caret_to_end(typing, element)
                self._add(typing)
            except Refused as error:
                if typing is judged:
                    raise
                raise NotTyped(str(error)) from error
        else:
            try:
                gate.set_text(judged, element, action.text)
            except Uncertain as error:  # what is in the field may be a mix, so it is not sent
                if action.submit:
                    raise NoReturn(str(error), verified=False) from error
                raise
        if action.submit:
            try:
                now = self._has_keyboard(element, obs, written)
                gate.return_after_typing(judged, now, [e for e in now.elements if self._is_filled(element, e, written)])
            except (DesktopError, Uncertain) as error:
                raise NoReturn(str(error)) from error

    def _add(self, judged: Judged) -> None:
        """To a longer text, which is never replaced."""
        try:
            self._gate.type_text(judged, judged.action.text)
        except (Paused, Uncertain) as error:  # a second try would add it twice
            raise HalfTyped(f"I was interrupted while adding text to {quote(judged.element.name or 'a field')}. "
                            "Please check what is there.") from error

    def _record_unverified_edit(self, obs: Observation, element: Element) -> None:
        place = _place_of(obs)
        if not any(p == place and self._same_edit_field(old, element)
                   for p, old in self._unverified_edits):
            self._unverified_edits.append((place, element))

    def _same_edit_field(self, a: Element, b: Element) -> bool:
        return self.desktop.same(a, b) or (a.role == b.role and _same_field(a, b))

    def _has_unverified_edit(self, obs: Observation, element: Element) -> bool:
        place = _place_of(obs)
        return any(p == place and self._same_edit_field(old, element)
                   for p, old in self._unverified_edits)

    def _has_keyboard(self, element: Element, obs: Observation, written: str | None = None) -> Observation:
        """Uncertain unless keys go to that field: a click or typing may have opened something else. A
        list of suggestions that took the focus is fine. `written`: what the field holds after typing."""
        now = self._observe()
        fields = [e for e in now.elements if e.focused and e.editable]
        if (now.window_key != obs.window_key or self._blocked_place(now)
                or any(e.secure for e in now.elements if e.focused)
                or fields and not any(_same_field(e, element) if written is None else self._is_filled(element, e, written)
                                      for e in fields)):
            raise Uncertain("something else has the keyboard now")
        return now

    def _is_filled(self, element: Element, now: Element, written: str) -> bool:
        """Whether `now` is the field that was typed into. Another one can come up in the same place, and the name of the
        same one can change, so what it holds decides. Its name does only when that can't be read."""
        if self.desktop.same(element, now):
            return True
        if not _same_field(element, now):
            return False
        if now.value is None:
            return _name(element) == _name(now)
        text = " ".join(written.split())
        return bool(text) and " ".join(now.value.split()).startswith(text)

    def _watch(self, before: Observation, now: Observation) -> None:
        """Nothing was done between these two looks, so what differs changes by itself."""
        old, new = ({(e.rect, _state(e)) for e in seen.elements} for seen in (before, now))
        came = [e for e in now.elements if (e.rect, _state(e)) not in old]
        said, says = ({word for e in seen.elements if e.role == "text" for word in _written(e)} for seen in (before, now))

        def changed(was: Element, e: Element) -> bool:
            if was.role != e.role or not was.rect.contains(*e.rect.center) or _state(was) == _state(e):
                return False
            # Texts that only moved, or that Chrome lists as one or as two, say nothing new.
            return e.role != "text" or not (says.issuperset(_written(was)) and said.issuperset(_written(e)))

        self._restless.append(((now.window_key, now.url), [
            (was.role, was.rect) for was in before.elements
            if (was.rect, _state(was)) not in new and any(changed(was, e) for e in came)]))

    def _changed_alone(self, window: str, url: str, role: str, x: float, y: float) -> tuple[int, int]:
        """How often what is there changed by itself, and how often this page was watched. A place and no handle: many pages
        make a new text for every tick of a clock."""
        looks = [places for page, places in self._restless if page == (window, url)]
        return sum(any(r == role and rect.contains(x, y) for r, rect in places) for places in looks), len(looks)

    def _same_screen(self, a: tuple, b: tuple) -> bool:
        """But for what keeps changing by itself. Once may be the late result of an action."""
        window, _, url, _ = a[0]
        return a[0] == b[0] and all(self._changed_alone(window, url, *place)[0] > 1 for place, _ in a[1] ^ b[1])

    def _reacted(self, clicked: Element | None, final: bool, before: Observation, now: Observation) -> bool | None:
        """Whether a click did more than what may come before its result: the focus moving, a clock ticking or, unless `final`,
        its own button turning off. None: only that, and the button is still off. The keyboard in another field is a result."""
        if _signature(before)[:4] != _signature(now)[:4]:
            return True
        field, was = now.focused, before.focused
        if field and field.editable and not (was and was.editable and _same_field(was, field)):
            return True

        def ticks(e: Element) -> bool:
            """Not after a single change, such as a late counter in a cart, once the text mostly stayed the same."""
            times, looks = self._changed_alone(now.window_key, now.url, e.role, *e.rect.center)
            return times > 0 and 2 * times >= looks

        old, new = ([e for e in seen.elements if e.role not in ("text", PICTURE) or not ticks(e)] for seen in (before, now))
        off = False
        if clicked is not None and clicked.enabled and not final:
            # A busy button may be called otherwise, so it is known by its handle first.
            same = next((e for e in new if self.desktop.same(clicked, e)), None) or several.find(self.desktop, clicked, before, now)
            if off := same is not None and not same.enabled:
                old = [e for e in old if e is not clicked and not self.desktop.same(clicked, e)]
                new = [e for e in new if e is not same]
        if clicked is not None and clicked.role == PICTURE:
            same = next((e for e in new if self.desktop.same(clicked, e)), None) or several.find(self.desktop, clicked, before, now)
            if same is None or same.selected != clicked.selected:
                return True
        # Chrome lists the same words as one text or as two from one look to the next.
        words = [[w for e in seen if e.role == "text" for w in _written(e)] for seen in (old, new)]
        rest = [[_state(replace(e, focused=False)) for e in seen if e.role not in ("text", PICTURE)] for seen in (old, new)]
        return True if words[0] != words[1] or rest[0] != rest[1] else None if off else False

    def _settle(self, before: Observation, opening: bool, still: float = 0,
                enough: Callable[[Observation], bool] | None = None, checked_for: float = 0,
                navigated: Callable[[Observation], bool] | None = None,
                reacted: Callable[[Observation], bool | None] | None = None) -> Observation:
        """Until two looks in a row agree and something changed, or nothing seems to come. `still`: seconds
        without any change that it takes. `enough`: whether the request can end with what one look shows; then no second
        one is needed. A new page also gets time to load, unless `navigated` says that its address is enough. `reacted`:
        whether something changed, when not every change counts. None: the clicked button is off, which gets it until BUSY."""
        patience, limit = (5.0, 10.0) if opening else (1.2, 4.0)
        patience = max(0, patience - checked_for)  # direct control reads already waited for this change
        start, last, old = time.monotonic(), None, _signature(before)
        since = calm_since = start  # of the last change, and of the last one that was more than a clock
        looks, looking, said, rule = 0, 0.0, 0, ""
        asked, silent = False, None  # a page was asked for, and since when the browser says nothing about it
        there = None  # since when the new page shows, loaded, with its main content empty or the old one
        # A targeted result can be ready on the first frame. Space full reads further apart,
        # counting time spent in accessibility calls toward the next interval.
        delay = 0.06 if enough else 0.12
        began = start
        while True:
            self.desktop.stop.wait(max(0.02, delay - (time.monotonic() - began)))
            delay = min(0.24, delay * 2)
            began = time.monotonic()
            now = self._observe(patient=False)
            took = time.monotonic() - start
            looks, looking, said = looks + 1, looking + time.monotonic() - began, said + bool(now.loading or now.browser_loading)
            calm = last is not None and _nearly(last, now)
            if not calm:
                calm_since = time.monotonic()
            if last is not None and _signature(last) != _signature(now):
                since = time.monotonic()
            coming = _coming(before, last or now, now, time.monotonic() - calm_since) if took < LOADING else ""
            here = now.window_key == before.window_key and not now.dialog and not _new_address(before, now)
            if now.loading or now.browser_loading:
                asked, silent = asked or here and not before.loading and not before.browser_loading, None
            elif asked and here and now.loading is None:  # while Chrome swaps the pages, for about 0.2
                silent = silent or began
                coming = "no answer yet" if took < LOADING and time.monotonic() - silent < FILLING else ""
            else:
                silent = None
            if took < LOADING and _unfilled(before, now):
                there = there or began
                coming = coming or ("old content" if time.monotonic() - there < FILLING else "")
            if now.address is Address.UNREADABLE:
                # The address and page share a clock. A second observe_page wait would start over.
                held = "address" if took < PAGE_PATIENCE and (self.never.sites or now.window_key != self._silent) else ""
                if not held:
                    self._silent = now.window_key
            elif navigated and navigated(now):
                held, rule = "", "enough"
            elif coming:
                held = coming
            elif enough and enough(now):
                held, rule = "", rule or "enough"
            elif enough and took < (patience if opening else 0.4) and not now.dialog and not self._blocked_place(now):
                # An early focus change can settle before the click takes effect.
                held = "destination" if opening else "first look"
            elif not calm:
                held = "changing" if last else "first look"
            elif time.monotonic() - since < still:
                held = "keys"
            else:
                changed = reacted(now) if reacted else _signature(now) != old
                held = "" if changed or _moved(before, now) or took > (BUSY if changed is None else patience) else "nothing new"
            rule = held or rule
            if not held or took >= limit and not coming and held != "address":
                acting, self._sent = None if self._sent is None else round(start - self._sent, 3), None
                if not self._blocked_place(now):
                    self._trace.write("wait", acting=acting, seconds=round(time.monotonic() - start, 3), looks=looks,
                                      looking=round(looking, 3), loading=None if now.loading is None else said,
                                      things=_on_page(now), texts=now.texts, rule=rule)
                return now
            last = now

    # --- telling ------------------------------------------------------------------------------------

    def _note(self, text: str) -> None:
        text, self._hint, self._reading = text + self._hint, "", None
        if self._read:
            self._pages, self._read = keep(self._pages, self._read), None
        self._turns.append((self._answer, text))
        self._trace.write("result", text=text)

    def _told(self, status: str, why: str, then: str = "") -> Outcome:
        """Why it stopped, after what was done before that, because that stays done."""
        return self._ended(status, then + why, problem=why) if self._did else Outcome(status, why)

    def _told_did(self, last: int = 2, *, for_model: bool = False) -> str:
        """Everything that was done, or, when that is a lot, how much of what, the `last` ones and those
        that did not go as they should."""
        if len(self._did) <= ALL_TOLD:
            return _joined(self._did, for_model=for_model)
        counts = Counter(DONE.get(d.kind, d.kind) for d in self._did)
        said = ", ".join(f"{what} {'once' if n == 1 else 'twice' if n == 2 else f'{n} times'}"
                         for what, n in counts.items())
        told = f"Did {len(self._did)} actions: {said}. Last: {_joined(self._did[-last:], start=1, for_model=for_model)}"
        for group in (d for d in self._did[:-last]
                      if d.kind in (Kind.CLICK_ALL, Kind.SET_CHECKED_MANY)):  # its names are never left out
            told += f" {group.model or group.text if for_model else group.text}."
        if unclear := [d for d in self._did[:-last]
                       if not d.clear and d.kind not in (Kind.CLICK_ALL, Kind.SET_CHECKED_MANY)]:
            more = f" and {len(unclear) - 2} more" if len(unclear) > 2 else ""
            told += f" Please check: {_joined(unclear[:2], start=1, for_model=for_model)[:-1]}{more}."
        return told

    def _ended(self, status: str, extra: str = "", answer: str = "", problem: str | None = None) -> Outcome:
        """The message is made from what was done, never from what the model claims. Its answer to a
        question stays apart from that. The reason is the message without the actions, for the panel.
        `problem`: what of `extra` belongs in the reason, by default all of it."""
        did = self._told_did()
        if (self._unverified_doubles or self._unverified_edits) and status == "done":
            status = "unverified"
        missed, added = self._missed, []
        if missed is not None:
            if status == "done":
                status = "unverified"
                added.append(missed)
            elif status == "unverified" and not extra:
                added.append(missed)
        if status == "done" and self._doubt:
            status = "unverified"
            added.append(self._doubt)
        # A group says itself what it saw, one by one.
        if (did and not self._sure and not any([extra, *added]) and status == "unverified"
                and self._did[-1].kind not in (Kind.CLICK_ALL, Kind.SET_CHECKED_MANY)
                and self._did[-1].clear):  # one that didn't go as it should says so itself
            added.append("I could not see that it changed anything.")
        reason = " ".join(filter(None, [extra if problem is None else problem, *added]))
        if status == "unverified" and not reason and self._did:
            # Then only the action itself says what went wrong.
            last = self._did[-1]
            if not last.clear or last.kind in (Kind.CLICK_ALL, Kind.SET_CHECKED_MANY):
                reason = _joined([last])
            elif missed == "":  # an earlier scroll that moved the page and missed
                reason = _joined([d for d in self._did if not d.clear][-1:])
        if not did and not answer:
            did = "I didn’t do anything."
            reason = " ".join(filter(None, [did, reason]))
        if status == "unverified" and not reason and not answer:
            reason = NOT_SURE
        return Outcome(status, " ".join(filter(None, [did, extra, *added])), answer=answer, reason=reason)


ALL_TOLD = 6  # actions that are told one by one
NOT_SURE = "I’m not sure it worked."  # when there is nothing more to say about it
DONE = {Kind.CLICK: "clicked", Kind.DOUBLE_CLICK: "double-clicked", Kind.LOOK: "clicked", Kind.TYPE: "typed",
        Kind.KEY: "pressed keys", Kind.OPEN: "opened something", Kind.SEARCH_WEB: "searched the web",
        Kind.SCROLL: "scrolled", Kind.SCROLL_TO_TEXT: "scrolled", Kind.SLIDE: "set a slider", Kind.CLICK_ALL: "clicked several",
        Kind.SET_CHECKED: "set a checkbox",
        Kind.SET_CHECKED_MANY: "set checkboxes", Kind.SELECT_OPTION: "selected an option", Kind.QUIT: "closed an app"}
AGAIN = ". You did the same on this same screen before, so you may be going in circles"
REPEATED = ("You chose the same action again, but it changed nothing the last time. It was not repeated. "
            "Use answer, or do something else")
REPEATED_CLOUD = ("You chose the same action again, but it changed nothing the last time. It was not repeated. "
                  "Try another way, answer the question, or ask for help")
DOUBLE_CLICKED = "I haven’t confirmed the previous double-click on this item. Check what opened or do something else"
UNVERIFIED_EDIT = "I haven’t confirmed the previous edit in this field. Check what is in it or do something else"


CHANGED = "The screen changed before it could be done, so nothing was done"
SEVERAL_FIT = ("Several things there look the same and could not be told apart, so nothing was done. "
               "Choosing the same one again won't help. Try another way")
OFF_LIMITS = "what is at that spot is off limits"
NO_PICTURE = ("a picture of this window could show something that is off limits. Choose from the list. "
              "If a menu is open, close it first")
# For the user, as it ends the request.
NO_SCREENSHOT = ("a screenshot could show something that is off limits, so I took none. If a menu is open, close it "
                 "and try again.")
ATTACHED = "Took a screenshot. It comes with the next screen only"
NOT_ATTACHED = ("Took a screenshot, but the screen may have changed since, so you did not get to see it. Take another one "
                "if you still need it")


READING = "Read more of the page. Its text is kept until the request ends, unless it has to make room for other pages"
NOT_READ = "The page changed before more of it could be read, so you did not get its text"


def _answer_text(text: str) -> str:
    """Some services ignore maxLength. Keep whole sentences, including any closing quotes."""
    text = clean(text, len(text)).strip()
    if len(text) <= LONGEST_ANSWER:
        return text
    ends = (m.end() for m in re.finditer(r"""[.!?。！？]["'”’)]*(?=\s|$)""", text) if m.end() <= LONGEST_ANSWER)
    end = max(ends, default=0)
    return text[:end] if end else clean(text, LONGEST_ANSWER)  # a long list may have no full stop at all


def _place_of(obs: Observation) -> tuple:
    return obs.window_key, obs.app_id, obs.url, obs.dialog, obs.window_dialog


def _screenshot_place(obs: Observation) -> tuple:
    return (*_place_of(obs), obs.window, obs.address)


def _name(e: Element | None) -> tuple | None:
    return (e.role, e.name, e.secure) if e else None


def _near(a: Element, b: Element) -> bool:
    return (abs(a.rect.center[0] - b.rect.center[0]) <= SAME_SPOT
            and abs(a.rect.center[1] - b.rect.center[1]) <= SAME_SPOT)


def _valid_rect(rect: Rect) -> bool:
    return (all(map(math.isfinite, (rect.x, rect.y, rect.w, rect.h)))
            and rect.w > 0 and rect.h > 0
            and all(map(math.isfinite, rect.center)))


def _center_offsets(a: Element, b: Element) -> tuple[float, float]:
    ax, ay = a.rect.center
    bx, by = b.rect.center
    return abs(bx - ax), abs(by - ay)


def _readable_for_recheck(element: Element, obs: Observation) -> bool:
    return (obs.address is not Address.UNREADABLE
            and (not element.page or obs.address is Address.OTHER
                 or obs.address is Address.WEBSITE and bool(obs.url)))


def _button_places(obs: Observation, peers: list[Element]) -> dict[int, list[tuple]]:
    """Describe same-name buttons by area and what they belong to, without relying on observation-local IDs."""
    ids = {e.id for e in peers}
    places: defaultdict[int, list[tuple]] = defaultdict(list)
    areas_by_id: defaultdict[int, list[str]] = defaultdict(list)
    for area in obs.areas:
        for i in ids.intersection(area.entries):
            areas_by_id[i].append(area.name)
    owners = Surroundings(obs)
    for e in peers:
        owner = owners.of(e)
        area_names = areas_by_id.get(e.id) or ([""] if owner is not None else [])
        for area_name in area_names:
            if owner is not None:
                places[e.id].append((area_name, owner.title, owner.details))
            else:
                places[e.id].append((area_name,))
    return places


def _button_state(e: Element) -> tuple:
    return _state(e), e.enabled, e.editable, e.search


def _target_drift(element: Element, fresh: Observation) -> dict[str, float]:
    same = [e for e in fresh.elements if _name(e) == _name(element)]
    offsets = (_center_offsets(element, e) for e in same)
    nearest = min((delta for delta in offsets if all(map(math.isfinite, delta))), key=max, default=None)
    stats: dict[str, float] = {"same_name_candidates": len(same)}
    if nearest is not None:
        stats.update(nearest_center_dx=round(nearest[0], 2), nearest_center_dy=round(nearest[1], 2))
    return stats


def _same_field(a: Element, b: Element) -> bool:
    """Search boxes grow when they are used, so the name or the place is enough."""
    return _near(a, b) or bool(a.name) and _name(a) == _name(b)


def _target(action: Action, obs: Observation) -> Element | None:
    return obs.by_id(action.id) if action.id is not None else None


def _double_click_name(element: Element) -> str:
    return re.sub(r"\.app$", "", element.name.strip(), flags=re.IGNORECASE)


def _matches_double_click(action: Action, element: Element) -> bool:
    """Use its own name, never the name of a nearby control or container."""
    said = _words(action.text)
    wanted = said - NOT_ITEM_NAMES or said
    return bool(wanted) and any(wanted <= _words(name) for name in (element.name, _double_click_name(element)))


def _joined(did: list[Did], start: int = 0, *, for_model: bool = False) -> str:
    """`start`: 1 when it goes on after other words."""
    texts = [d.model or d.text if for_model else d.text for d in did]
    told = ", then ".join(t if i == 0 else t[:1].lower() + t[1:] for i, t in enumerate(texts, start))
    return told and f"{told}."


def _step(action: Action, target: Element | None) -> tuple:
    """The same action, however the model words a click."""
    at = action.id
    if target and all(map(math.isfinite, target.rect.center)):
        at = (target.role, target.name, *map(round, target.rect.center))
    said = "" if action.kind == Kind.CLICK or action.kind == Kind.DOUBLE_CLICK and target else action.text
    return (action.kind, at, said, action.url, action.direction, action.submit, action.picks, action.screens,
            action.percent, action.checked, str(action.marks), action.highlight, action.engine)  # the last three: `scroll_to_text`, `search_web`


def _things(obs: Observation) -> tuple[tuple, frozenset]:
    """A screen, to compare with another: the window, and what is where."""
    states = set()
    for element in obs.elements:
        x, y = element.rect.center
        if math.isfinite(x) and math.isfinite(y):
            states.add(((element.role, round(x), round(y)), _state(element)))
    return (obs.window_key, obs.window, obs.url, obs.dialog), frozenset(states)


def _check_keys(text: str, obs: Observation) -> None:
    """Letters without a field are for the window itself. DesktopError when they would go elsewhere."""
    if obs.focused and obs.focused.editable:
        raise DesktopError(f"the field {quote(obs.focused.name)} has the keyboard. Use its number, or click "
                           "somewhere else first")
    if not text or len(text) > LONGEST_KEYS or not text.isprintable():
        raise DesktopError("without a field only a word or a few characters can be typed")


def slider_goal(text: str, slider: Element | None) -> tuple[float, bool]:
    """The value to set and whether it is a part of the track, for a slider that doesn't tell its range."""
    if slider is None or slider.role != "slider":
        raise DesktopError("that is not a slider")
    said = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(%|percent)?", text.strip())
    if not said:
        raise DesktopError("a slider needs a number or a percentage")
    value, low, high = float(said[1]), slider.low, slider.high
    if said[2]:
        if not 0 <= value <= 100:
            raise DesktopError("a percentage goes from 0 to 100")
        return (value / 100, True) if low is None else (low + value / 100 * (high - low), False)
    if low is not None and not low <= value <= high:
        raise DesktopError(f"it goes from {number(low)} to {number(high)}")
    return value, False


def _is_browser(app: AppRef, never: Never) -> bool:
    """Not one that is off limits: some terminals can show websites."""
    return app.browser and not approval.blocked_app(app, never)


def _only_the_way_there(app: AppRef, name: str, url: str, never: Never) -> bool:
    """The model names the browser when it means the site: ("Safari", "wikipedia.org"). An address that
    is about the browser itself was made up: ("Google Chrome", "google.com/chrome")."""
    try:
        return (_is_browser(app, never) and not all(word in url.casefold() for word in plain(name).split())
                and "://" in open_target(url))
    except ValueError:
        return False


def _spotlight_ready(obs: Observation) -> bool:
    field = obs.focused
    return bool(obs.app_id == "com.apple.Spotlight" and not obs.secure_input and field and field.search
                and field.editable and field.enabled and not field.secure)


def _offers(field: Element) -> bool:
    """Whether a field may still answer with things to choose from, or is there to be sent."""
    return field.role == "combobox" or field.search or bool(field.popup) or field.expanded is not None


def _usage(model: Model | None) -> dict[str, int | float]:
    """What the service counted for the last answer, for the trace: numbers only, never words."""
    usage = getattr(model, "last_usage", None)
    if not isinstance(usage, dict):
        return {}
    return {key: value for key, value in usage.items() if isinstance(value, (int, float)) and key not in ("t", "kind")}


def _finished(action: Action, element: Element | None, before: Observation, after: Observation) -> bool:
    """Whether the model's word that this was the last action holds without another look. False when in
    doubt: that only costs time."""
    if action.kind == Kind.LOOK:
        return False
    if action.kind == Kind.TYPE and element is None:
        return False  # what the letters did has to be seen
    if element is not None and element.editable and not action.submit:
        return False  # what is in a field usually still has to be sent
    if action.kind == Kind.CLICK and _place_of(before) == _place_of(after) and before.window == after.window:
        # A clock or counter elsewhere on the page isn't evidence that a click worked.
        # An unrelated control changing enabled state isn't either; the clicked control disabling itself
        # is checked by identity in `Agent._disabled`.
        def controls(obs: Observation) -> list[tuple]:
            return [(e.role, e.name, e.checked, e.selected, e.open_state is True,
                     None if e.editable or e.secure else e.value) for e in obs.elements if e.role not in ("text", PICTURE)]
        if controls(before) == controls(after):
            return False
    return _outside_fields(after) != _outside_fields(before)


def missed_words(said: str, found: Element | None, obs: Observation, point: tuple[float, float]) -> str:
    """Sight always points at something. Why it may be the wrong thing: what was looked for is written in view, or is a text
    of the page further on, but what was clicked has half of its words or fewer in its name. "" when in doubt, and when the
    click was on the words themselves: a button may be called otherwise than it reads."""
    wanted = _words(said) - NOT_NAMES
    if not wanted or found is None or not found.name.strip():
        return ""
    owner = surround_of(found, obs)
    called = _words(" ".join([found.name, found.value or "", found.context, owner.title if owner else ""]))
    if len(wanted & called) * 2 > len(wanted):
        return ""
    written = [e for e in obs.elements if any(h.whole for h in spans.find([e.full or e.name], said))]
    further = obs.column is not None and any(_calls(said, p.text) for p in obs.column.passages)
    if not (written or further) or any(e.rect.contains(*point) for e in written):
        return ""
    return f"I looked for {quote(said)}, but what I clicked is called something else."


def _out_of_view(said: str, found: Element | None, obs: Observation) -> str:
    """Sight always points at something. "up" or "down" when that is called nothing like what was looked for, and the page has
    these very words out of view."""
    wanted = _words(said) - NOT_NAMES
    if not wanted or found is None or not found.name.strip() or obs.column is None or (
            wanted & _words(f"{found.name} {found.value or ''} {found.context}")):
        return ""
    if any(h.whole for e in obs.elements for h in spans.find([e.full or e.name], said)):
        return ""
    sides = {p.where for p in obs.column.passages if any(h.whole for h in spans.find([p.text], said))}
    return "down" if "below" in sides else "up" if "above" in sides else ""


def means_named(said: str, target: Element | None, obs: Observation, ids: frozenset[int]) -> Element | None:
    """The model says exactly what one thing on the list is called, but gives the number of something that is
    called nothing like it: the thing it says."""
    wanted = _words(said) - NOT_NAMES
    if target is None or target.nameless or not wanted or (
            wanted & _words(f"{target.name} {target.value or ''} {target.context}")):
        return None
    if (owner := surround_of(target, obs)) and wanted & _words(" ".join([owner.title, *owner.details])):
        return None
    found = [e for e in obs.elements if e.id in ids and not e.closes and plain(e.name) == plain(said)]
    return found[0] if len(found) == 1 else None


def _calls(said: str, name: str) -> bool:
    """Whether this is the whole name, or all of it up to where one of the two was cut short."""
    a, b = plain(said), plain(name)
    cut = [text.rstrip().endswith(("…", "...")) for text in (said, name)]
    return bool(a) and (a == b or cut[0] and b.startswith(a) or cut[1] and a.startswith(b))


def _words(text: str) -> set[str]:
    return set(plain(text).split())


def _place(action: Action, tab: Element | None, goal: AppRef | str) -> str:
    if tab is not None:
        return f"the tab {quote(tab.name)}"
    if isinstance(goal, AppRef):
        return goal.name
    site = plain(action.text).replace(" ", "") in host(goal)
    return f"{action.text} ({host(goal)})" if site else host(goal)


def _state(e: Element) -> tuple:
    # Only "open" is compared: it comes with every reading, while "closed" is missing when there was no time to ask.
    return (e.role, e.name, None if e.secure else e.value, e.checked, e.selected, e.open_state is True, e.focused,
            e.enabled, e.full)


def _written(e: Element) -> list[str]:
    return (e.full or e.name).split()


def _signature(obs: Observation) -> tuple:
    return (obs.window_key, obs.window, obs.url, obs.dialog, *map(_state, obs.elements))


def _on_page(obs: Observation) -> int:
    return sum(e.page and e.role != PICTURE for e in obs.elements)


def _coming(before: Observation, last: Observation, now: Observation, calm: float) -> str:
    """Why more of a new page is to be expected, or "". `last`: the look before this one, `calm`: seconds without a change.
    Never for a page that was there before, however long it goes on loading, or when the browser doesn't tell."""
    if now.loading is None and not now.browser_loading:
        return ""
    new = _new_address(before, now)
    small = _on_page(now) < THIN
    # Chromium's tab can stay busy with subframes after the main page has arrived.
    # Use this sign only for an apparent navigation that is still showing the old page.
    waiting_for_answer = ((now.browser_loading or last.browser_loading and last.window_key == now.window_key)
                          and not before.browser_loading and not now.dialog and before.url == now.url
                          and before.window_key == now.window_key and not _was_open(before, now))
    if now.loading or last.loading or waiting_for_answer:  # the list can be a moment behind "loaded"
        if not new:
            if before.loading:
                return ""
            # A same-address refresh may have replaced the results while background requests continue.
            # An unchanged page or a ticking counter still says nothing about the navigation.
            if not small and calm >= PART:
                old = {(e.role, e.name) for e in before.elements if e.page and e.role != PICTURE}
                fresh = {(e.role, e.name) for e in now.elements if e.page and e.role != PICTURE}
                if len(fresh - old) >= THIN:
                    return ""
            return "no answer yet"
        return "loading, small" if small else "loading" if calm < PART else ""
    small = small and (now.texts is None or now.texts < MANY_TEXTS)  # only now: while it loads, a long menu may be all there is
    return "small" if new and small and calm < FILLING and not _was_open(before, now) else ""


def _new_address(before: Observation, now: Observation) -> bool:
    return bool(now.url) and now.url.partition("#")[0] != before.url.partition("#")[0]


def _unfilled(before: Observation, now: Observation) -> bool:
    """Whether the main content of a new page is still empty or the one from before: a page that stays changes its address first
    and its content later. False when the main content can't be told apart from the rest."""
    if now.loading is not False or now.dialog or not _new_address(before, now) or not _things_in(now, BESIDE) or _was_open(before, now):
        return False
    # What was beside it before doesn't count: with an empty main content the menu may be taken for it.
    menu = set(_things_in(before, BESIDE))
    old, new = ([t for t in _things_in(obs, ("main content",)) if t not in menu] for obs in (before, now))
    old_texts = {_said(name) for role, name in old if role == "text"}
    if any(_new_text(name, old_texts) for role, name in new if role == "text"):
        return False
    was, things = ([t for t in found if t[0] not in ("text", PICTURE)] for found in (old, new))
    if not things:
        return (now.texts or 0) < MANY_TEXTS
    it = iter(was)
    return all(t in it for t in things)


def _things_in(obs: Observation, names: tuple[str, ...]) -> list[tuple[str, str]]:
    """Page controls and texts in these areas."""
    by_id = {e.id: e for e in obs.elements if e.page}
    found: list[tuple[str, str]] = []
    for area in obs.areas:
        if area.name not in names:
            continue
        for entry in area.entries:
            if (e := by_id.get(entry)) and e.name.strip():
                found.append((e.role, e.name))
    return found


def _said(text: str) -> str:
    """A text without its digits, so that a ticking clock or counter stays the same."""
    return re.sub(r"\d+", "", text)


def _new_text(name: str, old_texts: set[str]) -> bool:
    """Whether `name` is real new text, not a ticking clock or counter or a short "Loading…"."""
    if _said(name) in old_texts:
        return False
    words = re.findall(r"[^\W\d_]{2,}", name)
    return len(words) >= 2 and (not name.rstrip().endswith(("…", "...")) or len(words) >= 6)


def _was_open(before: Observation, now: Observation) -> bool:
    """Whether the tab in front was there before, behind another. Chrome adds to the names of those behind."""
    here = next((e.name for e in now.elements if e.role == "tab" and e.selected and not e.page), "")
    return bool(here) and any(e.role == "tab" and not e.selected and not e.page and e.name.startswith(here) for e in before.elements)


def _moved(a: Observation, b: Observation) -> bool:
    """Whether things that are on both screens are further up or down. One alone may be something else of the same name. Of
    several with one name, none may be where one was before."""
    was, now = defaultdict(list), defaultdict(list)
    for seen, places in (a, was), (b, now):
        for e in seen.elements:
            if not e.closes:
                places[e.role, e.name].append(e.rect.y)
    return sum(all(abs(y - old) > 3 for y in ys for old in was[name]) for name, ys in now.items() if name in was) > 1


def _asks(dialog: str) -> str:
    return f"A dialog came up, and I left it for you: {quote(dialog.rstrip('.'), 160)}."


def _outside_fields(obs: Observation) -> tuple:
    """Without what is in the fields, where the keyboard is, and enabled flags: a Return that did nothing
    changes focus/values, and an unrelated control disabling itself is not evidence for another action."""
    return _signature(replace(obs, elements=[
        replace(e, focused=False, enabled=True, value=None if e.editable else e.value) for e in obs.elements]))


def _nearly(a: Observation, b: Observation) -> bool:
    """Equal but for a clock or a counter."""
    one, two = _signature(a), _signature(b)
    return one[:4] == two[:4] and len(set(one) ^ set(two)) <= 2 + len(one) // 25


def _fields(obs: Observation) -> list[tuple[str, str | None]]:
    return [(e.name, e.value) for e in obs.elements if e.editable and not e.secure]


def _highlight_rect(action: Action, obs: Observation, element: Element | None) -> Rect | None:
    """Target rectangle to highlight, including main-page scroll anchors when no element id was given."""
    if element is not None:
        return element.rect
    if action.kind == Kind.SCROLL:
        anchor = scrolling.anchor(obs) or main_text(obs)
        return anchor.rect if anchor is not None else obs.window_rect
    return None


def _highlight_meta(action: Action, obs: Observation) -> dict[str, str]:
    """Animation kind (and scroll direction) carried on a highlight event."""
    if action.kind == Kind.TYPE:
        return {"action": "type"}
    if action.kind == Kind.SCROLL:
        direction = action.direction
        if action.percent is not None:
            if obs.position is not None:
                direction = "up" if action.percent / 100.0 < obs.position.share else "down"
            elif action.percent <= 0:
                direction = "up"
        return {"action": "scroll", "direction": direction}
    if action.kind == Kind.SLIDE:
        return {"action": "slide"}
    return {"action": "click"}


def _recheck_fields(obs: Observation) -> list[tuple]:
    return [(_name(e), e.context, e.native_id, e.page, e.enabled, e.focused, e.search,
             None if e.secure else e.value) for e in obs.elements if e.editable]


def changes(before: Observation, after: Observation, never: Never = approval.NO_LIST) -> str:
    """What an action changed on screen, in a line for the model."""
    if never.place(after):
        return "a window that the user has blocked is in front now"
    if approval.blocked_place(after):
        return f"{after.app} is in front now"
    if before.app_id != after.app_id or before.app != after.app:
        return f"{after.app} is in front now, window {quote(after.window)}"
    if after.dialog and after.dialog != before.dialog:
        return f"a dialog opened: {quote(after.dialog)}"
    if before.window != after.window or before.url != after.url:
        return f"the window shows {quote(after.window) if after.window else 'something else'} now"
    if before.dialog and not after.dialog:
        return "the dialog closed"
    old = set(map(_state, before.elements))
    new = [e for e in after.elements if _state(e) not in old and e.name.strip() and not e.closes]
    if new:
        said = {(e.role, e.name): len(e.full or e.name) for e in before.elements}
        return "changed on screen: " + ", ".join(  # a long text may have grown past where its name is cut
            _described(e) + (" is longer now" if len(e.full) > said.get((e.role, e.name), len(e.full)) else "")
            for e in new[:4])
    return "nothing visible changed" if _signature(before) == _signature(after) else (
        "some things disappeared from the screen")


def _described(e: Element) -> str:
    said = quote(e.name, 160 if e.role == "text" else 50)
    if not e.enabled:
        said += " is disabled"
    elif e.editable and e.value and not e.secure:
        said += f" contains {quote(e.value, 50)}"
    elif e.checked is not None:
        said += " is on" if e.checked else " is off"
    elif e.open_state:
        said += " is open"
    elif e.role == "slider" and e.value:
        said += f" is at {quote(e.value, 50)}"
    elif e.selected:
        said += " is selected"
    elif e.open_state is False:
        said += " is closed"
    return said


def _old_value(value: str | None) -> str:
    """One cleaned line for a control's old value, or "" when it could not be read."""
    if not value:
        return ""
    cleaned = " ".join(value.split())
    return cleaned if len(cleaned) <= 90 else cleaned[:89] + "…"


def _clicked_change(element: Element, obs: Observation, desktop: DesktopView, after: Observation | None = None) -> str:
    """For a cloud model: the old value of a confirmed toggle, option button or popup dropdown change. `after`: None when
    the control itself was read and has changed."""
    if element.secure or after is not None and _place_of(obs) != _place_of(after):
        return ""

    def state(e: Element) -> bool | None:
        if after is not None:
            found = several.find(desktop, e, obs, after)
            return found.checked if found else None
        with suppress(DesktopError, Uncertain):
            return desktop.control_state(e)
        return None

    if element.role == "checkbox" and element.checked is not None:
        if after is not None and state(element) is not (not element.checked):
            return ""
        old, new = ("on", "off") if element.checked else ("off", "on")
        return f"Set {name_of(element, obs)} to {new} from {old}"
    if element.role == "radio" and element.checked is False and element.name.strip():
        if after is not None and state(element) is not True:
            return ""
        # One that stayed selected belongs to another group.
        left = [e for e in _radio_peers(element, obs) if e.checked is True and state(e) is False]
        return _radio_change(element, obs, left[0]) if len(left) == 1 and left[0].name.strip() else ""
    if after is not None and element.role in ("menuitem", "row") and element.popup:
        boxes = [e for e in obs.elements
                 if e.role == "combobox" and not e.editable and not e.secure and e.popup == element.popup]
        if len(boxes) == 1 and (old := _old_value(boxes[0].value)):
            now_box = special.same_control(desktop, boxes[0], obs, after)
            if (now_box is not None and not now_box.secure and (new := _old_value(now_box.value))
                    and special.label(new) != special.label(old)):
                return f"Set {name_of(boxes[0], obs)} to {quote(new)} from {quote(old)}"
    return ""


def _radio_peers(element: Element, obs: Observation) -> list[Element]:
    """Other option buttons in the same group as `element`."""
    candidates = [e for e in obs.elements
                  if e.role == "radio" and e.id != element.id and not e.secure and e.page == element.page]
    by_id = {e.id: e for e in candidates}
    path = Surroundings(obs).paths.get(element.id) or ()
    for ancestor in reversed(path[:-1]):
        inside = _radios_under(ancestor, by_id)
        if inside:
            candidates = inside
            break
    return [e for e in candidates if e.context == element.context]


def _radios_under(line, by_id: dict[int, Element]) -> list[Element]:
    found: list[Element] = []
    stack = list(reversed(line.lines))
    while stack:
        node = stack.pop()
        if node.element is not None and node.element in by_id:
            found.append(by_id[node.element])
        stack.extend(reversed(node.lines))
    return found


def _radio_change(element: Element, obs: Observation, prev: Element) -> str:
    group = element.context.strip() or (named_around(element, obs).strip())
    if group:
        return f"Set {quote(group)} to {quote(element.name)} from {quote(prev.name)}"
    return f"Selected {quote(element.name)} from {quote(prev.name)}"

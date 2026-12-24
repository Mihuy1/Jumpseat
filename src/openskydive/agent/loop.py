"""Look, let the model pick one action, check it, do it, look again."""
from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from .. import listing, spans
from ..desktop.base import Desktop, observe_page
from ..desktop.grouping import main_text
from ..model.client import Garbled, Model, ModelError
from ..never import Never
from ..types import (
    Action,
    Address,
    AppRef,
    Capture,
    Column,
    DesktopError,
    Element,
    Event,
    Kind,
    Observation,
    Outcome,
    Passage,
    Paused,
    Stopped,
    Uncertain,
    number,
)
from ..ui.panel_text import clean
from . import approval, drawing, reveal
from .addresses import app_name, host, open_tab, open_target, plain, website
from .memory import Last, Memory, background
from .prompt import messages, not_complete, observation, parse, schema
from .tabs import hide
from .trace import SECRET, Trace, runs_dir
from .words import Phrase, item_of, phrase, quote

SAME_SPOT = 12  # points a target may drift while a question is open
STUCK = 5  # tries in a row that changed nothing visible, then the request ends
PATIENCE = 3.0  # seconds for a first answer; normal ones take up to 2.5, lost in thought it is 4 to 8
LONGEST_KEYS = 30  # characters typed without a field
MOVES = 3  # scrolls to bring a marked place into view: one, and two corrections
SEARCH = 1.5  # seconds to look through the rest of a long page for words to be shown
CALM = 0.6  # seconds without a change after keys without a field: games turn tiles over one by one


class HalfTyped(Exception):
    """Text was added in part. Nobody can tell how much, so the request ends."""


class Did(NamedTuple):
    """One thing that was done."""

    kind: str
    text: str
    clear: bool = True  # False: interrupted, or it did not work out as asked


class NoReturn(Uncertain):
    """The text was typed, but the Return after it was not sent."""


class Agent:
    def __init__(self, desktop: Desktop, model: Model, *, on_event: Callable[[Event], None],
                 confirm: Callable[[str], bool], dry_run: bool = False, mode: str = approval.SOME,
                 max_actions: int = 40, max_seconds: float = 300,
                 runs: Path | None = None, never: Never = approval.NO_LIST,
                 memory: Memory | None = None, draws: bool = False) -> None:
        self.desktop, self.model = desktop, model
        self.on_event, self.confirm, self.dry_run = on_event, confirm, dry_run
        self.mode = mode  # may be changed while a request runs
        self.max_actions, self.max_seconds = max_actions, max_seconds
        self.runs = runs or runs_dir()
        self.never = never  # apps and sites the user blocked
        self.memory = memory  # of the request before this one
        self.draws = draws  # somebody puts `Outcome.drawing` on the screen

    def run(self, request: str) -> Outcome:
        """Blocks until the request has ended. Stops through `desktop.stop`."""
        self._request = request
        self._turns: list[tuple[str, str]] = []  # the model's answers and what came of them
        self._did: list[Did] = []  # what was done, for the user
        self._idle = 0  # tries in a row that changed nothing visible
        self._tried: list[tuple[tuple, tuple]] = []  # each action and the screen it was done on
        self._revealed: set[str] = set()  # texts that were scrolled to when the model asked to look for them
        self._restless: Counter[tuple] = Counter()  # places that change by themselves, such as a clock
        self._letters: set[tuple] = set()  # where the user allowed letters without a field
        self._hint = ""  # for the next note
        self._sure = True  # the last action visibly did something
        self._doubt = ""  # why it may not be what was asked for; nothing later takes it back
        self._last: tuple[Action, tuple] | None = None  # changed nothing on this screen
        self._refused: tuple[Action, tuple] | None = None  # could not be done on this screen
        self._screen: Observation | None = None  # still fresh, from after the last action
        self._silent = ""  # a window whose page stayed unreadable: waited for once
        self._asked = self._denied = ""  # the question or the action it ended with
        self._marked = ""  # what was drawn, for the next request
        self._unfold = False  # the model was told that what it marked is folded away
        host = getattr(self.model, "host", "")
        self._before = self.memory.take(host, self.never) if self.memory else None
        self._start = time.monotonic()
        self._deadline = self._start + self.max_seconds
        self._trace = Trace(self.runs)
        if SECRET.search(request):
            self._trace.conceal()
        self._trace.write("request", request=request, mode=self.mode, remembers=self._before is not None)
        try:
            outcome = self._loop()
        except Stopped as stopped:
            outcome = Outcome("stopped", str(stopped))
        except ModelError as error:
            outcome = self._told("failed", str(error), "Then I had to stop. ")
        except (DesktopError, Uncertain, HalfTyped) as error:
            why = str(error)
            outcome = self._told("failed", why[:1].upper() + why[1:], "Then I had to stop. ")
        outcome.steps, outcome.seconds = len(self._did), time.monotonic() - self._start
        self._trace.write("outcome", status=outcome.status, message=outcome.message, answer=outcome.answer)
        self._trace.close()
        self._tried.clear()
        self._revealed.clear()
        self._remember(outcome, host)
        return outcome

    def _remember(self, outcome: Outcome, host: str) -> None:
        """Not the message: it may name what the user has blocked. Nothing of a refused request, as its
        words may name it too, and nothing when a password may be in it."""
        if self.memory and outcome.status != "refused" and not self._trace.concealed:
            did = " ".join(filter(None, [self._told_did(4), self._marked]))
            last = Last(self._request, did, outcome.status, outcome.answer, self._asked, self._denied)
            self.memory.keep(last, host, self.never)

    def _loop(self) -> Outcome:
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
        self._screen = None
        self._trace.write("paused")
        self._event("paused")
        since = time.monotonic()
        self.desktop.stop.wait_for_quiet()
        self._deadline += time.monotonic() - since

    def _event(self, kind: str, text: str = "", **data: object) -> None:
        self.on_event(Event(kind, text, data))

    def _observe(self, patient: bool = True) -> Observation:
        """The only way to the screen: without the tabs of blocked sites. A page that can't be read yet
        gets a moment: asking the model about a browser without its page costs more."""
        obs = self.desktop.observe()
        if (patient and obs.address is Address.UNREADABLE
                and (self.never.sites or obs.window_key != self._silent)):
            obs = observe_page(self.desktop, obs)
            if obs.address is Address.UNREADABLE:
                self._silent = obs.window_key
        if obs.secure_input or (obs.focused and obs.focused.secure):
            self._trace.conceal()
        return hide(obs, self.never)

    def _blocked_place(self, obs: Observation) -> str:
        return approval.blocked_place(obs, self.never)

    # --- one action -------------------------------------------------------------------------------

    def _turn(self) -> Outcome | None:
        """None: go on."""
        self.desktop.stop.check()
        obs = self._screen or self._observe()
        self._screen = None
        if time.monotonic() > self._deadline:
            return self._ended("unverified", "I stopped here because it took too long.")
        why = self._blocked_place(obs)
        self._event("status", f"Looking at {obs.app}" if obs.app else "Looking")
        action = self._decide(obs, why)
        self.desktop.stop.check()
        if action.kind == Kind.ASK:
            text = self._asked = action.text or "I’m not sure what you mean."
            return Outcome("needs_user", f"{why} {text}" if why else text)
        if action.kind == Kind.DONE:
            answer = clean(action.text, LONGEST_ANSWER).strip()
            if why:
                return (self._ended("unverified", why, answer) if self._did
                        else Outcome("done" if answer else "refused", why, answer=answer))
            if action.marks and self.draws and not self.dry_run:
                return self._drawn(action, obs, answer)
            sure = self._sure if self._did else answer
            return self._ended("done" if sure else "unverified", answer=answer)
        if len(self._did) >= self.max_actions:
            return self._ended("unverified", f"I stopped after {self.max_actions} actions.")
        if self._last == (action, _signature(obs)):
            if self._turns[-1][1] == REPEATED:
                return self._ended("unverified", "Nothing changed after that.")
            self._note(REPEATED)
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
            self._note(f"Tried to {phrase(action, obs, _target(action, obs)).ask}. "
                       f"Not possible, nothing was done: {error}")
            tried = action, _signature(obs)
            if self._refused == tried:  # once more may help, a third time doesn't
                self._last = tried
            self._refused = tried
            return None

    def _drawn(self, action: Action, obs: Observation, answer: str) -> Outcome | None:
        """Ends with marks on the screen, where things are now: the answer took a while. What was drawn is told by code
        alone. A page is only moved when the user asked to be shown something; marks on an answer are an extra."""
        show = action.show or not answer
        now, found, lost = self._same_place(obs), [], 0
        if now is not None:
            if show:
                now.column = self._column(now)
            found, lost = drawing.find(action.marks, self._shown, obs, now, self.desktop)
            if show and lost and now.column and (now.column.more_above or now.column.more_below):  # further on in a long page
                now.column = self._column(now, seconds=SEARCH)
                found, lost = drawing.find(action.marks, self._shown, obs, now, self.desktop)
        if show and now is not None and self._must_open(found):
            now = self._bring_fold(obs, now, found)
            found, lost = drawing.find(action.marks, self._shown, obs, now, self.desktop) if now is not None else ([], 0)
            if self._must_open(found):
                return self._open_first(found)
        changed = now is None
        if show and found:
            now, found, gone = self._bring(obs, now, found)
            lost, changed = lost + gone, now is None
            if now is not None and self._must_open(found):  # only now it could be seen that it is folded
                return self._open_first(found)
        ready = [f for f in found if f.shown]
        made = drawing.draw(ready, now, self.desktop) if ready and now is not None else None
        self._trace.write("drawing", marks=len(ready) if made else 0, lost=lost, changed=changed,
                          out_of_view=len(found) - len(ready))
        if made is None:
            if not show:
                return self._ended("done" if self._sure or not self._did else "unverified", answer=answer)
            why = ("The screen changed" if changed or ready else "It is folded away on the page" if any(f.folded for f in found)
                   else "I could not scroll to it" if found else "I could not find the place")
            why = f"{why}, so I drew nothing."
            return self._ended("unverified", why, answer) if self._did else Outcome("unverified", why, answer=answer)
        told, missing = _told_marks(ready, found, lost)
        self._marked = "Marked on the screen: " + ", ".join(quote(f.said, 60) for f in ready[:4]) + "."
        outcome = self._ended("unverified" if missing or self._did and not self._sure else "done", told, answer)
        if not self._did:
            outcome.message = told
        outcome.drawing = made
        return outcome

    def _must_open(self, found: list[drawing.Found]) -> bool:
        return any(f.folded for f in found) and not any(f.shown for f in found) and not self._unfold

    def _open_first(self, found: list[drawing.Found]) -> None:
        self._unfold = True
        self._note(f"Nothing was marked: {quote(next(f.said for f in found if f.folded))} is folded away. Scrolling "
                   'doesn\'t help. Open it first: click "show more", or use look for "show more" if that is not in the list. '
                   "Then answer with the marks again")

    def _bring_fold(self, obs: Observation, now: Observation, found: list[drawing.Found]) -> Observation | None:
        """Scrolls the page to the end of the fold that the marks are in, where "show more" is. Never to the text itself: that
        would scroll inside the fold, and "show more" out of it."""
        column = now.column
        element = next(f for f in found if f.folded).places[0].parts[0].element
        after = reveal.after_fold(element, column) if column else None
        if after is None or reveal.end_in_view(after.place, column.view):
            return now
        end = drawing.Place([drawing.Part(after.element)])
        if not drawing.measure(end, self.desktop, column):
            return now
        return self._bring(obs, now, [drawing.Found("box", "", [end])])[0]

    def _column(self, obs: Observation, element: Element | None = None, seconds: float = 0.25) -> Column | None:
        """The column of a page that an element is in, by default the one with the main text."""
        element = element or main_text(obs)
        try:
            return self.desktop.column(element, seconds) if element is not None and element.page else None
        except DesktopError:
            return None

    def _bring(self, obs: Observation, now: Observation, found: list[drawing.Found],
               ) -> tuple[Observation | None, list[drawing.Found], int]:
        """Scrolls until the marked places can be seen well. What is comfortably in view is left alone, and at the end of a
        page being readable is enough. Returns the screen, None if it is another one now, the marks where they are then, and
        how many are gone."""
        lands, wheel, gone = reveal.MIDDLE, False, 0
        for left in range(MOVES, -1, -1):
            movable = [f for f in found if not f.folded and f.places[0].parts[0].element.page]
            first = next((f for f in movable if not f.shown), movable[0] if movable else None)
            if first is None:
                break
            column = now.column
            if column is None or reveal.beside(first.rect, column.view):
                column = self._column(now, first.places[0].parts[0].element)
            if column is None:
                break
            together = reveal.group([f for f in movable if not reveal.beside(f.rect, column.view)], column.view)
            if not together:
                break
            box, ready = reveal.box(together), all(f.shown for f in together)
            if ready and reveal.comfortable(box, column.view):
                break
            far = reveal.distance(box, column.view)
            stone = reveal.stepping_stone(far, box, column, lands)
            if stone is None and ready or not left or not self._may_scroll(now):
                self._part_of_it(together, column)
                break
            moved = self._move(together[0], stone and stone[0], far, wheel)
            if abs(moved) < 3:
                if wheel:
                    self._part_of_it(together, column)
                    break
                wheel = True
            elif stone and not wheel:
                lands = min(1.0, max(0.0, (stone[1] - moved - column.view.y) / column.view.h))
            fresh = self._same_place(obs, scrolled=True)
            if fresh is None:
                return None, found, gone
            fresh.column = self._column(fresh)
            undone = False
            if not wheel and reveal.pushed(fresh.column):
                fresh, undone = self._fold_back(fresh), True
                if fresh is None:
                    return None, found, gone
            now, before = fresh, len(found)
            found = [f for f in found if all(drawing.measure(p, self.desktop, now.column) for p in f.places)]
            gone += before - len(found)
            for place in (p for f in found for p in f.places if undone and not p.shown):
                place.folded = True
        return now, found, gone

    def _fold_back(self, now: Observation) -> Observation | None:
        """Undoes it when a fold was scrolled inside, because it could not be seen before that the text was in one. By asking for
        its first text. None: another page is in front."""
        for _ in range(MOVES):
            top = reveal.pushed(now.column)
            if top is None or not self._may_scroll(now):
                break
            self._trace.write("action", action="Scroll the folded text back to its start")
            with suppress(DesktopError):
                self.desktop.reveal(top)
            self.desktop.stop.wait(0.3)
            fresh = self._same_place(now, scrolled=True)
            if fresh is None:
                return None
            fresh.column = self._column(fresh)
            now = fresh
        return now

    def _part_of_it(self, found: list[drawing.Found], column: Column) -> None:
        """Of something too tall for the window, what can be seen is marked."""
        view = column.view
        for place in (p for f in found for p in f.places if p.rect.h > reveal.FITS * view.h and not p.folded):
            if seen := [r for r in place.lines if r.y >= view.y and r.y + r.h <= view.y + view.h]:
                place.lines, place.shown = seen, True

    def _may_scroll(self, now: Observation) -> bool:
        """What goes for every other action."""
        self.desktop.stop.check()
        return not (len(self._did) >= self.max_actions or time.monotonic() > self._deadline
                    or approval.blocked(Action(Kind.SCROLL), now, never=self.never))

    def _move(self, target: drawing.Found, stone: Element | None, far: float, wheel: bool) -> float:
        """Scrolls once, and returns by how much the target moved up. The mouse is only used when nothing else helps."""
        part = target.places[0].parts[0]
        words = "Scroll to it", "Scrolling to it", "Scrolled to it"
        self._event("action", words[1])
        self._trace.write("action", action=words[0], by=round(far), wheel=wheel)
        self.desktop.stop.check()
        old = target.places[0].lines[0].y
        try:
            if wheel:
                self.desktop.scroll("down" if far > 0 else "up", part.element, by=abs(far))
            else:
                self.desktop.reveal(stone or part.element)
            now = self._come_to_rest(part, old)
        except Paused:
            self._did.append(Did(Kind.SCROLL, f"{words[2]} (interrupted)", False))
            self._note("Began to scroll to what was to be marked, but the user interrupted it")
            raise
        except (DesktopError, Uncertain):
            return 0.0
        if abs(old - now) >= 3 and not (self._did and self._did[-1].text == words[2]):
            self._did.append(Did(Kind.SCROLL, words[2]))
            self._sure, self._idle = True, -1
        return old - now

    def _come_to_rest(self, part: drawing.Part, old: float) -> float:
        """Where the words are once they have stopped moving, or when nothing seems to come."""
        start, last = time.monotonic(), None
        while True:
            self.desktop.stop.wait(0.07)
            written = self.desktop.written(part.element, part.words, part.last)
            look = None if written else self.desktop.look_at(part.element)
            now = written.lines[0].y if written else look[0].y if look else old
            took = time.monotonic() - start
            if now == last and (now != old or took > 0.5) or took > 1.5:
                return now
            last = now

    def _decide(self, obs: Observation, why: str) -> Action:
        """`why`: nothing in this window may be touched, so the model doesn't see it either."""
        more = listing.MORE if getattr(self.model, "host", "") else 0  # long texts in full, for a cloud model
        if more and not why:
            obs.column = self._column(obs)
        shown = listing.Listing("", frozenset()) if why else listing.describe(obs, more=more)
        self._shown = shown.ids
        private = bool(self.never.place(obs))
        seen = observation(obs, shown.text, why, private)
        began = time.monotonic()
        sliders = frozenset(e.id for e in obs.elements if e.role == "slider" and e.id in shown.ids)
        before = background(self._before) if self._before else ""
        for again in (False, True):  # one bad answer must not end a long request; nothing is done by asking
            # At "minimal" Flash-Lite sometimes gets lost in thought until it is cut off, also twice in a row. At "low"
            # that was not seen. The second time it may take as long as it needs: the connection may just be slow.
            how = {"thinking": "low"} if again else {"patience": PATIENCE}
            if again:
                self.desktop.stop.check()  # paused or stopped meanwhile: no second call that would be thrown away
            cloud = bool(getattr(self.model, "host", ""))
            try:
                answer = self.model.complete(messages(self._request, self._turns, seen, before, self.draws, cloud),
                                             schema(shown.ids, bool(why), sliders, self.draws, cloud), stop=self.desktop.stop, **how)
                action = parse(answer)
                break
            except (Garbled, ValueError) as error:
                bad = answer if isinstance(error, ValueError) else ""
                self._trace.write("decision", screen=seen, answer=bad, error=str(error),
                                  model_seconds=round(time.monotonic() - began, 2))
                if again:
                    if isinstance(error, Garbled):
                        raise
                    raise ModelError("The model gave an answer I can’t use.") from error
        seconds = round(time.monotonic() - began, 2)
        self._answer = not_complete(answer)
        target = _target(action, obs)
        if action.kind == Kind.CLICK and (means_further(action.text, obs) or means_other(action.text, target, obs)):
            action = Action(Kind.LOOK, text=action.text)
            target = None
        elif action.kind == Kind.CLICK and (named := means_named(action.text, target, obs, shown.ids)):
            action = replace(action, id=named.id)
            target = named
        elif action.kind == Kind.CLICK and (whole := means_item(action.text, target, obs, shown.ids)):
            action = replace(action, id=whole.id)
            target = whole
        secret = target is not None and target.secure
        # Words on the screen are no sign of a password: a "Pin" button or "Forgot password?" is common.
        if secret or SECRET.search(action.text):
            self._trace.conceal()
        self._trace.write("decision", app="" if private else obs.app, screen=seen, answer=answer,
                          model_seconds=seconds, tries=getattr(self.model, "tried", 1), blocked=why)
        if action.id is not None and action.id not in shown.ids and not secret:  # refused later
            raise ModelError("The model chose something that is not on the list.")
        return action

    def _perform(self, action: Action, obs: Observation) -> Outcome | None:
        """Everything that is sent to the computer goes through here."""
        element, point, goal = _target(action, obs), None, ""
        words = phrase(action, obs, element)
        if action.kind == Kind.TYPE and element is None:
            _check_keys(action.text, obs)
        elif action.kind == Kind.SLIDE:
            slider_goal(action.text, element)
        if action.kind == Kind.OPEN:
            element, goal = self._destination(action, obs)
            if element is not None and element.selected:
                self._note(f"{quote(action.text)} is the open tab already")
                self._did.append(Did("open", f"{quote(action.text)} was open already"))
                return None
            words = phrase(action, obs, place=_place(action, element, goal))
        elif action.kind == Kind.LOOK:
            # Before a picture is taken of it.
            if why := approval.blocked(action, obs, never=self.never):
                return self._told("refused", why)
            passage = means_further(action.text, obs)
            if passage and not self.dry_run and plain(action.text) not in self._revealed:  # once: it may not move
                self._revealed.add(plain(action.text))
                return self._scroll_to(action.text, obs, passage.element)
            capture = self._picture(action, obs)
            if capture is None:
                self._note(CHANGED)
                return None
            point = self.model.point(capture, action.text, stop=self.desktop.stop)
            element = self.desktop.element_at(*point)
            if self.never:
                seen = self._same_place(obs)
                if seen is None:  # the name found may be from there
                    self._note(CHANGED)
                    return None
                element = self._no_tab(element, point, seen)
            if element and element.secure:
                self._trace.conceal()
            if side := _out_of_view(action.text, element, obs):
                self._note(f"{quote(action.text)} is further {side} on the page, so it was not on the picture and nothing was "
                           "clicked. Scroll there first")
                return None
            words = phrase(action, obs, element)
        browser = self._browser(action, obs) if isinstance(goal, str) and goal else None
        if why := (approval.blocked(action, obs, element, goal, self.never)
                   or self._blocked_default(goal, browser)):
            self._trace.write("blocked", action=words.ask, why=why)
            return self._told("refused", why)
        if self.dry_run:
            return Outcome("unverified", f"Dry run, nothing was done. First action: {words.ask}.")
        if question := self._question(action, obs, element):
            began = time.monotonic()
            allowed = self.confirm(question)
            self._deadline += time.monotonic() - began
            self._trace.write("question", question=question, allowed=allowed)
            self.desktop.stop.check()
            if not allowed:
                self._denied = words.ask
                return Outcome("stopped", f"You didn’t allow it: {words.ask}")
        return self._act(action, obs, element, point, goal, browser, words, question)

    def _scroll_to(self, what: str, obs: Observation, element: Element) -> None:
        """A picture shows only what is in view, so what the page has further on is brought there instead. It gets a number
        then, and the model chooses it."""
        did = f"Scrolled to {quote(what)}"
        self._event("action", f"Scrolling to {quote(what)}")
        self.desktop.stop.check()
        self.desktop.reveal(element)
        self._trace.write("action", action=f"Scroll to {quote(what)}")
        self._did.append(Did(Kind.SCROLL, did))
        self._screen = self._settle(obs, False)
        self._sure, self._idle = True, -1
        self._note(f"{did}. Result: see the screen")

    def _question(self, action: Action, obs: Observation, element: Element | None) -> str:
        if self.mode == approval.NOTHING:
            return ""
        return approval.question(action, obs, element, _place_of(obs) in self._letters)

    def _destination(self, action: Action, obs: Observation) -> tuple[Element | None, AppRef | str]:
        """An open tab, a running app, an installed app, a website, in that order."""
        name = app_name(action.text)
        tab = None if self._blocked_place(obs) else open_tab(name, obs)
        if tab is not None:
            return tab, ""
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

    def _picture(self, action: Action, obs: Observation) -> Capture | None:
        """The window with the tabs of blocked sites covered. None when it changed meanwhile: it may
        show something else then, or the tabs moved, so nobody sees it."""
        before = self._same_place(obs)  # deciding took a while
        if before is None:
            return None
        if before.hidden is None:
            raise DesktopError(NO_PICTURE)
        self._event("status", f"Searching for {quote(action.text)} by sight")
        capture = self.desktop.capture(alone=True) if self.never else self.desktop.capture()
        after = self._same_place(obs)
        if after is None or not obs.hidden == before.hidden == after.hidden:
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

    def _still(self, action: Action, obs: Observation, element: Element | None,
               point: tuple[float, float] | None, goal: AppRef | str,
               question: str) -> tuple[Observation, Element | None] | None:
        """The screen and the target as they are right before input, or None when something the action
        depends on is different from what was decided and, with a `question`, approved."""
        if action.kind == Kind.OPEN and element is None:
            return obs, None  # doesn't depend on what is in front
        fresh = self._observe()
        if _place_of(fresh) != _place_of(obs):
            return None
        self._watch(obs, fresh)
        if (action.kind == Kind.KEY or action.kind == Kind.TYPE and element is None) and (
                _name(fresh.focused) != _name(obs.focused)):
            return None
        if point:
            now = self._no_tab(self.desktop.element_at(*point), point, fresh)
            if _name(now) != _name(element):
                return None
        elif element is not None:
            now = next((e for e in fresh.elements if _name(e) == _name(element) and _near(e, element)), None)
            if now is None:
                return None
        else:
            now = None
        if approval.blocked(action, fresh, now, goal, self.never):
            return None  # the next look says why
        if question and (_fields(fresh) != _fields(obs) or fresh.window != obs.window):
            return None
        if self._question(action, fresh, now) != question:
            return None  # it has to be asked about now, or about something else
        return fresh, now

    def _act(self, action: Action, obs: Observation, element: Element | None,
             point: tuple[float, float] | None, goal: AppRef | str,
             browser: AppRef | None, words: Phrase, question: str) -> Outcome | None:
        self._event("action", words.doing)
        if point:
            self._event("highlight", point=point)
        elif element is not None:
            self._event("highlight", rect=tuple(element.rect))
        self.desktop.stop.check()  # up to here a pause means that nothing was sent
        found = self._still(action, obs, element, point, goal, question)
        if found is None:
            self._note(CHANGED)
            return None
        self._tried.append((_step(action, _target(action, obs)), _things(obs)))
        # Judged by what was found by sight, before the screen is read again.
        missed = action.kind == Kind.LOOK and missed_words(action.text, element, obs, point)
        obs, element = found
        if approval.LETTERS in question:  # only when that is what the user was asked
            self._letters.add(_place_of(obs))
        self._trace.write("action", action=words.ask)
        unclear = ""
        try:
            if action.kind == Kind.SLIDE:
                did, unclear = self._slide(action, element, words.did)
                words = words._replace(did=did)
            else:
                self._send(action, obs, element, point, goal, browser)
        except Paused:
            self._did.append(Did(action.kind, f"{words.did} (interrupted)", False))
            self._sure = False
            self._doubt = self._doubt or missed
            self._note(f"{words.did}, but the user interrupted it, so it may be half done")
            raise
        except NoReturn as error:
            unclear = str(error)
            did = words.did.removesuffix(" and pressed Return")
            words = words._replace(did=f"{did}, but did not press Return")
        except Uncertain as error:
            unclear = str(error)
        self._did.append(Did(action.kind, words.did, not unclear))
        self._doubt = self._doubt or missed
        loose = approval.without_field(action, obs) or action.kind == Kind.KEY and approval.combo(action.text) == "return"
        try:
            after = self._settle(obs, action.kind == Kind.OPEN, CALM if loose else 0)
            if after.address is Address.UNREADABLE:
                empty, after = after, self._observe()
                if after.address is not Address.UNREADABLE:
                    after = self._settle(empty, False)  # the page has only begun to appear
        except Paused:
            self._sure = True  # it was sent; what it changed is on the next screen
            self._note(f"{words.did}. Result: see the screen")
            raise
        scrolled = action.kind == Kind.SCROLL and _moved(obs, after)
        same = _signature(after) == _signature(obs) and not scrolled
        self._last = (action, _signature(after)) if same else None
        self._sure = not same and not (unclear and action.kind == Kind.SLIDE)
        if not self._same_screen(_things(obs), _things(after)):
            self._idle = -1  # `_loop` adds one
        changed = changes(obs, after, self.never)
        if scrolled and _signature(after) == _signature(obs):
            changed = "it moved a little, and the same things are in view"
        changed += (f" (unclear: {unclear})" if unclear else "")
        if action.kind == Kind.CLICK and element is not None and element.editable:
            changed += ". It is a field: to write in it, use type"
        self._note(f"{words.did}. Result: {changed}")
        self._screen = after
        if action.last and not unclear and _finished(
                action, element, obs, after, self.never) and not (
                action.kind == Kind.OPEN and self._wants_more_than(f"{action.text} {words.did}")):
            return self._ended("done")
        return None

    def _wants_more_than(self, opened: str) -> bool:
        """The request has words that are not about what was opened: "the first post on Reddit". Holo
        often calls that complete once Reddit is open. Also those of a request that this one completes."""
        asked = self._before.request if self._before and self._before.asked else ""
        return bool(_words(f"{asked} {self._request}") - _words(opened) - OPENING)

    def _send(self, action: Action, obs: Observation, element: Element | None,
              point: tuple[float, float] | None, goal: AppRef | str,
              browser: AppRef | None) -> None:
        desktop = self.desktop
        match action.kind:
            case Kind.LOOK:
                desktop.click_at(*point, window_key=obs.window_key)
            case Kind.OPEN if element is None:
                desktop.open(goal, browser)
            case Kind.CLICK | Kind.OPEN:
                desktop.click(element)
            case Kind.KEY:
                desktop.key(action.text)
            case Kind.SCROLL:
                desktop.scroll(action.direction, main_text(obs))
            case Kind.TYPE if element is None:
                self._press_letters(action, obs)
            case Kind.TYPE:
                self._type(action, obs, element)

    def _slide(self, action: Action, element: Element, did: str) -> tuple[str, str]:
        """What to say was done, by the value the slider has afterwards, and what is unclear about it."""
        to, share = slider_goal(action.text, element)
        now = self.desktop.set_slider(element, to, share)
        what = did.removeprefix("Set ")
        if now is None:
            return f"Set {what}, but could not check it", "its value can't be read"
        if share:
            return f"{did} (it says {number(now)})", "it doesn't tell its range"
        whole = element.high - element.low if element.low is not None else 0
        if abs(now - to) <= whole / 1000 + 1e-3:
            return did, ""
        if abs(now - to) <= whole / 100:
            return f"{did} (it is at {number(now)})", ""
        return f"Tried to set {what}, but it is at {number(now)}", f"it is at {number(now)}, not {action.text}"

    def _press_letters(self, action: Action, obs: Observation) -> None:
        self.desktop.type_keys(action.text)
        if not action.submit:
            return
        # A letter may have been a command: Return must not go to what that opened.
        now, enter = self._observe(), Action(Kind.KEY, text="return")
        if (_place_of(now) != _place_of(obs) or now.focused and now.focused.editable
                or _name(now.focused) != _name(obs.focused)
                or approval.blocked(enter, now, never=self.never)
                or self._question(enter, now, None) not in ("", self._question(enter, obs, None))):
            raise NoReturn("the letters opened something, so look first")
        try:
            self.desktop.key("return")
        except (DesktopError, Uncertain) as error:
            raise NoReturn(str(error)) from error

    def _type(self, action: Action, obs: Observation, element: Element) -> None:
        if not approval.replaces(action, element):
            if not element.focused:
                self.desktop.click(element)
                self._has_keyboard(element, obs)
                self.desktop.caret_to_end(element)
            try:
                self.desktop.type_text(action.text)  # add to a longer text, never replace it
            except (Paused, Uncertain) as error:  # a second try would add it twice
                raise HalfTyped(f"I was interrupted while adding text to {quote(element.name or 'a field')}. "
                                "Please check what is there.") from error
        else:
            try:
                self.desktop.set_text(element, action.text)
            except Uncertain as error:  # what is in the field may be a mix, so it is not sent
                if action.submit:
                    raise NoReturn(str(error)) from error
                raise
        if action.submit:
            try:
                self._has_keyboard(element, obs)
                self.desktop.key("return")
            except (DesktopError, Uncertain) as error:
                raise NoReturn(str(error)) from error

    def _has_keyboard(self, element: Element, obs: Observation) -> None:
        """Uncertain unless keys go to that field: a click or typing may have opened something else. A
        list of suggestions that took the focus is fine."""
        now = self._observe()
        fields = [e for e in now.elements if e.focused and e.editable]
        if (now.window_key != obs.window_key or self._blocked_place(now)
                or any(e.secure for e in now.elements if e.focused)
                or fields and not any(_same_field(e, element) for e in fields)):
            raise Uncertain("something else has the keyboard now")

    def _watch(self, before: Observation, now: Observation) -> None:
        """Nothing was done between these two looks, so what differs changes by itself."""
        old = dict(_things(before)[1])
        self._restless.update(place for place, state in _things(now)[1] if old.get(place, state) != state)

    def _same_screen(self, a: tuple, b: tuple) -> bool:
        """But for what keeps changing by itself. Once may be the late result of an action."""
        return a[0] == b[0] and all(self._restless[place] > 1 for place, _ in a[1] ^ b[1])

    def _settle(self, before: Observation, opening: bool, still: float = 0) -> Observation:
        """Until two looks in a row agree and something changed, or nothing seems to come. `still`: seconds
        without any change that it takes."""
        patience, limit = (5.0, 10.0) if opening else (1.2, 4.0)
        start, last, old = time.monotonic(), None, _signature(before)
        since = start  # of the last change
        while True:
            self.desktop.stop.wait(0.2)
            now = self._observe(patient=False)
            took = time.monotonic() - start
            calm = last is not None and _nearly(last, now)
            if last is not None and _signature(last) != _signature(now):
                since = time.monotonic()
            calm = calm and time.monotonic() - since >= still
            if calm and (_signature(now) != old or _moved(before, now) or took > patience) or took > limit:
                return now
            last = now

    # --- telling ------------------------------------------------------------------------------------

    def _note(self, text: str) -> None:
        text, self._hint = text + self._hint, ""
        self._turns.append((self._answer, text))
        self._trace.write("result", text=text)

    def _told(self, status: str, why: str, then: str = "") -> Outcome:
        """Why it stopped, after what was done before that, because that stays done."""
        return self._ended(status, then + why) if self._did else Outcome(status, why)

    def _told_did(self, last: int = 2) -> str:
        """Everything that was done, or, when that is a lot, how much of what, the `last` ones and those
        that did not go as they should."""
        if len(self._did) <= ALL_TOLD:
            return _joined(self._did)
        counts = Counter(DONE.get(d.kind, d.kind) for d in self._did)
        said = ", ".join(f"{what} {'once' if n == 1 else 'twice' if n == 2 else f'{n} times'}"
                         for what, n in counts.items())
        told = f"Did {len(self._did)} actions: {said}. Last: {_joined(self._did[-last:], start=1)}"
        if unclear := [d for d in self._did[:-last] if not d.clear]:
            more = f" and {len(unclear) - 2} more" if len(unclear) > 2 else ""
            told += f" Please check: {_joined(unclear[:2], start=1)[:-1]}{more}."
        return told

    def _ended(self, status: str, extra: str = "", answer: str = "") -> Outcome:
        """The message is made from what was done, never from what the model claims. Its answer to a
        question stays apart from that."""
        did = self._told_did()
        if status == "done" and self._doubt:
            status, extra = "unverified", " ".join(filter(None, [extra, self._doubt]))
        if did and not self._sure and not extra and status == "unverified":
            extra = "I could not see that it changed anything."
        if not did and not answer:
            did = "I didn’t do anything."
        return Outcome(status, " ".join(filter(None, [did, extra])), answer=answer)


ALL_TOLD = 6  # actions that are told one by one
DONE = {Kind.CLICK: "clicked", Kind.LOOK: "clicked", Kind.TYPE: "typed", Kind.KEY: "pressed keys", Kind.OPEN: "opened something",
        Kind.SCROLL: "scrolled", Kind.SLIDE: "set a slider"}
AGAIN = ". You did the same on this same screen before, so you may be going in circles"
LONGEST_ANSWER = 600  # characters; a cloud service may ignore the limit in the schema
NOT_NAMES = {"the", "a", "an", "button", "link", "text", "option", "item", "icon", "image"}
# Said when nothing but opening is wanted. A word that is missing here only costs another look.
OPENING = set(re.findall(r"\w+", "open up launch start go to switch show me bring can could would will you i want need "
                              "please now just the a an my this that app website site page tab window browser"))
REPEATED = ("You chose the same action again, but it changed nothing the last time. It was not repeated. "
            "Use answer, or do something else")


CHANGED = "The screen changed before it could be done, so nothing was done"
OFF_LIMITS = "what is at that spot is off limits"
NO_PICTURE = ("a picture of this window could show something that is off limits. Choose from the list. "
              "If a menu is open, close it first")


def _place_of(obs: Observation) -> tuple:
    return obs.window_key, obs.app_id, obs.url, obs.dialog


def _name(e: Element | None) -> tuple | None:
    return (e.role, e.name, e.secure) if e else None


def _near(a: Element, b: Element) -> bool:
    return (abs(a.rect.center[0] - b.rect.center[0]) <= SAME_SPOT
            and abs(a.rect.center[1] - b.rect.center[1]) <= SAME_SPOT)


def _same_field(a: Element, b: Element) -> bool:
    """Search boxes grow when they are used, so the name or the place is enough."""
    return _near(a, b) or bool(a.name) and _name(a) == _name(b)


def _target(action: Action, obs: Observation) -> Element | None:
    return obs.by_id(action.id) if action.id is not None else None


def _told_marks(ready: list[drawing.Found], found: list[drawing.Found], lost: int) -> tuple[str, bool]:
    """What was drawn and what was not, and whether something is missing that can't be scrolled to."""
    def more(n: int, what: str) -> str:
        return f"{n} more {'is' if n == 1 else 'are'} {what}." if n else ""

    middle = drawing.around([f.rect for f in ready]).center[1]
    rest = [f for f in found if not f.shown]
    folded = sum(f.folded for f in rest)
    up = sum(f.rect.center[1] < middle for f in rest if not f.folded)
    n = len(ready)
    told = [f"Marked {n} thing{'s' if n > 1 else ''} on the screen.", more(up, "further up"),
            more(len(rest) - folded - up, "further down"), more(folded, "folded away"),
            f"Could not find the place of {lost} more." if lost else ""]
    return " ".join(filter(None, told)), bool(lost or folded)


def _joined(did: list[Did], start: int = 0) -> str:
    """`start`: 1 when it goes on after other words."""
    told = ", then ".join(d.text if i == 0 else d.text[:1].lower() + d.text[1:] for i, d in enumerate(did, start))
    return told and f"{told}."


def _step(action: Action, target: Element | None) -> tuple:
    """The same action, however the model words a click."""
    at = (target.role, target.name, *map(round, target.rect.center)) if target else action.id
    said = "" if action.kind == Kind.CLICK else action.text
    return action.kind, at, said, action.url, action.direction, action.submit


def _things(obs: Observation) -> tuple[tuple, frozenset]:
    """A screen, to compare with another: the window, and what is where."""
    return ((obs.window_key, obs.window, obs.url, obs.dialog),
            frozenset(((e.role, *map(round, e.rect.center)), _state(e)) for e in obs.elements))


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


def _finished(action: Action, element: Element | None, before: Observation, after: Observation,
              never: Never) -> bool:
    """Whether the model's word that this was the last action holds without another look. False when in
    doubt: that only costs time."""
    if action.kind == Kind.LOOK or after.dialog or approval.blocked_place(after, never):
        return False
    if action.kind == Kind.TYPE and element is None:
        return False  # what the letters did has to be seen
    if element is not None and element.editable and not action.submit:
        return False  # what is in a field usually still has to be sent
    return _outside_fields(after) != _outside_fields(before)


def means_other(said: str, target: Element | None, obs: Observation) -> bool:
    """The model must give a number, so for a text that has none it says "Level 2" and gives the
    number of something else. True when what it says fits such a text and not its target at all."""
    # "Start button in the game menu": the name comes first, then where it is.
    wanted = _words(re.split(r"\b(?:in|on|at|from|under|near)\b", said)[0]) - NOT_NAMES
    if not wanted or target is None:
        return False
    item = item_of(target, obs)
    about = [target.name, target.value or "", target.context]
    about += [item.title, *item.details] if item else []
    if wanted & _words(" ".join(about)):
        return False
    return any(e.role == "text" and len(wanted & _words(e.name)) * 2 > len(wanted) for e in obs.elements)


def missed_words(said: str, found: Element | None, obs: Observation, point: tuple[float, float]) -> str:
    """Sight always points at something. Why it may be the wrong thing: what was looked for is written in view, or is a text
    of the page further on, but what was clicked has half of its words or fewer in its name. "" when in doubt, and when the
    click was on the words themselves: a button may be called otherwise than it reads."""
    wanted = _words(said) - NOT_NAMES
    if not wanted or found is None or not found.name.strip():
        return ""
    item = item_of(found, obs)
    called = _words(" ".join([found.name, found.value or "", found.context, item.title if item else ""]))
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
    if target is None or not wanted or wanted & _words(f"{target.name} {target.value or ''} {target.context}"):
        return None
    if (item := item_of(target, obs)) and wanted & _words(" ".join([item.title, *item.details])):
        return None
    found = [e for e in obs.elements if e.id in ids and plain(e.name) == plain(said)]
    return found[0] if len(found) == 1 else None


def means_item(said: str, target: Element | None, obs: Observation,
               ids: frozenset[int]) -> Element | None:
    """The model says the title of an item but gives the number of a control in it, such as "More":
    what opens the item. None when what it says fits the control too. A link there may repeat the title, as an address or
    after the site's name, and leads somewhere else: the title alone means the item."""
    item = item_of(target, obs) if target else None
    if item is None or item.open == target.id or item.open not in ids:
        return None
    if target.role == "link" and _calls(said, item.title) and not _calls(said, target.name):
        return obs.by_id(item.open)
    wanted = _words(said) - NOT_NAMES
    own = _words(f"{target.name} {target.value or ''}")
    return obs.by_id(item.open) if wanted & _words(item.title) - own and not wanted & own else None


def means_further(said: str, obs: Observation) -> Passage | None:
    """The text of the page, out of view, that is called just this, such as the title of a post further down. None when it is
    written in view too, or is too short to be sure of."""
    if obs.column is None or len(plain(said).split()) < 3 or any(
            h.whole for e in obs.elements for h in spans.find([e.full or e.name], said)):
        return None
    return next((p for p in obs.column.passages
                 if p.where in ("above", "below") and not p.tucked and _calls(said, p.text)), None)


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
    return e.role, e.name, None if e.secure else e.value, e.checked, e.selected, e.focused, e.full


def _signature(obs: Observation) -> tuple:
    return (obs.window_key, obs.window, obs.url, obs.dialog, *map(_state, obs.elements))


def _moved(a: Observation, b: Observation) -> bool:
    """Whether things that are on both screens are further up or down. One alone may be something else of the same name."""
    was = {(e.role, e.name): e.rect.y for e in a.elements}
    return sum(abs(e.rect.y - was.get((e.role, e.name), e.rect.y)) > 3 for e in b.elements) > 1


def _outside_fields(obs: Observation) -> tuple:
    """Without what is in the fields and where the keyboard is: a Return that did nothing changes those too."""
    return _signature(replace(obs, elements=[
        replace(e, focused=False, value=None if e.editable else e.value) for e in obs.elements]))


def _nearly(a: Observation, b: Observation) -> bool:
    """Equal but for a clock or a counter."""
    one, two = _signature(a), _signature(b)
    return one[:4] == two[:4] and len(set(one) ^ set(two)) <= 2 + len(one) // 25


def _fields(obs: Observation) -> list[tuple[str, str | None]]:
    return [(e.name, e.value) for e in obs.elements if e.editable and not e.secure]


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
    new = [e for e in after.elements if _state(e) not in old and e.name.strip()]
    if new:
        said = {(e.role, e.name): len(e.full or e.name) for e in before.elements}
        return "changed on screen: " + ", ".join(  # a long text may have grown past where its name is cut
            _described(e) + (" is longer now" if len(e.full) > said.get((e.role, e.name), len(e.full)) else "")
            for e in new[:4])
    return "nothing visible changed" if _signature(before) == _signature(after) else (
        "some things disappeared from the screen")


def _described(e: Element) -> str:
    said = quote(e.name, 160 if e.role == "text" else 50)
    if e.editable and e.value and not e.secure:
        said += f" contains {quote(e.value, 50)}"
    elif e.checked is not None:
        said += " is on" if e.checked else " is off"
    elif e.role == "slider" and e.value:
        said += f" is at {quote(e.value, 50)}"
    elif e.selected:
        said += " is selected"
    return said

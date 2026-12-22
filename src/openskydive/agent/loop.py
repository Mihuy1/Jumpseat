"""Look, let the model pick one action, check it, do it, look again."""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from .. import listing
from ..desktop.base import Desktop, observe_page
from ..model.client import Model, ModelError
from ..never import Never
from ..types import (
    Action,
    Address,
    AppRef,
    Capture,
    DesktopError,
    Element,
    Event,
    Kind,
    Observation,
    Outcome,
    Paused,
    Stopped,
    Uncertain,
)
from ..ui.panel_text import clean
from . import approval
from .addresses import app_name, host, open_tab, open_target, plain, website
from .memory import Last, Memory, background
from .prompt import messages, not_complete, observation, parse, schema
from .tabs import hide
from .trace import SECRET, Trace, runs_dir
from .words import Phrase, item_of, phrase, quote

SAME_SPOT = 12  # points a target may drift while a question is open


class HalfTyped(Exception):
    """Text was added in part. Nobody can tell how much, so the request ends."""


class NoReturn(Uncertain):
    """The text was typed, but the Return after it was not sent."""


class Agent:
    def __init__(self, desktop: Desktop, model: Model, *, on_event: Callable[[Event], None],
                 confirm: Callable[[str], bool], dry_run: bool = False, mode: str = approval.SOME,
                 max_actions: int = 8, max_seconds: float = 120,
                 runs: Path | None = None, never: Never = approval.NO_LIST,
                 memory: Memory | None = None) -> None:
        self.desktop, self.model = desktop, model
        self.on_event, self.confirm, self.dry_run = on_event, confirm, dry_run
        self.mode = mode  # may be changed while a request runs
        self.max_actions, self.max_seconds = max_actions, max_seconds
        self.runs = runs or runs_dir()
        self.never = never  # apps and sites the user blocked
        self.memory = memory  # of the request before this one

    def run(self, request: str) -> Outcome:
        """Blocks until the request has ended. Stops through `desktop.stop`."""
        self._request = request
        self._turns: list[tuple[str, str]] = []  # the model's answers and what came of them
        self._did: list[str] = []  # what was done, for the user
        self._sure = True  # the last action visibly did something
        self._last: tuple[Action, tuple] | None = None  # changed nothing on this screen
        self._refused: tuple[Action, tuple] | None = None  # could not be done on this screen
        self._screen: Observation | None = None  # still fresh, from after the last action
        self._silent = ""  # a window whose page stayed unreadable: waited for once
        self._asked = self._denied = ""  # the question or the action it ended with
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
        self._remember(outcome, host)
        return outcome

    def _remember(self, outcome: Outcome, host: str) -> None:
        """Not the message: it may name what the user has blocked. Nothing of a refused request, as its
        words may name it too, and nothing when a password may be in it."""
        if self.memory and outcome.status != "refused" and not self._trace.concealed:
            last = Last(self._request, self._told_did(), outcome.status, outcome.answer, self._asked, self._denied)
            self.memory.keep(last, host, self.never)

    def _loop(self) -> Outcome:
        tries = 0
        while tries < self.max_actions + 4:  # a few may fail before anything is sent
            try:
                if outcome := self._turn():
                    return outcome
                tries += 1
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

    def _decide(self, obs: Observation, why: str) -> Action:
        """`why`: nothing in this window may be touched, so the model doesn't see it either."""
        shown = listing.Listing("", frozenset()) if why else listing.describe(obs)
        private = bool(self.never.place(obs))
        seen = observation(obs, shown.text, why, private)
        began = time.monotonic()
        before = background(self._before) if self._before else ""
        answer = self.model.complete(messages(self._request, self._turns, seen, before),
                                     schema(shown.ids, bool(why)), stop=self.desktop.stop)
        seconds = round(time.monotonic() - began, 2)
        try:
            action = parse(answer)
        except ValueError as error:
            self._trace.write("decision", screen=seen, answer=answer, model_seconds=seconds)
            raise ModelError("The model gave an answer I can’t use.") from error
        self._answer = not_complete(answer)
        target = _target(action, obs)
        if action.kind == Kind.CLICK and means_other(action.text, target, obs):
            action = Action(Kind.LOOK, text=action.text)
            target = None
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
        if action.kind == Kind.OPEN:
            element, goal = self._destination(action, obs)
            if element is not None and element.selected:
                self._note(f"{quote(action.text)} is the open tab already")
                self._did.append(f"{quote(action.text)} was open already")
                return None
            words = phrase(action, obs, place=_place(action, element, goal))
        elif action.kind == Kind.LOOK:
            # Before a picture is taken of it.
            if why := approval.blocked(action, obs, never=self.never):
                return self._told("refused", why)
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

    def _question(self, action: Action, obs: Observation, element: Element | None) -> str:
        if self.mode == approval.NOTHING:
            return ""
        return approval.question(action, obs, element)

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

    def _same_place(self, obs: Observation) -> Observation | None:
        """The screen now, if it is still the same window and page."""
        now = self._observe()
        return now if _place_of(now) == _place_of(obs) and not self._blocked_place(now) else None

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
        if action.kind == Kind.KEY and _name(fresh.focused) != _name(obs.focused):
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
        if question and (_fields(fresh) != _fields(obs) or fresh.window != obs.window
                         or self._question(action, fresh, now) != question):
            return None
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
        obs, element = found
        self._trace.write("action", action=words.ask)
        unclear = ""
        try:
            self._send(action, obs, element, point, goal, browser)
        except Paused:
            self._did.append(f"{words.did} (interrupted)")
            self._sure = False
            self._note(f"{words.did}, but the user interrupted it, so it may be half done")
            raise
        except NoReturn as error:
            unclear = str(error)
            did = words.did.removesuffix(" and pressed Return")
            words = words._replace(did=f"{did}, but did not press Return")
        except Uncertain as error:
            unclear = str(error)
        self._did.append(words.did)
        try:
            after = self._settle(obs, action.kind == Kind.OPEN)
            if after.address is Address.UNREADABLE:
                empty, after = after, self._observe()
                if after.address is not Address.UNREADABLE:
                    after = self._settle(empty, False)  # the page has only begun to appear
        except Paused:
            self._sure = True  # it was sent; what it changed is on the next screen
            self._note(f"{words.did}. Result: see the screen")
            raise
        same = _signature(after) == _signature(obs)
        self._last = (action, _signature(after)) if same else None
        self._sure = not same
        changed = changes(obs, after, self.never) + (f" (unclear: {unclear})" if unclear else "")
        if action.kind == Kind.CLICK and element is not None and element.editable:
            changed += ". It is a field: to write in it, use type, which replaces what is there"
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
                desktop.scroll(action.direction)
            case Kind.TYPE:
                self._type(action, obs, element)

    def _type(self, action: Action, obs: Observation, element: Element) -> None:
        old = element.value or ""
        if element.role == "textarea" and old.strip() and not action.text.startswith(old):
            if not element.focused:
                self.desktop.click(element)
                self._has_keyboard(element, obs)
            try:
                self.desktop.type_text(action.text)  # add to a longer text, never replace it
            except (Paused, Uncertain) as error:  # a second try would add it twice
                raise HalfTyped(f"I was interrupted while adding text to {quote(element.name or 'a field')}. "
                                "Please check what is there.") from error
        else:
            self.desktop.set_text(element, action.text)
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

    def _settle(self, before: Observation, opening: bool) -> Observation:
        """Until two looks in a row agree and something changed, or nothing seems to come."""
        patience, limit = (5.0, 10.0) if opening else (1.2, 4.0)
        start, last, old = time.monotonic(), None, _signature(before)
        while True:
            self.desktop.stop.wait(0.2)
            now = self._observe(patient=False)
            took = time.monotonic() - start
            calm = last is not None and _nearly(last, now)
            if calm and (_signature(now) != old or took > patience) or took > limit:
                return now
            last = now

    # --- telling ------------------------------------------------------------------------------------

    def _note(self, text: str) -> None:
        self._turns.append((self._answer, text))
        self._trace.write("result", text=text)

    def _told(self, status: str, why: str, then: str = "") -> Outcome:
        """Why it stopped, after what was done before that, because that stays done."""
        return self._ended(status, then + why) if self._did else Outcome(status, why)

    def _told_did(self) -> str:
        did = ", then ".join(d if i == 0 else d[:1].lower() + d[1:]
                             for i, d in enumerate(self._did))
        return did and f"{did}."

    def _ended(self, status: str, extra: str = "", answer: str = "") -> Outcome:
        """The message is made from what was done, never from what the model claims. Its answer to a
        question stays apart from that."""
        did = self._told_did()
        if did and not self._sure and not extra and status == "unverified":
            extra = "I could not see that it changed anything."
        if not did and not answer:
            did = "I didn’t do anything."
        return Outcome(status, " ".join(filter(None, [did, extra])), answer=answer)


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


def means_item(said: str, target: Element | None, obs: Observation,
               ids: frozenset[int]) -> Element | None:
    """The model says the title of an item but gives the number of a control in it, such as "More":
    what opens the item. None when what it says fits the control too."""
    item = item_of(target, obs) if target else None
    if item is None or item.open == target.id or item.open not in ids:
        return None
    wanted = _words(said) - NOT_NAMES
    own = _words(f"{target.name} {target.value or ''}")
    return obs.by_id(item.open) if wanted & _words(item.title) - own and not wanted & own else None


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
    return e.role, e.name, None if e.secure else e.value, e.checked, e.selected, e.focused


def _signature(obs: Observation) -> tuple:
    return (obs.window_key, obs.window, obs.url, obs.dialog, *map(_state, obs.elements))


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
        return "changed on screen: " + ", ".join(_described(e) for e in new[:4])
    return "nothing visible changed" if _signature(before) == _signature(after) else (
        "some things disappeared from the screen")


def _described(e: Element) -> str:
    said = quote(e.name, 50)
    if e.editable and e.value and not e.secure:
        said += f" contains {quote(e.value, 50)}"
    elif e.checked is not None:
        said += " is on" if e.checked else " is off"
    elif e.selected:
        said += " is selected"
    return said

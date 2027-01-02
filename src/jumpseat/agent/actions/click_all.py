"""Execution of the cloud-only `click_all` and `close_tabs` Actions.

`gone` and `select_and_close` also serve a single click that closes a tab, from `loop.py`."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from ...types import (
    PICTURE,
    Action,
    Address,
    DesktopError,
    Element,
    Kind,
    Observation,
    Outcome,
    Paused,
    StaleTarget,
    Stopped,
    Uncertain,
)
from .. import approval, drawing, loop, several
from ..gate import Judged, Refused
from ..words import phrase, quote
from . import controls

if TYPE_CHECKING:
    from ..loop import Agent

# The clock is `loop.time`, as the deadline is set with it and tests and evals replace it there.

CLOSING = 0.4  # seconds to ask a tab itself whether it has gone, before the whole window is waited for
ASK_EVERY = 0.025


def run(agent: Agent, action: Action, obs: Observation) -> Outcome | None:
    """Each in turn, without asking the model again, with all the checks of a single click when its turn comes. It
    stops when in doubt, and what is told is what code saw."""
    picks = []
    wrong = ""
    listed = agent._shown | agent._texts
    for i, name in action.picks:
        if i not in listed or (element := obs.by_id(i)) is None:
            wrong = f"there is no {i} on the list"
            break
        if action.kind == Kind.CLOSE_TABS:
            # Some models give the listed Close button's id instead of its parent tab's.
            tab = obs.by_id(element.closes) if element.closes else element
            buttons = [e for e in obs.elements if e.closes == (element.closes or i) and e.id in agent._shown]
            if (tab is None or tab.id not in agent._shown or not several.is_tab(tab)
                    or len(buttons) != 1 or not name):
                wrong = "close_tabs needs each listed browser tab's title and its tab or Close button id"
                break
            element = buttons[0]
        elif several.is_tab(element):
            wrong = "click_all only selects tabs. Use close_tabs with tab ids to close them or click to switch."
            break
        elif i in agent._texts and not loop._calls(name, element.name):
            what = "a picture" if element.role == PICTURE else "a text"
            wrong = f"number {i} is {what} that is not called just {quote(name, several.NAME)}, so click it on its own"
            break
        picks.append((element, name))
    wrong = wrong or several.misnamed(picks, obs, listed) or several.unnamed([e for e, _ in picks])
    if wrong:
        agent._sure, agent._late = False, None
        agent._note(f"Nothing was clicked: {wrong}")
        agent._screen = obs
        return None
    targets = several.order(list({e.id: e for e, _ in picks}.values()), obs)
    for e in targets:  # before anything is sent
        if why := agent._blocked(Action(Kind.CLICK, id=e.id), obs, e):
            return agent._told("refused", why)
    if agent.dry_run:
        first = phrase(Action(Kind.CLICK, id=targets[0].id), obs, targets[0]).ask
        return Outcome("unverified", f"Dry run, nothing was done. First action: {first}.")
    agent._tried.append((loop._step(action, None), loop._things(obs)))
    names = {e.id: several.said(e, obs) for e in targets}
    closing = all(e.closes for e in targets)
    done: list[Element] = []  # gone or changed, as far as code saw
    unclear: list[Element] = []
    halt, after, current, agent._pressed = None, obs, targets[0], None
    front = next((e for e in obs.elements if several.is_tab(e) and e.selected), None)
    # Some tabs have to be selected first, and "all but this one" may still go on after that.
    moved = (f". {quote(front.name, several.NAME)} was in front before"
             if front and any(e.unshown for e in targets) and all(e.closes != front.id for e in targets) else "")

    def summary() -> str:
        left = [names[e.id] for e in targets if e not in done and e not in unclear]
        return several.told([names[e.id] for e in done], [names[e.id] for e in unclear], left, closing)

    try:
        for current in targets:
            if len(agent._did) + len(done) + len(unclear) >= agent.max_actions:
                raise loop.Halt("unverified", f"I stopped after {agent.max_actions} actions.")
            if loop.time.monotonic() > agent._deadline:
                raise loop.Halt("unverified", "I stopped here because it took too long.")
            after, worked = _one(agent, current, obs, [*done, *unclear, current],
                                 after if done or unclear else None)
            (done if worked else unclear).append(current)
        agent._screen = after
        if closing and after.window_key == obs.window_key:  # none has come back
            back = [e for e in done if several.still_there(
                agent.desktop, several.anchor(e, obs), obs, after, [several.anchor(d, obs) for d in done])]
            done = [e for e in done if e not in back]
            if back:
                raise loop.Halt("unverified", "Not all of them went away.")
    except Stopped as stopped:  # also Paused: the request goes on then, once the user is done
        _look_back(agent, current, obs, done, unclear)
        agent._did.append(loop.Did(Kind.CLICK_ALL, f"{summary()} (interrupted)", False))
        agent._sure = False
        if not isinstance(stopped, Paused):
            return agent._ended("stopped", str(stopped))
        agent._note(f"{summary()}. The user interrupted it{moved}")
        raise
    except loop.Halt as stopped:
        halt = stopped
        if agent._pressed is current and not current.closes and current not in done:
            done.append(current)  # it was clicked, whatever came of it
    except DesktopError as error:  # the screen can't be read any more
        _look_back(agent, current, obs, done, unclear)
        halt = loop.Halt("unverified", f"Then I had to stop: {error}.")
    agent._did.append(loop.Did(Kind.CLICK_ALL, summary(), not (halt or unclear)))
    agent._last = None
    if done:
        agent._idle = -1  # `Agent._turns_to_the_end` adds one
    agent._sure = bool(done) and not unclear
    if halt:
        return agent._ended(halt.status, halt.why, problem=halt.why.removeprefix("Then I had to stop: "))
    window_gone = ". The window closed with its last tab" if closing and after.window_key != obs.window_key else ""
    agent._note(f"{summary()}. Result: {loop.changes(obs, after, agent.never)}{window_gone}{moved}")
    left_out = closing and any(several.is_tab(e) and e.id not in agent._shown for e in obs.elements)
    if action.last and not unclear and not left_out and not approval.blocked_place(after, agent.never):
        return agent._ended("done")  # not when the list was too full for some tabs: the model looks again
    return None


def _look_back(agent: Agent, current: Element, start: Observation, done: list[Element], unclear: list[Element]) -> None:
    """What came of the last one of a group that was cut off. A tab may have gone already: that can still be seen.
    Without waiting for the next page, as that would be stopped too, and then nothing would be told."""
    if agent._pressed is not current or current in done or current in unclear:
        return
    if not current.closes:
        done.append(current)
        return
    try:
        if gone(agent, current, start, start, agent._observe(patient=False), [*done, current]):
            done.append(current)
    except (DesktopError, Stopped):
        unclear.append(current)


def _one(agent: Agent, target: Element, start: Observation, clicked: list[Element],
         previous: Observation | None) -> tuple[Observation, bool]:
    """One of a group: found again, checked and clicked. The screen after it, and whether code saw it work.
    `start`: the screen it was chosen on. Halt when the group may not go on."""
    pointed = None  # where the Assistant pointer was sent
    if previous is None and not target.cut and not agent._question(Action(Kind.CLICK, id=target.id), start, target):
        pointed = _point(agent, target, start, first=True)  # so that the window is read while the user sees it
    for again in (False, True):
        now, element = _there(agent, target, start, None if again else previous)
        if element.cut:
            if (found := agent._uncover(now, element)) is None:
                raise loop.Halt("unverified", f"{loop.CHANGED}.")
            now, element = found
        click, point, pressed = _press_of(agent, element, now)
        if why := agent._blocked(click, now, pressed):
            raise loop.Halt("refused", why)
        words = phrase(click, now, pressed)
        if question := agent._question(click, now, pressed):
            if not agent._allowed(question):
                agent._denied = words.ask
                raise loop.Halt("stopped", f"You didn’t allow it: {words.ask}")
            fields, window = loop._fields(now), now.window
            now, element = _there(agent, target, start)
            click, point, pressed = _press_of(agent, element, now)
            if (agent._blocked(click, now, pressed) or agent._question(click, now, pressed) != question
                    or (loop._fields(now), now.window) != (fields, window)):
                raise loop.Halt("unverified", f"{loop.CHANGED}.")
        if question or pointed is None or not loop._near(pointed, element):
            pointed = _point(agent, element, now, first=previous is None)
        agent._await_pointer()  # up to here a pause means that nothing was sent
        agent._trace.write("action", action=words.ask)
        agent._sent = loop.time.monotonic()
        agent._closing = start.dialog if element.closes else None
        judged = Judged(click, now, pressed, approved=question)
        gate = agent._gate
        unsure = ""  # the app did not confirm it: what is on screen then tells
        if element.closes:
            agent._pressed = target  # even when it is cut off, it can be seen whether the tab has gone
        try:
            if element.unshown:
                select_and_close(agent, judged)
            elif point:
                gate.click_at(judged, point)
            else:
                gate.click(judged, element)
        except Refused as error:
            raise loop.Halt("unverified", f"Not possible: {error}.") from error
        except DesktopError as error:  # nothing was sent, so once more
            if again:
                raise loop.Halt("unverified", f"Not possible: {error}.") from error
            agent.desktop.stop.wait(0.3)
            continue
        except Uncertain as error:
            unsure = f"{str(error)[:1].upper()}{str(error)[1:]}."
        agent._pressed = target
        break

    def worked_now(after: Observation) -> bool:
        if element.closes:  # first: the page that came to the front may have a dialog of its own
            return gone(agent, target, start, now, after, clicked)
        return not (after.dialog or after.truncated) and agent._toggled(element, now, after)

    check = worked_now if element.checked is not None else None
    checkbox = element.role == "checkbox" and element.checked is not None
    if checkbox:
        after, worked = controls.wait_checked(agent, click, now, element)
    elif element.closes:
        after = closed(agent, target, start, now, worked_now)
        if not after.dialog and not worked_now(after):
            after = agent._settle(after, False, enough=worked_now)  # a question may take a moment to come up
    else:
        after = agent._settle(now, False, enough=check)
    worked = element.closes and worked_now(after)
    if not worked and after.dialog and after.dialog != start.dialog:
        raise loop.Halt("unverified", loop._asks(after.dialog))
    if element.closes:
        if not worked:
            raise loop.Halt("unverified", unsure or f"The tab {several.said(target, start)} is still there.")
        return after, True
    if checkbox:
        if unsure and not worked:
            raise loop.Halt("unverified", unsure)
        return after, worked
    if element.checked is not None:
        worked = agent._toggled(element, now, after)
    elif (found := several.find(agent.desktop, target, start, after)) is None:
        worked = not several.still_there(agent.desktop, target, start, after, clicked) or loop._signature(after) != loop._signature(now)
    else:
        worked = loop._state(found) != loop._state(element) or loop._signature(after) != loop._signature(now)
    if unsure and not worked:
        raise loop.Halt("unverified", unsure)
    return after, worked


def _point(agent: Agent, element: Element, now: Observation, *, first: bool) -> Element:
    """Shows what is next. The pointer is seen for shorter on all but the first."""
    agent._event("action", f"{'Closing' if element.closes else 'Clicking'} {several.said(element, now)}")
    agent._event("highlight", rect=tuple(element.rect), action="click", **({} if first else {"brief": True}))
    agent.desktop.stop.check()
    return element


def closed(agent: Agent, closer: Element, start: Observation, before: Observation,
           enough: Callable[[Observation], bool]) -> Observation:
    """The screen after a tab was told to close. Asking the tab itself is cheap, so the window is read once it has gone.
    `start`: the screen `closer` was chosen on, `before`: the one right before the press."""
    began = loop.time.monotonic()
    tab = several.anchor(closer, start)
    try:
        while loop.time.monotonic() - began < CLOSING:
            agent.desktop.stop.wait(ASK_EVERY)
            agent.desktop.look_at(tab)
    except StaleTarget:
        after = agent._observe(patient=False)
        if after.address is not Address.UNREADABLE and enough(after):
            agent._sent = None
            agent._trace.write("wait", tool="close_tab", seconds=round(loop.time.monotonic() - began, 3), looks=1,
                               verdict="evidence")
            return after
    except DesktopError:
        pass  # it can't be asked, so the window tells
    return agent._settle(before, False, enough=enough, checked_for=loop.time.monotonic() - began)


def _press_of(agent: Agent, element: Element, now: Observation) -> tuple[Action, tuple[float, float] | None, Element | None]:
    """The click on one of a group, and what it is judged by: for a text or picture, where it goes and what is there."""
    if element.role not in ("text", PICTURE):
        return Action(Kind.CLICK, id=element.id), None, element
    if (place := drawing.written(element, element.name, agent.desktop)) is None:
        raise loop.Halt("unverified", f"I could not tell where {several.said(element, now)} is.")
    found = agent.desktop.element_at(*place.center)
    if agent.never:
        found = agent._no_tab(found, place.center, now)
    found = several.on_list(agent.desktop, found, now)
    return Action(Kind.LOOK, id=element.id, text=element.name), place.center, found


def gone(agent: Agent, target: Element, start: Observation, before: Observation, after: Observation,
         clicked: list[Element]) -> bool:
    """Whether the tab of a close button has gone: not while there are as many tabs as before, as it may only
    have another title now. The last one takes its window with it, and then another window is in front, which says
    nothing: the app is asked about the tab itself. So it is under a new dialog, which may be all that could be read."""
    if after.truncated and after.tabs is None:
        return False
    elsewhere = after.window_key != before.window_key
    if elsewhere or after.dialog and after.dialog != start.dialog:
        try:
            agent.desktop.look_at(several.anchor(target, start))
            return False
        except StaleTarget:
            if elsewhere:
                return True
        except DesktopError:
            return False
    tabs, left = (sum(map(several.is_tab, seen.elements)) for seen in (start, after))
    return left <= tabs - len(clicked) and not several.still_there(
        agent.desktop, several.anchor(target, start), start, after, [several.anchor(e, start) for e in clicked])


def _there(agent: Agent, target: Element, start: Observation,
           previous: Observation | None = None) -> tuple[Observation, Element]:
    """Reuse only the observation immediately after the previous click. Questions and retries read afresh."""
    now = previous if previous and previous.address is not Address.UNREADABLE else agent._observe()
    if now.dialog and now.dialog != start.dialog:
        raise loop.Halt("unverified", loop._asks(now.dialog))
    if (now.window_key, now.app_id) != (start.window_key, start.app_id):
        raise loop.Halt("unverified", "Another window is in front now.")
    if target.page and now.url.partition("#")[0] != start.url.partition("#")[0]:
        raise loop.Halt("unverified", "Another page is in front now.")
    element = several.find(agent.desktop, target, start, now)
    if element is None:
        raise loop.Halt("unverified", f"I could not tell for sure where {several.said(target, start)} is now.")
    return now, element


def select_and_close(agent: Agent, judged: Judged) -> None:
    """A tab the browser shows no close button on: selected, then closed by the button it has then, else by the
    shortcut. Uncertain when it was not closed."""
    gate = agent._gate
    obs = now = judged.obs
    tab = obs.by_id(judged.element.closes)
    if not several.alone_in_front(tab, obs):
        gate.click(judged, tab)
        now = agent._settle(obs, False)
    found = several.find(agent.desktop, tab, obs, now)
    if found is None or not several.alone_in_front(found, now) or now.window_key != obs.window_key or now.dialog != obs.dialog:
        raise Uncertain("I selected the tab, but could not be sure that it is in front, so I did not close it")
    button = next((e for e in now.elements if e.closes == found.id and not e.unshown), None)
    # The button is still judged as the closing that was chosen: its own name may hold the tab's title.
    closing = replace(judged, obs=now) if button else Judged(Action(Kind.KEY, text="cmd+w"), now)
    agent._sent = loop.time.monotonic()
    try:
        if button:
            gate.click(closing, button)
        else:
            gate.key(closing, "cmd+w")
    except Refused as error:
        why = agent._blocked_input(closing) or str(error)
        raise Uncertain(f"I selected the tab, but did not close it. {why}".rstrip(".")) from error

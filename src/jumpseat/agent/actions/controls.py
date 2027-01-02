"""Execution of the cloud-only `set_checked`, `set_checked_many` and `select_option` Actions.

`wait_checked` also serves ordinary clicks on checkboxes, from `loop.py`."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from ...types import (
    Action,
    Address,
    DesktopError,
    Element,
    Kind,
    Observation,
    Outcome,
    Paused,
    Stopped,
    Uncertain,
)
from .. import loop, several, special
from ..gate import Judged
from ..words import Phrase, name_of, phrase, quote

if TYPE_CHECKING:
    from ..loop import Agent

# The clock is `loop.time`, as the deadline is set with it and tests and evals replace it there.


def run_special(agent: Agent, action: Action, obs: Observation) -> Outcome | None:
    target = loop._target(action, obs)
    if target is None or target.id not in agent._special_ids.get(action.kind, ()):
        raise DesktopError("this tool is unavailable for that control. Use click")
    words = phrase(action, obs, target)
    step = len(agent._did)
    try:
        _special_safe(agent, obs, target)
        if agent.dry_run:
            return Outcome("unverified", f"Dry run, nothing was done. First action: {words.ask}.")
        needs_click = not (
            action.kind == Kind.SET_CHECKED and target.checked is action.checked
            or action.kind == Kind.SELECT_OPTION and (
                target.expanded is True or special.label(target.value) == special.label(action.text)
            )
        )
        if target.cut and needs_click:
            if (found := agent._uncover(obs, target)) is None:
                raise DesktopError(f"{loop.CHANGED} on this step")
            obs, target = found
            action = replace(action, id=target.id)
        before, current = _special_fresh(agent, obs, target)
        if action.kind == Kind.SET_CHECKED:
            after, did, model_did = _set_checked(agent, action, before, current, words, step)
        else:
            after, did, model_did = _select_option(agent, action, before, current, words, step)
    except Paused:
        if len(agent._did) == step:
            raise
        agent._note("The user interrupted verification after a click. Check the current state before continuing.")
        agent._wait_for_user()
        return agent._ended("unverified", "Verification was interrupted after a click.")
    except loop.Halt as halt:
        if halt.status == "refused":
            agent._trace.write("blocked", action=words.ask, why=halt.why)
        if isinstance(halt, loop.Unseen) and not action.last:
            agent._tried.append((loop._step(action, target), loop._things(obs)))
            agent._last = None
            agent._note(f"{loop._joined(agent._did[step:])} {halt.why} Check the screen before you go on")
            return None
        agent._note(halt.why)
        return agent._told(halt.status, halt.why)
    except DesktopError as error:
        if len(agent._did) == step:
            raise
        agent._note(str(error))
        return agent._ended("unverified", str(error))
    agent._did[step:] = [loop.Did(action.kind, did, model=model_did)]
    agent._sure, agent._screen, agent._idle, agent._last = True, after, -1, None
    agent._tried.append((loop._step(action, target), loop._things(obs)))
    agent._note(f"{model_did or did}.")
    if action.last:
        return agent._ended("done")
    return None


def _special_safe(agent: Agent, obs: Observation, element: Element) -> None:
    if why := agent._blocked(Action(Kind.CLICK), obs, element):
        raise loop.Halt("refused", why)


def _special_fresh(agent: Agent, before: Observation, element: Element) -> tuple[Observation, Element]:
    try:
        now = agent._observe(patient=False)
    except (DesktopError, Uncertain) as error:
        agent._revalidation_failed("observation_failed", before)
        raise DesktopError("I could not read the screen before the click") from error
    found = special.same_control(agent.desktop, element, before, now)
    if (loop._place_of(now) != loop._place_of(before) or now.window != before.window or now.truncated
            or found is None or not loop._near(found, element) or not loop._valid_rect(found.rect)):
        agent._revalidation_failed("special_target_changed", before, now)
        raise DesktopError(f"{loop.CHANGED} on this step")
    _special_safe(agent, now, found)
    return now, found


def _special_click(agent: Agent, action: Action, obs: Observation, element: Element, step: int, *,
                   refresh: Callable[[], tuple[Observation, Element]],
                   skip: Callable[[Element], bool] | None = None, option: bool = False,
                   ) -> tuple[Observation, Element, bool]:
    """Use ordinary click approvals for every input, including a dropdown's actual option."""
    click = Action(Kind.CLICK, text=element.name)
    words = phrase(click, obs, element)

    def judged(target: Element) -> Element:
        return replace(target, role="menuitem") if option else target

    if skip and skip(element):
        return obs, element, False
    if not element.enabled:
        raise DesktopError("the control is disabled")
    agent._event("action", words.doing)
    granted = agent._question(click, obs, judged(element))
    if granted and not agent._allowed(granted):
        agent._denied = words.ask
        raise loop.Halt("stopped", f"You didn’t allow it: {words.ask}")
    # After the question, whose card could cover the target again.
    agent._event("highlight", rect=tuple(element.rect), **loop._highlight_meta(click, obs))
    old = obs
    agent.desktop.stop.check()
    # As old as it will be at the press. While the pointer is shown, a new look costs no time.
    fresh_enough = (not granted and agent._last_observed is not None
                    and agent._last_observed[0] is obs
                    and loop.time.monotonic() - agent._last_observed[1] + agent.pointer_left() < loop.FRESH_LOOK)
    if not fresh_enough:
        obs, element = refresh()
    if agent._question(click, obs, judged(element)) != granted or (granted and loop._fields(obs) != loop._fields(old)):
        agent._revalidation_failed("special_approval_changed", old, obs)
        raise DesktopError(f"{loop.CHANGED} on this step")
    if skip and skip(element):
        return obs, element, False
    if not element.enabled:
        raise DesktopError("the control is disabled")
    agent._await_pointer()
    if loop.time.monotonic() >= agent._deadline:
        raise loop.Halt("unverified", "I stopped here because it took too long.")
    agent._closing = None
    agent._trace.write("action", action=words.ask, tool=action.kind)
    did, paused, gate = words.did, None, agent._gate
    try:
        gate.click(Judged(click, obs, judged(element), approved=granted), element)
    except (Uncertain, Paused) as error:
        did = f"Tried to click {name_of(element, obs)}"
        if isinstance(error, Paused):
            paused = error
        else:
            # The press may have taken effect. Read the result and never send the same press again.
            agent._trace.write("input", tool=action.kind, verdict="uncertain")
    if len(agent._did) > step:
        did = f"{agent._did[step].text} and {did[:1].lower()}{did[1:]}"
    agent._did[step:] = [loop.Did(action.kind, did, False)]
    agent._sure = False
    if paused is not None:
        raise paused
    return obs, element, True


def _special_wait(agent: Agent, action: Action, before: Observation, seconds: float,
                  ready: Callable[[Observation], bool]) -> Observation | None:
    began = loop.time.monotonic()
    end = min(began + seconds, agent._deadline)
    delay, looks, verdict = 0.06, 0, "interrupted"
    try:
        while loop.time.monotonic() < end:
            agent.desktop.stop.wait(min(delay, max(0, end - loop.time.monotonic())))
            delay = min(delay * 2, 0.24)
            looks += 1
            try:
                now = agent._observe(patient=False)
            except (DesktopError, Uncertain):
                continue
            # An unreadable intermediate browser address is common during navigation. Its
            # content is never used, but the next read may reveal an allowed destination.
            known = replace(now, address=Address.NONE) if now.address is Address.UNREADABLE else now
            if agent._blocked_place(known):
                raise loop.Halt("unverified", "A window that is off limits came to the front.")
            if now.dialog and now.dialog != before.dialog:
                raise loop.Halt("unverified", loop._asks(now.dialog))
            # While a native menu is open, only the menu is read, not the dialog it was opened in.
            here = replace(now, dialog=before.dialog) if now.menu_items is not None else now
            if loop._place_of(here) != loop._place_of(before):
                raise loop.Unseen("The window or page changed while I was checking the result.")
            agent.desktop.stop.check()
            # Without an address to compare, only the title can tell that it is still the same page.
            same_page = (now.window == before.window if before.address is Address.UNREADABLE
                         else now.address is not Address.UNREADABLE)
            if same_page and ready(now):
                verdict = "evidence"
                return now
        verdict = "timeout"
        return None
    finally:
        agent._trace.write("wait", tool=action.kind, seconds=round(loop.time.monotonic() - began, 3),
                           looks=looks, verdict=verdict)


def _set_checked_one(agent: Agent, action: Action, obs: Observation, target: Element,
                     step: int) -> tuple[Observation, bool]:
    """Set one verified checkbox to `action.checked`. Returns `(after, clicked)`."""
    def ready(element: Element) -> bool:
        if element.checked is None:
            raise DesktopError("the checkbox state is unknown")
        return element.checked is action.checked

    before, target, clicked = _special_click(agent, action, obs, target, step,
                                             refresh=lambda: _special_fresh(agent, obs, target),
                                             skip=ready)
    if not clicked:
        return before, False

    after, confirmed = wait_checked(agent, action, before, target)
    if not confirmed:
        raise loop.Unseen(f"I could not verify that it was {'on' if action.checked else 'off'}.")
    return after, True


def wait_checked(agent: Agent, action: Action, before: Observation, element: Element, *,
                 direct: bool = False) -> tuple[Observation, bool]:
    """One wait for a checkbox press, whether or not its original handle still answers."""
    began = loop.time.monotonic()
    end = min(began + 1.2, agent._deadline)
    setting = action.kind == Kind.SET_CHECKED
    wanted = not element.checked
    direct = (direct and not agent.never and not before.dialog and not before.secure_input
              and before.address is Address.NONE and not element.page and not element.secure)
    now, looks, verdict = before, 0, "interrupted"
    try:
        for at in (0.06, 0.12, 0.24, 0.4, 0.64, 0.88, 1.12, 1.2):
            if loop.time.monotonic() >= end or began + at > end:
                break
            agent.desktop.stop.wait(max(0, began + at - loop.time.monotonic()))
            agent.desktop.stop.check()
            looks += 1
            held = agent._read_control(element)
            if direct and held is wanted:
                verdict = "evidence"
                return before, True
            if direct and held is not None and at < 1.2 and loop.time.monotonic() < end:
                continue
            direct = False
            try:
                now = agent._observe(patient=False)
            except (DesktopError, Uncertain):
                continue
            known = replace(now, address=Address.NONE) if now.address is Address.UNREADABLE else now
            if agent._blocked_place(known):
                if setting:
                    raise loop.Halt("unverified", "A window that is off limits came to the front.")
                break
            if now.dialog != before.dialog or (now.address is not Address.UNREADABLE
                                               and loop._place_of(now) != loop._place_of(before)):
                if setting:
                    if now.dialog:
                        raise loop.Halt("unverified", loop._asks(now.dialog))
                    raise loop.Unseen("The window or page changed while I was checking the result.")
                break
            agent.desktop.stop.check()
            if agent._toggled(element, before, now, held=held):
                verdict = "evidence"
                return now, True
        verdict = "timeout"
        return now, False
    finally:
        agent._sent = None
        agent._trace.write("wait", tool=action.kind, seconds=round(loop.time.monotonic() - began, 3),
                           looks=looks, verdict=verdict)


def _set_checked(agent: Agent, action: Action, obs: Observation, target: Element, words: Phrase,
                 step: int) -> tuple[Observation, str, str]:
    after, clicked = _set_checked_one(agent, action, obs, target, step)
    if not clicked:
        return after, f"{name_of(target, after)} was already {'on' if action.checked else 'off'}", ""
    old = "off" if action.checked else "on"
    model_did = f"{words.did} from {old}" if agent._cloud and not target.secure else ""
    return after, words.did, model_did


def run_set_checked_many(agent: Agent, action: Action, obs: Observation) -> Outcome | None:
    """Set multiple eligible checkboxes to the same state, reusing single `set_checked` safety and checks."""
    eligible = agent._special_ids.get(Kind.SET_CHECKED_MANY, frozenset())
    if not eligible:
        raise DesktopError("set_checked_many is unavailable here. Use set_checked or click")
    if type(action.checked) is not bool:
        raise DesktopError("invalid checked state")
    desired = action.checked
    picks = []
    wrong = ""
    for i, name in action.picks:
        if i not in agent._shown or (element := obs.by_id(i)) is None:
            wrong = f"there is no {i} on the list"
            break
        if i not in eligible:
            wrong = f"number {i} is not an eligible checkbox or switch with a known state"
            break
        if not name:
            wrong = f"number {i} needs a title"
            break
        picks.append((element, name))
    wrong = wrong or several.misnamed(picks, obs, agent._shown) or several.unnamed([e for e, _ in picks])
    targets = list({e.id: e for e, _ in picks}.values())
    if not wrong and len(targets) < 2:
        wrong = "set_checked_many needs at least two different checkboxes"
    if wrong:
        agent._sure, agent._late = False, None
        agent._note(f"Nothing was changed: {wrong}")
        agent._screen = obs
        return None
    words = phrase(action, obs)
    try:
        for e in targets:
            _special_safe(agent, obs, e)
    except loop.Halt as halt:
        if halt.status == "refused":
            agent._trace.write("blocked", action=words.ask, why=halt.why)
        return agent._told(halt.status, halt.why)
    if agent.dry_run:
        first_need = next((e for e in targets if e.checked is not desired), None)
        if first_need is None:
            return Outcome("unverified",
                           f"Dry run, nothing was done. All were already {'on' if desired else 'off'}.")
        first = phrase(Action(Kind.SET_CHECKED, id=first_need.id, checked=desired), obs, first_need).ask
        return Outcome("unverified", f"Dry run, nothing was done. First action: {first}.")
    agent._tried.append((loop._step(action, None), loop._things(obs)))
    names = {e.id: several.said(e, obs) for e in targets}
    done: list[Element] = []
    already: list[Element] = []
    unclear: list[Element] = []
    halt: loop.Halt | None = None
    after: Observation | None = None
    step = len(agent._did)
    current = targets[0]

    def told(clear: bool, end: str = "") -> loop.Did:
        handled = (*done, *already, *unclear)
        left = [e for e in targets if e not in handled]
        groups = [[names[e.id] for e in group] for group in (done, already, unclear, left)]
        return loop.Did(Kind.SET_CHECKED_MANY, several.told_checked(*groups, desired) + end, clear,
                        several.told_checked(*groups, desired, with_old=True) + end)

    try:
        for current in targets:
            if len(agent._did) + len(done) + len(unclear) >= agent.max_actions:
                raise loop.Halt("unverified", f"I stopped after {agent.max_actions} actions.")
            if loop.time.monotonic() > agent._deadline:
                raise loop.Halt("unverified", "I stopped here because it took too long.")
            agent.desktop.stop.check()
            now = agent._observe(patient=False) if after is None else after
            if now.dialog and now.dialog != obs.dialog:
                raise loop.Halt("unverified", loop._asks(now.dialog))
            if loop._place_of(now) != loop._place_of(obs) or now.window != obs.window:
                raise loop.Halt("unverified", "Another window or page is in front now.")
            if now.truncated:
                raise loop.Halt("unverified", f"{loop.CHANGED} on this step.")
            found = special.same_control(agent.desktop, current, obs, now)
            if found is None or not loop._valid_rect(found.rect):
                raise loop.Halt("unverified", f"I could not tell for sure where {names[current.id]} is now.")
            _special_safe(agent, now, found)
            if found.checked is None:
                raise loop.Halt("unverified", f"The state of {names[current.id]} is unknown.")
            if found.checked is desired:
                already.append(current)
                after = now
                continue
            if found.cut:
                if (uncovered := agent._uncover(now, found)) is None:
                    raise loop.Halt("unverified", f"{loop.CHANGED}.")
                now, found = uncovered
                if now.dialog and now.dialog != obs.dialog:
                    raise loop.Halt("unverified", loop._asks(now.dialog))
                if loop._place_of(now) != loop._place_of(obs) or now.window != obs.window or now.truncated:
                    raise loop.Halt("unverified", f"{loop.CHANGED}.")
                _special_safe(agent, now, found)
                if found.checked is None:
                    raise loop.Halt("unverified", f"The state of {names[current.id]} is unknown.")
                if found.checked is desired:
                    already.append(current)
                    after = now
                    continue
            single = Action(Kind.SET_CHECKED, id=found.id, checked=desired)
            agent._did[step:] = []
            after, clicked = _set_checked_one(agent, single, now, found, step)
            agent._did[step:] = []
            (done if clicked else already).append(current)
    except loop.Unseen:
        if current not in done and current not in unclear:
            unclear.append(current)
        halt = loop.Halt("unverified",
                         f"I could not verify that {names[current.id]} was {'on' if desired else 'off'}.")
    except Paused:
        if len(agent._did) > step and current not in done and current not in unclear:
            unclear.append(current)
        if done or already or unclear:
            agent._did[step:] = [told(False, " (interrupted)")]
            agent._sure = False
            agent._note(f"{told(False).model}. The user interrupted it.")
        else:
            agent._did[step:] = []
        raise
    except Stopped as stopped:
        if len(agent._did) > step and current not in done and current not in unclear:
            unclear.append(current)
        if done or already or unclear:
            agent._did[step:] = [told(False, " (interrupted)")]
            agent._sure = False
            agent._note(f"{agent._did[-1].model}.")
            return agent._ended("stopped", str(stopped))
        agent._did[step:] = []
        return agent._told("stopped", str(stopped))
    except loop.Halt as stopped:
        if stopped.status == "refused":
            agent._trace.write("blocked", action=words.ask, why=stopped.why)
        if len(agent._did) > step and current not in done and current not in unclear:
            unclear.append(current)
        halt = stopped
    except DesktopError as error:
        if len(agent._did) > step and current not in done and current not in unclear:
            unclear.append(current)
        halt = loop.Halt("unverified", f"Then I had to stop: {error}.")
    if halt and halt.status in ("refused", "stopped") and not (done or already or unclear):
        agent._did[step:] = []
        return agent._told(halt.status, halt.why)
    agent._did[step:] = [told(not (halt or unclear))]
    agent._last = None
    if done or (already and not halt and not unclear):
        agent._idle = -1
    agent._sure = not halt and not unclear
    if after is not None:
        agent._screen = after
    agent._note(f"{agent._did[-1].model}.")
    if halt:
        return agent._ended(halt.status, halt.why, problem=halt.why.removeprefix("Then I had to stop: "))
    if action.last:
        return agent._ended("done")
    return None


def _select_option(agent: Agent, action: Action, obs: Observation, target: Element, words: Phrase,
                   step: int) -> tuple[Observation, str, str]:
    wanted = special.label(action.text)

    def no_open(element: Element) -> bool:
        return element.expanded is True or special.label(element.value) == wanted

    before, target, clicked = _special_click(agent, action, obs, target, step,
                                             refresh=lambda: _special_fresh(agent, obs, target), skip=no_open)
    if not clicked and special.label(target.value) == wanted:
        return before, f"{quote(action.text)} was already selected in {name_of(target, before)}", ""

    def menu(now: Observation) -> list[Element] | None:
        return special.options(agent.desktop, target, before, now)

    opened = _special_wait(agent, action, before, 1.2, lambda now: bool(menu(now)))
    if opened is None:
        raise loop.Unseen("I could not read the complete list of options for that dropdown.")

    def match(now: Observation) -> Element:
        found = [e for e in menu(now) or () if special.label(e.name) == wanted]
        if not found:
            raise loop.Unseen(f"I could not identify an option for {quote(action.text)}.")
        if len(found) != 1 or found[0].name.endswith("…") or len(found[0].name) >= 200:
            why = "More than one option matches" if len(found) > 1 else "I could not identify an option for"
            raise loop.Halt("unverified", f"{why} {quote(action.text)}.")
        if not found[0].enabled:
            raise loop.Halt("unverified", f"The option {quote(action.text)} is disabled.")
        return found[0]

    option = match(opened)

    def refresh_option() -> tuple[Observation, Element]:
        now, current = _special_fresh(agent, opened, option)
        if match(now).id != current.id:
            raise DesktopError("the dropdown options changed")
        return now, current

    opened, option = refresh_option()
    _special_click(agent, action, opened, option, step, refresh=refresh_option, option=True)

    def chosen(now: Observation) -> bool:
        current = special.same_control(agent.desktop, target, before, now)
        if (current is None or now.menu_items is not None or current.expanded
                or special.label(current.value) != wanted):
            return False
        return not current.popup or (current.expanded is False and not any(
            e.id != current.id and e.popup == current.popup for e in now.elements))

    after = _special_wait(agent, action, before, 1.2, chosen)
    if after is None:
        raise loop.Unseen(f"I could not verify that {quote(action.text)} was selected.")
    old = loop._old_value(target.value) if agent._cloud and not target.secure else ""
    model_did = f"Set {name_of(target, before)} to {quote(option.name)} from {quote(old)}" if old else ""
    return after, words.did, model_did

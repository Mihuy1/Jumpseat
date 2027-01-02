"""Execution of the cloud-only `search_web` Action."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from typing import TYPE_CHECKING

from ...desktop.base import PAGE_PATIENCE
from ...types import (
    Action,
    Address,
    AppRef,
    DesktopError,
    Element,
    Kind,
    Observation,
    Outcome,
    Paused,
    Uncertain,
)
from .. import approval, loop, search, special
from ..gate import Judged, Refused
from ..words import Phrase, phrase, quote

if TYPE_CHECKING:
    from ..loop import Agent

# The clock is `loop.time`, as the deadline is set with it and tests and evals replace it there.


def _search_browser(agent: Agent, obs: Observation) -> tuple[AppRef, bool]:
    """Allowed browser for `search_web`, and whether it must be activated first."""
    if obs.app:
        with suppress(DesktopError):
            current = agent.desktop.resolve_app(obs.app)
            if current.browser and (not obs.app_id or current.app_id == obs.app_id):
                return current, False
    default = agent.desktop.resolve_app("default browser")
    if not default.browser:
        raise DesktopError("no web browser is available")
    return default, obs.app_id != default.app_id


def run(agent: Agent, action: Action, obs: Observation) -> Outcome | None:
    if not getattr(agent.model, "host", ""):
        raise DesktopError("this planning model has no web search Action")
    query = search.normalize_query(action.text)
    engine = action.engine
    if not query or engine not in ("default", "google"):
        raise DesktopError("a web search needs a query and a valid engine")
    action = replace(action, text=query, engine=engine)
    words = phrase(action, obs)
    if why := approval.blocked(action, obs, never=agent.never):
        agent._trace.write("blocked", action=words.ask, why=why)
        return agent._told("refused", why)
    browser, activate = _search_browser(agent, obs)
    if why := approval.blocked(action, obs, target=browser, never=agent.never):
        agent._trace.write("blocked", action=words.ask, why=why)
        return agent._told("refused", why)
    if engine == "default" and search.looks_like_address(query):
        raise DesktopError("that looks like a web address or path, not a search query. Use open for a website")
    if agent.dry_run:
        return Outcome("unverified", f"Dry run, nothing was done. First action: {words.ask}.")
    field = search.google_search_field(obs) if engine == "google" and not activate else None
    if field is not None:
        type_action = Action(Kind.TYPE, id=field.id, text=query, submit=True, add=False)
        if why := approval.blocked(type_action, obs, field, never=agent.never):
            agent._trace.write("blocked", action=words.ask, why=why)
            return agent._told("refused", why)
        question = agent._question(action, obs, field) or agent._question(type_action, obs, field)
    else:
        question = agent._question(action, obs, None)
    if question and not agent._allowed(question):
        agent._denied = words.ask
        return Outcome("stopped", f"You didn’t allow it: {words.ask}")
    fresh = agent._observe(patient=False)
    agent.desktop.stop.check()
    if (loop._place_of(fresh) != loop._place_of(obs) or fresh.window != obs.window
            or bool(question) and loop._fields(fresh) != loop._fields(obs)):
        agent._revalidation_failed("place_changed", obs, fresh)
        agent._note(loop.CHANGED)
        return None
    if why := approval.blocked(action, fresh, target=browser, never=agent.never):
        agent._trace.write("blocked", action=words.ask, why=why)
        return agent._told("refused", why)
    if field is not None:
        now_field = special.same_control(agent.desktop, field, obs, fresh)
        type_action = Action(Kind.TYPE, id=field.id, text=query, submit=True, add=False)
        if (now_field is None or not now_field.enabled or not now_field.editable or now_field.secure
                or not loop._near(now_field, field)
                or approval.blocked(type_action, fresh, now_field, never=agent.never)
                or (agent._question(action, fresh, now_field) or agent._question(type_action, fresh, now_field)) != question):
            if question:
                agent._revalidation_failed("question_changed", obs, fresh)
                agent._note(loop.CHANGED)
                return None
            field = None
        else:
            field = now_field
    elif agent._question(action, fresh, None) != question:
        agent._revalidation_failed("question_changed", obs, fresh)
        agent._note(loop.CHANGED)
        return None
    obs = fresh
    if loop.time.monotonic() > agent._deadline:
        return agent._ended("unverified", "I stopped here because it took too long.")
    agent._tried.append((loop._step(action, None), loop._things(obs)))
    agent._event("action", words.doing)
    agent._closing = None
    agent._sent = loop.time.monotonic()
    agent._acted.append(action)
    agent._after = obs
    final = action.last and not agent._wants_more_than(f"{query} {engine} {words.did} search web google for")
    judged = Judged(action, obs, goal=browser, approved=question)
    if engine == "google":
        if field is not None:
            if agent._has_unverified_edit(obs, field):
                agent._trace.write("search_web", engine=action.engine, route="google_field",
                                   verified=False, reason="unverified_edit")
                return _finish_search_failure(
                    agent,
                    action,
                    f"Tried to search Google for {quote(query)}, "
                    "but the previous edit in the search field was unverified",
                    loop.UNVERIFIED_EDIT,
                    after=obs,
                )
            try:
                return _search_google_field(agent, action, obs, field, words, final, question)
            except Refused:
                raise
            except DesktopError:
                pass  # nothing was sent; fall back to the explicit Google search URL
        return _search_google_url(agent, judged, browser, words, final)
    return _search_address_bar(agent, judged, browser, activate, words, final)


def _search_google_field(agent: Agent, action: Action, obs: Observation, field: Element,
                         words: Phrase, final: bool, question: str) -> Outcome | None:
    query = action.text
    type_action = Action(Kind.TYPE, id=field.id, text=query, submit=True, add=False)
    agent._trace.write("action", action=words.ask, tool=action.kind, engine=action.engine, route="google_field")
    try:
        agent._type(Judged(type_action, obs, field, approved=question))
    except loop.NoReturn as error:
        if not error.verified:
            agent._record_unverified_edit(obs, field)
            return _finish_search_failure(
                agent, action, f"Tried to search Google for {quote(query)}, but typing was uncertain",
                f"Typing into the Google search field was uncertain ({error}), so I did not press Return",
            )
        return _finish_search_failure(
            agent, action, f"Typed {quote(query)} into the Google search field, but did not press Return",
            f"Typed {quote(query)} into the Google search field, but did not press Return: {error}",
        )
    except Uncertain as error:
        agent._record_unverified_edit(obs, field)
        return _finish_search_failure(
            agent, action, f"Tried to search Google for {quote(query)}, but typing was uncertain",
            f"Typing into the Google search field was uncertain ({error}), so I did not press Return",
        )
    except Paused:
        agent._did.append(loop.Did(action.kind, f"Tried to search Google for {quote(query)} (interrupted)", False))
        agent._sure = False
        agent._note(f"I was interrupted while searching Google for {quote(query)}. Please check the search field")
        raise
    return _verify_search(agent, action, obs, obs, words, final, route="google_field")


def _search_google_url(agent: Agent, judged: Judged, browser: AppRef, words: Phrase, final: bool) -> Outcome | None:
    action, obs, gate = judged.action, judged.obs, agent._gate
    url = search.google_url(action.text)
    if why := (approval.blocked(Action(Kind.OPEN), obs, target=url, never=agent.never)
               or approval.blocked_app(browser, agent.never)):
        agent._trace.write("blocked", action=words.ask, why=why)
        return agent._told("refused", why)
    agent._trace.write("action", action=words.ask, tool=action.kind, engine=action.engine, route="google_url")
    try:
        gate.open(judged, url, browser)
    except Paused:
        agent._did.append(loop.Did(action.kind, f"Tried to search Google for {quote(action.text)} (interrupted)", False))
        agent._sure = False
        agent._note(f"I was interrupted while opening Google search for {quote(action.text)}")
        raise
    except Uncertain as error:
        return _finish_search_failure(
            agent, action, f"Tried to search Google for {quote(action.text)}, but opening it was uncertain",
            f"Opening Google search was uncertain: {error}",
        )
    return _verify_search(agent, action, obs, obs, words, final, route="google_url")


def _search_address_bar(agent: Agent, judged: Judged, browser: AppRef, activate: bool,
                        words: Phrase, final: bool) -> Outcome | None:
    """Each key is judged as the search it is part of, on the latest reading."""
    action, obs, gate = judged.action, judged.obs, agent._gate
    query = action.text
    cur = obs
    activated = False
    if activate:
        agent._event("status", f"Opening {browser.name}")
        agent._trace.write("action", action=f"Open {browser.name}", tool=action.kind, engine=action.engine)
        try:
            gate.open(judged, browser)
        except Paused:
            agent._did.append(loop.Did(action.kind, f"Tried to open {browser.name} (interrupted)", False))
            agent._sure = False
            agent._note(f"I was interrupted while opening {browser.name}")
            raise
        except Uncertain as error:
            return _finish_search_failure(
                agent, action, f"Tried to open {browser.name}, but opening it was uncertain",
                f"Opening {browser.name} was uncertain: {error}",
            )
        activated = True
        try:
            ready = _wait_search(
                agent,
                lambda now: now.app_id == browser.app_id and not now.dialog and not agent._blocked_place(now),
                seconds=PAGE_PATIENCE, allow_place_change=True, before=obs,
            )
        except Paused:
            agent._did.append(loop.Did(action.kind, f"Opened {browser.name} (interrupted)", False))
            agent._sure = False
            agent._note(f"Opened {browser.name}, but the user interrupted before searching")
            raise
        if ready is None or ready.app_id != browser.app_id:
            return _finish_search_failure(
                agent, action, f"Tried to search the web for {quote(query)}, but {browser.name} did not come to the front",
                f"Tried to search the web for {quote(query)}, but {browser.name} did not come to the front",
                after=ready,
            )
        if why := agent._blocked_place(ready):
            agent._trace.write("blocked", action=words.ask, why=why)
            agent._did.append(loop.Did(action.kind, f"Opened {browser.name}, then stopped", False))
            agent._sure = False
            return agent._told("refused", why)
        if ready.secure_input or (ready.focused and ready.focused.secure):
            agent._trace.conceal()
            why = "A password is being entered, so I’m keeping my hands off."
            agent._trace.write("blocked", action=words.ask, why=why)
            agent._did.append(loop.Did(action.kind, f"Opened {browser.name}, then stopped", False))
            agent._sure = False
            return agent._told("refused", why)
        if ready.dialog:
            return _finish_search_failure(
                agent, action, f"Opened {browser.name}, but a dialog came up", loop._asks(ready.dialog), after=ready,
            )
        cur = ready
        agent._after = cur

    if why := approval.blocked(action, cur, target=browser, never=agent.never):
        agent._trace.write("blocked", action=words.ask, why=why)
        if activated:
            agent._did.append(loop.Did(action.kind, f"Opened {browser.name}, then stopped", False))
            agent._sure = False
        return agent._told("refused", why)
    agent._trace.write("action", action=words.ask, tool=action.kind, engine=action.engine, route="address_bar")
    try:
        gate.key(replace(judged, obs=cur), "cmd+l")
    except Paused:
        did = f"Tried to focus the browser address bar for {quote(query)} (interrupted)"
        if activated:
            did = f"Opened {browser.name}, then {did[:1].lower()}{did[1:]}"
        agent._did.append(loop.Did(action.kind, did, False))
        agent._sure = False
        agent._note(f"{did}. Nothing was typed")
        raise
    except Uncertain as error:
        agent._trace.write("search_web", engine=action.engine, route="address_bar", verified=False,
                           reason="address_bar_not_focused")
        did = (f"Opened {browser.name}, but focusing the address bar was uncertain" if activated
               else f"Tried to search the web for {quote(query)}, but focusing the address bar was uncertain")
        return _finish_search_failure(
            agent, action, did,
            f"Focusing the browser address bar was uncertain ({error}), so I did not type the search",
            after=cur,
        )
    except DesktopError as error:
        if activated:
            return _finish_search_failure(
                agent, action, f"Opened {browser.name}, but could not focus the address bar",
                f"Opened {browser.name}, but could not focus the address bar: {error}",
                after=cur,
            )
        raise

    try:
        focused = _wait_search(
            agent,
            lambda now: (now.window_key == cur.window_key and now.app_id == cur.app_id
                         and search.is_address_bar(now.focused)),
            seconds=1.0, allow_place_change=False, before=cur,
        )
    except Paused:
        agent._did.append(loop.Did(action.kind, f"Tried to focus the address bar for {quote(query)} (interrupted)", False))
        agent._sure = False
        agent._note("The user interrupted while focusing the browser address bar. Nothing was typed")
        raise
    if (focused is None or focused.window_key != cur.window_key or focused.app_id != cur.app_id
            or not search.is_address_bar(focused.focused)):
        if focused is not None and (why := agent._blocked_place(focused)):
            agent._trace.write("blocked", action=words.ask, why=why)
            agent._did.append(loop.Did(action.kind, f"Tried to search the web for {quote(query)}, but stopped", False))
            agent._sure = False
            return agent._told("refused", why)
        if focused is not None and (focused.secure_input or (focused.focused and focused.focused.secure)):
            agent._trace.conceal()
            why = "A password is being entered, so I’m keeping my hands off."
            agent._trace.write("blocked", action=words.ask, why=why)
            agent._did.append(loop.Did(action.kind, f"Tried to search the web for {quote(query)}, but stopped", False))
            agent._sure = False
            return agent._told("refused", why)
        if focused is not None and focused.dialog and focused.dialog != cur.dialog:
            return _finish_search_failure(
                agent, action, f"Tried to search the web for {quote(query)}, but a dialog came up",
                loop._asks(focused.dialog), after=focused,
            )
        agent._trace.write("search_web", engine=action.engine, route="address_bar", verified=False,
                           reason="address_bar_not_focused")
        return _finish_search_failure(
            agent, action,
            f"Tried to search the web for {quote(query)}, but could not verify address bar focus",
            "I could not verify that the browser address bar had focus, so I did not type the search",
            after=focused,
        )

    try:
        gate.type_text(replace(judged, obs=focused), query)
    except Paused:
        agent._did.append(loop.Did(action.kind, f"Tried to search the web for {quote(query)} (interrupted)", False))
        agent._sure = False
        agent._note(f"I was interrupted while typing the search for {quote(query)}. Please check the address bar")
        raise
    except (DesktopError, Uncertain) as error:
        agent._trace.write("search_web", engine=action.engine, route="address_bar", verified=False,
                           reason="typing_uncertain" if isinstance(error, Uncertain) else "typing_failed")
        return _finish_search_failure(
            agent, action,
            f"Tried to search the web for {quote(query)}, but typing {'was uncertain' if isinstance(error, Uncertain) else 'failed'}",
            f"Typing the search {'was uncertain' if isinstance(error, Uncertain) else 'failed'} ({error}), so I did not press Return",
            after=focused,
        )

    try:
        typed = _wait_search(
            agent,
            lambda now: (now.window_key == cur.window_key and now.app_id == cur.app_id
                         and search.is_address_bar(now.focused)
                         and search.query_matches(query, now.focused.value)),
            seconds=0.6, allow_place_change=False, before=cur,
        )
    except Paused:
        agent._did.append(loop.Did(action.kind, f"Typed {quote(query)} in the address bar (interrupted)", False))
        agent._sure = False
        agent._note("The user interrupted while checking the browser address bar. Return was not pressed")
        raise
    if typed is not None and (why := agent._blocked_place(typed)):
        agent._trace.write("blocked", action=words.ask, why=why)
        agent._did.append(loop.Did(action.kind, f"Tried to search the web for {quote(query)}, but stopped", False))
        agent._sure = False
        return agent._told("refused", why)
    if typed is not None and (typed.secure_input or (typed.focused and typed.focused.secure)):
        agent._trace.conceal()
        why = "A password is being entered, so I’m keeping my hands off."
        agent._trace.write("blocked", action=words.ask, why=why)
        agent._did.append(loop.Did(action.kind, f"Tried to search the web for {quote(query)}, but stopped", False))
        agent._sure = False
        return agent._told("refused", why)
    if (typed is None or typed.window_key != cur.window_key or typed.app_id != cur.app_id
            or typed.dialog != cur.dialog
            or not search.is_address_bar(typed.focused)
            or not search.query_matches(query, typed.focused.value)):
        agent._trace.write("search_web", engine=action.engine, route="address_bar", verified=False,
                           reason="query_mismatch_or_focus_lost")
        return _finish_search_failure(
            agent, action,
            f"Tried to search the web for {quote(query)}, but did not press Return",
            "The browser address bar did not show only that query with focus, so I did not press Return",
            after=typed,
        )

    try:
        gate.key(replace(judged, obs=typed), "return")
    except Paused:
        agent._did.append(loop.Did(action.kind, f"Typed {quote(query)} in the address bar (interrupted)", False))
        agent._sure = False
        agent._note(f"Typed {quote(query)} in the address bar, but the user interrupted before pressing Return")
        raise
    except (DesktopError, Uncertain) as error:
        return _finish_search_failure(
            agent, action, f"Typed {quote(query)} in the address bar, but did not press Return",
            f"Typed {quote(query)} in the address bar, but could not press Return: {error}",
            after=typed,
        )
    return _verify_search(agent, action, cur, typed, words, final, route="address_bar")


def _wait_search(agent: Agent, ready: Callable[[Observation], bool], *, seconds: float,
                 allow_place_change: bool, before: Observation) -> Observation | None:
    began = loop.time.monotonic()
    end = min(began + seconds, agent._deadline)
    delay = 0.04
    now: Observation | None = None
    while True:
        agent.desktop.stop.check()
        try:
            now = agent._observe(patient=False)
        except DesktopError:
            now = None
        if now is not None:
            known = replace(now, address=Address.NONE) if allow_place_change and now.address is Address.UNREADABLE else now
            if agent._blocked_place(known) or now.secure_input or (now.focused and now.focused.secure):
                return now
            if now.dialog and now.dialog != before.dialog:
                return now
            if not allow_place_change and (now.window_key, now.app_id) != (before.window_key, before.app_id):
                return now
            if ready(now):
                return now
        if loop.time.monotonic() >= end:
            return now
        agent.desktop.stop.wait(min(delay, max(0.0, end - loop.time.monotonic())))
        delay = min(delay * 2, 0.16)


def _finish_search_failure(agent: Agent, action: Action, did: str, note: str,
                           after: Observation | None = None) -> None:
    agent._did.append(loop.Did(action.kind, did, False))
    agent._sure = False
    if after is not None:
        agent._screen = agent._after = after
    agent._note(note)


def _verify_search(agent: Agent, action: Action, before: Observation, sent_obs: Observation,
                   words: Phrase, final: bool, *, route: str) -> Outcome | None:
    query, engine = action.text, action.engine

    def matched(now: Observation) -> bool:
        if now.dialog or agent._blocked_place(now):
            return False
        return search.verified(query, engine, before, now)

    try:
        after = agent._settle(sent_obs, True, enough=matched)
    except Paused:
        did = f"{words.did} (interrupted)"
        agent._did.append(loop.Did(action.kind, did, False))
        agent._sure = False
        agent._note(f"{words.did}, but the user interrupted while waiting for search results")
        raise
    except (DesktopError, Uncertain) as error:
        agent._trace.write("search_web", engine=engine, route=route, verified=False, reason="verification_failed")
        return _finish_search_failure(
            agent,
            action,
            f"Tried to {words.ask[:1].lower()}{words.ask[1:]}, but could not confirm the search results",
            f"Could not read the browser while verifying the search ({error})",
        )
    if why := agent._blocked_place(after):
        agent._did.append(loop.Did(action.kind, f"{words.did}, then a blocked window came up", False))
        agent._sure = False
        agent._screen = None
        return agent._told("refused", why)
    if after.dialog and after.dialog != sent_obs.dialog:
        agent._did.append(loop.Did(action.kind, words.did, False))
        agent._sure = False
        agent._screen = agent._after = after
        return agent._ended("unverified", loop._asks(after.dialog))
    ok = matched(after)
    agent._trace.write("search_web", engine=engine, route=route, verified=ok)
    agent._last = (action, loop._signature(after)) if loop._signature(after) == loop._signature(before) and not ok else None
    agent._sure = ok
    if not agent._same_screen(loop._things(before), loop._things(after)):
        agent._idle = -1
    agent._screen = agent._after = after
    if ok:
        agent._did.append(loop.Did(action.kind, words.did))
        changed = loop.changes(before, after, agent.never)
        if loop._unfilled(before, after):
            changed += ". The main content may still be loading"
        agent._note(f"{words.did}. Result: {changed}")
        return agent._ended("done") if final else None
    did = f"Tried to {words.ask[:1].lower()}{words.ask[1:]}, but could not confirm the search results"
    agent._did.append(loop.Did(action.kind, did, False))
    agent._note(f"{did}. Result: {loop.changes(before, after, agent.never)}")
    return None

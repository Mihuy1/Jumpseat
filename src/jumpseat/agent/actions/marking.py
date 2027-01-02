"""Marks on the screen, and the `scroll_to_text` Action, which brings a place on a page into view.

`drawn` ends a Request with the marks of an answer, and `highlighted` adds what `scroll_to_text` was asked to highlight."""
from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import replace
from typing import TYPE_CHECKING

from ...types import (
    Action,
    Column,
    DesktopError,
    Element,
    Kind,
    Observation,
    Outcome,
    Paused,
    Uncertain,
)
from .. import approval, drawing, loop, reveal
from ..addresses import plain
from ..gate import Judged
from ..words import phrase, quote

if TYPE_CHECKING:
    from ..loop import Agent

# The clock is `loop.time`, as the deadline is set with it and tests and evals replace it there.

MOVES = 3  # scrolls to bring a marked place into view: one, and two corrections
REST_POLL = 0.04  # seconds between position reads while waiting for a scroll to settle
REST_STABLE = 5  # consecutive identical readings (~160ms span) to ride out smooth-scroll stalls
REST_IDLE = 0.5  # seconds before giving up when nothing has moved at all
REST_MAX = 2.0  # seconds; smooth scrolls can animate for ~1.2s


def drawn(agent: Agent, action: Action, obs: Observation, answer: str) -> Outcome | None:
    """Ends with marks on the screen, where things are now: the answer took a while. What was drawn is told by code
    alone. A page is only moved when the user asked to be shown something; marks on an answer are an extra."""
    show = action.show or not answer
    now, found, lost = agent._same_place(obs), [], 0
    if now is not None:
        found, lost = _find(agent, action.marks, obs, now, show)
    if agent._missing_name and not any(_matches_missing(agent, f) for f in found):
        return agent._ended("unverified", answer=answer)
    if show and now is not None and _must_open(agent, found):
        now = _bring_fold(agent, obs, now, found)
        found, lost = drawing.find(action.marks, agent._shown | agent._texts, obs, now, agent.desktop) if now is not None else ([], 0)
        if _must_open(agent, found):
            return _open_first(agent, found)
    changed = now is None
    if show and found:
        now, found, gone = _bring(agent, obs, now, found)
        lost, changed = lost + gone, now is None
        if now is not None and _must_open(agent, found):  # only now it could be seen that it is folded
            return _open_first(agent, found)
    ready = [f for f in found if f.shown]
    kept, moved_off = _still_there(agent, now, ready) if now is not None else ([], [])
    ready += kept
    if ready and now is not None:
        ready, unstable = drawing.settle(ready, agent.desktop, now.column, trim=_trim_place)
        if unstable:
            moved_off.extend(f for f in unstable if any(f is k for k in kept))
            lost += sum(not any(f is k for k in kept) for f in unstable)
            if not ready:
                changed = True
        ready = [f for f in ready if f.shown]
    made = drawing.draw(ready, now, agent.desktop) if ready and now is not None else None
    agent._trace.write("drawing", marks=len(ready) if made else 0, lost=lost, changed=changed,
                       out_of_view=len(found) - len(ready))
    cloud = bool(getattr(agent.model, "host", ""))
    sure = agent._sure and (not cloud or agent._did[-1].clear) if agent._did else True
    if made is None:
        if not show or answer and agent._pictured:  # what only the screenshot shows has no place to mark
            return agent._ended("done" if sure else "unverified", answer=answer)
        why = ("The screen changed" if changed or ready else "It is folded away on the page" if any(f.folded for f in found)
               else "I could not scroll to it" if found else "I could not find the place")
        why = f"{why}, so I drew nothing."
        return agent._ended("unverified", why, answer) if agent._did else Outcome("unverified", why, answer=answer)
    marked, problem, missing = _told_marks(ready, found, lost)
    if moved_off:
        problem = " ".join(filter(None, [problem, _not_marked(moved_off)]))
    told = " ".join(filter(None, [marked, problem]))
    agent._marked = _remembered_marks(ready)
    # What could not be scrolled to by its text is marked after all.
    agent._missed, agent._highlights = None, []
    outcome = agent._ended("done" if sure and not missing and not moved_off else "unverified", told, answer,
                           problem)
    if not agent._did:
        outcome.message, outcome.reason = told, problem
    outcome.drawing = made
    return outcome


def scroll_to_text(agent: Agent, action: Action, obs: Observation) -> Outcome | None:
    """Brings the place on the page that the model names into view, as `drawn` does for what it shows. But the request
    can go on, and the model is told when it did not get there, so that it can try other words. With `highlight` the place
    is marked when the request ends, see `highlighted`."""
    on = action.marks[0]["on"]
    listed = obs.by_id(on["id"]) if on["id"] in agent._shown | agent._texts else None
    words = phrase(replace(action, text=action.text or (listed.name if listed else on["area"].strip())), obs)
    what = words.ask.removeprefix("Scroll to ")
    if why := approval.blocked(action, obs, never=agent.never):
        agent._trace.write("blocked", action=words.ask, why=why)
        return agent._told("refused", why)
    if agent.dry_run:
        return Outcome("unverified", f"Dry run, nothing was done. First action: {words.ask}.")
    now = agent._same_place(obs)  # deciding took a while
    if now is None or not agent._may_scroll(now):
        agent._note(loop.CHANGED)
        return None
    agent._tried.append((loop._step(action, None), loop._things(obs)))
    agent._closing = None
    step = len(agent._did)
    found, _ = _find(agent, action.marks, obs, now, True)
    if agent._missing_name and (not found or not _matches_missing(agent, found[0])):
        agent._last = action, loop._signature(obs)
        agent._note(f"{agent._missed} Do not substitute another destination. Continue with independent actions.")
        return None
    try:
        if found and found[0].folded and not found[0].shown:  # to where "show more" is
            now = _bring_fold(agent, obs, now, found)
            found = _find(agent, action.marks, obs, now, True)[0] if now is not None else []
        if found and now is not None:
            now, found, _ = _bring(agent, obs, now, found)
    except Paused:
        agent._sure = False  # it may be half way there
        raise
    moved = len(agent._did) > step  # what `_move` added, which is told as one thing here
    shown = now is not None and bool(found) and _in_view(found[0], now.column)
    agent._trace.write("scroll_to_text", words=action.text, found=bool(found), shown=shown)
    if shown:
        did = f"Scrolled to {what}" if moved else f"{what[:1].upper()}{what[1:]} was in view already"
        agent._did[step:] = [loop.Did(action.kind, did)]
        agent._sure, agent._last = True, None if moved else (action, loop._signature(obs))
        agent._missed = None
        agent._missing_name = ""
        if moved:
            agent._idle = -1  # `_turns_to_the_end` adds one
        later = ""
        if action.highlight and agent.draws:
            agent._highlights.append((found[0], _page(now), _highlight_text(agent, found[0])))
            later = ". It will be marked when you are done, so don't mark it again"
        agent._note(f"{did}{later}. Result: see the screen")
        return agent._ended("done") if action.last else None
    folded, hint = bool(found) and found[0].folded, ""
    if folded:
        but = "it is folded away on the page"
        hint = ('. Scrolling doesn\'t help. Open it first: click "show more", or use click_by_sight for "show more" if '
                "that is not in the list. Then use scroll_to_text again")
    elif now is None:
        but = "the screen changed"
    elif found:
        but = "could not bring it into view"
    else:
        but = "could not find it"
        hint = (". Give words that are there only once, exactly as listed, such as a title: the same words in two places "
                "can't be told apart. If it is not in the list, scroll on. Keep the same destination. Never "
                "substitute another heading for one the user named. If absent, leave it unmarked and continue "
                "only with independent actions the user requested")
    reason = ""  # when the page was moved, what was done says it
    if moved:
        agent._did[step:] = [loop.Did(action.kind, f"Tried to scroll to {what}, but {but}", False)]
    else:
        reason = (f"{what[:1].upper()}{what[1:]} is folded away on the page." if folded
                  else f"I could not {'scroll to' if found else 'find'} {what}{'' if found else ' on the page'}.")
    # Not `_sure`: that stays what the actions before made it, for when the place is marked after all.
    agent._missed, agent._last = reason, (action, loop._signature(obs))
    # A retry can use another title to disambiguate a repeated site name. If the literal
    # destination was absent altogether, a different heading is not evidence of success.
    name = plain(action.text)
    if not found and not moved and now and _named(agent._request, name):
        texts = [e.full or e.name for e in now.elements if not e.secure]
        if now.column:
            texts.extend(p.text for p in now.column.passages)
        if not any(name in plain(text) for text in texts):
            agent._missing_name = name
    agent._note(f"Tried to scroll to {what}, but {but}{hint}")
    return None


def highlighted(agent: Agent, outcome: Outcome) -> Outcome:
    """Marks what `scroll_to_text` was asked to highlight, where it is as the request ends: marked earlier, a later action
    could leave the box where the text was. Nothing is scrolled for it."""
    if not agent._highlights or outcome.status not in ("done", "unverified", "needs_user"):
        return outcome
    ready, gone, made = [], [found for found, _, _ in agent._highlights], None
    while True:
        try:
            agent.desktop.stop.check()
            now = agent._observe()
            if not agent._blocked_place(now):
                ready, gone = _still_there(agent, now, [])
                if ready:
                    def _col(f: drawing.Found, obs: Observation = now) -> Column | None:
                        return agent._column(obs, f.places[0].parts[0].element) if any(p.trimmed for p in f.places) else obs.column

                    ready, unstable = drawing.settle(ready, agent.desktop, _col, trim=_trim_place)
                    gone += unstable
                    off = [f for f in ready if not f.shown]
                    gone += off
                    ready = [f for f in ready if f.shown]
                made = drawing.draw(ready, now, agent.desktop) if ready else None
            break
        except Paused:
            agent._wait_for_user()
        except DesktopError:
            break
    agent._highlights = []
    agent._trace.write("drawing", marks=len(ready) if made else 0, lost=0, changed=made is None,
                       out_of_view=len(gone))
    told, problem = [], []
    if made is not None:
        outcome.drawing, agent._marked = made, _remembered_marks(ready)
        told.append(_told_marks(ready, ready, 0)[0])
    if gone or made is None:
        problem.append(_not_marked(gone or ready))
        if outcome.status == "done":
            outcome.status = "unverified"
    reason = outcome.message if outcome.reason is None else outcome.reason
    if problem and reason == loop.NOT_SURE:
        reason = ""
    outcome.reason = " ".join(filter(None, [reason, *problem]))
    outcome.message = " ".join(filter(None, [outcome.message, *told, *problem]))
    return outcome


def _find(agent: Agent, marks: tuple[dict, ...], obs: Observation, now: Observation,
          further: bool) -> tuple[list[drawing.Found], int]:
    """The places of what the model names, and how many have none. `further`: also in the text of the page that is out of
    view, which is read for longer when something is not found at once."""
    if further:
        now.column = agent._column(now)
    found, lost = drawing.find(marks, agent._shown | agent._texts, obs, now, agent.desktop)
    if further and lost and now.column and (now.column.more_above or now.column.more_below):  # further on in a long page
        now.column = agent._column(now, seconds=loop.SEARCH)
        found, lost = drawing.find(marks, agent._shown | agent._texts, obs, now, agent.desktop)
    return found, lost


def _matches_missing(agent: Agent, found: drawing.Found) -> bool:
    words = " ".join(part.words or part.element.name for place in found.places for part in place.parts)
    return f" {agent._missing_name} " in f" {plain(words)} "


def _highlight_text(agent: Agent, found: drawing.Found) -> tuple[str, ...] | None:
    """A page can reuse a text node for different words without changing its handle."""
    texts = []
    for place in found.places:
        for part in place.parts:
            element = part.element
            if element.handle is None:
                texts.append(element.full or element.name)
                continue
            try:
                look = agent.desktop.look_at(element)
            except DesktopError:
                return None
            if look is None:
                return None
            texts.append(look[1])
    return tuple(texts)


def _still_there(agent: Agent, now: Observation,
                 marked: list[drawing.Found]) -> tuple[list[drawing.Found], list[drawing.Found]]:
    """Of what is to be highlighted, what is in view on the same page, and what is not. `marked`: what gets a mark
    anyway, which needs no second one."""
    kept, gone = [], []
    for found, page, texts in agent._highlights:
        if page != _page(now) or texts is None or _highlight_text(agent, found) != texts:
            gone.append(found)
            continue
        column = agent._column(now, found.places[0].parts[0].element)
        there = all(drawing.measure(p, agent.desktop, column) for p in found.places)
        if there and column and not found.shown:
            _part_of_it([found], column)  # as when it was scrolled to
        if not there or not _in_view(found, column):
            gone.append(found)
        elif not any(f.places[0].rect == found.places[0].rect for f in marked + kept):
            kept.append(found)
    return kept, gone


def _must_open(agent: Agent, found: list[drawing.Found]) -> bool:
    return any(f.folded for f in found) and not any(f.shown for f in found) and not agent._unfold


def _open_first(agent: Agent, found: list[drawing.Found]) -> None:
    agent._unfold = True
    sight = "click_by_sight" if getattr(agent.model, "host", "") else "look"
    agent._note(f"Nothing was marked: {quote(next(f.said for f in found if f.folded))} is folded away. Scrolling "
                f'doesn\'t help. Open it first: click "show more", or use {sight} for "show more" if that is not in the list. '
                "Then answer with the marks again")


def _bring_fold(agent: Agent, obs: Observation, now: Observation, found: list[drawing.Found]) -> Observation | None:
    """Scrolls the page to the end of the fold that the marks are in, where "show more" is. Never to the text itself: that
    would scroll inside the fold, and "show more" out of it."""
    column = now.column
    element = next(f for f in found if f.folded).places[0].parts[0].element
    after = reveal.after_fold(element, column) if column else None
    if after is None or reveal.end_in_view(after.place, column.view):
        return now
    end = drawing.Place([drawing.Part(after.element)])
    if not drawing.measure(end, agent.desktop, column):
        return now
    return _bring(agent, obs, now, [drawing.Found("box", "", [end])])[0]


def _bring(agent: Agent, obs: Observation, now: Observation, found: list[drawing.Found],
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
            column = agent._column(now, first.places[0].parts[0].element)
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
        if stone is None and ready or not left or not agent._may_scroll(now):
            _part_of_it(together, column)
            break
        moved = _move(agent, now, together[0], stone and stone[0], far, wheel)
        if abs(moved) < 3:
            if wheel:
                _part_of_it(together, column)
                break
            wheel = True
        elif stone and not wheel:
            lands = min(1.0, max(0.0, (stone[1] - moved - column.view.y) / column.view.h))
        fresh = agent._same_place(obs, scrolled=True)
        if fresh is None:
            return None, found, gone
        fresh.column = agent._column(fresh)
        undone = False
        if not wheel and reveal.pushed(fresh.column):
            fresh, undone = _fold_back(agent, fresh), True
            if fresh is None:
                return None, found, gone
        now, before = fresh, len(found)
        found = [f for f in found if all(drawing.measure(p, agent.desktop, now.column) for p in f.places)]
        gone += before - len(found)
        for place in (p for f in found for p in f.places if undone and not p.shown):
            place.folded = True
    return now, found, gone


def _fold_back(agent: Agent, now: Observation) -> Observation | None:
    """Undoes it when a fold was scrolled inside, because it could not be seen before that the text was in one. By asking for
    its first text. None: another page is in front."""
    gate = agent._gate
    for _ in range(MOVES):
        top = reveal.pushed(now.column)
        if top is None or not agent._may_scroll(now):
            break
        agent._trace.write("action", action="Scroll the folded text back to its start")
        with suppress(DesktopError):
            gate.reveal(Judged(Action(Kind.SCROLL), now), top)
        agent.desktop.stop.wait(0.3)
        fresh = agent._same_place(now, scrolled=True)
        if fresh is None:
            return None
        fresh.column = agent._column(fresh)
        now = fresh
    return now


def _part_of_it(found: list[drawing.Found], column: Column) -> None:
    """Of something too tall for the window, what can be seen is marked."""
    for place in (p for f in found for p in f.places):
        _trim_place(place, column)


def _trim_place(place: drawing.Place, column: Column) -> None:
    view = column.view
    if (place.rect.h > reveal.FITS * view.h and not place.folded
            and (seen := [r for r in place.lines if r.y >= view.y and r.y + r.h <= view.y + view.h])):
        place.lines, place.shown, place.trimmed = seen, True, True


def _move(agent: Agent, obs: Observation, target: drawing.Found, stone: Element | None, far: float, wheel: bool) -> float:
    """Scrolls once, and returns by how much the target moved up. The mouse is only used when nothing else helps."""
    part, judged = target.places[0].parts[0], Judged(Action(Kind.SCROLL), obs)
    words = "Scroll to it", "Scrolling to it", "Scrolled to it"
    agent._event("action", words[1])
    agent._trace.write("action", action=words[0], by=round(far), wheel=wheel)
    agent.desktop.stop.check()
    old = target.places[0].lines[0].y
    gate = agent._gate
    try:
        if wheel:
            gate.scroll(judged, "down" if far > 0 else "up", part.element, abs(far))
        else:
            gate.reveal(judged, stone or part.element)
        now = _come_to_rest(agent, part, old)
    except Paused:
        agent._did.append(loop.Did(Kind.SCROLL, f"{words[2]} (interrupted)", False))
        agent._note("Began to scroll to the place that was asked for, but the user interrupted it")
        raise
    except (DesktopError, Uncertain):
        return 0.0
    if abs(old - now) >= 3 and not (agent._did and agent._did[-1].text == words[2]):
        agent._did.append(loop.Did(Kind.SCROLL, words[2]))
        agent._sure, agent._idle = True, -1
    return old - now


def _come_to_rest(agent: Agent, part: drawing.Part, old: float) -> float:
    """Where the words are once they have stopped moving, or when nothing seems to come."""
    start, last, same, moved = loop.time.monotonic(), None, 0, False
    while True:
        agent.desktop.stop.wait(REST_POLL)
        written = agent.desktop.written(part.element, part.words, part.last)
        look = None if written else agent.desktop.look_at(part.element)
        now = written.lines[0].y if written else look[0].y if look else old
        if now != old:
            moved = True
        if now == last:
            same += 1
        else:
            last, same = now, 1
        took = loop.time.monotonic() - start
        if moved and same >= REST_STABLE or not moved and took > REST_IDLE or took > REST_MAX:
            return now


def _named(request: str, name: str) -> bool:
    """A search copied from a description like 'where ...' can still be a guess at the page's words."""
    if not name or f" {name} " not in f" {plain(request)} ":
        return False
    # A short instruction and its destination ("scroll to reviews") need no quotation marks.
    # In a longer description the model can have picked out just a few words to try.
    if len(plain(request).split()) <= len(name.split()) + 3:
        return True
    quoted = re.findall(r"""(?<!\w)["“‘'«](.+?)["”’'»](?!\w)""", request)
    if any(f" {name} " in f" {plain(q)} " for q in quoted):
        return True
    pattern = r"\b" + r"\W+".join(name.split()) + r"\b"
    return any(any(c.isupper() for c in m.group()) for m in re.finditer(pattern, request, re.IGNORECASE))


def _in_view(found: drawing.Found, column: Column | None) -> bool:
    """Whether where it starts can be seen. `shown` alone doesn't say that of a thing without words of its own, which
    keeps a place at the edge of the view while it is out of it."""
    first = found.places[0].start or found.places[0].lines[0]
    if not found.shown or first.h <= 0:
        return False
    if column is None or reveal.beside(first, column.view):
        return True
    return first.y < column.view.y + column.view.h and first.y + first.h > column.view.y


def _told_marks(ready: list[drawing.Found], found: list[drawing.Found], lost: int) -> tuple[str, str, bool]:
    """What was drawn, what was not, and whether something is missing that can't be scrolled to."""
    def more(n: int, what: str) -> str:
        return f"{n} more {'is' if n == 1 else 'are'} {what}." if n else ""

    middle = drawing.around([f.rect for f in ready]).center[1]
    rest = [f for f in found if not f.shown]
    folded = sum(f.folded for f in rest)
    up = sum(f.rect.center[1] < middle for f in rest if not f.folded)
    n = len(ready)
    missing = [more(up, "further up"), more(len(rest) - folded - up, "further down"), more(folded, "folded away"),
               f"Could not find the place of {lost} more." if lost else ""]
    return f"Marked {n} thing{'s' if n > 1 else ''} on the screen.", " ".join(filter(None, missing)), bool(lost or folded)


def _page(obs: Observation) -> tuple:
    """`_place_of` without the "#" of the address, where some pages put the chapter that was scrolled to."""
    return loop._place_of(replace(obs, url=obs.url.partition("#")[0]))


def _remembered_marks(marked: list[drawing.Found]) -> str:
    return "Marked on the screen: " + ", ".join(quote(f.said, 60) for f in marked[:4]) + "."


def _not_marked(gone: list[drawing.Found]) -> str:
    what = quote(gone[0].said, 60) if len(gone) == 1 else f"{len(gone)} places"
    return f"I could not mark {what}, as the screen changed."

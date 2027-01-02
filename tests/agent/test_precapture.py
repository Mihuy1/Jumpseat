"""The Screen list that was read while the user spoke or typed the Request, as the agent gets it."""
import json
import time
from dataclasses import replace

import pytest
from fake import FakeDesktop, FakeModel, click, el, last, screen

from jumpseat.agent.loop import Agent
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Element, Paused, Precaptured, Rect

INBOX = screen(el(1, "button", "Archive"), window="Inbox")
DONE = screen(el(1, "button", "Undo"), window="Inbox")


class Counted(FakeDesktop):
    looks = 0

    def observe(self):
        self.looks += 1
        return super().observe()


def ask(desktop, seen, *answers, request="archive it", age=1.0, never=None, **how):
    model = FakeModel(*answers)
    agent = Agent(desktop, model, on_event=lambda e: None, confirm=lambda q: True,
                  **({"never": never} if never else {}))
    # Looks up to the first Decision are what precapture saves.
    complete = model.complete

    def first(*args, **more):
        agent.looks_before = getattr(agent, "looks_before", desktop.looks)
        return complete(*args, **more)

    model.complete = first
    agent.outcome = agent.run(request, precaptured=Precaptured(seen, time.monotonic() - age) if seen else None, **how)
    agent.lines = [json.loads(line) for line in agent._trace.path.read_text().splitlines()]
    agent.events = [line for line in agent.lines if line["kind"] == "precapture"]
    return agent


def test_the_first_decision_uses_it_and_the_target_is_still_checked_before_the_click():
    desktop = Counted(INBOX, {("click", "Archive"): DONE})
    agent = ask(desktop, INBOX, last(click(1)), precapture_wait=0.05)
    assert agent.looks_before == 0 and desktop.looks > 0
    assert desktop.sent == [("click", "Archive")] and agent.outcome.status == "done"
    [event] = agent.events
    assert event["hit"] is True and event["stage"] == "obs" and event["miss_reason"] is None
    assert event["wait_ms"] == 50 and 1000 <= event["age_ms"] < 2000


def test_an_instant_action_is_recognized_in_it():
    start = screen(el(1, "text", "Hello"))
    opened = screen(app="Chrome", app_id="test.chrome", window="New tab")
    chrome = AppRef("Chrome", "test.chrome")

    def looks(seen):
        desktop = Counted(start, {("open", "Chrome"): opened}, apps=[chrome])
        agent = ask(desktop, seen, request="open Chrome")
        assert desktop.sent == [("open", "Chrome")] and agent.outcome.instant
        return desktop.looks

    assert looks(start) == looks(None) - 1


PASSWORD = Element(1, "textfield", "Password", Rect(0, 0, 9, 9), focused=True, secure=True)


@pytest.mark.parametrize("age, changes, reason", [
    (26, {}, "expired"),
    (1, {"window": "Sent"}, "window_changed"),
    (1, {"window_key": "Safari:2"}, "window_changed"),
    (1, {"address": Address.UNREADABLE}, "unreadable"),
    (1, {"loading": True}, "loading"),
    (1, {"browser_loading": True}, "loading"),
    (1, {"secure_input": True}, "secure"),
    (1, {"elements": [PASSWORD]}, "secure"),
])
def test_one_that_may_no_longer_hold_is_read_anew(age, changes, reason):
    desktop = Counted(INBOX, {("click", "Archive"): DONE})
    agent = ask(desktop, replace(INBOX, **changes), last(click(1)), age=age)
    assert agent.looks_before == 1 and desktop.sent == [("click", "Archive")]
    [event] = agent.events
    assert event["hit"] is False and event["miss_reason"] == reason
    concealed = any(line["kind"] == "concealed" for line in agent.lines)
    assert concealed == (reason == "secure") and ("Archive" in json.dumps(agent.lines)) != concealed


def test_a_desktop_that_cannot_confirm_the_window_reads_anew():
    desktop = Counted(INBOX)
    desktop.front_window = lambda: None
    agent = ask(desktop, INBOX)
    assert agent.looks_before == 1 and agent.events[0]["miss_reason"] == "unverified"


def test_a_password_asked_for_by_the_fresh_window_keeps_the_event():
    agent = ask(Counted(replace(INBOX, secure_input=True)), None, precapture_miss="incomplete")
    assert [line["kind"] for line in agent.lines][:2] == ["concealed", "precapture"]
    assert agent.events[0]["hit"] is False and agent.events[0]["miss_reason"] == "incomplete"


def test_tabs_blocked_since_then_are_hidden():
    seen = screen(el(1, "tab", "MyBank"), el(2, "tab", "News", selected=True), window="News",
                  url="https://news.example/", address=Address.WEBSITE)
    desktop = Counted(seen)
    agent = ask(desktop, seen, never=Never(sites=("mybank.com",)))
    assert agent.looks_before == 0 and "News" in agent.model.prompts[0] and "MyBank" not in agent.model.prompts[0]


def test_what_the_user_did_in_a_pause_is_looked_at():
    desktop = Counted(INBOX)
    check, paused = desktop.stop.check, []

    def pause_once():
        if not paused:
            paused.append(True)
            raise Paused("paused")
        check()

    desktop.stop.check = pause_once
    agent = ask(desktop, INBOX)
    assert agent.looks_before == 1 and [e["miss_reason"] for e in agent.events] == ["paused"]

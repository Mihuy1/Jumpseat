"""The Screen list that was read while the user spoke or typed the Request, as the agent gets it."""
import json
import time
from dataclasses import replace

import pytest
from fake import FakeDesktop, FakeModel, call, click, el, last, screen

from jumpseat.agent.loop import Agent
from jumpseat.never import Never
from jumpseat.types import (
    Address,
    AppRef,
    Area,
    Column,
    Discarded,
    Element,
    Passage,
    Paused,
    Position,
    Precaptured,
    Rect,
    Stopped,
)

INBOX = screen(el(1, "button", "Archive"), window="Inbox")
DONE = screen(el(1, "button", "Undo"), window="Inbox")


class Counted(FakeDesktop):
    looks = 0

    def observe(self):
        self.looks += 1
        return super().observe()


def ask(desktop, seen, *answers, request="archive it", age=1.0, never=None, host="", **how):
    model = FakeModel(*answers)
    model.host = host
    agent = Agent(desktop, model, on_event=lambda e: None, confirm=lambda q: True,
                  **({"never": never} if never else {}))
    # Looks up to the first Decision are what precapture saves.
    complete = model.complete

    def first(*args, **more):
        agent.looks_before = getattr(agent, "looks_before", desktop.looks)
        return complete(*args, **more)

    model.complete = first
    if seen is not None and not isinstance(seen, Precaptured):
        seen = Precaptured(seen, time.monotonic() - age)
    agent.outcome = agent.run(request, precaptured=seen, **how)
    agent.lines = [json.loads(line) for line in agent._trace.path.read_text().splitlines()]
    agent.events = [line for line in agent.lines if line["kind"] == "precapture"]
    return agent


def test_the_first_decision_uses_it_and_the_target_is_still_checked_before_the_click():
    unfocused_password = Element(2, "textfield", "Password", Rect(0, 10, 9, 9), focused=False, secure=True)
    inbox = replace(INBOX, elements=[*INBOX.elements, unfocused_password])
    desktop = Counted(inbox, {("click", "Archive"): DONE})
    agent = ask(desktop, inbox, last(click(1)), precapture_wait=0.05)
    assert agent.looks_before == 0 and desktop.looks > 0
    assert desktop.sent == [("click", "Archive")] and agent.outcome.status == "done"
    [event] = agent.events
    assert event["hit"] is True and event["stage"] == "obs" and event["miss_reason"] is None
    assert event["wait_ms"] == 50 and 1000 <= event["age_ms"] < 2000
    assert not any(line["kind"] == "concealed" for line in agent.lines)


PASSWORD = Element(1, "textfield", "Password", Rect(0, 0, 9, 9), focused=True, secure=True)


@pytest.mark.parametrize("age, changes, reason", [
    (26, {}, "expired"),
    (1, {"window": "Sent"}, "window_changed"),
    (1, {"window_key": "Safari:2"}, "window_changed"),
    (1, {"address": Address.UNREADABLE}, "unreadable"),
    (1, {"loading": True}, "loading"),
    (1, {"browser_loading": True}, "loading"),
    (1, {"app_id": "com.1password.1password"}, "blocked"),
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


@pytest.mark.parametrize("seen, miss, stage", [
    (None, "secure", None),
    (replace(INBOX, secure_input=True), "clicked", "obs"),
])
def test_a_password_seen_only_ahead_conceals_the_trace(seen, miss, stage):
    agent = ask(Counted(INBOX), seen, request="type hunter2", precapture_miss=miss)
    assert agent.lines[0]["kind"] == "concealed" and "hunter2" not in json.dumps(agent.lines)
    assert agent.events[0]["miss_reason"] == miss and agent.events[0]["stage"] == stage


def test_stopping_before_the_first_decision_still_records_the_event():
    desktop = Counted(INBOX)
    checks = 0

    def stop_after_look():
        nonlocal checks
        checks += 1
        if checks == 2:
            raise Stopped("esc")

    desktop.stop.check = stop_after_look
    agent = ask(desktop, INBOX)
    assert agent.outcome.status == "stopped" and desktop.looks == 0
    assert [(e["hit"], e["stage"], e["miss_reason"]) for e in agent.events] == [(True, "obs", None)]


# Stage 2: the text out of view and the scroll position, for a cloud planning model

HOST = "api.example"
TEXT = el(1, "text", "The first part", page=True)
PAGE = screen(TEXT, window="Story", url="https://news.example/", address=Address.WEBSITE,
              areas=(Area("main content", (1,)),))
VIEW = Rect(0, 0, 500, 500)
FAR = el(9, "text", "Far below", page=True)
COLUMN = Column(VIEW, [Passage(FAR.name, FAR, FAR.rect, "below")], more_below=True)
PLACE = Position(VIEW, 0, 2000)


class Reader(Counted):
    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.further = []

    def column(self, element, seconds=0.25):
        self.further.append(seconds)
        return COLUMN

    def position(self, element, main=True):
        self.further.append("position")
        return PLACE


def full(column=COLUMN, position=PLACE):
    return Precaptured(replace(PAGE, column=column, position=position), time.monotonic(), True, True)


def reads_at_first(desktop, seen, *answers, **how):
    """What was read until the first Decision."""
    at_first = []

    def first():
        at_first.extend(desktop.further)
        return answers[0] if answers else call("answer", asked_to_know=True, content="So.")

    agent = ask(desktop, seen, first, *answers[1:], host=HOST, **how)
    return agent, at_first


@pytest.mark.parametrize("column, position", [(COLUMN, PLACE), (None, None)])
def test_the_first_decision_reads_nothing_again(column, position):
    agent, read = reads_at_first(Reader(PAGE), full(column, position))
    assert agent.looks_before == 0 and read == []
    assert ("Far below" in agent.model.prompts[0]) == (column is not None)
    assert ("Scrolled to" in agent.model.prompts[0]) == (position is not None)
    [event] = agent.events
    assert event["hit"] is True and event["stage"] == "full"


def test_without_it_the_first_decision_reads_the_rest():
    agent, read = reads_at_first(Reader(PAGE), PAGE)
    assert agent.looks_before == 0 and read == [0.25, "position"] and agent.events[0]["stage"] == "obs"


def test_read_page_still_reads_deeply():
    desktop = Reader(PAGE)
    _, read = reads_at_first(desktop, full(), call("read_page"))
    assert read == [] and desktop.further[:2] == [1.5, "position"]


def test_what_is_still_being_read_is_waited_for():
    def rest():
        time.sleep(0.05)
        return full()

    agent, read = reads_at_first(Reader(PAGE), PAGE, precapture_rest=rest)
    assert read == [] and "Far below" in agent.model.prompts[0]
    [event] = agent.events
    assert event["stage"] == "full" and event["wait_ms"] >= 50


def never_asked():
    pytest.fail("waited for what it doesn't need")


def test_a_local_model_neither_waits_for_it_nor_gets_it():
    agent = ask(Reader(PAGE), PAGE, precapture_rest=never_asked)
    assert agent.outcome.status != "failed" and agent.events[0]["stage"] == "obs"
    agent = ask(Reader(PAGE), full())
    assert "Far below" not in agent.model.prompts[0] and "Scrolled to" not in agent.model.prompts[0]


def test_an_instant_action_uses_it_and_does_not_wait_for_the_rest():
    opened = screen(app="Chrome", app_id="test.chrome", window="New tab")
    chrome = AppRef("Chrome", "test.chrome")

    def run(seen, **more):
        desktop = Reader(PAGE, {("open", "Chrome"): opened}, apps=[chrome])
        agent = ask(desktop, seen, request="open Chrome", host=HOST, **more)
        assert desktop.sent == [("open", "Chrome")] and agent.outcome.instant and agent.model.prompts == []
        return desktop, agent

    desktop, agent = run(PAGE, precapture_rest=never_asked)
    baseline, _ = run(None)
    assert desktop.looks == baseline.looks - 1
    assert [(e["hit"], e["stage"]) for e in agent.events] == [(True, "obs")]
    kinds = [line["kind"] for line in agent.lines]
    assert kinds.index("precapture") < kinds.index("instant")


def test_esc_ends_the_wait_for_it():
    def rest():
        raise Stopped("esc")

    agent = ask(Reader(PAGE), PAGE, host=HOST, precapture_rest=rest)
    assert agent.outcome.status == "stopped" and agent.model.prompts == []
    [event] = agent.events
    assert event["hit"] is False and event["miss_reason"] == "stopped"


def test_discarded_during_the_wait_the_window_is_read_anew():
    """Without a pause, as just after the start of a Request."""
    def rest():
        desktop.now = replace(PAGE, elements=[replace(TEXT, name="Another part")])
        raise Discarded("clicked")

    desktop = Reader(PAGE)
    agent, read = reads_at_first(desktop, PAGE, precapture_rest=rest)
    assert agent.looks_before == 1 and read == [0.25, "position"]
    assert "Another part" in agent.model.prompts[0] and TEXT.name not in agent.model.prompts[0]
    [event] = agent.events
    assert event["hit"] is False and event["miss_reason"] == "clicked"


def test_it_is_not_used_for_a_later_look():
    """A window read again after the user touched something."""
    def rest():
        raise Paused("paused")

    desktop = Reader(PAGE)
    agent, read = reads_at_first(desktop, PAGE, precapture_rest=rest)
    assert agent.looks_before == 1 and read == [0.25, "position"]
    [event] = agent.events
    assert event["hit"] is False and event["miss_reason"] == "paused"


def test_a_concealed_trace_still_says_how_much_was_read():
    agent, _ = reads_at_first(Reader(PAGE), full(), request="what is the password")
    [event] = agent.events
    assert event["hit"] is True and event["stage"] == "full" and event["miss_reason"] is None
    assert "Far below" not in json.dumps(agent.lines)


def test_with_rest_hides_blocked_tabs_before_picking_main_text():
    from jumpseat.agent import ahead

    blocked = el(2, "text", "MyBank")
    obs = screen(TEXT, blocked, window="Story", url="https://news.example/", address=Address.WEBSITE,
                 areas=(Area("dialog", (2,)), Area("main content", (1,))))
    picked = []

    class RecordingDesktop(Reader):
        def column(self, element, seconds=0.25):
            picked.append(("column", element.id))
            return super().column(element, seconds)

        def position(self, element, main=True):
            picked.append(("position", element.id))
            return super().position(element, main)

    result = ahead.with_rest(RecordingDesktop(obs), Precaptured(obs, time.monotonic()), Never(sites=("mybank.com",)))
    assert result.has_column and result.has_position and picked == [("column", 1), ("position", 1)]

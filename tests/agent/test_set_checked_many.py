"""Batch checkbox action `set_checked_many` with scripted observations and virtual clock."""
import json
from dataclasses import replace

import pytest
from fake import FakeDesktop, call, click, el, finish, last, run, screen

from jumpseat.agent import loop, prompt
from jumpseat.never import Never
from jumpseat.types import Address, Element, Kind, Rect, Uncertain

pytestmark = pytest.mark.real_wait
HOST = "model.test"


def boxes(*states, start_y=100, dialog=""):
    elements = [
        Element(i, "checkbox", name, Rect(40, start_y + 40 * (i - 1), 220, 24),
                checked=checked, handle=name)
        for i, (name, checked) in enumerate(states, 1)
    ]
    return screen(*elements, dialog=dialog)


def batch(targets, checked, *, complete=True):
    action = call("set_checked_many", targets=[{"id": i, "title": title} for i, title in targets], checked=checked)
    return last(action) if complete else action


def tools(r):
    return {entry["properties"]["tool_name"]["const"]: entry["properties"]
            for entry in r.model.schemas[0]["properties"]["tool_call"]["anyOf"]}


def test_offered_only_for_cloud_with_multiple_eligible_checkboxes():
    two = boxes(("Email alerts", True), ("Push notifications", False))
    cloud = run(FakeDesktop(two), finish(), host=HOST)
    offered = tools(cloud)
    assert "set_checked_many" in offered
    assert "click_all" in offered
    assert "set_checked" in offered
    assert set(offered["set_checked_many"]) == {"tool_name", "targets", "checked"}
    assert offered["set_checked_many"]["targets"]["minItems"] == 2
    assert offered["set_checked_many"]["checked"] == {"type": "boolean"}

    for obs, host in [
        (two, ""),
        (boxes(("Only one", False)), HOST),
        (screen(el(1, "checkbox", "A", checked=False), el(2, "checkbox", "Mixed")), HOST),
        (screen(el(1, "checkbox", "A", checked=False), el(2, "checkbox", "Disabled", checked=False, enabled=False)), HOST),
        (replace(two, truncated=True), HOST),
        (replace(two, app="Terminal"), HOST),
        (replace(two, secure_input=True), HOST),
    ]:
        other = run(FakeDesktop(obs), finish(), host=host)
        assert "set_checked_many" not in tools(other)

    for draws in (False, True):
        local_prompt = prompt.messages("request", [], "screen", draws=draws, cloud=False)[0]["content"]
        cloud_prompt = prompt.messages("request", [], "screen", draws=draws, cloud=True)[0]["content"]
        assert "set_checked_many" not in local_prompt
        assert "set_checked_many" in cloud_prompt


@pytest.mark.parametrize("fields", [
    {"targets": [{"id": 1, "title": "A"}], "checked": True},
    {"targets": [], "checked": True},
    {"targets": [{"id": 1, "title": "A"}, {"id": 2, "title": "B"}], "checked": "true"},
    {"targets": [{"id": 1, "title": "A"}, {"id": 2, "title": "B"}], "checked": 1},
    {"targets": [{"id": True, "title": "A"}, {"id": 2, "title": "B"}], "checked": True},
    {"targets": [{"id": 0, "title": "A"}, {"id": 2, "title": "B"}], "checked": True},
    {"targets": [{"id": -1, "title": "A"}, {"id": 2, "title": "B"}], "checked": True},
    {"targets": [{"id": "1", "title": "A"}, {"id": 2, "title": "B"}], "checked": True},
    {"targets": [{"id": 1, "title": 123}, {"id": 2, "title": "B"}], "checked": True},
    {"targets": [{"id": 1, "title": "A"}, {"id": 2}], "checked": True},
])
def test_parser_rejects_invalid_set_checked_many_arguments(fields):
    with pytest.raises(ValueError):
        prompt.parse(json.dumps({"tool_call": call("set_checked_many", **fields)}))


def test_parser_accepts_valid_set_checked_many():
    parsed = prompt.parse(json.dumps({
        "thought": "Set both.",
        "tool_call": call("set_checked_many",
                          targets=[{"id": 11, "title": " Email alerts "}, {"id": 12, "title": "Push"}],
                          checked=False),
        "request_complete": True,
    }))
    assert parsed.kind == Kind.SET_CHECKED_MANY
    assert parsed.picks == ((11, "Email alerts"), (12, "Push"))
    assert parsed.checked is False
    assert parsed.last is True


@pytest.mark.parametrize("bad_target", [
    (2, "Email alerts"),   # misnamed (swapped with 1)
    (99, "Missing"),       # not on list
    (3, "Mixed"),          # unknown checked state
    (4, "Save"),           # not a checkbox
    (2, ""),               # empty title
    (1, "Email alerts"),   # duplicate leaving only 1 unique target
])
def test_rejects_whole_group_before_any_click(bad_target):
    obs = screen(
        Element(1, "checkbox", "Email alerts", Rect(40, 100, 200, 24), checked=False, handle="email"),
        Element(2, "checkbox", "Push notifications", Rect(40, 140, 200, 24), checked=False, handle="push"),
        Element(3, "checkbox", "Mixed", Rect(40, 180, 200, 24), checked=None, handle="mixed"),
        Element(4, "button", "Save", Rect(40, 220, 100, 24), handle="save"),
    )
    r = run(FakeDesktop(obs), batch([(1, "Email alerts"), bad_target], True), finish(), host=HOST)
    assert not r.sent
    assert "Nothing was changed:" in r.model.prompts[1]
    assert r.outcome.status == "unverified"


def test_mixed_batch_skips_already_correct_and_verifies_others(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    states = [("Email alerts", True), ("Push notifications", False), ("SMS alerts", False)]
    desktop = FakeDesktop(boxes(*states))

    def click_box(element, count=1):
        desktop.stop.check()
        desktop.sent.append(("click", element.name))
        updated = [(name, True if name == element.name else state)
                   for name, state in states]
        states[:] = updated
        desktop.now = boxes(*states)

    desktop.click = click_box
    r = run(desktop, batch([(1, "Email alerts"), (2, "Push notifications"), (3, "SMS alerts")], True), host=HOST)
    assert r.outcome.status == "done"
    assert r.sent == [("click", "Push notifications"), ("click", "SMS alerts")]
    assert "Set “Push notifications” and “SMS alerts” to on" in r.outcome.message
    assert "“Email alerts” was already on" in r.outcome.message
    assert len(r.model.prompts) == 1


def test_all_already_correct_sends_no_input(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    obs = boxes(("Email alerts", False), ("Push notifications", False))
    r = run(FakeDesktop(obs), batch([(1, "Email alerts"), (2, "Push notifications")], False), host=HOST)
    assert r.outcome.status == "done"
    assert not r.sent and not r.asked
    assert "“Email alerts” and “Push notifications” were already off" in r.outcome.message


def test_racing_change_skips_click_without_input(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    initial = boxes(("Email alerts", False), ("Push notifications", False))

    class Racing(FakeDesktop):
        reads = 0

        def observe(self):
            self.reads += 1
            if not self.sent and self.reads >= 2:
                return boxes(("Email alerts", True), ("Push notifications", False))
            return super().observe()

    d = Racing(initial)

    def click_box(element, count=1):
        d.sent.append(("click", element.name))
        d.now = boxes(("Email alerts", True), ("Push notifications", True))

    d.click = click_box
    r = run(d, batch([(1, "Email alerts"), (2, "Push notifications")], True), host=HOST)
    assert r.outcome.status == "done"
    assert r.sent == [("click", "Push notifications")]
    assert "“Email alerts” was already on" in r.outcome.message
    assert "Set “Push notifications” to on" in r.outcome.message


def test_reidentifies_moved_and_renumbered_checkboxes(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    initial = boxes(("Email alerts", False), ("Push notifications", False))
    desktop = FakeDesktop(initial)
    stage = [0]

    def click_box(element, count=1):
        desktop.sent.append(("click", element.name))
        stage[0] += 1
        if stage[0] == 1:
            # First checkbox shifts IDs and pushes the second down by 60px.
            desktop.now = screen(
                Element(10, "checkbox", "Email alerts", Rect(40, 100, 220, 24), checked=True, handle="Email alerts"),
                Element(11, "checkbox", "Push notifications", Rect(40, 200, 220, 24), checked=False,
                        handle="Push notifications"),
            )
        else:
            desktop.now = screen(
                Element(20, "checkbox", "Email alerts", Rect(40, 100, 220, 24), checked=True, handle="Email alerts"),
                Element(21, "checkbox", "Push notifications", Rect(40, 200, 220, 24), checked=True,
                        handle="Push notifications"),
            )

    desktop.click = click_box
    r = run(desktop, batch([(1, "Email alerts"), (2, "Push notifications")], True), host=HOST)
    assert r.outcome.status == "done"
    assert r.sent == [("click", "Email alerts"), ("click", "Push notifications")]


def test_partial_failure_when_second_checkbox_does_not_verify(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    initial = boxes(("Email alerts", False), ("Push notifications", False), ("SMS alerts", False))
    desktop = FakeDesktop(initial)

    def click_box(element, count=1):
        desktop.sent.append(("click", element.name))
        if element.name == "Email alerts":
            desktop.now = boxes(("Email alerts", True), ("Push notifications", False), ("SMS alerts", False))
        # Clicking Push notifications leaves it False (does not infer success from SMS or Email).

    desktop.click = click_box
    r = run(desktop, batch([(1, "Email alerts"), (2, "Push notifications"), (3, "SMS alerts")], True), host=HOST)
    assert r.outcome.status == "unverified"
    assert r.sent == [("click", "Email alerts"), ("click", "Push notifications")]
    assert "Set “Email alerts” to on" in r.outcome.message
    assert "Clicked “Push notifications”, but could not verify that it was on" in r.outcome.message
    assert "Not set: “SMS alerts”" in r.outcome.message


def test_uncertain_click_still_verifies_without_resending(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    initial = boxes(("Email alerts", False), ("Push notifications", False))
    desktop = FakeDesktop(initial)

    def click_box(element, count=1):
        desktop.sent.append(("click", element.name))
        desktop.now = boxes(("Email alerts", True), ("Push notifications", element.name == "Push notifications"))
        if element.name == "Email alerts":
            raise Uncertain("press did not answer")

    desktop.click = click_box
    r = run(desktop, batch([(1, "Email alerts"), (2, "Push notifications")], True), host=HOST)
    assert r.outcome.status == "done"
    assert r.sent == [("click", "Email alerts"), ("click", "Push notifications")]


def test_approval_mode_asks_and_declining_stops_remaining(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    obs = boxes(("Send receipts", True), ("Delete history", False), ("Delete drafts", False), dialog="Cleanup")
    desktop = FakeDesktop(obs)

    def click_box(element, count=1):
        desktop.sent.append(("click", element.name))
        desktop.now = boxes(("Send receipts", True), ("Delete history", True), ("Delete drafts", False), dialog="Cleanup")

    desktop.click = click_box
    answers = iter([True, False])
    r = run(desktop, batch([(1, "Send receipts"), (2, "Delete history"), (3, "Delete drafts")], True),
            allow=lambda: next(answers), host=HOST)
    assert r.outcome.status == "stopped"
    assert len(r.asked) == 2
    assert "Delete history" in r.asked[0] and "Delete drafts" in r.asked[1]
    assert "Send receipts" not in str(r.asked)
    assert r.sent == [("click", "Delete history")]
    assert "Set “Delete history” to on" in r.outcome.message
    assert "“Send receipts” was already on" in r.outcome.message
    assert "Not set: “Delete drafts”" in r.outcome.message


def test_blocked_upfront_and_mid_batch(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    blocked_obs = replace(boxes(("Email alerts", False), ("Push notifications", False)),
                          url="https://bank.test", address=Address.WEBSITE)
    upfront = run(FakeDesktop(blocked_obs), batch([(1, "Email alerts"), (2, "Push notifications")], True),
                  never=Never(sites=("bank.test",)), host=HOST)
    assert upfront.outcome.status == "refused" and not upfront.sent

    # Mid-batch during verification wait stops safely as unverified without touching the next checkbox.
    during_wait = FakeDesktop(boxes(("Email alerts", False), ("Push notifications", False)))

    def click_into_secure(element, count=1):
        during_wait.sent.append(("click", element.name))
        during_wait.now = replace(boxes(("Email alerts", True), ("Push notifications", False)), secure_input=True)

    during_wait.click = click_into_secure
    wait_res = run(during_wait, batch([(1, "Email alerts"), (2, "Push notifications")], True), host=HOST)
    assert wait_res.outcome.status == "unverified"
    assert wait_res.sent == [("click", "Email alerts")]
    assert "Clicked “Email alerts”, but could not verify that it was on" in wait_res.outcome.message
    assert "Not set: “Push notifications”" in wait_res.outcome.message

    # Mid-batch after checkbox 1 verifies, before checkbox 2 clicks, refuses the remaining checkbox.
    class SecureBeforeSecond(FakeDesktop):
        verified_first = False

        def observe(self):
            if self.sent == [("click", "Email alerts")]:
                if not self.verified_first:
                    self.verified_first = True
                    return boxes(("Email alerts", True), ("Push notifications", False))
                return replace(boxes(("Email alerts", True), ("Push notifications", False)), secure_input=True)
            return super().observe()

    between = SecureBeforeSecond(boxes(("Email alerts", False), ("Push notifications", False)))
    orig_check = between.stop.check

    def stall_after_first():
        if between.verified_first:
            clock.now += 0.35
        orig_check()

    between.stop.check = stall_after_first

    def click_first(element, count=1):
        between.sent.append(("click", element.name))

    between.click = click_first
    mid = run(between, batch([(1, "Email alerts"), (2, "Push notifications")], True), host=HOST)
    assert mid.outcome.status == "refused"
    assert mid.sent == [("click", "Email alerts")]
    assert "Set “Email alerts” to on" in mid.outcome.message
    assert "Not set: “Push notifications”" in mid.outcome.message


def test_pause_after_click_reports_interrupted_without_resending():
    desktop = FakeDesktop(boxes(("Email alerts", False), ("Push notifications", False)))

    def click_box(element, count=1):
        desktop.sent.append(("click", element.name))
        desktop.now = boxes(("Email alerts", True), ("Push notifications", False))
        desktop.stop.pause(0.01)

    desktop.click = click_box
    r = run(desktop, batch([(1, "Email alerts"), (2, "Push notifications")], True), finish(), host=HOST)
    assert r.sent == [("click", "Email alerts")]
    assert "Clicked “Email alerts”, but could not verify that it was on" in r.model.prompts[1]
    assert "Not set: “Push notifications”" in r.model.prompts[1]
    assert "The user interrupted it." in r.model.prompts[1]


def test_stop_mid_batch_reports_progress():
    desktop = FakeDesktop(boxes(("Email alerts", False), ("Push notifications", False), ("SMS alerts", False)))

    def click_box(element, count=1):
        desktop.sent.append(("click", element.name))
        desktop.now = boxes(("Email alerts", True), ("Push notifications", False), ("SMS alerts", False))
        desktop.stop.stop("Stopped.")

    desktop.click = click_box
    r = run(desktop, batch([(1, "Email alerts"), (2, "Push notifications"), (3, "SMS alerts")], True), host=HOST)
    assert r.outcome.status == "stopped"
    assert r.sent == [("click", "Email alerts")]
    assert "Clicked “Email alerts”, but could not verify that it was on" in r.outcome.message
    assert "Not set: “Push notifications” and “SMS alerts”" in r.outcome.message


def test_stop_or_decline_before_first_checkbox_records_no_step(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    # Declining approval on the very first checkbox leaves steps == 0.
    obs = boxes(("Delete history", False), ("Delete drafts", False), dialog="Cleanup")
    r = run(FakeDesktop(obs), batch([(1, "Delete history"), (2, "Delete drafts")], True),
            allow=False, host=HOST)
    assert r.outcome.status == "stopped"
    assert r.outcome.steps == 0
    assert not r.sent
    assert "Nothing was changed" not in r.outcome.message

    # Stop before any checkbox is touched or skipped leaves steps == 0.
    class StopBeforeFirst(FakeDesktop):
        reads = 0

        def observe(self):
            self.reads += 1
            if self.reads == 2:
                self.stop.stop("Stopped.")
            return super().observe()

    d = StopBeforeFirst(boxes(("Email alerts", False), ("Push notifications", False)))
    r2 = run(d, batch([(1, "Email alerts"), (2, "Push notifications")], True), host=HOST)
    assert r2.outcome.status == "stopped"
    assert r2.outcome.steps == 0
    assert not r2.sent
    assert "Nothing was changed" not in r2.outcome.message


def test_dry_run_skips_already_correct_and_sends_no_input(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    mixed = boxes(("Email alerts", True), ("Push notifications", False))
    r = run(FakeDesktop(mixed), batch([(1, "Email alerts"), (2, "Push notifications")], True),
            dry_run=True, host=HOST)
    assert r.outcome.status == "unverified" and not r.sent and not r.asked
    assert "First action: Set “Push notifications” to on." in r.outcome.message

    all_on = boxes(("Email alerts", True), ("Push notifications", True))
    r2 = run(FakeDesktop(all_on), batch([(1, "Email alerts"), (2, "Push notifications")], True),
             dry_run=True, host=HOST)
    assert r2.outcome.status == "unverified" and not r2.sent
    assert "All were already on." in r2.outcome.message


def test_follow_up_action_continues_after_batch(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)
    initial = screen(
        Element(1, "checkbox", "Email alerts", Rect(40, 100, 220, 24), checked=False, handle="Email alerts"),
        Element(2, "checkbox", "Push notifications", Rect(40, 140, 220, 24), checked=False, handle="Push notifications"),
        Element(3, "button", "Save", Rect(40, 200, 100, 24), handle="Save"),
    )
    desktop = FakeDesktop(initial)
    state = {"Email alerts": False, "Push notifications": False}

    def click_item(element, count=1):
        desktop.sent.append(("click", element.name))
        if element.name in state:
            state[element.name] = True
            desktop.now = screen(
                Element(1, "checkbox", "Email alerts", Rect(40, 100, 220, 24),
                        checked=state["Email alerts"], handle="Email alerts"),
                Element(2, "checkbox", "Push notifications", Rect(40, 140, 220, 24),
                        checked=state["Push notifications"], handle="Push notifications"),
                Element(3, "button", "Save", Rect(40, 200, 100, 24), handle="Save"),
            )
        else:
            desktop.now = screen(Element(1, "text", "Saved", Rect(40, 100, 100, 24), handle="Saved"))

    desktop.click = click_item
    r = run(desktop, batch([(1, "Email alerts"), (2, "Push notifications")], True, complete=False),
            last(click(3)), host=HOST)
    assert r.outcome.status == "done"
    assert r.sent == [("click", "Email alerts"), ("click", "Push notifications"), ("click", "Save")]
    assert "Set “Email alerts” and “Push notifications” to on from off." in r.model.prompts[1]

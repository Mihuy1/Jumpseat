import json
from dataclasses import replace
from unittest.mock import Mock

import pytest
from fake import Card, FakeDesktop, FakeModel, changed_screen, click, el, finish, last, run, screen

from jumpseat.agent.loop import CHANGED, RECHECK_DRIFT, SEVERAL_FIT, Agent
from jumpseat.agent.trace import Trace
from jumpseat.never import Never
from jumpseat.types import Action, Address, Area, DesktopError, Element, Kind, Rect, Stopped

FIELD = el(1, "textarea", "original-placeholder", value="private-draft", focused=True)
SEND = Element(2, "button", "Send private-recipient", Rect(800, 900, 100, 25), handle="send-ref")
BEFORE = screen(FIELD, SEND, window="private-title", url="https://private.example/path",
                address=Address.WEBSITE)
CLICK = Action(Kind.CLICK, id=SEND.id, text="private-model-text")
READ = {"truncated": False, "shortened": False, "address_unreadable": False}


def records(agent):
    return [json.loads(line) for line in agent._trace.path.read_text().splitlines()]


def diagnostics(trace):
    return [{k: v for k, v in record.items() if k != "t"}
            for record in trace if record["kind"] == "revalidation"]


def test_approved_send_after_a_transient_placeholder_change():
    changed = changed_screen(BEFORE, elements=[replace(FIELD, name="rotating-placeholder"), SEND], shortened=True)
    sent = screen(el(1, "text", "Delivered"))
    desktop = FakeDesktop(BEFORE, {("click", SEND.name): sent})
    desktop.observe = Mock(side_effect=[BEFORE, changed, BEFORE, BEFORE, sent])
    r = run(desktop, click(SEND.id), click(SEND.id), finish(), request="private-request")

    assert r.sent == [("click", SEND.name)]
    assert len(r.asked) == 2 and r.asked[0] == r.asked[1]
    assert len(r.model.prompts) == 3 and desktop.observe.call_count == 5
    assert CHANGED in r.model.prompts[1]
    trace = records(r.agent)
    decisions = [row["screen"] for row in trace if row["kind"] == "decision"]
    assert decisions[0] == decisions[1]
    assert diagnostics(trace) == [{
        "kind": "revalidation",
        "rule": "approved_context_changed",
        "details": {
            "before": READ, "fresh": {**READ, "shortened": True},
            "editable_fields_before": 1, "editable_fields_fresh": 1,
            "field_names_changed": True, "field_values_changed": False, "window_title_changed": False,
        },
    }]
    kinds = [row["kind"] for row in trace]
    rejected = kinds.index("revalidation")
    assert kinds[rejected - 1:rejected + 2] == ["question", "revalidation", "result"]
    assert trace[rejected + 1]["text"] == CHANGED
    assert kinds.index("action") > rejected


@pytest.fixture
def ready(tmp_path):
    def prepare(fresh):
        desktop = FakeDesktop(fresh)
        agent = Agent(desktop, None, on_event=lambda _: None, confirm=lambda _: False)
        agent._trace = Trace(tmp_path)
        agent._restless = []
        agent._letters = set()
        agents.append(agent)
        return agent, desktop

    agents = []
    yield prepare
    for agent in agents:
        agent._trace.close()


@pytest.mark.parametrize(("rects", "drift"), [
    ((), {}),
    ((Rect(849, 902, 100, 25), Rect(796, 916, 100, 25)), {
        "nearest_center_dx": 4.0, "nearest_center_dy": 16.0,
    }),
])
def test_same_name_candidates_and_relative_geometry(ready, rects, drift):
    candidates = [replace(SEND, id=i, rect=rect) for i, rect in enumerate(rects, 8)]
    # Neither a renamed button nor a same-name link would pass the target check.
    fresh = changed_screen(BEFORE, elements=[
        replace(SEND, name="private-replacement"), replace(SEND, id=3, role="link"), *candidates,
    ], truncated=True)
    agent, _ = ready(fresh)

    assert agent._still(CLICK, BEFORE, SEND, None, "", "") is None
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation", "rule": "target_not_near",
        "details": {
            "before": READ, "fresh": {**READ, "truncated": True},
            "same_name_candidates": len(rects), **drift,
        },
    }]


@pytest.mark.parametrize(("field", "title", "expected"), [
    (replace(FIELD, value="different-private-draft"), BEFORE.window, (1, False, True, False)),
    (None, BEFORE.window, (0, True, True, False)),
    (FIELD, "different-private-title", (1, False, False, True)),
])
def test_approval_context_reports_field_values_count_and_title(ready, field, title, expected):
    fresh = changed_screen(BEFORE, window=title, elements=[SEND, *([field] if field else [])])
    agent, _ = ready(fresh)
    question = agent._question(CLICK, BEFORE, SEND)
    assert question

    assert agent._still(CLICK, BEFORE, SEND, None, "", question) is None
    count, names, values, window = expected
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation", "rule": "approved_context_changed",
        "details": {
            "before": READ, "fresh": READ, "editable_fields_before": 1, "editable_fields_fresh": count,
            "field_names_changed": names, "field_values_changed": values, "window_title_changed": window,
        },
    }]


def test_a_sheet_replacing_an_in_page_dialog_with_the_same_caption_invalidates_input(ready):
    before = replace(BEFORE, dialog="dialog", dialog_in_page=True)
    agent, _ = ready(replace(before, dialog_in_page=False))

    assert agent._still(CLICK, before, SEND, None, "", agent._question(CLICK, before, SEND)) is None
    assert diagnostics(records(agent))[0]["details"]["dialog_changed"]


def test_place_change_reports_an_unreadable_address(ready):
    fresh = replace(BEFORE, address=Address.UNREADABLE, url="", truncated=True)
    agent, desktop = ready(fresh)
    agent._silent = fresh.window_key
    desktop.observe = Mock(wraps=desktop.observe)

    assert agent._still(CLICK, BEFORE, SEND, None, "", "") is None
    desktop.observe.assert_called_once_with()
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation", "rule": "place_changed",
        "details": {
            "before": READ, "fresh": {**READ, "address_unreadable": True, "truncated": True},
            "window_key_changed": False, "app_changed": False, "url_changed": True, "dialog_changed": False,
        },
    }]


@pytest.mark.parametrize(("stage", "rule"), [
    ("observe", "observation_failed"),
    ("element_at", "point_lookup_failed"),
])
def test_desktop_failures_keep_the_original_error_without_tracing_it(ready, stage, rule):
    agent, desktop = ready(BEFORE)
    error = DesktopError("private-desktop-error")
    setattr(desktop, stage, Mock(side_effect=error))

    with pytest.raises(DesktopError) as raised:
        agent._still(Action(Kind.LOOK, text="private-look-target"), BEFORE, SEND, SEND.rect.center, "", "")
    assert raised.value is error
    details = {"before": READ}
    if stage != "observe":
        details["fresh"] = READ
    assert diagnostics(records(agent)) == [{"kind": "revalidation", "rule": rule, "details": details}]


def test_focus_change_can_distinguish_a_missing_focused_element(ready):
    agent, _ = ready(changed_screen(BEFORE, elements=[SEND]))
    action = Action(Kind.KEY, text="private-key-combination")

    assert agent._still(action, BEFORE, None, None, "", "") is None
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation", "rule": "focus_changed",
        "details": {"before": READ, "fresh": READ, "had_focus": True, "has_focus": False},
    }]


@pytest.mark.parametrize("blocked", [False, True])
def test_a_point_can_change_or_become_blocked(ready, blocked):
    point = SEND.rect.center
    agent, desktop = ready(replace(BEFORE, hidden=(SEND.rect,) if blocked else ()))
    desktop.under = el(8, "button", "private-hit")
    action = Action(Kind.LOOK, text="private-look-target")

    if blocked:
        with pytest.raises(DesktopError, match="what is at that spot is off limits"):
            agent._still(action, BEFORE, SEND, point, "", "")
    else:
        assert agent._still(action, BEFORE, SEND, point, "", "") is None
    details = {"before": READ, "fresh": READ}
    if not blocked:
        details["hit_found"] = True
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation", "rule": "point_blocked" if blocked else "point_target_changed", "details": details,
    }]


@pytest.mark.parametrize("handles", [("new", "new"), ("new", "other")], ids=["one thing listed twice", "two things"])
def test_several_that_look_the_same(handles):
    visit = el(1, "link", "Visit", handle="old")
    before = screen(visit, el(2, "text", "Prices"))
    fresh = changed_screen(before, elements=[
        *(replace(visit, id=i, handle=handle) for i, handle in enumerate(handles, 1)), el(3, "text", "Prices")])
    desktop = FakeDesktop(fresh, {("click", "Visit"): screen(el(1, "text", "Shop"), window="Shop")})
    first, observe = iter([before]), desktop.observe
    desktop.observe = lambda *args, **more: next(first, None) or observe(*args, **more)
    r = run(desktop, click(1), finish())

    if handles[0] == handles[1]:
        assert r.sent == [("click", "Visit")]
    else:
        assert r.sent == []
        assert SEVERAL_FIT in r.model.prompts[1] and CHANGED not in r.model.prompts[1]
        assert diagnostics(records(r.agent)) == [{
            "kind": "revalidation", "rule": "target_unmatched", "details": {"before": READ, "fresh": READ, "matches": 2},
        }]


def test_tab_close_target_failure_has_its_own_rule(ready):
    tab = el(3, "tab", "private-tab-name")
    close = el(4, "button", "Close", closes=tab.id)
    before = changed_screen(BEFORE, elements=[FIELD, SEND, tab, close])
    agent, _ = ready(BEFORE)

    assert agent._still(Action(Kind.CLICK, id=close.id), before, close, None, "", "") is None
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation", "rule": "tab_close_target_unmatched", "details": {"before": READ, "fresh": READ},
    }]


def test_the_fresh_safety_check_reports_only_that_it_blocked_the_action(ready):
    agent, _ = ready(replace(BEFORE, addresses=("https://vault.bitwarden.com/private-route",)))

    assert agent._still(CLICK, BEFORE, SEND, None, "", "") is None
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation", "rule": "blocked", "details": {"before": READ, "fresh": READ},
    }]


def test_the_question_can_change_when_the_target_and_fields_still_match(ready):
    button = replace(SEND, name="OK")
    before = changed_screen(BEFORE, elements=[FIELD, button])
    fresh = changed_screen(before, elements=[FIELD, replace(button, context="Delete private-item")])
    agent, _ = ready(fresh)
    question = agent._question(CLICK, before, button)
    assert question == ""

    assert agent._still(CLICK, before, button, None, "", question) is None
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation", "rule": "question_changed",
        "details": {"before": READ, "fresh": READ, "had_question": False, "needs_question": True},
    }]


def test_a_fresh_secure_observation_conceals_the_diagnostics(ready):
    agent, _ = ready(changed_screen(BEFORE, elements=[FIELD], secure_input=True))
    agent._trace.write("request", request="private-request")

    assert agent._still(CLICK, BEFORE, SEND, None, "", "") is None
    trace = records(agent)
    assert [row["kind"] for row in trace] == ["concealed", "revalidation"]
    assert diagnostics(trace) == [{"kind": "revalidation", "rule": "target_not_near"}]


def test_a_successful_revalidation_writes_no_diagnostics(ready):
    moved = replace(SEND, id=3, rect=Rect(812, 912, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, moved], truncated=True, shortened=True)
    agent, desktop = ready(fresh)
    desktop.observe = Mock(wraps=desktop.observe)
    question = agent._question(CLICK, BEFORE, SEND)

    assert agent._still(CLICK, BEFORE, SEND, None, "", question) == (fresh, moved)
    desktop.observe.assert_called_once_with()
    assert records(agent) == []


def _no_private_text(record):
    blob = json.dumps(record)
    for secret in ("private-draft", "private-recipient", "private-title", "private.example",
                   "private-model-text", "private-desktop-error", "private-request",
                   "original-placeholder", "different-private"):
        assert secret not in blob


def test_moved_button_recovers_without_extra_approval_or_model_call():
    button = replace(SEND, page=True)
    before = changed_screen(BEFORE, elements=[FIELD, button])
    moved = replace(button, id=9, rect=Rect(817.5, 900, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, moved])
    recheck = changed_screen(BEFORE, elements=[FIELD, replace(moved, id=10)])
    sent = screen(el(1, "text", "Delivered"))
    desktop = FakeDesktop(before, {("click", SEND.name): sent})
    clicked_rects = []
    real_click = desktop.click

    def record_click(element, count=1):
        clicked_rects.append(element.rect)
        real_click(element, count)

    desktop.click = record_click
    desktop.observe = Mock(side_effect=[before, fresh, recheck, sent])
    r = run(desktop, click(SEND.id), finish(), request="private-request")

    assert r.sent == [("click", SEND.name)]
    assert clicked_rects == [Rect(817.5, 900, 100, 25)]
    assert len(r.asked) == 1
    assert len(r.model.prompts) == 2
    assert desktop.observe.call_count == 4
    trace = records(r.agent)
    assert diagnostics(trace) == [{
        "kind": "revalidation",
        "rule": "target_moved_recovered",
        "details": {
            "before": READ, "fresh": READ, "recheck": READ,
            "recheck_attempted": True, "recovered": True,
            "center_dx": 17.5, "center_dy": 0.0,
            "final_center_dx": 17.5, "final_center_dy": 0.0,
            "settle_dx": 0.0, "settle_dy": 0.0,
        },
    }]
    _no_private_text(diagnostics(trace)[0])


def test_moved_button_recovers_at_drift_and_stability_bounds(ready):
    fresh_el = replace(SEND, id=9, rect=Rect(800 + RECHECK_DRIFT - 2, 900, 100, 25))
    settled_el = replace(SEND, id=10, rect=Rect(800 + RECHECK_DRIFT, 900, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, fresh_el])
    recheck = changed_screen(BEFORE, elements=[FIELD, settled_el])
    agent, desktop = ready(fresh)
    desktop.observe = Mock(side_effect=[fresh, recheck])
    question = agent._question(CLICK, BEFORE, SEND)

    assert agent._still(CLICK, BEFORE, SEND, None, "", question) == (recheck, settled_el)
    assert desktop.observe.call_count == 2
    assert diagnostics(records(agent)) == [{
        "kind": "revalidation",
        "rule": "target_moved_recovered",
        "details": {
            "before": READ, "fresh": READ, "recheck": READ,
            "recheck_attempted": True, "recovered": True,
            "center_dx": 34.0, "center_dy": 0.0,
            "final_center_dx": 36.0, "final_center_dy": 0.0,
            "settle_dx": 2.0, "settle_dy": 0.0,
        },
    }]


def test_moved_button_recovers_for_unapproved_contextual_and_item_button(ready):
    other = Element(3, "button", "Reply", Rect(100, 200, 80, 24), context="Other message",
                    handle="reply-other")
    target = Element(4, "button", "Reply", Rect(100, 400, 80, 24), context="Target message",
                     handle="reply-target")

    def chat(button):
        item = Card("Target post", ("Team",), open=button.id)
        return screen(other, button, window="Chat", url="https://private.example/chat",
                      address=Address.WEBSITE, areas=(Area("main content", (other.id, item)),))

    moved = replace(target, id=8, rect=Rect(118, 400, 80, 24))
    before, fresh, recheck = chat(target), chat(moved), chat(replace(moved, id=9))
    agent, desktop = ready(fresh)
    desktop.observe = Mock(side_effect=[fresh, recheck])
    click_reply = Action(Kind.CLICK, id=target.id)

    assert agent._still(click_reply, before, target, None, "", "") == (recheck, recheck.elements[1])
    assert diagnostics(records(agent))[0]["rule"] == "target_moved_recovered"


def test_fast_path_within_same_spot_does_not_call_same_or_extra_observe(ready):
    unhandled = replace(SEND, handle=None)
    before = changed_screen(BEFORE, elements=[FIELD, unhandled])
    near = replace(unhandled, id=3, rect=Rect(812, 912, 100, 25))
    fresh = changed_screen(before, elements=[FIELD, near], truncated=True, shortened=True)
    agent, desktop = ready(fresh)
    desktop.observe = Mock(wraps=desktop.observe)
    desktop.same = Mock(wraps=desktop.same)
    question = agent._question(CLICK, before, unhandled)

    assert agent._still(CLICK, before, unhandled, None, "", question) == (fresh, near)
    desktop.observe.assert_called_once_with()
    desktop.same.assert_not_called()
    assert records(agent) == []


def test_moved_button_fails_closed_on_weak_identity(ready):
    moved = replace(SEND, id=9, rect=Rect(817.5, 900, 100, 25), handle="different-ref")
    fresh = changed_screen(BEFORE, elements=[FIELD, moved])
    agent, desktop = ready(fresh)
    desktop.observe = Mock(wraps=desktop.observe)

    assert agent._still(CLICK, BEFORE, SEND, None, "", "") is None
    desktop.observe.assert_called_once_with()
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_moved_fallback"
    assert event["details"]["recheck_attempted"] is False
    assert event["details"]["recovered"] is False
    assert event["details"]["reason"] == "identity_mismatch"
    _no_private_text(event)


@pytest.mark.parametrize(("before_extra", "fresh_extra", "reason"), [
    ((replace(SEND, id=9, handle="other-ref"),), (), "ambiguous_original"),
    ((replace(SEND, id=9),), (), "ambiguous_original"),
    ((), (replace(SEND, id=10, rect=Rect(840, 900, 100, 25), handle="other-ref", context="Sidebar"),),
     "ambiguous_target"),
    ((), (replace(SEND, id=10, rect=Rect(840, 900, 100, 25)),), "ambiguous_target"),
    ((), (replace(SEND, id=10, role="link", name="Different label"),), "ambiguous_target"),
])
def test_moved_button_fails_closed_on_ambiguity(ready, before_extra, fresh_extra, reason):
    before = changed_screen(BEFORE, elements=[FIELD, SEND, *before_extra])
    moved = replace(SEND, id=8, rect=Rect(817.5, 900, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, moved, *fresh_extra])
    agent, desktop = ready(fresh)
    desktop.observe = Mock(wraps=desktop.observe)

    assert agent._still(CLICK, before, SEND, None, "", "") is None
    desktop.observe.assert_called_once_with()
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_moved_fallback"
    assert event["details"]["reason"] == reason
    assert event["details"]["recheck_attempted"] is False


@pytest.mark.parametrize(("stage", "calls", "reason"), [
    (0, 1, "ambiguous_original"), (1, 1, "ambiguous_target"), (2, 2, "ambiguous_target"),
])
def test_repeated_buttons_with_the_same_context_are_ambiguous_even_with_distinct_native_ids(
    ready, stage, calls, reason,
):
    target = replace(SEND, context="Target message", name="Reply", native_id="target-id")
    other = replace(target, id=3, rect=Rect(800, 700, 100, 25), context="Other message", handle="other-ref")
    duplicate = replace(target, id=4, rect=Rect(850, 900, 100, 25),
                        handle="duplicate-ref", native_id="duplicate-id")
    moved = replace(target, id=9, rect=Rect(817.5, 900, 100, 25))
    reads = [changed_screen(BEFORE, elements=[FIELD, other, button]) for button in (target, moved, moved)]
    reads[stage] = changed_screen(reads[stage], elements=[*reads[stage].elements, duplicate])
    before, fresh, recheck = reads
    agent, desktop = ready(fresh)
    desktop.observe = Mock(side_effect=[fresh, recheck])
    action = Action(Kind.CLICK, id=target.id)
    question = agent._question(action, before, target)

    assert agent._still(action, before, target, None, "", question) is None
    assert desktop.observe.call_count == calls
    assert diagnostics(records(agent))[0]["details"]["reason"] == reason


def test_moved_button_cannot_change_area_on_the_extra_read(ready):
    moved = replace(SEND, id=9, name="View details", rect=Rect(817.5, 900, 100, 25))
    button = replace(moved, id=SEND.id, rect=SEND.rect)
    link = el(8, "link", "Target message")
    item = Card(link.name, ("Team",), open=button.id)
    before = changed_screen(BEFORE, elements=[FIELD, button, link],
                            areas=(Area("main content", (item, link.id)),))
    fresh_item = item._replace(open=moved.id)
    fresh = changed_screen(before, elements=[FIELD, moved, link],
                           areas=(Area("main content", (fresh_item, link.id)),))
    recheck = changed_screen(fresh, areas=(Area("sidebar", (fresh_item, link.id)),))
    agent, desktop = ready(fresh)
    desktop.observe = Mock(side_effect=[fresh, recheck])
    action = Action(Kind.CLICK, id=button.id)
    assert agent._question(action, before, button) == agent._question(action, recheck, moved) == ""

    assert agent._still(action, before, button, None, "", "") is None
    assert desktop.observe.call_count == 2
    assert diagnostics(records(agent))[0]["details"]["reason"] == "context_changed"


@pytest.mark.parametrize(("dx", "reason"), [
    (RECHECK_DRIFT + 0.5, "drift_too_large"),
    (50.0, "drift_too_large"),
])
def test_moved_button_fails_closed_on_excessive_drift(ready, dx, reason):
    moved = replace(SEND, id=9, rect=Rect(800 + dx, 900, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, moved])
    agent, desktop = ready(fresh)
    desktop.observe = Mock(wraps=desktop.observe)

    assert agent._still(CLICK, BEFORE, SEND, None, "", "") is None
    desktop.observe.assert_called_once_with()
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_moved_fallback"
    assert event["details"]["reason"] == reason
    assert event["details"]["center_dx"] == dx
    assert event["details"]["recheck_attempted"] is False


@pytest.mark.parametrize("bad_rect", [
    Rect(817.5, 900, 0, 25),
    Rect(817.5, 900, 100, -5),
    Rect(float("nan"), 900, 100, 25),
    Rect(817.5, float("inf"), 100, 25),
])
@pytest.mark.parametrize("stage", [0, 1, 2])
def test_moved_button_fails_closed_on_invalid_geometry(ready, bad_rect, stage):
    moved = replace(SEND, id=9, rect=Rect(817.5, 900, 100, 25))
    buttons = [SEND, moved, replace(moved, id=10)]
    buttons[stage] = replace(buttons[stage], rect=bad_rect)
    before, fresh, recheck = [changed_screen(BEFORE, elements=[FIELD, button]) for button in buttons]
    agent, desktop = ready(fresh)
    desktop.observe = Mock(side_effect=[fresh, recheck])
    question = agent._question(CLICK, before, buttons[0])

    assert agent._still(CLICK, before, buttons[0], None, "", question) is None
    assert desktop.observe.call_count == (2 if stage == 2 else 1)
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_moved_fallback"
    assert event["details"]["reason"] == "invalid_geometry"


@pytest.mark.parametrize(("fresh_dx", "recheck_dx", "reason"), [
    (17.5, 20.0, "location_unstable"),
    (17.5, 0.0, "location_unstable"),
    (35.0, 36.5, "drift_too_large"),
])
def test_moved_button_fails_closed_when_recheck_location_is_unstable_or_over_bound(
    ready, fresh_dx, recheck_dx, reason,
):
    moved = replace(SEND, id=9, rect=Rect(800 + fresh_dx, 900, 100, 25))
    settled = replace(SEND, id=10, rect=Rect(800 + recheck_dx, 900, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, moved])
    recheck = changed_screen(BEFORE, elements=[FIELD, settled])
    agent, desktop = ready(fresh)
    desktop.observe = Mock(side_effect=[fresh, recheck])
    question = agent._question(CLICK, BEFORE, SEND)

    assert agent._still(CLICK, BEFORE, SEND, None, "", question) is None
    assert desktop.observe.call_count == 2
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_moved_fallback"
    assert event["details"]["recheck_attempted"] is True
    assert event["details"]["recovered"] is False
    assert event["details"]["reason"] == reason
    assert event["details"]["recheck"] == READ


@pytest.mark.parametrize(("stage", "mutate", "reason"), [
    ("fresh", lambda o, b: changed_screen(o, elements=[FIELD, replace(b, enabled=False)]), "target_state_changed"),
    ("fresh", lambda o, b: changed_screen(o, elements=[FIELD, replace(b, context="Other")]), "context_changed"),
    ("fresh", lambda o, b: changed_screen(o, elements=[FIELD, replace(b, native_id="new-id")]), "context_changed"),
    ("fresh", lambda o, b: replace(o, window="different-private-title"), "window_title_changed"),
    ("fresh", lambda o, b: changed_screen(o, elements=[replace(FIELD, value="changed"), b]), "fields_changed"),
    ("fresh", lambda o, b: changed_screen(o, elements=[replace(FIELD, context="Another composer"), b]), "fields_changed"),
    ("fresh", lambda o, b: changed_screen(o, elements=[FIELD, el(7, "textfield", "Password", secure=True), b]),
     "fields_changed"),
    ("fresh", lambda o, b: replace(o, addresses=("https://vault.bitwarden.com/private",)), "blocked"),
    ("recheck", lambda o, b: replace(o, window_key="other-window"), "place_changed"),
    ("recheck", lambda o, b: replace(o, url="https://other.example/path"), "place_changed"),
    ("recheck", lambda o, b: replace(o, dialog="Confirm?"), "place_changed"),
    ("recheck", lambda o, b: replace(o, address=Address.UNREADABLE, url=""), "place_changed"),
    ("recheck", lambda o, b: replace(o, address=Address.UNREADABLE), "place_changed"),
    ("recheck", lambda o, b: replace(o, truncated=True), "recheck_incomplete"),
    ("recheck", lambda o, b: replace(o, shortened=True), "recheck_incomplete"),
    ("recheck", lambda o, b: replace(o, secure_input=True), "recheck_secure"),
    ("recheck", lambda o, b: replace(o, window="different-private-title"), "window_title_changed"),
    ("recheck", lambda o, b: changed_screen(o, elements=[replace(FIELD, value="changed"), b]), "fields_changed"),
    ("recheck", lambda o, b: changed_screen(o, elements=[replace(FIELD, focused=False), b]), "fields_changed"),
    ("recheck", lambda o, b: changed_screen(o, elements=[FIELD, replace(b, enabled=False)]), "target_state_changed"),
    ("recheck", lambda o, b: changed_screen(o, elements=[FIELD, replace(b, handle="other-ref")]), "identity_mismatch"),
    ("recheck", lambda o, b: replace(o, addresses=("https://vault.bitwarden.com/private",)), "blocked"),
    ("recheck", lambda o, b: replace(o, addresses=("https://other.example/embed",)), "place_changed"),
])
def test_moved_button_preserves_safety_and_context_checks_on_both_observations(
    ready, stage, mutate, reason,
):
    moved = replace(SEND, id=9, rect=Rect(817.5, 900, 100, 25))
    clean_fresh = changed_screen(BEFORE, elements=[FIELD, moved])
    clean_recheck = changed_screen(BEFORE, elements=[FIELD, replace(moved, id=10)])
    if stage == "fresh":
        fresh = mutate(clean_fresh, moved)
        recheck = clean_recheck
        expected_calls = 1
    else:
        fresh = clean_fresh
        recheck = mutate(clean_recheck, replace(moved, id=10))
        expected_calls = 2
    agent, desktop = ready(fresh)
    desktop.observe = Mock(side_effect=[fresh, recheck])
    question = agent._question(CLICK, BEFORE, SEND)

    assert agent._still(CLICK, BEFORE, SEND, None, "", question) is None
    assert desktop.observe.call_count == expected_calls
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_moved_fallback"
    if reason == "recheck_secure":
        assert "details" not in event
    else:
        assert event["details"]["recheck_attempted"] is (stage == "recheck")
        assert event["details"]["recovered"] is False
        assert event["details"]["reason"] == reason
    _no_private_text(event)


@pytest.mark.parametrize("stage", ["fresh", "recheck"])
def test_moved_button_fails_closed_when_question_changes(ready, stage):
    button = replace(SEND, name="OK")
    before = changed_screen(BEFORE, elements=[FIELD, button])
    moved = replace(button, id=9, rect=Rect(817.5, 900, 100, 25))
    fresh = changed_screen(before, elements=[FIELD, moved])
    recheck = changed_screen(before, elements=[FIELD, replace(moved, id=10)])
    agent, desktop = ready(fresh)
    desktop.observe = Mock(side_effect=[fresh, recheck])
    questions = ["Confirm?"] if stage == "fresh" else ["", "Confirm?"]
    agent._question = Mock(side_effect=questions)

    assert agent._still(CLICK, before, button, None, "", "") is None
    assert desktop.observe.call_count == len(questions)
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_moved_fallback"
    assert event["details"]["recheck_attempted"] is (stage == "recheck")
    assert event["details"]["reason"] == "question_changed"


def test_moved_button_recheck_secure_conceals_trace(ready):
    moved = replace(SEND, id=9, rect=Rect(817.5, 900, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, moved])
    recheck = changed_screen(BEFORE, elements=[FIELD, replace(moved, id=10)], secure_input=True)
    agent, desktop = ready(fresh)
    agent._trace.write("request", request="private-request")
    desktop.observe = Mock(side_effect=[fresh, recheck])
    question = agent._question(CLICK, BEFORE, SEND)

    assert agent._still(CLICK, BEFORE, SEND, None, "", question) is None
    trace = records(agent)
    assert [row["kind"] for row in trace] == ["concealed", "revalidation"]
    assert diagnostics(trace) == [{"kind": "revalidation", "rule": "target_moved_fallback"}]


@pytest.mark.parametrize("stage", [0, 1, 2])
def test_secure_focus_prevents_moved_button_recovery_and_conceals_trace(ready, stage):
    password = el(7, "textfield", "Password", secure=True, focused=True)
    moved = replace(SEND, id=9, rect=Rect(817.5, 900, 100, 25))
    reads = [changed_screen(BEFORE, elements=[FIELD, button]) for button in (SEND, moved, moved)]
    # Check all focus markers, even when the ordinary editor is listed first.
    reads[stage] = changed_screen(reads[stage], elements=[FIELD, password, reads[stage].elements[-1]])
    before, fresh, recheck = reads
    agent, desktop = ready(fresh)
    agent._trace.write("request", request="private-request")
    desktop.observe = Mock(side_effect=[fresh, recheck])
    question = agent._question(CLICK, before, SEND)

    assert agent._still(CLICK, before, SEND, None, "", question) is None
    assert desktop.observe.call_count == (2 if stage == 2 else 1)
    trace = records(agent)
    assert [row["kind"] for row in trace] == ["concealed", "revalidation"]
    rule = "target_moved_fallback" if stage == 2 else "target_not_near"
    assert diagnostics(trace) == [{"kind": "revalidation", "rule": rule}]


@pytest.mark.parametrize("pause", [False, True])
def test_stop_or_pause_during_extra_read_is_handled_before_input(pause):
    moved = replace(SEND, id=9, rect=Rect(817.5, 900, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, moved])
    desktop = FakeDesktop(BEFORE)

    def interrupt():
        if pause:
            desktop.stop.pause(seconds=0)
        else:
            desktop.stop.stop()
        return fresh

    reads = iter([lambda: BEFORE, lambda: fresh, interrupt, lambda: fresh])
    desktop.observe = Mock(side_effect=lambda: next(reads)())
    r = run(desktop, click(SEND.id), finish())

    assert r.sent == []
    assert len(r.asked) == 1
    assert desktop.observe.call_count == (4 if pause else 3)
    trace = records(r.agent)
    assert diagnostics(trace) == []
    assert not any(row["kind"] == "action" for row in trace)
    assert any(row["kind"] == "paused" for row in trace) == pause


def test_moved_page_button_requires_known_address(ready):
    button = replace(SEND, page=True)
    moved = replace(button, id=9, rect=Rect(817.5, 900, 100, 25))
    before = changed_screen(BEFORE, address=Address.NONE, url="", elements=[FIELD, button])
    fresh = changed_screen(before, elements=[FIELD, moved])
    agent, desktop = ready(fresh)
    desktop.observe = Mock(wraps=desktop.observe)

    assert agent._still(CLICK, before, button, None, "", agent._question(CLICK, before, button)) is None
    desktop.observe.assert_called_once_with()
    assert diagnostics(records(agent))[0]["rule"] == "target_not_near"


def test_moved_button_recheck_desktop_error_and_stopped_propagate(ready):
    moved = replace(SEND, id=9, rect=Rect(817.5, 900, 100, 25))
    fresh = changed_screen(BEFORE, elements=[FIELD, moved])
    agent, desktop = ready(fresh)
    error = DesktopError("private-desktop-error")
    desktop.observe = Mock(side_effect=[fresh, error])
    question = agent._question(CLICK, BEFORE, SEND)

    with pytest.raises(DesktopError) as raised:
        agent._still(CLICK, BEFORE, SEND, None, "", question)
    assert raised.value is error
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_moved_fallback"
    assert event["details"]["recheck_attempted"] is True
    assert event["details"]["reason"] == "observation_failed"
    _no_private_text(event)

    agent2, desktop2 = ready(fresh)
    desktop2.observe = Mock(side_effect=[fresh, Stopped("stopped")])
    with pytest.raises(Stopped):
        agent2._still(CLICK, BEFORE, SEND, None, "", question)


@pytest.mark.parametrize(("action", "before_el", "before_mod", "fresh_mod"), [
    (Action(Kind.TYPE, id=SEND.id, text="hi"), SEND, lambda o: o, lambda o: o),
    (Action(Kind.CLICK), SEND, lambda o: o, lambda o: o),
    (CLICK, replace(SEND, role="link"), lambda o: o, lambda o: o),
    (CLICK, replace(SEND, name=""), lambda o: o, lambda o: o),
    (CLICK, replace(SEND, enabled=False), lambda o: o, lambda o: o),
    (CLICK, SEND, lambda o: replace(o, shortened=True), lambda o: o),
    (CLICK, SEND, lambda o: o, lambda o: replace(o, shortened=True)),
    (CLICK, SEND, lambda o: replace(o, truncated=True), lambda o: o),
])
def test_ineligible_cases_stay_on_target_not_near(ready, action, before_el, before_mod, fresh_mod):
    before = before_mod(changed_screen(BEFORE, elements=[FIELD, before_el]))
    moved = replace(before_el, id=9, rect=Rect(817.5, 900, 100, 25))
    fresh = fresh_mod(changed_screen(BEFORE, elements=[FIELD, moved]))
    agent, desktop = ready(fresh)
    desktop.observe = Mock(wraps=desktop.observe)

    assert agent._still(action, before, before_el, None, "", "") is None
    desktop.observe.assert_called_once_with()
    [event] = diagnostics(records(agent))
    assert event["rule"] == "target_not_near"


@pytest.mark.parametrize("interrupt", [None, "stop", "pause"])
def test_the_target_is_checked_while_the_pointer_is_shown(interrupt):
    button = el(1, "button", "Play")
    order = []

    class Ordered(FakeDesktop):
        def observe(self):
            order.append("look")
            return super().observe()

        def click(self, element, count=1):
            order.append("click")
            super().click(element, count)

    desktop = Ordered(screen(button), {("click", "Play"): screen(el(1, "button", "Pause"))})
    model = FakeModel(last(click(1)))
    agent = Agent(desktop, model, on_event=lambda event: order.append(event.kind), confirm=None)

    def left():
        order.append("wait")
        if interrupt == "stop":
            desktop.stop.stop("esc")
        elif interrupt == "pause" and order.count("wait") == 1:
            desktop.stop.pause(0.03)
        return 0.01

    agent.pointer_left = left
    model.answers.append(last(click(1)))
    outcome = agent.run("play it")
    shown = order.index("highlight")
    assert order[shown:shown + 3] == ["highlight", "look", "wait"]
    if interrupt is None:
        assert order[shown + 3] == "click"
    elif interrupt == "stop":
        assert outcome.status == "stopped" and "click" not in order
        assert not any(row["kind"] == "action" for row in records(agent))
    else:
        assert order.count("click") == 1 and order.index("click") > order.index("paused")


def test_a_numbered_text_is_not_looked_for_twice():
    text = el(1, "text", "Details")
    desktop = FakeDesktop(screen(text), {("click_at", 60.0, 40.0): screen(el(1, "text", "More"))})
    desktop.under = text
    looks, observe = [], desktop.observe
    desktop.observe = lambda: looks.append(len(desktop.sent)) or observe()
    r = run(desktop, click(1), finish(), host="cloud.test", never=Never(sites=("bank.test",)))
    assert len(r.sent) == 1
    assert looks.count(0) == 3  # for the decision, where the words are, and right before the click

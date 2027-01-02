"""Action-specific verification with a virtual clock and the real polling loop."""
import json
from dataclasses import replace

import pytest
from fake import FakeDesktop, FakeModel, call, click, el, finish, go_to, last, run, screen
from test_long import slide, slider
from test_several import Browser, pick

from jumpseat.agent import loop
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, StaleTarget

pytestmark = pytest.mark.real_wait


@pytest.fixture(autouse=True)
def timing(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)


class Counted(FakeDesktop):
    reads = 0

    def observe(self):
        self.reads += 1
        return super().observe()


APP = AppRef("Bread", "test.bread")
READY = screen(app=APP.name, app_id=APP.app_id, window="Loaf")


def test_active_app_is_rechecked_without_launching_or_asking_again():
    desktop = Counted(READY, apps=[APP])
    r = run(desktop, last(go_to("Bread")), request="i want the Bread app")
    assert r.outcome.status == "done" and len(r.model.prompts) == 1
    assert desktop.sent == [] and desktop.reads == 2


def test_a_counter_is_not_a_successful_click_or_launch():
    def tick(n):
        return screen(el(1, "button", "Save"), el(2, "text", str(n)))

    for action, sent in [(go_to("Bread"), ("open", "Bread")), (click(1), ("click", "Save"))]:
        d = Counted(tick(1), {sent: tick(2)}, apps=[APP])
        r = run(d, last(action), finish(), request="i want the Bread app")
        assert r.outcome.status == "unverified" and len(r.model.prompts) == 2


def test_waits_for_the_right_app_instead_of_accepting_an_early_change(clock):
    class Launching(Counted):
        def observe(self):
            if self.sent:
                self.now = READY if clock.now >= 0.6 else screen(window="Still in Safari")
            return super().observe()

    d = Launching(screen(), apps=[APP])
    r = run(d, last(go_to("Bread")), request="i want the Bread app")
    assert r.outcome.status == "done" and len(r.model.prompts) == 1
    assert 0.6 <= clock.now < 1


def test_already_correct_slider_needs_no_screen_afterwards():
    d = Counted(slider(75))
    r = run(d, last(slide("75%")))
    assert r.outcome.status == "done" and d.reads == 2 and len(r.model.prompts) == 1


@pytest.mark.parametrize("role, latency, checks", [("checkbox", 0, 1), ("checkbox", 0.08, 2),
                                                    ("checkbox", 0.4, 4), ("tab", 0, 1)])
def test_final_control_only_reads_its_handle(clock, role, latency, checks):
    d = Counted(screen(el(1, role, "Option", checked=False if role == "checkbox" else None)))
    times = []

    def read(element):
        times.append(clock.now)
        return clock.now >= latency

    d.control_state = read
    r = run(d, last(click(1)))
    assert r.outcome.status == "done" and len(r.model.prompts) == 1
    assert len(times) == checks and d.reads == 2 and clock.now < latency + 0.08


def test_stale_handle_falls_back_to_full_verification():
    box = el(1, "checkbox", "Option", checked=False)
    d = Counted(screen(box), {("click", "Option"): screen(replace(box, checked=True))})

    def gone(element):
        raise StaleTarget("gone")

    d.control_state = gone
    r = run(d, last(click(1)))
    assert r.outcome.status == "done" and d.reads == 3


def test_no_shortcut_into_a_blocked_site():
    tab = el(1, "tab", "Option")
    blocked = screen(replace(tab, selected=True), url="https://blocked.test", address=Address.WEBSITE)
    d = Counted(screen(tab), {("click", "Option"): blocked})
    d.control_state = lambda element: pytest.fail("must check the address")
    r = run(d, last(click(1)), finish(), never=Never(sites=("blocked.test",)))
    assert r.outcome.status == "unverified"


def test_reuse_the_screen_after_each_close(clock):
    class Tabs(Browser):
        reads = 0

        def observe(self):
            self.reads += 1
            return super().observe()

    d = Tabs(*"ABCDEF", front=5)
    r = run(d, last(pick(*enumerate("ABCDE", 101))), host="model.test")
    assert d.closed == list("ABCDE") and r.outcome.status == "done"
    assert d.reads == 7 and len(r.model.prompts) == 1 and clock.now < 0.5


def test_same_address_loaded_results_can_settle_while_background_work_continues(clock):
    def page(label, loading):
        return screen(*(el(i, "link", f"{label} {i}", page=True) for i in range(1, 21)),
                      address=Address.WEBSITE, url="https://example.test/", loading=loading)

    d = Counted(page("Old", False), {("click", "Old 1"): page("New", True)})
    r = run(d, last(click(1)))
    assert r.outcome.status == "done" and loop.PART <= clock.now < loop.PART + 0.5


def test_unreadable_address_does_not_restart_the_wait(clock):
    d = Counted(screen(el(1, "button", "Go")), {("click", "Go"): screen(address=Address.UNREADABLE)})
    r = run(d, last(click(1)), finish())
    assert r.outcome.status == "unverified" and loop.PAGE_PATIENCE <= clock.now < loop.PAGE_PATIENCE + 0.5


def test_close_shortcut_checks_the_selected_tab():
    d = Browser("A", "B")
    d.stuck = ("A",)
    r = run(d, last(call("press_keys", keys="cmd+w")), finish(), host="model.test")
    assert r.outcome.status == "unverified" and d.closed == []


def test_a_checkbox_must_change_even_when_the_surroundings_change():
    box = el(1, "checkbox", "Option", checked=False)
    d = Counted(screen(box), {("click", "Option"): screen(box, el(2, "button", "Other"))})
    r = run(d, last(click(1)), finish())
    assert r.outcome.status == "unverified" and len(r.model.prompts) == 2


def test_unresponsive_control_shares_the_normal_wait_budget(clock):
    d = Counted(screen(el(1, "checkbox", "Option", checked=False)))
    d.control_state = lambda element: False
    r = run(d, last(click(1)), finish())
    assert r.outcome.status == "unverified" and 1.2 <= clock.now < 1.5


def test_clicked_submit_disabling_itself_is_verified_without_claiming_submission():
    submit = el(1, "button", "Submit")
    d = Counted(screen(submit), {("click", "Submit"): screen(replace(submit, enabled=False))})
    r = run(d, last(click(1)))
    assert r.outcome.status == "done" and r.outcome.message == "Clicked “Submit”."
    assert "submitted" not in r.outcome.message.casefold()
    assert len(r.model.prompts) == 1


def test_clicked_submit_disabling_itself_reports_observed_change_when_not_final():
    submit = el(1, "button", "Submit")
    d = Counted(screen(submit), {("click", "Submit"): screen(replace(submit, enabled=False))})
    r = run(d, click(1), finish())
    assert r.outcome.status == "done" and r.outcome.message == "Clicked “Submit”."
    assert "changed on screen: “Submit” is disabled" in r.model.prompts[1]
    assert "submitted" not in r.model.prompts[1].casefold()


def test_unrelated_control_disabling_itself_does_not_verify_click():
    submit, other = el(1, "button", "Submit"), el(2, "button", "Other")
    d = Counted(screen(submit, other), {("click", "Submit"): screen(submit, replace(other, enabled=False))})
    r = run(d, last(click(1)), finish())
    assert r.outcome.status == "unverified" and len(r.model.prompts) == 2


def test_other_same_name_button_disabling_itself_does_not_verify_click():
    first = el(1, "button", "Submit", context="Form A")
    second = el(2, "button", "Submit", context="Form B")
    d = Counted(screen(first, second), {("click", "Submit"): screen(first, replace(second, enabled=False))})
    r = run(d, last(click(1)), finish())
    assert r.outcome.status == "unverified" and len(r.model.prompts) == 2


def test_ambiguous_same_name_buttons_require_identity_for_disabled_verification():
    # Without handle identity, two identical buttons cannot prove which one disabled.
    a1, a2 = el(1, "button", "Submit"), el(2, "button", "Submit")
    d_ambig = Counted(screen(a1, a2), {("click", "Submit"): screen(replace(a1, enabled=False), a2)})
    r_ambig = run(d_ambig, last(click(1)), finish())
    assert r_ambig.outcome.status == "unverified"

    # With handle identity, only the actual clicked button disabling verifies the click.
    first = el(1, "button", "Submit", handle="btn-1")
    second = el(2, "button", "Submit", handle="btn-2")
    after_other = screen(first, replace(second, enabled=False))
    after_clicked = screen(replace(first, enabled=False), second)

    r_other = run(Counted(screen(first, second), {("click", "Submit"): after_other}), last(click(1)), finish())
    assert r_other.outcome.status == "unverified"

    r_clicked = run(Counted(screen(first, second), {("click", "Submit"): after_clicked}), last(click(1)))
    assert r_clicked.outcome.status == "done" and len(r_clicked.model.prompts) == 1


def test_clicked_submit_disabling_with_dialog_still_needs_another_look():
    submit = el(1, "button", "Submit")
    d = Counted(
        screen(submit),
        {("click", "Submit"): screen(replace(submit, enabled=False), dialog="Confirm submission?")},
    )
    r = run(d, last(click(1)), finish())
    assert r.outcome.status == "unverified" and len(r.model.prompts) == 2


@pytest.mark.parametrize("meanwhile, status", [
    ("page", "done"), ("page, then another click", "done"), ("page after a pause", "unverified"), ("button", "unverified")])
def test_a_page_that_comes_after_the_wait_still_proves_the_click(meanwhile, status):
    shop = screen(el(1, "link", "Checkout", page=True, href="https://shop.test/pay"), url="https://shop.test/", address=Address.WEBSITE)
    pay = screen(el(1, "link", "Terms", page=True), url="https://shop.test/pay", address=Address.WEBSITE)
    banner = screen(*shop.elements, el(2, "button", "Accept", page=True), url=shop.url, address=Address.WEBSITE)
    desktop = FakeDesktop(shop)

    def deciding():
        desktop.now = pay if "page" in meanwhile else banner
        if "pause" in meanwhile:
            desktop.stop.pause(0.03)
        return click(1) if "click" in meanwhile else finish()

    r = run(desktop, click(1), deciding, finish(), host="cloud.test")
    assert r.outcome.status == status and len(r.sent) == 1


def test_a_late_page_does_not_prove_a_group_that_was_refused():
    shop = screen(el(1, "link", "Checkout", page=True, href="https://shop.test/pay"), el(2, "button", "Help", page=True),
                  el(3, "button", "Menu", page=True), url="https://shop.test/", address=Address.WEBSITE)
    desktop = FakeDesktop(shop)

    def deciding():
        desktop.now = screen(el(1, "link", "Terms", page=True), url="https://shop.test/pay", address=Address.WEBSITE)
        return finish()

    group = call("click_all", targets=[{"title": "Red", "id": 2}, {"title": "Blue", "id": 3}])
    r = run(desktop, click(1), group, deciding, host="cloud.test")
    assert r.outcome.status == "unverified" and len(r.sent) == 1


NOTE = el(1, "textarea", "Note", value="", handle="note")
TYPED = replace(NOTE, value="milk", focused=True)
LATER = el(2, "button", "Send", enabled=False)


@pytest.mark.parametrize("field, after, decisions", [
    (NOTE, [TYPED, replace(LATER, enabled=True)], 1),
    (NOTE, [replace(TYPED, value="mil"), LATER], 2),
    (NOTE, [TYPED, LATER, el(3, "row", "milkshake")], 2),  # a suggestion
    (NOTE, [TYPED, LATER, el(3, "text", "That name is taken")], 2),
    (replace(NOTE, role="combobox", editable=True), [replace(TYPED, role="combobox", editable=True), LATER], 2),
    (replace(NOTE, search=True), [replace(TYPED, search=True), LATER], 2),
])
def test_typing_ends_a_request_only_when_nothing_else_came_up(field, after, decisions):
    d = Counted(screen(field, LATER), {("set_text", "Note", "milk"): screen(*after)})
    typing = call("type_in_field", id=1, existing="replace", text="milk", submit=False)
    r = run(d, last(typing), finish(), host="model.test")
    assert len(r.model.prompts) == decisions and len(r.sent) == 1


def test_the_trace_gets_what_the_service_counted_but_no_words(tmp_path):
    model = FakeModel(finish())
    model.last_usage = {"cached_tokens": 12, "answer": 3, "id": "private"}
    run(FakeDesktop(READY), model=model, host="model.test", tmp=tmp_path)
    rows = [json.loads(line) for line in next(tmp_path.glob("*.jsonl")).read_text().splitlines()]
    [row] = [row for row in rows if row["kind"] == "decision"]
    assert row["cached_tokens"] == 12 and isinstance(row["answer"], str) and "id" not in row

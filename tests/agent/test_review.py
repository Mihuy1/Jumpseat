"""The cases an independent reviewer reproduced: the screen changes at the worst moment, or an
action does something else than its name says. Numbers are those of the review."""

import threading
import time

import pytest
from fake import FakeModel, extra, run

from openskydive.agent.checks import Status, evaluate
from openskydive.agent.decide import Choices, parse
from openskydive.agent.safety import ALLOW, CONFIRM, REFUSE, Policy
from openskydive.agent.steps import NEVER, Step
from openskydive.types import Action, Element, Kind, Observation, Rect, StaleTarget

MAJA, OSKAR, INVOICE = (
    "Maja Lind, Trip photos",
    "Oskar Berg, Lunch on Thursday?",
    "Tom Reyes, Invoice 2291",
)
WRITE = 'fill "To" with "Anna"\nfill "Message" with "hello"\ndo "send"'


def yes(question):
    return True


def el(id, role, name, **more):
    return Element(id, role, name, Rect(0, 30 * id, 100, 28), **more)


def screen(*elements, app="Notes", app_id="com.apple.Notes", **more):
    return Observation(app, app_id, "Window", list(elements), "w", **more)


def level(action, obs, element=None, never=(), request=""):
    return Policy(request, [Step(NEVER, *n) for n in never]).check(action, obs, element).level


CLICK = Action(Kind.CLICK, id=1)
RETURN = Action(Kind.KEY, text="return")


# -- 1 -------------------------------------------------------------------------------------


def test_1_recipient_changed_during_the_question(desktop):
    desktop._compose()
    asked = []

    def confirm(question):
        asked.append(question)
        desktop.fields["To"] = "Bob"
        return True

    outcome, _, _ = run(desktop, "tell Anna hello and send it", WRITE, confirm=confirm)
    assert desktop.sent == []
    assert outcome.status == "needs_user"
    assert "Anna" in asked[0] and "hello" in asked[0]
    assert "Maja" not in asked[0]  # an unrelated selected mail


@pytest.mark.parametrize("field", ["Subject", "Message body"])
def test_1_any_field_changed_lapses_the_approval(desktop, field):
    desktop._compose()
    answers = iter([True, False])

    def confirm(question):
        desktop.fields[field] += "x"
        return next(answers)

    run(desktop, "send it", 'do "send"', confirm=confirm)
    assert desktop.sent == []


# -- 2 -------------------------------------------------------------------------------------


def test_2_selection_changed_during_the_highlight(desktop):
    highlights = []

    def on_highlight():
        highlights.append(1)
        desktop.selected = OSKAR

    asked = []

    def confirm(question):
        asked.append(question)
        return len(asked) == 1

    run(
        desktop,
        "delete the trip photos",
        'do "delete" to "trip photos"',
        confirm=confirm,
        on_highlight=on_highlight,
    )
    assert highlights
    assert desktop.deleted == []


def test_2_switch_that_got_there_by_itself(desktop):
    def on_highlight():
        desktop.toggles["Dark mode"] = True

    outcome, _, _ = run(desktop, "turn on dark mode", on_highlight=on_highlight)
    assert outcome.status == "done"
    assert desktop.toggles["Dark mode"] and desktop.log == []


# -- 3 -------------------------------------------------------------------------------------


def test_3_never_covers_typing():
    title = el(1, "textfield", "Title", editable=True, value="Old")
    typing = Action(Kind.TYPE, id=1, text="New")
    for rule in (("Title", "change"), ("title", "edit"), ("title", "overwrite"), ("", "type")):
        assert level(typing, screen(title), title, [rule], "New") == REFUSE
    assert level(typing, screen(title), title, [("Body", "change")], "New") == ALLOW


def test_3_never_covers_dialog_answers():
    ok, cancel = el(1, "button", "OK"), el(2, "button", "Cancel")
    obs = screen(ok, cancel, dialog="Delete all messages?")
    assert level(CLICK, obs, ok, [("", "delete")]) == REFUSE
    assert level(RETURN, obs, None, [("", "delete")]) == REFUSE
    assert level(CLICK, obs, cancel, [("", "delete")]) == ALLOW


# -- 4 -------------------------------------------------------------------------------------


def test_4_return_in_an_email_address_field():
    field = el(1, "textfield", "Email address", editable=True, focused=True)
    send = el(2, "button", "Send")
    assert level(RETURN, screen(field, send), None, [("", "send")]) == REFUSE
    assert level(RETURN, screen(field, send)) == CONFIRM
    assert level(RETURN, screen(field, truncated=True)) == CONFIRM


def test_4_return_in_a_real_search_field():
    field = el(1, "textfield", "Search mail", editable=True, focused=True)
    assert level(RETURN, screen(field, el(2, "button", "Send"))) == ALLOW


# -- 5 -------------------------------------------------------------------------------------


def contact(desktop, effect=lambda: None):
    """A form with a Save button that leaves the form open."""
    desktop.fields = {"Phone": ""}
    desktop.extra = [extra("Save", context="New message")]
    desktop.buttons = {"Save": effect}


@pytest.mark.parametrize("uncertain", [False, True])
def test_5_saves_once(desktop, uncertain):
    contact(desktop)
    desktop.uncertain = {"Save"} if uncertain else set()
    run(
        desktop,
        "set the phone to 123, save, and turn on dark mode",
        'fill "Phone" with "123"\ndo "save"\nturn on "Dark mode"',
        confirm=yes,
    )
    assert desktop.log.count("click Save") == 1


def test_5_filling_in_is_not_saving(desktop):
    contact(desktop)
    outcome, _, _ = run(desktop, "set the phone to 123", 'fill "Phone" with "123"')
    assert outcome.status == "done"
    assert "click Save" not in desktop.log
    assert "Save" in outcome.message  # and it says so


# -- 6 -------------------------------------------------------------------------------------


def test_6_a_row_click_without_effect_is_no_selection(desktop):
    real = desktop._press
    desktop._press = lambda name: None if name == INVOICE else real(name)
    outcome, _, _ = run(desktop, "archive the invoice", 'do "archive" to "invoice"')
    assert desktop.archived == []
    assert outcome.status != "done"


def test_6_two_selected_rows(desktop):
    desktop.selected, desktop.also_selected = INVOICE, {MAJA}
    desktop._press = lambda name: (
        desktop.archived.append("both") if name == "Archive" else None
    )  # clicking a row adds to the selection
    run(desktop, "archive the invoice", 'do "archive" to "invoice"')
    assert desktop.archived == []


# -- 7 -------------------------------------------------------------------------------------


def test_7_send_waits_for_a_verified_recipient(desktop):
    desktop._compose()
    desktop.typed_as = lambda field, text: "Bob" if field == "To" else text
    outcome, _, _ = run(
        desktop, "tell Ann hello and send it", WRITE.replace("Anna", "Ann"), confirm=yes
    )
    assert desktop.sent == []
    assert outcome.status == "needs_user" and "Ann" in outcome.message


# -- 8 -------------------------------------------------------------------------------------


def test_8_joanna_is_not_anna():
    from openskydive.agent.checks import Record

    step = Step("fill", "To", "anna")

    def status(value, before=""):
        field = el(1, "textfield", "To", editable=True, value=value)
        was = el(1, "textfield", "To", editable=True, value=before)
        record = Record(step, Action(Kind.TYPE, id=1, text="anna"), was, changes=("x",))
        return evaluate(step, screen(field), [record])

    assert status("Joanna") != Status.SATISFIED
    assert status("Bob, Anna") != Status.SATISFIED
    assert status("Anna Bob", before="Bob") != Status.SATISFIED
    assert status("Anna") == Status.SATISFIED
    assert status("Anna Berg <a.berg@example.com>") == Status.SATISFIED  # the app completed it


# -- 10 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["Replace", "Replace All", "Delete all files stored in this shared folder", "Overwrite"]
)
def test_10_risky_names_of_any_length(name):
    button = el(1, "button", name)
    assert level(CLICK, screen(button), button) == CONFIRM
    assert level(Action(Kind.MENU, path=("File", name)), screen()) == CONFIRM


@pytest.mark.parametrize(
    "keys", ["option+cmd+delete", "option+shift+cmd+backspace", "ctrl+backspace", "cmd+enter"]
)
def test_10_risky_shortcuts(keys):
    assert level(Action(Kind.KEY, text=keys), screen()) == CONFIRM


# -- 11 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said, name, app_id",
    [
        ("Termina", "Terminal", "com.apple.Terminal"),
        ("Passw", "Passwords", "com.apple.Passwords"),
        ("Shelly", "Shelly", "com.googlecode.iterm2"),  # renamed, but the id gives it away
    ],
)
def test_11_the_resolved_app_is_judged(desktop, said, name, app_id):
    desktop.apps[name] = app_id
    outcome, _, _ = run(desktop, f"open {said}", f'open "{said}"', confirm=yes)
    assert outcome.status == "refused"
    assert desktop.log == []


def test_11_the_vetted_app_is_the_one_opened(desktop):
    opened = []
    real = desktop.open
    desktop.open = lambda target: opened.append(target) or real(target)
    run(desktop, "open Safari")
    assert opened == [desktop.resolve_app("Safari")]


# -- 12 ------------------------------------------------------------------------------------


def test_12_an_error_after_sending_is_not_nothing_sent(desktop):
    real, failures = desktop.observe, []

    def observe():
        if desktop.log and not failures:
            failures.append(1)
            raise StaleTarget("the window is being rebuilt")
        return real()

    desktop.observe = observe
    run(desktop, "press cmd n", 'press "cmd+n"')
    assert failures and desktop.log == ["key cmd+n"]


# -- 13 ------------------------------------------------------------------------------------


def test_13_text_for_a_focused_password_field_is_never_traced(desktop, tmp_path):
    desktop.extra = [extra("Code", "textfield", editable=True, secure=True, focused=True)]
    model = FakeModel('fill "Code" with "sesame99"')
    outcome, _, _ = run(desktop, "type sesame99", model=model, runs=tmp_path)
    assert outcome.status == "refused"
    text = "".join(p.read_text() for p in tmp_path.glob("*.jsonl"))
    assert text and "sesame99" not in text


# -- 14 ------------------------------------------------------------------------------------


def test_14_an_unrelated_change_is_no_evidence(desktop):
    desktop.selected = INVOICE

    def archive():
        desktop.toggles["Dark mode"] = True

    desktop._archive = archive
    outcome, _, _ = run(
        desktop, "archive the invoice", 'do "archive" to "invoice"', confirm=yes
    )
    assert outcome.status == "unverified"
    assert desktop.log == ["click Archive"]


def test_14_a_search_needs_a_search_field(desktop):
    from openskydive.agent.checks import Record

    step = Step("search", text="Anna")
    to = el(1, "textfield", "To", editable=True, value="")
    record = Record(step, Action(Kind.TYPE, id=1, text="Anna", submit=True), to, changes=("x",))
    if hasattr(record, "evidence"):
        record.evidence = ("x",)
    assert evaluate(step, screen(to), [record]) != Status.SATISFIED


# -- 15 ------------------------------------------------------------------------------------


def test_15_unknown_is_neither_on_nor_off():
    mixed = el(1, "checkbox", "Wi-Fi")
    calling = el(2, "checkbox", "Wi-Fi calling", checked=False)
    step = Step("toggle", "Wi-Fi", on=False)
    assert evaluate(step, screen(mixed, calling)) != Status.SATISFIED
    assert evaluate(step, screen(mixed)) != Status.SATISFIED


def test_15_a_mixed_switch_can_still_be_set(desktop):
    state = [None, True, False]
    box = extra("Backups", "checkbox")
    desktop.extra = [box]

    def click():
        box.checked = state[(state.index(box.checked) + 1) % 3]

    desktop.buttons = {"Backups": click}
    outcome, _, _ = run(desktop, "turn off backups")
    assert outcome.status == "done" and box.checked is False


def test_15_an_option_of_another_setting():
    step = Step("choose", "text size", "Medium")
    other = el(1, "radio", "Medium", checked=True, context="Priority")
    size = el(2, "combobox", "Text size", value="Small")
    assert evaluate(step, screen(other, size)) != Status.SATISFIED
    assert evaluate(step, screen(other)) != Status.SATISFIED
    own = el(3, "radio", "Medium", checked=True, context="Text size")
    assert evaluate(step, screen(other, own)) == Status.SATISFIED


# -- 18 ------------------------------------------------------------------------------------


def test_18_a_slow_model_call_uses_up_the_time(desktop):
    class Slow(FakeModel):
        def complete(self, *args, **kwargs):
            answer = super().complete(*args, **kwargs)
            time.sleep(0.15 if "CURRENT STEP" in args[1] else 0)
            return answer

    model = Slow('do "archive" to "the bill"', (f'click "{INVOICE}"',))
    outcome, _, _ = run(desktop, "archive the bill", model=model, max_seconds=0.1)
    assert outcome.status == "failed" and "time" in outcome.message
    assert desktop.log == []


def test_18_time_is_checked_right_before_acting(desktop):
    outcome, _, _ = run(
        desktop, "turn on dark mode", on_highlight=lambda: time.sleep(0.15), max_seconds=0.1
    )
    assert outcome.status == "failed" and desktop.log == []


def test_18_the_users_own_thinking_time_does_not_count(desktop):
    def confirm(question):
        threading.Event().wait(0.3)
        return True

    outcome, _, _ = run(
        desktop,
        "delete the trip photos",
        'do "delete" to "trip photos"',
        confirm=confirm,
        max_seconds=0.25,
    )
    assert outcome.status == "done"


# -- decide.py -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw", ["click 2", "type 1", "menu 0", "menu 2", "scroll left", "finished", "click x", "rm"]
)
def test_commands_that_were_not_offered(raw):
    send, other = el(1, "button", "Save"), el(2, "button", "Send")
    offered = Choices(clicks=[send], menus=[("File", "Save")])
    with pytest.raises(ValueError):
        parse(raw, Step("do", text="save"), screen(send, other), offered)


def test_a_model_that_ignores_the_grammar_ends_the_task(desktop):
    class Rogue(FakeModel):
        def complete(self, system, user, grammar, max_tokens=90):
            return "click 99999" if "CURRENT STEP" in user else self.steps

    outcome, _, _ = run(desktop, "tidy up", model=Rogue('do "tidy up"'), confirm=yes)
    assert outcome.status == "failed" and desktop.log == []

"""Screens that change between looking and acting, names that look alike, forms whose default
button is risky, dialogs that appear halfway. And the harmless steps that must not need a question."""

import json

import pytest
from fake import FakeDesktop, extra, run
from test_review import CLICK, INVOICE, MAJA, OSKAR, RETURN, el, level, screen, yes

from openskydive.agent.checks import Record, Status, evaluate
from openskydive.agent.steps import Step
from openskydive.types import Action, AppRef, Kind, Rect, StaleTarget

GYM = "Gym Central, New opening hours"


def collect(asked, answer=True):
    return lambda question: asked.append(question) or answer


# -- the screen changes between looking and acting -------------------------------------------


def test_dialog_that_appears_during_the_highlight_is_not_answered(desktop):
    """Return was harmless when it was decided on."""
    wiped = []

    def pop_up(event_target="Dark mode"):
        desktop.dialog = "Erase everything?"
        desktop.dialog_buttons = {"Dark mode": lambda: wiped.append(1)}  # same name, new meaning

    run(desktop, "turn on dark mode", on_highlight=pop_up)
    assert wiped == []


def test_password_field_takes_the_cursor_during_the_highlight(desktop, tmp_path):
    desktop._compose()

    def steal():
        desktop.password = True

    outcome, _, _ = run(
        desktop,
        "put sesame99 in the subject",
        'fill "Subject" with "sesame99"',
        on_highlight=steal,
        runs=tmp_path,
    )
    assert outcome.status == "refused"
    assert desktop.fields["Subject"] == ""
    assert "sesame99" not in "".join(p.read_text() for p in tmp_path.glob("*"))


def test_same_title_other_window(desktop):
    desktop._compose()
    desktop.fields["To"] = "Anna"
    key = ["w1"]
    desktop.window_key = lambda: key[0]
    asked = []

    def confirm(question):
        asked.append(question)
        key[0] = f"w{len(asked) + 1}"
        return len(asked) == 1

    run(desktop, "send it", 'do "send"', confirm=confirm)
    assert desktop.sent == [] and len(asked) == 2


def test_list_that_moves_during_the_highlight_still_hits_the_right_row(desktop):
    def arrive():
        desktop.mails = {f"Parcel {len(desktop.mails)}, On its way": False, **desktop.mails}

    outcome, _, _ = run(
        desktop, "archive the invoice", 'do "archive" to "invoice"', on_highlight=arrive, confirm=yes
    )
    assert outcome.status == "done" and desktop.archived == [INVOICE]


def test_status_text_does_not_void_an_approval(desktop):
    desktop._compose()
    desktop.fields["To"] = "Anna"
    clock = extra("Saved 12:01", "text", context="New message")
    desktop.extra = [clock]
    asked = []

    def confirm(question):
        clock.name = "Saved 12:02"
        return collect(asked)(question)

    run(desktop, "send it", 'do "send"', confirm=confirm)
    assert len(asked) == 1 and len(desktop.sent) == 1


def test_a_recipient_chip_that_changes_voids_the_approval():
    from openskydive.agent.effects import basis, effects

    def compose(chip):
        to = el(1, "textfield", "To", editable=True, value="", context="New message")
        name = el(2, "button", chip, context="New message")
        name.rect = Rect(40, 32, 20, 20)
        send = el(3, "button", "Send", context="New message")
        return screen(to, name, send), send

    seen = []
    for chip in ("Anna", "Bob"):
        obs, send = compose(chip)
        seen.append(basis(CLICK, obs, send, effects(CLICK, obs, send)))
    assert seen[0] != seen[1]


# -- names that look alike -------------------------------------------------------------------


def test_group_chat_is_not_the_person():
    step = Step("go", "Priya")
    person = el(1, "row", "Priya")
    group = screen(person)
    group.window = "Priya & Tom"
    assert evaluate(step, group) != Status.SATISFIED
    group.window = "Priya — Chat"
    assert evaluate(step, group) == Status.SATISFIED


def test_sticky_notes_is_not_notes(desktop):
    desktop.app, desktop.app_id = "Sticky Notes", "test.stickies"
    desktop.apps |= {"Sticky Notes": "test.stickies", "Notes": "test.notes"}
    outcome, _, _ = run(desktop, "open Notes")
    assert outcome.status == "done" and desktop.app_id == "test.notes"
    front = screen(app="Notes", app_id="com.fake.notes")
    assert evaluate(Step("open", "Notes"), front, [], AppRef("Notes", "real")) != Status.SATISFIED


def test_leftover_recipient_next_to_the_new_one():
    step = Step("fill", "To", "Anna")
    to = el(1, "textfield", "To", editable=True, value="")
    anna, bob = el(2, "button", "Anna Berg"), el(3, "button", "Bob")
    anna.rect, bob.rect = Rect(40, 32, 20, 20), Rect(70, 32, 20, 20)
    record = Record(step, Action(Kind.TYPE, id=1, text="Anna"), to, changes=("x",))
    assert evaluate(step, screen(to, anna), [record]) == Status.SATISFIED
    assert evaluate(step, screen(to, bob, anna), [record]) != Status.SATISFIED


def test_two_mails_that_match_ask_even_if_one_is_selected(desktop):
    desktop.mails["Tom Reyes, Invoice 2307"] = False
    desktop.selected = INVOICE
    outcome, _, _ = run(desktop, "archive Tom's invoice", 'do "archive" to "Tom\'s invoice"')
    assert outcome.status == "needs_user" and desktop.archived == []


# -- risky defaults --------------------------------------------------------------------------


@pytest.mark.parametrize("button", ["Place order", "Pay", "Go", "Replace"])
def test_return_in_a_form_asks(button):
    field = el(1, "textfield", "Quantity", editable=True, focused=True, context="Order")
    obs = screen(field, el(2, "button", button, context="Order"))
    assert level(RETURN, obs) == "confirm"


def test_never_holds_for_the_apps_own_question(desktop):
    """never "delete", and the dialog only says OK."""
    gone = []
    desktop.dialog = "Delete all messages?"
    desktop.dialog_buttons = {"Cancel": lambda: None, "OK": lambda: gone.append(1)}
    for request, steps in (
        ("click OK but don't delete anything", 'do "OK"\nnever "delete"'),
        ("press return but don't delete anything", 'press "return"\nnever "delete"'),
    ):
        outcome, _, _ = run(desktop, request, steps, confirm=yes)
        assert outcome.status == "refused" and gone == []


def test_question_text_outside_the_dialog_title():
    ok = el(1, "button", "OK", context="Postbox")
    said = el(2, "text", "Delete all messages?", context="Postbox")
    assert level(CLICK, screen(ok, said, dialog="Postbox"), ok) == "confirm"
    assert level(CLICK, screen(ok, said, dialog="Postbox"), ok, [("", "delete")]) == "refuse"


# -- dialogs halfway -------------------------------------------------------------------------


@pytest.mark.parametrize("works", [True, False])
def test_an_ok_that_does_nothing_is_not_a_deletion(desktop, works):
    real = desktop._delete

    def ask_first():
        desktop.dialog = "Delete this mail?"
        desktop.dialog_buttons = {"Cancel": lambda: None, "OK": real if works else lambda: None}

    desktop._delete = ask_first
    outcome, _, _ = run(desktop, "delete the gym mail", 'do "delete" to "gym mail"', confirm=yes)
    assert outcome.status == ("done" if works else "unverified")
    assert desktop.deleted == ([GYM] if works else [])


def test_saving_does_not_say_yes_to_replacing(desktop):
    replaced = []

    def ask():
        desktop.dialog = "A file with this name exists. Replace it?"
        desktop.dialog_buttons = {"Cancel": lambda: None, "Replace": lambda: replaced.append(1)}

    desktop.extra = [extra("Save")]
    desktop.buttons = {"Save": ask}
    outcome, _, _ = run(desktop, "click Save", confirm=yes)
    assert replaced == []
    assert outcome.status == "needs_user" and "Replace it?" in outcome.message


def test_an_unrelated_dialog_is_not_the_effect(desktop):
    def dead():
        desktop.dialog = "Software update available"
        desktop.dialog_buttons = {"Later": lambda: None}

    desktop._archive = dead
    desktop.selected = INVOICE
    outcome, _, _ = run(
        desktop, "archive the invoice", 'do "archive" to "invoice"', confirm=yes
    )
    assert outcome.status != "done"


# -- once ------------------------------------------------------------------------------------


@pytest.mark.parametrize("second", ['press "shift+cmd+d"', 'do "send"', "menu"])
def test_an_uncertain_send_is_not_repeated_by_another_route(desktop, second):
    desktop._compose()
    desktop.fields["To"] = "Anna"
    desktop.uncertain = {"Send"}
    sent = []
    desktop._send = lambda: sent.append(1)
    desktop.keys["shift+cmd+d"] = lambda: sent.append(1)
    desktop.menus["Message", "Send"] = lambda: sent.append(1)
    if second == "menu":
        second = 'do "Message > Send"'
    run(
        desktop,
        "click send, press shift command d, send it two times",
        f'do "send"\n{second}',
        confirm=yes,
    )
    assert len(sent) == 1


def test_a_screen_that_stays_unreadable_after_sending(desktop):
    real = desktop.observe

    def observe():
        if desktop.log:
            raise StaleTarget("gone")
        return real()

    desktop.observe = observe
    outcome, _, _ = run(desktop, "press cmd n", 'press "cmd+n"')
    assert desktop.log == ["key cmd+n"]
    assert outcome.status in ("unverified", "failed")


# -- evidence --------------------------------------------------------------------------------


def test_new_mail_is_not_proof_of_archiving(desktop):
    desktop.selected = INVOICE
    desktop._archive = lambda: desktop.mails.update({"Parcel Post, On its way": False})
    outcome, _, _ = run(
        desktop, "archive the invoice", 'do "archive" to "invoice"', confirm=yes
    )
    assert outcome.status == "unverified"


def test_another_mail_disappearing_is_not_proof(desktop):
    desktop.selected = INVOICE
    desktop._archive = lambda: desktop.mails.pop(OSKAR)
    outcome, _, _ = run(
        desktop, "archive the invoice", 'do "archive" to "invoice"', confirm=yes
    )
    assert outcome.status == "unverified"


def test_a_failed_send_is_not_done(desktop):
    desktop._compose()
    desktop.fields["To"] = "Anna"
    desktop._send = lambda: desktop.extra.append(extra("Add a recipient first", "text"))
    outcome, _, _ = run(desktop, "send it", 'do "send"', confirm=yes)
    assert outcome.status == "unverified"


def test_doubt_about_the_conversation_stops_the_message(desktop):
    """Nothing shows that the click on Priya went anywhere."""
    desktop.extra = [extra("Priya", "link")]
    desktop.fields = {"Message": ""}
    outcome, _, _ = run(
        desktop,
        "message Priya hello",
        'go to "Priya"\nfill "Message" with "hello"\ndo "send"',
        confirm=yes,
    )
    assert desktop.sent == [] and outcome.status == "needs_user" and "Priya" in outcome.message


# -- what the user is told -------------------------------------------------------------------


def test_every_selected_row_is_named(desktop):
    desktop.selected, desktop.also_selected = INVOICE, {MAJA, OSKAR}
    asked = []
    run(desktop, "press cmd backspace", confirm=collect(asked, False))
    assert all(name in asked[0] for name in (INVOICE, MAJA, OSKAR))
    assert desktop.deleted == []


# -- and no questions for ordinary steps -----------------------------------------------------


@pytest.mark.parametrize(
    "request_, steps",
    [
        ("open Safari", ""),
        ("turn on dark mode", ""),
        ("turn off Wi-Fi", ""),
        ("scroll down", ""),
        ("click New message", ""),
        ("open the invoice", 'do "open" to "invoice"'),
        ("star the invoice", 'do "star" to "invoice"'),
        ("find invoice", 'search "invoice"'),
        ("put Dinner in the subject", 'fill "Subject" with "Dinner"'),
    ],
)
def test_ordinary_steps_run_without_a_question(request_, steps):
    desktop = FakeDesktop()
    if "Subject" in steps:
        desktop._compose()
    asked = []
    outcome, _, _ = run(desktop, request_, steps, confirm=collect(asked, False))
    assert asked == []
    assert outcome.status in ("done", "unverified"), outcome.message
    if steps:
        assert outcome.status == "done", outcome.message


def test_concealed_trace_keeps_what_happened(desktop, tmp_path):
    run(desktop, "turn on dark mode, my password is sesame99", 'turn on "dark mode"', runs=tmp_path)
    text = next(tmp_path.glob("*")).read_text()
    assert "sesame99" not in text
    assert [json.loads(x)["status"] for x in text.splitlines() if '"outcome"' in x] == ["done"]


# -- found while reviewing the new code ------------------------------------------------------


def chat(desktop):
    """Conversations on the left, one message field, and nothing that says who it goes to."""
    desktop.app_id = "com.example.messages"
    desktop.fields = {"Message": ""}
    desktop.mails = {"Priya": False, "Tom": False}
    desktop.selected = "Tom"
    desktop.keys["cmd+return"] = desktop._send


PRIYA = 'go to "Priya"\nfill "Message" with "hello"\ndo "send"'


def test_conversation_switched_while_typing(desktop):
    chat(desktop)
    real = desktop.set_text

    def set_text(element, text):
        real(element, text)
        desktop.selected = "Tom"

    desktop.set_text = set_text
    outcome, _, _ = run(desktop, "message Priya hello", PRIYA, confirm=yes)
    assert desktop.sent == [] and outcome.status == "needs_user"


def test_question_names_the_conversation(desktop):
    chat(desktop)
    asked = []
    run(desktop, "message Priya hello", PRIYA, confirm=collect(asked))
    assert len(asked) == 1 and "Priya" in asked[0] and "hello" in asked[0]
    assert desktop.sent == [{"Message": "hello"}]


def test_saving_a_form_without_a_name_depends_on_its_fields():
    from openskydive.agent.effects import basis, effects

    save = el(9, "button", "Save")
    seen = []
    for amount in ("10", "1000"):
        obs = screen(el(1, "textfield", "Amount", editable=True, value=amount), save)
        seen.append(basis(CLICK, obs, save, effects(CLICK, obs, save)))
    assert seen[0] != seen[1]


def test_question_admits_what_cannot_be_seen():
    from openskydive.agent.safety import describe

    send = el(2, "button", "Send")
    obs = screen(el(1, "textfield", "To", editable=True, value="Anna"), send, truncated=True)
    assert "can't see" in describe(CLICK, obs, send)


def test_a_new_form_left_open_is_not_done(desktop):
    """Nothing here can be recognised as its save button."""

    def ask():
        desktop.dialog = "New folder"
        desktop.dialog_buttons = {"Cancel": lambda: None, "Proceed": lambda: None}
        desktop.fields = {"Name": ""}

    real = desktop.observe

    def observe():
        obs = real()
        if desktop.dialog:
            obs.elements.append(
                el(
                    990,
                    "textfield",
                    "Name",
                    editable=True,
                    value=desktop.fields["Name"],
                    context="New folder",
                )
            )
        return obs

    desktop.observe = observe
    desktop.extra = [extra("New folder")]
    desktop.buttons = {"New folder": ask}
    outcome, _, _ = run(
        desktop, "create a new folder with name Taxes", 'do "new folder"\nfill "Name" with "Taxes"'
    )
    assert desktop.fields["Name"] == "Taxes"
    assert outcome.status == "unverified" and "still open" in outcome.message


# -- the remaining promises of docs/agent.md -------------------------------------------------


@pytest.mark.parametrize("opens", [True, False])
def test_an_app_that_reports_no_selection(desktop, opens):
    """There the mail has to be seen open before Archive may be used on it."""
    desktop.selection = set
    real = desktop._press

    def press(name):
        real(name)
        if opens and name == INVOICE:
            desktop.window = INVOICE

    desktop._press = press
    desktop.window_key = lambda: "w"
    run(desktop, "archive the invoice", 'do "archive" to "invoice"', confirm=yes)
    assert desktop.archived == ([INVOICE] if opens else [])


def test_one_doubtful_archive_does_not_stop_an_independent_delete(desktop):
    desktop._archive = lambda: None
    outcome, _, _ = run(
        desktop,
        "archive the invoice and delete the gym mail",
        'do "archive" to "invoice"\ndo "delete" to "gym mail"',
        confirm=yes,
    )
    assert desktop.deleted == [GYM]
    assert outcome.status == "unverified" and "gym" not in outcome.message.split("confirm")[1]


def test_long_text_and_many_rows_are_counted():
    from openskydive.agent.safety import describe

    send = el(2, "button", "Send")
    body = el(1, "textarea", "Message", editable=True, value="word " * 100)
    assert "499 characters" in describe(CLICK, screen(body, send), send)
    rows = [el(i, "row", f"Mail {i}", selected=True) for i in range(3, 8)]
    delete = el(1, "button", "Delete")
    assert "and 2 more" in describe(CLICK, screen(delete, *rows), delete)


def test_an_approval_for_a_control_in_its_own_row():
    """The selection elsewhere has no say in what this button deletes."""
    row = el(1, "row", "invoice.pdf", context="Files")
    own = el(2, "button", "Delete", context="invoice.pdf")
    other = el(3, "row", "photo.jpg", selected=True, context="Files")
    from openskydive.agent.safety import describe

    assert describe(CLICK, screen(row, own, other), own) == "Click “Delete” for “invoice.pdf”"

"""The step language, the corrections after translation, the router and the checks."""

import pytest

from openskydive.agent import goal, router
from openskydive.agent.checks import Record, Status, changes, evaluate
from openskydive.agent.steps import Step, combo, parse
from openskydive.types import Action, Element, Kind, Observation, Rect


def el(id, role, name, **more):
    return Element(id, role, name, Rect(0, 30 * id, 100, 28), **more)


def screen(*elements, app="Notes", app_id="com.apple.Notes", **more):
    return Observation(app, app_id, "", list(elements), "w", **more)


def test_parse_round_trip():
    text = (
        'fill "To" with "say \\"hi\\"\\nthere"\nturn off "Wi-Fi"\nchoose "A4" for "paper"\n'
        'do "archive" to "invoice"\nnever "send"\nscroll up'
    )
    steps = parse(text)
    assert steps[0].text == 'say "hi"\nthere'
    assert [s.kind for s in steps] == ["fill", "toggle", "choose", "do", "never", "scroll"]
    with pytest.raises(ValueError):
        parse("rm -rf /")


@pytest.mark.parametrize(
    "spoken, expected",
    [
        ("cmd s", "cmd+s"),
        ("Command Shift N", "shift+cmd+n"),
        ("cmd+-", "cmd+-"),
        ("enter", "return"),
        ("control option left arrow", "ctrl+alt+left"),
    ],
)
def test_combo(spoken, expected):
    assert combo(spoken) == expected


@pytest.mark.parametrize("spoken", ["Save", "s", "the button", ""])
def test_not_a_combo(spoken):
    with pytest.raises(ValueError):
        combo(spoken)


def finish(request, *lines):
    return [str(s) for s in goal.finish(request, parse("\n".join(lines)))]


def test_text_is_what_the_user_said():
    [step] = goal.finish(
        "write that I'll be there at Seven", [Step("fill", "Message", "i'll be there at seven")]
    )
    assert step.text == "I'll be there at Seven" and step.quoted
    [step] = goal.finish(
        "write in the message something nice", [Step("fill", "Message", "You rock")]
    )
    assert not step.quoted


def test_missing_prohibition_is_added():
    assert finish("save it but don't send it", 'do "save"') == ['do "save"', 'never "send"']
    assert finish("save it without closing", 'do "save"') == ['do "save"', 'never "closing"']


def test_prohibition_inside_dictation_is_text():
    said = "don't send the parcel yet"
    assert finish(f"write {said} in the message", f'fill "message" with "{said}"') == [
        f'fill "message" with "{said}"'
    ]


def test_invented_steps_are_dropped():
    assert finish(
        "write to Anna saying hi",
        'open "Mail"',
        'fill "To" with "Anna"',
        'fill "Subject" with "Greetings"',
        'do "send"',
    ) == ['fill "To" with "Anna"']
    assert finish("archive this", 'do "archive"', 'do "delete"') == ['do "archive"']


def test_pronouns_and_references_need_the_user():
    assert goal.unclear(Step("fill", "To", "him")) == "him"
    with pytest.raises(ValueError):
        finish(
            "use the subject of the mail as title", 'fill "title" with "the subject of the mail"'
        )


SAVE, ROW = el(1, "button", "Save"), el(2, "row", "Save the date")
MENUS = [("File", "New Window"), ("File", "Save…"), ("Edit", "Copy")]


@pytest.mark.parametrize(
    "request_, expected",
    [
        ("open Safari", 'open "Safari"'),
        ("Please open Safari.", 'open "Safari"'),
        ("go to example.com", 'open "https://example.com"'),
        ("scroll down", "scroll down"),
        ("click Save", 'do "Save"'),
        ("press cmd s", 'press "cmd+s"'),
        ("select File > New Window", "menu File > New Window"),
        ("new window", "menu File > New Window"),
        ("turn off Wi-Fi", 'turn off "Wi-Fi"'),
    ],
)
def test_router_takes(request_, expected):
    assert [str(s) for s in router.route(request_, screen(SAVE, ROW), MENUS)] == [expected]


@pytest.mark.parametrize(
    "request_",
    [
        "open Safari and go to example.com",
        "open the invoice from Tom",
        "open Frobnicator",
        "click Save but don't close",
        "save",
        "click Cancel",
        "archive the lunch email",
        "go to the trash",
        "press Save and quit",
        "select File > Nothing",
    ],
)
def test_router_leaves(request_):
    assert router.route(request_, screen(SAVE, ROW), MENUS) is None


def test_two_buttons_with_one_name_are_ambiguous():
    assert router.route("click Save", screen(SAVE, el(3, "button", "Save")), []) is None


def test_typing_into_the_focused_field():
    field = el(1, "textfield", "Name", editable=True, focused=True, value="")
    assert router.route("type see you and bye", screen(field), []) == [
        Step("fill", text="see you and bye")
    ]
    secret = el(1, "textfield", "Password", editable=True, focused=True, secure=True)
    assert router.route("type hunter2", screen(secret), []) is None


def test_missing_elements_prove_nothing():
    step = Step("toggle", "Dark mode")
    assert evaluate(step, screen(truncated=True)) == Status.UNSATISFIED
    clicked = Record(
        step,
        Action(Kind.CLICK, id=1),
        el(1, "checkbox", "Dark mode", checked=False),
        changes=("window is 'x'",),
    )
    assert evaluate(step, screen(truncated=True), [clicked]) == Status.UNKNOWN
    before, after = screen(SAVE, truncated=True), screen(truncated=True)
    assert changes(before, after) == ()


def test_open_check():
    chrome = {"app": "Google Chrome", "app_id": "com.google.Chrome"}
    assert evaluate(Step("open", "Chrome"), screen(**chrome)) == Status.SATISFIED
    page = screen(**chrome, url="https://www.example.com/start")
    assert evaluate(Step("open", "example.com"), page) == Status.SATISFIED
    assert evaluate(Step("open", "ample.com"), page) == Status.UNSATISFIED
    assert evaluate(Step("open", "example.com.evil.net"), page) == Status.UNSATISFIED


def test_folder_with_the_commands_name_is_not_the_command():
    step = Step("do", "invoice", "archive")
    folder = el(1, "button", "Archive", context="Folders")
    record = Record(
        step,
        Action(Kind.CLICK, id=1),
        folder,
        items=("Tom, Invoice",),
        changes=("'Archive' is selected",),
        ambiguous=True,
    )
    assert evaluate(step, screen(), [record]) == Status.UNSATISFIED


def test_text_in_the_wrong_field_is_not_proof():
    step = Step("fill", "Subject", "Dinner")
    notes = el(1, "textfield", "Location", editable=True, value="Dinner")
    other = el(2, "textfield", "Title", editable=True, value="")
    record = Record(step, Action(Kind.TYPE, id=1, text="Dinner"), notes, changes=("x",))
    assert evaluate(step, screen(notes, other), [record]) == Status.UNKNOWN

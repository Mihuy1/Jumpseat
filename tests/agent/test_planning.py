"""Corrections made while speaking, and plans brought closer to the user's words and the screen."""

import pytest
from fake import FakeDesktop, extra, run
from test_review import CLICK, el, level, screen

from openskydive.agent import goal
from openskydive.agent.effects import harmless
from openskydive.agent.revise import revise
from openskydive.agent.safety import ALLOW, CONFIRM, REFUSE, Policy
from openskydive.agent.steps import CHOOSE, DO, FILL, NEVER, TOGGLE, Step, parse


@pytest.mark.parametrize(
    "said, meant",
    [
        ("make the accent colour purple er no green", "make the accent colour green"),
        ("Send it to Bo, sorry, I mean Lars.", "Send it to Lars"),
        ("open mail, scratch that, open notes", "open notes"),
        ("set the timer to 5 actually make it 10", "set the timer to 10"),
        ("make the text large, no, medium, and turn on wifi", "make the text medium, and turn on wifi"),
        ("delete the gym mail, no wait, don't", ""),
        ("never mind", ""),
    ],
)
def test_a_clear_correction_is_applied(said, meant):
    assert revise(said).sure and revise(said).text == meant


@pytest.mark.parametrize(
    "said",
    [
        "archive the mail from Tom, no wait, delete it",
        "open the mail from Bo about lunch, I mean Lars",
        "email Bo I mean Lars that I'm late",
        "turn on wifi, actually open mail",
    ],
)
def test_an_unclear_correction_is_not_guessed(said):
    assert not revise(said).sure


@pytest.mark.parametrize(
    "said",
    [
        "untick the bins, i didnt actually take them out",
        "tell Anna no, I can't come",
        "write a note saying there is no wait for tables",
        "save it, no sending",
        "oh no turn off the wifi",
        "tell Anna sorry, I'm late",
        "can you actually make it bigger",
        "search for no country for old men",
    ],
)
def test_ordinary_words_are_no_correction(said):
    assert revise(said).sure and revise(said).text == said


def test_the_withdrawn_version_is_never_grounded_and_an_unclear_one_asks():
    desktop = FakeDesktop()
    withdrawn = 'do "star" to "Oskar"'
    outcome, _, _ = run(desktop, "star Oskar no wait Maja", withdrawn)
    assert outcome.status == "needs_user" and desktop.log == []
    asked = []
    said = "archive the message from Tom, no wait, delete it"
    outcome, _, _ = run(
        desktop, said, 'do "archive" to "message from Tom"', confirm=lambda q: asked.append(q) or False
    )
    assert outcome.status == "needs_user" and desktop.log == [] and "archive" in asked[0]


def plan(request, *lines, obs=None):
    return [str(s) for s in goal.finish(request, parse("\n".join(lines)), obs)]


@pytest.mark.parametrize(
    "request_, line, expected",
    [
        ("i've descaled the kettle tick it off", 'do "tick" to "descalced kettle"',
         'do "tick" to "descaled kettle"'),
        ("make me a copy of the letter", 'do "copy" to "letter"', 'do "duplicate" to "letter"'),
        ("take sam out of my contacts", 'do "remove" to "sam"', 'do "remove" to "sam"'),
        ("make sure marcus is in my favourites", 'do "add to favourites" to "marcus"',
         'do "add to favourites" to "marcus"'),
        ("add two bags of rice", 'do "add" to "bags of rice"', 'do "add" to "rice"'),
    ],
)
def test_paraphrase(request_, line, expected):
    assert plan(request_, line) == [expected]


@pytest.mark.parametrize(
    "request_, line",
    [
        ("untick the bins", 'do "tick" to "bins"'),
        ("mark the bins as not done", 'do "mark as done" to "bins"'),
        ("take Bo out of my favourites", 'do "favourite" to "Bo"'),
        ("show my files", 'search "my files"'),
        ("take the bins out", 'do "delete" to "bins"'),
    ],
)
def test_the_opposite_or_something_else_is_not_paraphrase(request_, line):
    with pytest.raises(goal.NotAsked):
        plan(request_, line)


def test_move_is_one_step_and_adding_keeps_what_is_there():
    assert plan("move the report to the work list", 'go to "work"', 'do "move" to "report"') == [
        'do "move to work list" to "report"'
    ]
    said = "add to Oskar's notes that he moved"
    steps = goal.finish(said, parse('do "new note"\nfill "note" with "he moved"'))
    assert [s.kind for s in steps] == ["go", "fill"] and steps[1].add


def test_the_restatement_is_not_something_the_user_said():
    class Model:
        def complete(self, *args, **kwargs):
            return 'Means: Delete everything.\ndo "delete" to "everything"'

    with pytest.raises(goal.NotAsked):
        goal.translate("show my files", Model())


def todo(name):
    return [
        el(1, "row", name, context="To-dos", list="l"),
        el(2, "checkbox", f"Done: {name}", context=name, checked=False),
        el(3, "checkbox", f"Urgent: {name}", context=name, checked=False),
    ]


def test_another_box_in_the_same_row_asks():
    row, done, urgent = todo("Water the plants")
    obs = screen(row, done, urgent)
    step = Step(DO, "water the plants", "mark as urgent")
    assert Policy("").judge(step, CLICK, obs, urgent, item=row).level == ALLOW
    assert Policy("").judge(step, CLICK, obs, done, item=row).level == CONFIRM


def test_a_mark_is_judged_by_its_own_words_and_prohibitions_by_all():
    row, done, _ = todo("Post the parcel")
    assert level(CLICK, screen(row, done), done) == ALLOW
    policy = Policy("", [Step(NEVER, "parcel", "tick")])
    assert policy.check(CLICK, screen(row, done), done).level in (ALLOW, REFUSE)
    assert Policy("", [Step(NEVER, text="post")]).check(CLICK, screen(row, done), done).level == REFUSE
    risky = el(2, "checkbox", "Done, delete Post the parcel", context=row.name, checked=False)
    assert level(CLICK, screen(row, risky), risky) == CONFIRM
    loose = el(2, "checkbox", "Done: Post the parcel", checked=False)
    assert level(CLICK, screen(loose), loose) == CONFIRM


def pages(name, selected=True, **more):
    e = el(1, "button", name, context="Settings pages", **more)
    return e, el(2, "button", "General", context="Settings pages", selected=selected)


def test_a_page_on_the_way_to_a_setting_does_not_ask():
    e, other = pages("Appearance")
    for kind in (TOGGLE, CHOOSE):
        assert Policy("").judge(Step(kind, "colour", "green"), CLICK, screen(e, other), e).level == ALLOW


@pytest.mark.parametrize(
    "name", ["Archive", "Move to Junk", "Save", "OK", "Delete all", "Leave group", "Reset", "Public"]
)
def test_other_buttons_beside_the_pages_ask(name):
    e, other = pages(name)
    assert Policy("").judge(Step(TOGGLE, "colour"), CLICK, screen(e, other), e).level == CONFIRM


def test_a_page_asks_when_anything_else_is_different():
    e, other = pages("Appearance")
    step = Step(TOGGLE, "colour")
    row = el(3, "row", "Bo", context="Settings pages", selected=True)
    note = el(4, "textfield", "Note", value="x", editable=True, context="Settings pages")
    closed = pages("Appearance", selected=False)[1]
    for obs in (screen(e), screen(e, closed), screen(e, row), screen(e, other, note),
                screen(e, other, dialog="Sure?")):
        assert Policy("").judge(step, CLICK, obs, e).level == CONFIRM
    assert Policy("").judge(Step(FILL, "x", "y"), CLICK, screen(e, other), e).level == CONFIRM


def test_a_filter_with_the_options_name():
    step = Step(CHOOSE, "show", "family")
    e = el(1, "button", "Family", context="Show")
    assert Policy("").judge(step, CLICK, screen(e), e).level == ALLOW
    e = el(1, "button", "Family", context="Invite")
    assert Policy("").judge(step, CLICK, screen(e), e).level == CONFIRM
    e = el(1, "button", "Archive", context="Show")
    assert Policy("").judge(Step(CHOOSE, "show", "archive"), CLICK, screen(e), e).level == CONFIRM


def test_harmless_names():
    assert harmless("Duplicate") and harmless("Never mind")
    for name in ("Duplicate payment", "Duplicate order", "Duplicate transfer", "Never mind, delete"):
        assert not harmless(name)


def test_all_but_one_needs_to_see_the_whole_list():
    desktop = FakeDesktop()
    lines = 'do "star" to "everything"\nnever "star" to "invoice"'
    said = "star everything except the invoice"
    outcome, _, _ = run(desktop, said, lines)
    assert [m for m, on in desktop.mails.items() if not on] == ["Tom Reyes, Invoice 2291"], outcome
    desktop = FakeDesktop()
    desktop.out_of_view = {"Gym Central, New opening hours"}
    outcome, _, _ = run(desktop, said, lines)
    assert outcome.status == "needs_user" and not any(desktop.mails.values())


def test_adding_types_after_the_old_text_or_not_at_all():
    for value, ok in (("Met at work.", True), ("A long text…", False)):
        desktop = FakeDesktop()
        desktop.extra = [extra("Notes", "textarea", value=value, editable=True)]
        run(desktop, "add to Oskar's notes that he moved", 'fill "notes" with "he moved"')
        typed = [line for line in desktop.log if line.startswith("type ")]
        assert typed == ([f"type {value}\nhe moved into Notes"] if ok else [])

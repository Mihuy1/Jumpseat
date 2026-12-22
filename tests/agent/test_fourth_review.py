"""The fourth review: rows with long names, buttons in sidebars, commands that run something, and
which list has the keyboard. Numbers are those of the review."""

import pytest
from test_review import CLICK, el, level, screen

from openskydive.agent.checks import Record
from openskydive.agent.effects import harmless
from openskydive.agent.items import chosen
from openskydive.agent.match import applied_to, keyboard_list, own_row
from openskydive.agent.safety import ALLOW, CONFIRM, Policy
from openskydive.agent.steps import Step
from openskydive.types import Action, Element, Kind, ListInfo, Rect

LONG = "Oskar Berg, Re: the very long subject line of a mail about lunch on Thursday"


def row(id, name, y, list="mails", **more):
    return Element(id, "row", name, Rect(0, y, 400, 40), list=list, **more)


def test_1_a_control_in_a_row_with_a_long_name_belongs_to_that_row():
    oskar, tom = row(1, LONG, 0), row(2, "Tom Reyes, Invoice 2291", 40, selected=True)
    cut = LONG[:59].rstrip() + "…"
    delete = Element(3, "button", "Delete", Rect(350, 5, 40, 20), context=cut)
    obs = screen(oskar, tom, delete, lists={"mails": ListInfo(1, 0)})
    assert own_row(delete, obs) is oskar
    assert applied_to(delete, obs) == [oskar]
    away = Element(4, "button", "Delete", Rect(900, 5, 40, 20), context=cut)
    assert own_row(away, screen(oskar, tom, away)) is oskar
    twin = row(5, LONG + " and Friday", 80)
    assert own_row(away, screen(oskar, twin, away)) is None  # could be either


@pytest.mark.parametrize("context", ["Sidebar", "navigation"])
@pytest.mark.parametrize("name", ["Move to Junk", "Archive", "Archive all", "Share", "Save"])
def test_2_a_button_in_a_sidebar_is_not_a_place(context, name):
    e = el(1, "button", name, context=context)
    assert level(CLICK, screen(e), e) == CONFIRM
    verdict = Policy("").judge(Step("go", name), CLICK, screen(e), e)
    assert verdict.level == CONFIRM


def test_2_going_to_a_named_page_in_a_sidebar_does_not_ask():
    e = el(1, "button", "Appearance", context="Sidebar")
    assert Policy("").judge(Step("go", "appearance"), CLICK, screen(e), e).level == ALLOW
    for role in ("row", "link", "tab"):
        e = el(1, role, "Archive", context="Sidebar")
        assert level(CLICK, screen(e), e) == ALLOW
    e = el(1, "link", "Archive all", context="Sidebar")
    assert level(CLICK, screen(e), e) == CONFIRM


def test_3_opening_something_that_may_run_asks():
    assert not any(map(harmless, ["Open in Terminal", "Open Attachment", "Open Anyway", "Open with"]))
    assert harmless("Open") and harmless("Open in new tab")
    menu = Action(Kind.MENU, path=("File", "Open With", "Terminal.app"))
    assert level(menu, screen()) == CONFIRM
    open_ = Action(Kind.KEY, text="cmd+o")
    assert level(open_, screen()) == ALLOW
    assert level(open_, screen(row(1, "setup.pkg", 0, selected=True))) == CONFIRM


def test_3_reply_next_to_a_written_answer_sends_it():
    reply = el(1, "button", "Reply", context="Actions")
    box = el(2, "textarea", "Comment", editable=True, value="I agree", context="Comment box")
    assert level(CLICK, screen(reply, box), reply) == CONFIRM
    box = el(2, "textarea", "Comment", editable=True, value="", context="Comment box")
    assert level(CLICK, screen(reply, box), reply) == ALLOW


def test_3_space_with_an_unknown_focus():
    space = Action(Kind.KEY, text="space")
    assert level(space, screen()) == ALLOW
    for unsure in ({"dialog": "Erase the disk?"}, {"truncated": True}, {"shortened": True}):
        assert level(space, screen(**unsure)) == CONFIRM


def test_4_the_innermost_list_with_rows_has_the_keyboard():
    a, b = row(1, "a.txt", 0, "column 2", selected=True), row(2, "Documents", 40, "column 1")
    lists = {"browser": ListInfo(focused=True), "column 1": ListInfo(1, 0),
             "column 2": ListInfo(1, 0, focused=True)}
    obs = screen(a, b, lists=lists)
    assert keyboard_list(obs) == "column 2" and applied_to(None, obs) == [a]
    lists = {"outer": ListInfo(1, 0, focused=True), "section": ListInfo(focused=True)}
    assert keyboard_list(screen(row(1, "a", 0, "outer"), lists=lists)) == "outer"


def test_5_the_keyboard_in_another_list_whose_selection_is_out_of_view():
    tom = row(1, "Tom Reyes, Invoice 2291", 0, selected=True)
    lists = {"folders": ListInfo(1, 1, focused=True), "mails": ListInfo(1, 0)}
    obs = screen(tom, lists=lists)
    assert not chosen(tom, obs, [])
    lists = {"folders": ListInfo(1, 1), "mails": ListInfo(1, 0, focused=True)}
    assert chosen(tom, screen(tom, lists=lists), [])


def test_6_ticked_boxes_count_when_the_app_reports_nothing_selected():
    oskar, maja = row(1, "Oskar Berg, Lunch", 0, focused=True), row(2, "Maja Lind, Trip", 40)
    box = Element(3, "checkbox", "Select", Rect(2, 45, 16, 16), checked=True, context="Maja Lind, Trip")
    click = Record(Step("do", "oskar", "archive"), Action(Kind.CLICK, id=1), oskar)
    click.evidence = ("it has the cursor",)
    obs = screen(oskar, maja, box, lists={"mails": ListInfo(0, 0)})
    assert not chosen(oskar, obs, [click])


def test_7_tabs_and_picked_options_do_not_ask():
    note = el(1, "textarea", "", editable=True, value="milk")
    tab = el(2, "tab", "Shared")
    assert level(CLICK, screen(tab, note), tab) == ALLOW
    name = el(1, "textfield", "Name", editable=True, value="Kim", context="Sign up")
    session = el(2, "combobox", "Session", context="Sign up")
    morning = el(3, "menuitem", "Morning", context="Sign up")
    obs = screen(name, session, morning)
    step = Step("choose", "session", "morning")
    assert Policy("").judge(step, CLICK, obs, morning, opened=session).level == ALLOW

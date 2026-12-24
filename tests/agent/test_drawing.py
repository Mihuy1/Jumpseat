"""Marks on the screen: where they go is worked out by code, and what was drawn is told by code."""
import json

import pytest
from fake import FakeDesktop, FakeModel, call, el, run, screen

from openskydive.agent.prompt import SYSTEM, SYSTEM_CLOUD, SYSTEM_DRAWS, messages, parse, schema
from openskydive.never import Never
from openskydive.types import Area, Item, Rect, Written

CHEAP, PRICE, OTHER = el(1, "link", "USB hub"), el(2, "text", "39 €"), el(3, "link", "Keyboard")
BUY, BUY2 = el(4, "button", "Buy"), el(5, "button", "Buy")
THINGS = [CHEAP, PRICE, OTHER, BUY, BUY2]
for e in THINGS:
    e.handle = object()
SHOP = screen(*THINGS, areas=(Area("main content", (Item("USB hub", ("39 €",), 1, (), Rect(0, 25, 300, 60)), 3)),
                              Area("toolbar", (4, 5))))


def mark(id=0, words="", area="", shape="circle", to=0, label=""):
    return {"shape": shape, "on": {"id": id, "words": words, "area": area}, "to": {"id": to, "words": ""}, "label": label}


def shows(*marks, say=""):
    """An answer to somebody who asked to be shown something."""
    return call("answer", asked_to_know=bool(say), content=say, asked_to_show=True, marks=list(marks))


def draws(desktop, *marks, say="", **options):
    answer = shows(*marks, say=say)
    return run(desktop, answer, draws=True, **options).outcome


def places(outcome):
    return [m.on for m in outcome.drawing.marks]


@pytest.mark.parametrize("asked, place", [
    (mark(3), OTHER.rect),
    (mark(1), Rect(10, 30, 100, 50)),  # the whole item, without the empty rest of its column
    (mark(3, area="main content"), OTHER.rect),
    (mark(1, "39 €"), PRICE.rect),
    (mark(area="toolbar"), Rect(10, 120, 100, 50)),
    (mark(area="## Toolbar"), Rect(10, 120, 100, 50)),
])
def test_what_the_model_names_becomes_a_place(asked, place):
    o = draws(FakeDesktop(SHOP), asked)
    assert places(o) == [place] and o.drawing.held
    assert (o.status, o.message, o.answer) == ("done", "Marked 1 thing on the screen.", "")


def test_an_arrow_needs_both_ends():
    o = draws(FakeDesktop(SHOP), mark(3, shape="arrow", to=4), mark(3, shape="arrow", to=99))
    assert [(m.on, m.to) for m in o.drawing.marks] == [(OTHER.rect, BUY.rect)]
    assert o.status == "unverified" and "1 more" in o.message


def test_the_exact_place_of_the_words_is_used():
    desktop = FakeDesktop(SHOP)
    desktop.written = lambda e, words="", last=False: Written((Rect(12, 60, 20, 15),), True) if words == "9 €" else None
    assert places(draws(desktop, mark(1, "9 €"))) == [Rect(12, 60, 20, 15)]


@pytest.mark.parametrize("bad", [mark(99), mark(area="cellar"), mark(3, shape="skull"), {}, "x", {"shape": "box", "on": 3}])
def test_a_mark_without_a_place_is_not_drawn_and_not_claimed(bad):
    o = draws(FakeDesktop(SHOP), bad)
    assert o.drawing is None and o.status == "unverified" and "drew nothing" in o.message


def test_the_marks_follow_what_moved_while_the_model_was_thinking():
    moved = [el(i + 10, e.role, e.name) for i, e in enumerate(THINGS)]
    desktop = FakeDesktop(SHOP)

    def answer():
        desktop.now = screen(*moved)
        return shows(mark(3), mark(5))

    o = run(desktop, answer, draws=True).outcome
    assert places(o) == [moved[2].rect, moved[4].rect]  # the second of two that are called the same
    assert o.drawing.seen is desktop.now.elements


@pytest.mark.parametrize("after", [screen(*THINGS, window_key="other"), screen(app="Terminal", app_id="com.apple.Terminal")])
def test_nothing_is_drawn_on_another_window(after):
    desktop = FakeDesktop(SHOP)

    def answer():
        desktop.now = after
        return shows(mark(3))

    o = run(desktop, answer, draws=True).outcome
    assert o.drawing is None and "screen changed" in o.message


def test_blocked_windows_are_not_drawn_on():
    never = Never(apps=("Safari",))
    assert draws(FakeDesktop(SHOP), mark(3), never=never).drawing is None


def test_only_when_somebody_shows_it():
    answer = call("answer", asked_to_know=True, content="Here.", marks=[mark(3)])
    r = run(FakeDesktop(SHOP), answer)
    assert r.outcome.drawing is None and r.outcome.only_answered
    assert "marks" not in json.dumps(r.model.schemas)
    assert run(FakeDesktop(SHOP), answer, draws=True, dry_run=True).outcome.drawing is None


def test_the_prompt_tells_of_marks_only_when_they_can_be_drawn():
    assert "marks" not in SYSTEM and "marks" in SYSTEM_DRAWS
    assert messages("x", [], "")[0]["content"] == SYSTEM
    assert "marks" in json.dumps(schema(draws=True)) and "marks" not in json.dumps(schema(blocked=True, draws=True))
    said = {"tool_name": "answer", "asked_to_know": True, "content": "a", "marks": "none"}
    assert parse(json.dumps({"tool_call": said})).marks == ()


def test_labels_are_one_short_line():
    o = draws(FakeDesktop(SHOP), mark(3, label="a\n\x00b " + "c" * 99))
    assert o.drawing.marks[0].label.startswith("a b c") and len(o.drawing.marks[0].label) == 60


def test_all_that_is_marked_is_watched():
    held = draws(FakeDesktop(SHOP), mark(1), mark(3, shape="arrow", to=4), mark(area="toolbar")).drawing.held
    assert [[e.name for e, _ in group] for group in held] == [["USB hub", "39 €"], ["Keyboard"], ["Buy"], ["Buy", "Buy"]]


# Two columns: cards on the left, the chosen one's details on the right.
def at(e, x, y, w, h):
    e.rect = Rect(x, y, w, h)
    return e


CARD = at(el(1, "link", "Baker"), 0, 100, 300, 40)
CARD_PLACE = at(el(2, "text", "Turku, Finland"), 0, 140, 300, 20)
TITLE = at(el(3, "link", "Senior Baker"), 400, 100, 500, 30)
DETAIL = at(el(4, "text", "Turku, Finland · 2 days ago"), 400, 135, 500, 20)
MENU = at(el(5, "button", "Turku"), 0, 0, 80, 20)
COLUMNS = (CARD, CARD_PLACE, TITLE, DETAIL, MENU)
for e in COLUMNS:
    e.handle = object()
JOBS = screen(*COLUMNS, areas=(Area("main content", (1, 2, 3, 4)), Area("top bar", (5,)), Area("tool bar", ())))


@pytest.mark.parametrize("asked, place", [
    (mark(words="2 days ago", area="main content"), DETAIL.rect),  # the words, not the whole area
    (mark(words="2 days ago", area="main"), DETAIL.rect),
    (mark(words="2 days ago", area="top bar"), DETAIL.rect),  # a wrong area, but there is no doubt
    (mark(words="Turku", area="top bar"), MENU.rect),
    (mark(words="Senior Ba…"), TITLE.rect),
    (mark(words="Senior Ba..."), TITLE.rect),
    (mark(area="main"), Rect(0, 100, 900, 60)),
])
def test_words_win_over_the_area(asked, place):
    assert places(draws(FakeDesktop(JOBS), asked)) == [place]


@pytest.mark.parametrize("asked", [
    mark(words="Python skills", area="main content"),  # not on the screen
    mark(words="Turku"),  # on it three times
    mark(words="Turku", area="main content"),
    mark(area="bar"),  # two areas could be meant
])
def test_nothing_rather_than_a_guess(asked):
    assert draws(FakeDesktop(JOBS), asked).drawing is None


@pytest.mark.parametrize("anchor", [mark(3), mark(words="Senior Baker")])
def test_another_mark_tells_which_words_are_meant(anchor):
    o = draws(FakeDesktop(JOBS), mark(words="Turku, Finland"), anchor)
    assert places(o) == [DETAIL.rect, TITLE.rect]


def test_a_mark_that_is_no_closer_to_one_tells_nothing():
    o = draws(FakeDesktop(JOBS), mark(words="Turku, Finland"), mark(area="main content"))
    assert places(o) == [Rect(0, 100, 900, 60)]
    between = at(el(6, "link", "Between"), 350, 120, 100, 20)
    between.handle = object()
    o = draws(FakeDesktop(screen(*COLUMNS, between)), mark(words="Turku, Finland"), mark(6))
    assert places(o) == [between.rect]


def test_only_a_cloud_model_is_told_that_the_list_is_what_is_in_view():
    assert "not on screen" not in SYSTEM and "not on screen" in SYSTEM_CLOUD and "not on screen" in SYSTEM_DRAWS
    assert messages("x", [], "", cloud=True)[0]["content"] == SYSTEM_CLOUD
    answer = call("answer", asked_to_know=True, content="Yes.")
    for host, system in (("", SYSTEM), ("example.com", SYSTEM_CLOUD)):
        model = FakeModel(answer)
        model.host = host
        run(FakeDesktop(SHOP), answer, model=model)
        assert model.messages[0]["content"] == system


@pytest.mark.parametrize("id, words", [(1, "USB hub [39 €]"), (1, "usb hub, 39 €"), (3, "Key-board!"), (3, "Key…board")])
def test_the_listed_words_of_a_thing_still_mark_it(id, words):
    assert len(places(draws(FakeDesktop(SHOP), mark(id, words)))) == 1


@pytest.mark.parametrize("id, words", [(4, "Fluent Finnish"), (1, "USB hub 45 €"), (3, "board Key…x")])
def test_an_id_with_words_that_are_not_there_marks_nothing(id, words):
    assert draws(FakeDesktop(SHOP), mark(id, words)).drawing is None


def test_a_mark_with_wrong_words_tells_nothing_about_the_others():
    o = draws(FakeDesktop(JOBS), mark(words="Turku, Finland"), mark(3, "Fluent Finnish"))
    assert o.drawing is None


def test_of_a_row_and_the_link_in_it_the_link_counts():
    row, link = at(el(1, "row", "Harbour Loaf, Baker"), 0, 100, 600, 30), at(el(2, "link", "Baker"), 200, 105, 80, 20)
    row.handle, link.handle = object(), object()
    assert places(draws(FakeDesktop(screen(row, link)), mark(words="Baker"))) == [link.rect]


def test_the_same_words_twice_mark_two_places_and_never_one_place_twice():
    logo = at(el(1, "link", "Harbour"), 100, 100, 200, 60)
    policy, note = at(el(2, "link", "Bread policy"), 100, 200, 100, 20), at(el(3, "text", "As a Harbour customer"), 100, 230, 300, 20)
    for e in (logo, policy, note):
        e.handle = object()
    mail = screen(logo, policy, note, areas=(Area("main content", (
        Item("Bread policy", ("As a Harbour customer",), 2, (1,), Rect(90, 90, 400, 200)),)),))
    o = draws(FakeDesktop(mail), mark(1, "Harbour"), mark(2, "Harbour"))
    assert places(o) == [logo.rect, note.rect]
    o = draws(FakeDesktop(mail), mark(1, "Harbour"), mark(1, "Harbour"))
    assert places(o) == [logo.rect] and o.message == "Marked 1 thing on the screen."

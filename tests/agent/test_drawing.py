"""Marks on the screen: where they go is worked out by code, and what was drawn is told by code."""
import json

import pytest
from fake import FakeDesktop, call, el, plain, run, screen

from jumpseat.never import Never
from jumpseat.types import Area, Item, Rect, Written

CHEAP, PRICE, OTHER = el(1, "link", "USB hub"), el(2, "text", "39 €"), el(3, "link", "Keyboard")
BUY, BUY2 = el(4, "button", "Buy"), el(5, "button", "Buy")
THINGS = [CHEAP, PRICE, OTHER, BUY, BUY2]
for e in THINGS:
    e.handle = object()
GROUPED_SHOP = screen(*THINGS, grouped=True, areas=(
    Area("main content", (Item("USB hub", ("39 €",), 1, (), Rect(0, 25, 300, 60)), 3)),
    Area("toolbar", (4, 5))))
SHOP = plain(GROUPED_SHOP)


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
    (mark(1), CHEAP.rect),
    (mark(1, "39 €"), PRICE.rect),
    (mark(area="## Toolbar"), Rect(10, 120, 100, 50)),
])
def test_what_the_model_names_becomes_a_place(asked, place):
    o = draws(FakeDesktop(SHOP), asked)
    assert places(o) == [place] and o.drawing.held
    assert (o.status, o.message, o.answer) == ("done", "Marked 1 thing on the screen.", "")


def test_grouped_item_covers_its_title_and_details():
    for asked in (mark(1), mark(1, "USB hub [39 €]")):
        assert places(draws(FakeDesktop(GROUPED_SHOP), asked, screen_list="grouped")) == [Rect(10, 30, 100, 50)]


def test_the_exact_place_of_the_words_is_used():
    desktop = FakeDesktop(SHOP)
    desktop.written = lambda e, words="", last=False: Written((Rect(12, 60, 20, 15),), True) if words == "9 €" else None
    assert places(draws(desktop, mark(1, "9 €"))) == [Rect(12, 60, 20, 15)]


@pytest.mark.parametrize("bad", [mark(99), mark(3, shape="skull"), {}, {"shape": "box", "on": 3}])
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
    (mark(words="2 days ago", area="top bar"), DETAIL.rect),  # a wrong area, but there is no doubt
    (mark(words="Senior Ba…"), TITLE.rect),
    (mark(words="Turku"), MENU.rect),  # one exact name among longer captions
    (mark(area="main"), Rect(0, 100, 900, 60)),
])
def test_words_win_over_the_area(asked, place):
    assert places(draws(FakeDesktop(JOBS), asked)) == [place]


@pytest.mark.parametrize("asked", [
    mark(words="Python skills", area="main content"),  # not on the screen
    mark(words="Finland"),  # in both columns
    mark(area="bar"),  # two areas could be meant
])
def test_nothing_rather_than_a_guess(asked):
    assert draws(FakeDesktop(JOBS), asked).drawing is None


@pytest.mark.parametrize("anchor", [mark(3), mark(words="Senior Baker")])
def test_another_mark_tells_which_words_are_meant(anchor):
    o = draws(FakeDesktop(JOBS), mark(words="Turku, Finland"), anchor)
    assert places(o) == [DETAIL.rect, TITLE.rect]


@pytest.mark.parametrize("id, words", [(1, '"USB hub"'), (3, "Key…board")])
def test_the_listed_words_of_a_thing_still_mark_it(id, words):
    assert places(draws(FakeDesktop(SHOP), mark(id, words))) == [SHOP.by_id(id).rect]


@pytest.mark.parametrize("id, words", [(4, "Fluent Finnish"), (1, "USB hub 45 €")])
def test_an_id_with_words_that_are_not_there_marks_nothing(id, words):
    assert draws(FakeDesktop(SHOP), mark(id, words)).drawing is None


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


def test_find_does_not_double_measure_anchored_marks():
    from jumpseat.agent import drawing

    desktop = FakeDesktop(SHOP)
    measured = []
    real_written = desktop.written

    def count_written(element, words="", last=False):
        measured.append((element.id, words))
        return real_written(element, words, last)

    desktop.written = count_written
    found, lost = drawing.find(
        (mark(1, "USB hub"), mark(3, "Keyboard"), mark(1, "39 €")),
        frozenset(e.id for e in SHOP.elements),
        SHOP, SHOP, desktop,
    )
    assert lost == 0 and len(found) == 3
    # Each anchored mark is measured once, not once in anchor() and again in the main loop.
    assert len(measured) == 3


def test_draw_reuses_held_baseline_and_populates_owners_for_marks_and_arrows():
    from jumpseat.agent import drawing

    desktop = FakeDesktop(SHOP)
    looks = []
    real_look_at = desktop.look_at

    def count_look(element):
        looks.append(element.id)
        return real_look_at(element)

    desktop.look_at = count_look
    found, lost = drawing.find(
        (mark(1), mark(3, shape="arrow", to=2)),
        frozenset(e.id for e in SHOP.elements),
        SHOP, SHOP, desktop,
    )
    assert lost == 0 and len(found) == 2
    before_draw = len(looks)
    made = drawing.draw(found, SHOP, desktop)
    assert made is not None
    assert len(looks) == before_draw  # draw() did not re-call look_at() for already-measured places
    assert made.owners == ((0, False), (1, False), (1, True))
    assert len(made.held) == len(made.owners)


def test_draw_falls_back_to_held_for_unmeasured_place():
    from jumpseat.agent import drawing

    desktop = FakeDesktop(SHOP)
    unmeasured = drawing.Place([drawing.Part(CHEAP)], lines=[CHEAP.rect], shown=True)
    assert unmeasured.held is None
    made = drawing.draw([drawing.Found("circle", "", [unmeasured])], SHOP, desktop)
    assert made is not None
    assert len(made.held) == 1 and made.held[0][0][0] is CHEAP
    assert made.owners == ((0, False),)

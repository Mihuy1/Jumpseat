"""Plain list marks through a scripted model and a pretend desktop."""
from dataclasses import replace

import pytest
from fake import FakeDesktop, call, el, last, run, screen
from test_drawing import mark, shows
from test_plain_list import CLOUD
from test_reveal import Page, height

from jumpseat.types import Area, Line, Rect


def ask(desktop, answer):
    return run(desktop, answer, draws=True, host=CLOUD, screen_list="plain")


@pytest.fixture
def library():
    link = el(1, "link", "Field guide")
    button = el(2, "button", "Details")
    caption = el(3, "text", "Updated yesterday")
    history = el(4, "link", "History")
    saved = el(5, "link", "Saved")
    duplicate = el(6, "button", "Details")
    outline = (
        Line(kind="page", lines=(
            Line(kind="navigation", name="Library", lines=(
                Line(element=4, lines=(Line(element=5),)),
            )),
            Line(kind="article", name="Featured", lines=(Line(element=1), Line(element=2), Line(element=3))),
            Line(kind="article", name="Drafts", lines=(Line(element=6),)),
        )),
    )
    return FakeDesktop(screen(link, button, caption, history, saved, duplicate, outline=outline,
                              areas=(Area("main content", (1, 2, 3, 6)), Area("sidebar", (4, 5)))))


def test_each_control_or_text_has_its_own_mark(library):
    r = ask(library, shows(mark(1), mark(2, words="Details"), mark(words="Updated yesterday")))
    assert [m.on for m in r.outcome.drawing.marks] == [e.rect for e in library.now.elements[:3]]
    assert not r.sent


@pytest.mark.parametrize("area", ["navigation", 'navigation "Library"', "Library", "sidebar"])
def test_whole_areas_use_the_outline_or_inferred_areas(library, area):
    r = ask(library, shows(mark(area=area, shape="box")))
    assert [m.on for m in r.outcome.drawing.marks] == [Rect(10, 120, 100, 50)]
    assert 'navigation "Library"' in r.model.prompts[0] and "sidebar" not in r.model.prompts[0]
    assert "use the kind or title of a section in the list" in r.model.all_messages[0][0]["content"]
    assert not r.sent


def test_a_pictures_description_is_no_area(library):
    library.now.outline = (*library.now.outline, Line(kind="image", name="Sidebar"))
    r = ask(library, shows(mark(area="sidebar", shape="box")))
    assert [m.on for m in r.outcome.drawing.marks] == [Rect(10, 120, 100, 50)]


def test_an_outline_area_distinguishes_repeated_words(library):
    r = ask(library, shows(mark(words="Details", area="Drafts")))
    assert [m.on for m in r.outcome.drawing.marks] == [library.now.by_id(6).rect]


@pytest.mark.parametrize("asked", [mark(words="Details"), mark(area="article"), mark(5, words="Details")])
def test_equally_good_matches_are_left_unmarked(library, asked):
    library.now.by_id(6).rect = Rect(10, 240, 100, 20)  # as far from number 5 as the other one
    r = ask(library, shows(asked))
    assert r.outcome.drawing is None and r.outcome.status == "unverified"


def test_nested_controls_with_the_same_words_are_distinct():
    outer = el(1, "row", "Field guide")
    inner = el(2, "link", "Field guide")
    outer.rect = Rect(0, 0, 400, 200)
    desktop = FakeDesktop(screen(outer, inner, outline=(Line(element=1, lines=(Line(element=2),)),)))

    r = ask(desktop, shows(mark(1, words="Field guide"), mark(2, words="Field guide")))
    assert [m.on for m in r.outcome.drawing.marks] == [outer.rect, inner.rect]
    assert ask(desktop, shows(mark(words="Field guide"))).outcome.drawing is None

    outer.name = "Field guide and notes"
    r = ask(desktop, shows(mark(words="Field guide")))
    assert [m.on for m in r.outcome.drawing.marks] == [inner.rect]


def test_words_near_a_number_are_those_of_its_own_card():
    things = [el(1, "link", "Tent"), el(2, "text", "$19"), el(3, "link", "Paddle"), el(4, "text", "$19")]
    for thing, y in zip(things, (0, 100, 130, 230), strict=True):
        thing.rect = Rect(10, y, 100, 20)
    cards = tuple(Line(kind="group", lines=(Line(a), Line(a + 1))) for a in (1, 3))
    r = ask(FakeDesktop(screen(*things, outline=cards)), shows(mark(3, words="$19")))
    assert [m.on for m in r.outcome.drawing.marks] == [things[3].rect]


class PlainPage(Page):
    def look(self):
        obs = super().look()
        return replace(obs, outline=(Line(kind="main", lines=tuple(Line(element=e.id) for e in obs.elements)),))


@pytest.mark.parametrize("tool", ["answer", "scroll_to_text"])
def test_offscreen_text_is_marked_after_scrolling(tool):
    page = PlainPage()
    target = mark(words="Recruitment process", area="below, not on screen")
    answer = shows(target) if tool == "answer" else last(call(tool, on=target["on"], highlight=True))
    r = ask(page, answer)
    assert r.outcome.status == "done" and 0.1 <= height(r.outcome) <= 0.6
    assert r.sent and all(action == "reveal" for action, *_ in r.sent)

"""Opening a post: not a link inside it, and not a thing in view when the post is further down. All content is made up."""
import pytest
from fake import FakeDesktop, FakeModel, call, el, run, screen

from openskydive.agent.loop import means_item
from openskydive.agent.prompt import parse
from openskydive.listing import describe
from openskydive.types import Area, Column, Element, Item, Observation, Passage, Rect

TITLE = "New bread oven rumoured to get a stone floor"


@pytest.mark.parametrize("link", ["https://news.example/2026/new-bread-oven-rumoured-to-get-a-stone-floor/",
                                  f"r/baking - {TITLE}", "news.example"])
def test_the_title_means_the_post_and_not_a_link_in_it(link):
    title, inner = el(1, "link", TITLE), el(2, "link", link)
    obs = Observation("Safari", "x", "", [title, inner], areas=(Area("main content", (Item(TITLE, (), 1, (2,)),)),))
    assert means_item(TITLE, inner, obs, frozenset({1, 2})) == title


def test_a_link_that_is_called_what_was_said_stays():
    title, inner = el(1, "link", TITLE), el(2, "link", "news.example")
    obs = Observation("Safari", "x", "", [title, inner], areas=(Area("main content", (Item(TITLE, (), 1, (2,)),)),))
    assert means_item("news.example", inner, obs, frozenset({1, 2})) is None


def test_a_click_that_names_its_thing_as_text_is_checked_too():
    answer = '{"thought": "", "tool_call": {"tool_name": "click", "id": 2, "text": "Home"}, "request_complete": true}'
    assert parse(answer).text == "Home"


class Page(FakeDesktop):
    """One post is in view and another is below it until it is scrolled to."""

    def __init__(self):
        self.first = el(1, "link", "The first post about sourdough starters", page=True)
        self.later = Element(2, "link", TITLE, Rect(10, 60, 100, 20))
        def shows(*things):
            return screen(*things, areas=(Area("main content", tuple(e.id for e in things)),))

        super().__init__(shows(self.first), {("reveal", TITLE): shows(self.first, self.later)})

    def column(self, element, seconds=0.25):
        below = Element(0, "text", TITLE, Rect(10, 900, 100, 0), page=True)
        where = "" if self.now.elements[-1] is self.later else "below"
        return Column(Rect(0, 0, 500, 600), [Passage(TITLE, below, below.rect, where)])


@pytest.mark.parametrize("first", [call("look", target=TITLE), call("click", element=TITLE, id=1)])
def test_a_post_further_down_is_scrolled_to_and_not_searched_for_on_a_picture(first):
    desktop = Page()
    model = FakeModel(first, call("click", element=TITLE, id=2), call("answer", asked_to_know=False, content=""))
    model.host = "model.test"  # only a cloud model is told what is out of view
    run(desktop, model=model, request=f"open the post {TITLE}")
    assert [sent[0] for sent in desktop.sent] == ["reveal", "click"]
    assert desktop.captures == 0


def test_an_address_inside_a_post_is_listed_as_its_site():
    title = el(1, "link", TITLE)
    address = el(2, "link", "https://www.news.example/2026/new-bread-oven-rumoured-to-get-a-stone-floor/")
    obs = screen(title, address, areas=(Area("main content", (Item(TITLE, (), 1, (2,)),)),))
    assert 'of 1: 2 link "news.example"' in describe(obs).text

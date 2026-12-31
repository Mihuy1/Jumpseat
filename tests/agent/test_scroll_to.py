"""Going to a place in a page: where it ends, what the user is told and what the model sees next. All content is made up."""
import pytest
from fake import FakeDesktop, call, el, finish, last, run, screen
from test_reveal import Page

from jumpseat.agent import scrolling
from jumpseat.agent.words import part_with
from jumpseat.types import Area, Element, Rect

pytestmark = pytest.mark.usefixtures("clock")  # waits in pretended time

ROOM = 2390  # points the made-up page can scroll


def to(percent, id=0):
    return call("scroll_to", percent=percent, id=id)


@pytest.mark.parametrize("host", ["model.test", ""])
def test_half_way_in_one_answer(host):
    page = Page()
    r = run(page, last(to(50)), host=host)
    assert abs(page.top / ROOM - 0.5) <= 0.05 and page.sent[0][0] == "reveal" and len(page.sent) <= 3
    assert (r.outcome.status, r.outcome.message) == ("done", "Scrolled to 50% of the main part.")
    line = "Scrolled to: 0% of the main part (the top), 4 screens left below"
    assert (line in r.model.prompts[0]) == bool(host)  # a local model has no tool that needs it
    assert len(r.model.prompts) == 1


def test_the_bottom_and_what_the_model_is_shown_next():
    page = Page()
    r = run(page, to(100), finish(), host="model.test")
    assert page.position(None).bottom and r.outcome.status == "done"
    assert "Scrolled to the bottom of the main part. Result:" in r.model.prompts[1]
    assert "Scrolled to: 100% of the main part (the bottom), 4 screens above" in r.model.prompts[1]


class Sluggish(Page):
    """Shows no text it is asked for, and its wheel goes only part of the way."""

    def shift(self, by):
        super().shift(by * 0.4)


def test_a_place_not_reached_is_told_and_not_done_though_the_model_said_so():
    page = Sluggish(reveals=False)
    r = run(page, last(to(50)), finish())
    assert [what for what, _ in page.sent] == ["wheel"] * 3
    assert (r.outcome.status, r.outcome.message) == ("unverified", "Tried to scroll to 50% of the main part, but it is at 39%.")
    assert len(r.model.prompts) == 2


def test_where_the_place_cant_be_read_nothing_is_sent():
    r = run(FakeDesktop(screen(el(1, "text", "Hello", page=True), url="https://bread.test/")), to(100), finish(),
            host="model.test")
    assert r.sent == [] and "can't be told here. Use scroll instead" in r.model.prompts[1]
    assert "Scrolled to:" not in r.model.prompts[0]



def test_a_browser_popover_does_not_make_the_page_scroll_like_a_web_dialog():
    button = el(1, "button", "Options")
    page = el(2, "text", "Article", page=True)
    obs = screen(button, page, areas=(Area("dialog", (1,)), Area("main content", (2,))))
    assert scrolling.is_main(obs, page) and not scrolling.in_dialog(obs)
    button.page = True
    assert not scrolling.is_main(obs, button) and scrolling.in_dialog(obs)


def test_the_part_is_called_by_what_can_be_read_in_it():
    """A row of a native list often has its words only as the value of a field in it."""
    def told(**fields):
        return part_with(Element(1, "textfield", rect=Rect(0, 0, 10, 10), **fields))

    assert told(name="Inbox", value="12") == "the part with “Inbox”"
    assert told(name="", value="Sidebar 3") == "the part with “Sidebar 3”"
    assert told(name="", value=None) == "that part"
    assert told(name="", value="hunter2", secure=True) == "that part"

"""Scrolling by a distance: how far the page went, what the user is told and what the model sees next. All content is made up."""
import pytest
from fake import FakeDesktop, call, el, finish, last, run, screen
from test_reveal import VIEW, Page

pytestmark = pytest.mark.usefixtures("clock")  # waits in pretended time


def down(screens=None, id=0, way="down"):
    return call("scroll", direction=way, id=id, **({} if screens is None else {"screens": screens}))


def test_three_screens_in_one_answer_go_by_a_text_and_are_done():
    page = Page()
    r = run(page, last(down(3)))
    assert abs(page.top - 3 * VIEW.h) <= 60 and page.sent[0][0] == "reveal"
    assert (r.outcome.status, r.outcome.message) == ("done", "Scrolled down 3 screens in the main part.")


def test_a_bit_goes_by_the_wheel_exactly_and_the_model_sees_where_it_is():
    page = Page()
    page.top = 900
    r = run(page, down(0.3, way="up"), finish(), host="model.test")
    assert page.sent == [("wheel", -180)] and page.top == 720
    assert "Scrolled up 0.3 screens in the main part. Result:" in r.model.prompts[1]
    assert "Scrolled to: 30% of the main part" in r.model.prompts[1]


def test_the_end_before_the_distance_is_fine_and_said():
    page = Page()
    page.top = 2000
    r = run(page, last(down(2)))
    assert page.position(None).bottom and r.outcome.status == "done"
    assert r.outcome.message == "Scrolled down 0.7 screens in the main part, to the bottom: that is as far as it goes."


def test_not_moving_is_told_and_not_done_though_the_model_said_so():
    page = Page(reveals=False, wheel=False)
    r = run(page, last(down()), finish())
    assert (r.outcome.status, r.outcome.message) == ("unverified", "Tried to scroll down in the main part, but it did not move.")


def test_where_it_cant_be_read_it_goes_by_the_wheel_as_before():
    r = run(FakeDesktop(screen(el(1, "text", "Hello", page=True), url="https://bread.test/")), down(2), finish())
    assert r.sent == [("scroll", "down")]

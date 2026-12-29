"""The cloud names of the renamed tools, each through the whole loop. Older tests still answer with Holo's names, which
code also understands from a cloud model, so they would not notice a new name that no longer works."""
import pytest
from fake import FakeDesktop, call, el, finish, last, run, screen
from test_reveal import Page

HOST = "model.test"
FIELD = screen(el(1, "button", "Go"), el(2, "textfield", "Search", value="old"))


@pytest.mark.parametrize("existing, sent", [
    ("replace", [("set_text", "Search", "cats"), ("key", "return")]),
    ("add", [("click", "Search"), ("type_text", "cats"), ("key", "return")]),
])
def test_type_in_field(existing, sent):
    r = run(FakeDesktop(FIELD), call("type_in_field", id=2, existing=existing, text="cats", submit=True), finish(), host=HOST)
    assert r.sent == sent


def test_type_without_field():
    r = run(FakeDesktop(screen(el(1, "button", "Q"), el(2, "button", "W"))),
            call("type_without_field", text="crane", submit=True), finish(), host=HOST)
    assert r.sent == [("type_keys", "crane"), ("key", "return")]


def test_click_by_sight():
    desktop = FakeDesktop(FIELD)
    r = run(desktop, call("click_by_sight", target="Logo"), finish(), host=HOST)
    assert r.sent == [("click_at", 50, 60)] and desktop.captures == 1


def test_inspect_screen_only_gives_the_next_decision_a_picture():
    desktop = FakeDesktop(FIELD)
    r = run(desktop, call("inspect_screen"), call("answer", content="It is blue."), host=HOST)
    assert (r.sent, desktop.captures, r.outcome.answer) == ([], 1, "It is blue.")
    assert [isinstance(m[-1]["content"], list) for m in r.model.all_messages] == [False, True]


@pytest.mark.usefixtures("clock")
def test_scroll_to_percent():
    page = Page()
    r = run(page, last(call("scroll_to_percent", percent=100, id=0)), host=HOST)
    assert page.position(None).bottom and r.outcome.status == "done"

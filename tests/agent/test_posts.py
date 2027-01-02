"""A click goes to the control that was numbered, whatever text its label resembles. All content is made up."""
import pytest
from fake import FakeDesktop, call, el, finish, run, screen

from jumpseat.types import Area, Column, Passage, Rect

TITLE = "New bread oven rumoured to get a stone floor"


@pytest.mark.parametrize("where", ["below", "above"])
def test_a_numbered_control_is_clicked_though_its_label_is_a_title_out_of_view(where):
    post = el(1, "link", "The first post about sourdough starters", page=True)
    title = el(0, "text", TITLE, page=True)
    desktop = FakeDesktop(screen(post, areas=(Area("main content", (1,)),)))
    desktop.column = lambda e, seconds=0.25: Column(Rect(0, 0, 500, 600), [Passage(TITLE, title, title.rect, where)])
    r = run(desktop, call("click", element=TITLE, id=1), finish(), host="model.test")
    assert f"## {where}, not on screen" in r.model.prompts[0] and TITLE in r.model.prompts[0]
    assert r.sent == [("click", post.name)]
    assert desktop.captures == 0


@pytest.mark.parametrize("host", ["", "model.test"])
def test_a_numbered_control_is_clicked_though_its_label_is_in_a_text(host):
    levels = el(2, "text", "Start Stop Settings Level 1 Level 2 Level 3")
    desktop = FakeDesktop(screen(el(1, "button", "Back"), levels))
    r = run(desktop, call("click", element="Level 2", id=1), finish(), host=host)
    assert r.sent == [("click", "Back")]
    assert desktop.captures == 0

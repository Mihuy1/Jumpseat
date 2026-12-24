"""When code says "Please check" although something visibly changed: sight clicked something else than was looked for."""
import pytest
from fake import FakeDesktop, FakeModel, call, el, finish, last, run, screen

from openskydive.types import Area, Column, Passage, Rect

TITLE = "Seven easy bread ideas"
OTHER = "Five old bread tricks you will use"  # shares a word, as the wrong video did
DOUBT = f"I looked for “{TITLE}”, but what I clicked is called something else."
# The fake model points at (50, 60): the element at id 1 is there, the one at id 9 isn't.
FEED = screen(el(9, "text", TITLE), el(2, "link", OTHER))
VIDEO = screen(el(1, "button", "Pause"), window="A video")
MORE = screen(el(1, "button", "Pause"), el(2, "button", "Like"), window="Another video")


def page(found, *, first=FEED, after=VIDEO, then=None):
    desktop = FakeDesktop(first, {("click_at", 50, 60): after, **(then or {})})
    desktop.under = found
    return desktop


@pytest.mark.parametrize("end", [[finish()], []])
def test_sight_that_clicks_something_else_than_the_text_on_the_screen(end):
    model = FakeModel(call("look", target=TITLE), *end)
    r = run(page(el(2, "link", OTHER)), model=model)
    assert (r.outcome.status, r.outcome.message) == ("unverified", f"Clicked “{OTHER}”. {DOUBT}")


def test_a_later_step_does_not_wipe_it_out():
    desktop = page(el(2, "link", OTHER), then={("click", "Pause"): MORE})
    r = run(desktop, call("look", target=TITLE), call("click", id=1), finish())
    assert r.outcome.status == "unverified" and DOUBT in r.outcome.message


def test_nor_does_the_shortcut_without_another_look():
    after = screen(el(1, "link", "Next one"), window="A video")
    desktop = page(el(2, "link", OTHER), after=after, then={("click", "Next one"): MORE})
    r = run(desktop, call("look", target=TITLE), last(call("click", id=1)))
    assert len(r.model.prompts) == 2 and r.outcome.status == "unverified"


def test_a_text_further_down_the_page_counts_too():
    far = el(0, "text", TITLE, page=True)
    desktop = page(el(2, "link", OTHER), first=screen(el(1, "text", "News", page=True), areas=(Area("main content", (1,)),)))
    desktop.column = lambda e, seconds=0.25: Column(Rect(0, 0, 500, 500), [Passage(TITLE, far, far.rect, "below")])
    model = FakeModel(call("look", target=TITLE), call("look", target=TITLE), finish())
    model.host = "made.up"  # the first look scrolls to it, the second searches the picture
    r = run(desktop, model=model)
    assert [s[0] for s in r.sent] == ["reveal", "click_at"]
    assert r.outcome.status == "unverified" and DOUBT in r.outcome.message


@pytest.mark.parametrize("said, found", [
    (TITLE, el(2, "link", f"{TITLE} 4 minutes, 53 seconds")),  # the name says more
    (TITLE, el(2, "button", "")),  # nobody can tell
    (TITLE, el(9, "button", "Play recipe")),  # called otherwise, but it is where the words are
    ("the red play button", el(2, "link", OTHER)),  # not a text on the screen
])
def test_sight_is_not_doubted_when_it_may_well_be_right(said, found):
    if found.id == 9:
        found.rect = FEED.elements[0].rect = Rect(40, 50, 100, 20)
    else:
        FEED.elements[0].rect = Rect(10, 270, 100, 20)
    r = run(page(found), call("look", target=said), finish())
    assert r.outcome.status == "done", r.outcome.message


def test_a_link_that_leads_to_another_site_is_done():
    start = screen(el(1, "link", TITLE), url="https://news.example/")
    there = screen(el(1, "text", "Elsewhere"), window="Elsewhere", url="https://bakery.example/post")
    r = run(FakeDesktop(start, {("click", TITLE): there}), call("click", id=1), finish())
    assert r.outcome.status == "done"


def test_a_page_whose_address_has_not_changed_yet_is_done():
    start = screen(el(1, "link", TITLE), url="https://news.example/")
    there = screen(el(1, "text", "The whole story"), url="https://news.example/")
    r = run(page(el(1, "link", TITLE), first=start, after=there), call("look", target=TITLE), finish())
    assert r.outcome.status == "done"


def test_a_dialog_that_the_right_click_opened_is_done():
    start = screen(el(1, "button", "Share"))
    asked = screen(el(1, "button", "Copy link"), dialog="Share")
    r = run(FakeDesktop(start, {("click", "Share"): asked}), call("click", id=1), finish())
    assert r.outcome.status == "done"

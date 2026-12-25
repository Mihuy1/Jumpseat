"""Going to a place in a native window, where the main part has a scroll bar and nothing is on a web page. All made up."""
import pytest
from fake import FakeDesktop, call, el, last, run, screen

from openskydive.types import Area, Position, Rect

pytestmark = pytest.mark.usefixtures("clock")  # waits in pretended time

VIEW, ROOM = Rect(300, 100, 700, 560), 5600


class Window(FakeDesktop):
    """Its main part goes where the bar is set, at once."""

    def __init__(self, front="main content"):
        super().__init__(screen(el(1, "button", "New note"), el(2, "text", "Shopping list: bread, milk and apples"),
                                app="Notes", app_id="com.apple.Notes", areas=(Area(front, (1, 2)),)))
        self.share, self.asked = 0.0, []

    def position(self, element, main=True):
        self.asked.append((element.name, main))
        return Position(VIEW, self.share * ROOM, (1 - self.share) * ROOM)

    def move(self, element, far, main=True, wheel=False):
        self.sent.append(("bar", round(far)))
        self.share = min(max(self.share + far / ROOM, 0.0), 1.0)
        return "bar"


def test_half_way_by_the_bar_with_the_line_from_the_main_text():
    window = Window()
    r = run(window, last(call("scroll_to", percent=50, id=0)), host="model.test")
    assert window.sent == [("bar", 2800)] and window.share == 0.5
    assert window.asked[0] == ("Shopping list: bread, milk and apples", True)
    assert (r.outcome.status, r.outcome.message) == ("done", "Scrolled to 50% of the main part.")
    assert "Scrolled to: 0% of the main part (the top), 10 screens left below" in r.model.prompts[0]


def test_in_a_dialog_the_desktop_still_looks_for_its_main_part():
    window = Window("dialog")
    r = run(window, last(call("scroll_to", percent=50, id=0)))
    assert window.asked and all(main for _, main in window.asked)
    assert r.outcome.message == "Scrolled to 50% of the dialog."

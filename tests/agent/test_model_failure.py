"""A model that fails in the middle of a request: the user hears what was done until then."""
from fake import FakeDesktop, click, el, run, screen

from openskydive.model.client import ModelError

BUSY = "example.com is busy. Try again in a moment."
LIST = screen(el(1, "button", "Pause"), window="List")
PLAYING = screen(el(1, "button", "Play"), window="Playing")


def fail():
    raise ModelError(BUSY)


def test_a_failure_afterwards_says_what_was_done_and_repeats_nothing():
    desktop = FakeDesktop(LIST, {("click", "Pause"): PLAYING})
    r = run(desktop, click(1), fail)
    assert r.sent == [("click", "Pause")]
    assert r.outcome.status == "failed" and r.outcome.steps == 1
    assert r.outcome.message == f"Clicked “Pause”. Then I had to stop. {BUSY}"

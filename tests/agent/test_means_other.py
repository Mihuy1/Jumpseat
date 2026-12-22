"""The model names one thing and gives the number of another."""
import pytest

from openskydive.agent.loop import means_item, means_other
from openskydive.types import Area, Element, Item, Observation, Rect


def el(id, role, name, context=""):
    return Element(id, role, name, Rect(0, 30 * id, 100, 20), context=context)


BACK, TAB = el(1, "button", "Back", "toolbar"), el(2, "tab", "Block Game")
BLOB = el(3, "text", "Start Stop Settings Level 1 Level 2 Level 3")
VIDEO = el(4, "link", "China's Plan 37 minutes")
OBS = Observation("Safari", "x", "Block Game", [BACK, TAB, BLOB, VIDEO],
                  areas=(Area("main content", (3, Item("China's Plan", ("fern", "910K views"), 4))),))


@pytest.mark.parametrize(("said", "target", "other"), [
    ("Level 2", BACK, True),
    ("Start button in the game menu", TAB, True),
    ("Back", BACK, False),
    ("Settings", VIDEO, True),
    ("fern video", VIDEO, False),  # named by what belongs to it
    ("the first video", VIDEO, False),  # described, and no text on screen says it better
    ("orange triangle", BACK, False),
    ("", BACK, False),
])
def test_a_text_without_a_number(said, target, other):
    assert means_other(said, target, OBS) is other


@pytest.mark.parametrize(("said", "part", "whole"), [
    ("Every Other Laptop is WEAK", "More", True),
    ("link to story #41 about laptops, every other", "example.com", True),
    ("More", "More", False),
    ("More button of Every Other Laptop", "More", False),
    ("the menu", "More", False),
])
def test_the_title_with_the_number_of_a_part(said, part, whole):
    title, inner = el(1, "link", "Every Other Laptop is WEAK"), el(2, "button", part)
    obs = Observation("Safari", "x", "", [title, inner],
                      areas=(Area("main content", (Item(title.name, (), 1, (2,)),)),))
    assert means_item(said, inner, obs, frozenset({1, 2})) == (title if whole else None)

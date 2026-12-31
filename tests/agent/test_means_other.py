"""The model names one thing and gives the number of another."""
import pytest
from fake import Card, el, screen

from jumpseat.agent.loop import means_other
from jumpseat.types import Area

BACK, TAB = el(1, "button", "Back", context="toolbar"), el(2, "tab", "Block Game")
BLOB = el(3, "text", "Start Stop Settings Level 1 Level 2 Level 3", page=True)
VIDEO = el(4, "link", "China's Plan 37 minutes", page=True)
OBS = screen(BACK, TAB, BLOB, VIDEO, window="Block Game", tabs=((TAB.name, TAB.rect),),
             areas=(Area("toolbar", (1,)), Area("tabs", (2,)),
                    Area("main content", (3, Card("China's Plan", ("fern", "910K views"), 4)))))


@pytest.mark.parametrize(("said", "target", "other"), [
    ("Level 2", BACK, True),
    ("Start button in the game menu", TAB, True),
    ("fern", VIDEO, False),  # named by what belongs to it
    ("the first video", VIDEO, False),  # described, and no text on screen says it better
])
def test_a_text_without_a_number(said, target, other):
    assert means_other(said, target, OBS) is other

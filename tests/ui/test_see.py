from openskydive.types import Element, Observation, Rect
from openskydive.ui.see import describe

BOX = Rect(0, 0, 10, 10)


def test_lists_state_and_hides_passwords():
    text = describe(Observation("Mail", "mail", "Inbox", [
        Element(1, "checkbox", "Dark mode", BOX, checked=False),
        Element(2, "textfield", "Password", BOX, value="hunter2", secure=True),
        Element(3, "button", "", BOX, enabled=False),
    ]))
    assert "Dark mode, off" in text
    assert "hunter2" not in text and "never read" in text
    assert "(no name), not available" in text
    assert "3 things, 1 without a name." in text


def test_says_when_an_app_shows_nothing():
    assert "only clicking by sight" in describe(Observation("Game", "game", "", []))

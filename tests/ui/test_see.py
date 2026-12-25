from openskydive.types import Element, Observation, Rect
from openskydive.ui.see import describe

BOX = Rect(0, 0, 10, 10)


def test_lists_state_and_hides_passwords():
    text = describe(Observation("Mail", "mail", "Inbox", [
        Element(1, "checkbox", "Dark mode", BOX, checked=False),
        Element(2, "textfield", "Password", BOX, value="hunter2", secure=True),
        Element(3, "button", "", BOX, enabled=False),
    ]))
    assert "hunter2" not in text and "never read" in text

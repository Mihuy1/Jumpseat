from jumpseat.types import Element, Line, Observation, Rect
from jumpseat.ui.see import describe

BOX = Rect(0, 0, 10, 10)


def test_lists_state_and_hides_passwords():
    text = describe(Observation("Mail", "mail", "Inbox", [
        Element(1, "checkbox", "Dark mode", BOX, checked=False),
        Element(2, "textfield", "Password", BOX, value="hunter2", secure=True),
        Element(3, "button", "", BOX, enabled=False),
    ], outline=(Line(1), Line(2), Line(3))))
    assert "hunter2" not in text and "never read" in text

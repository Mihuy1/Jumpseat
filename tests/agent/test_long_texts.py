"""Long texts of a page are read in full by a cloud model. All content is made up."""
from fake import FakeDesktop, call, el, run, screen
from test_drawing import mark

from jumpseat import listing
from jumpseat.types import Area, Item

LONG = "We are a small bakery by the harbour. " * 8 + "You need a hygiene passport."
CUT = LONG[:199] + "…"
TEXT, SHORT = el(1, "text", CUT, full=LONG, page=True), el(2, "text", "About the job", page=True)
APPLY = el(3, "button", "Apply", page=True)
PAGE = screen(TEXT, SHORT, APPLY, areas=(Area("main content", (1, 2, Item("Apply " * 40, (), 3))),))


def test_only_long_texts_get_longer():
    short, long = listing.describe(PAGE), listing.describe(PAGE, more=listing.MORE)
    assert "hygiene passport" not in short.text and f'text "{LONG}"' in long.text
    assert short.ids == long.ids
    assert '3 button "Apply"' in short.text and 'group "Apply ' in short.text
    assert short.text.split('text "About the job"')[1] == long.text.split('text "About the job"')[1]
    assert ("Apply " * 40).strip() not in long.text and '…"' in long.text


def test_marks_find_words_beyond_the_cut():
    TEXT.handle = object()
    o = run(FakeDesktop(PAGE), call("answer", asked_to_know=True, content="Here.",
                                    marks=[mark(words="hygiene passport")]), draws=True).outcome
    assert [m.on for m in o.drawing.marks] == [TEXT.rect]

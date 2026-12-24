"""Long texts of a page are read in full by a cloud model. All content is made up."""
from fake import FakeDesktop, FakeModel, call, el, run, screen
from test_drawing import mark

from openskydive import listing
from openskydive.agent.loop import changes
from openskydive.types import Area, Item

LONG = "We are a small bakery by the harbour. " * 8 + "You need a hygiene passport."
CUT = LONG[:199] + "…"
TEXT, SHORT = el(1, "text", CUT, full=LONG), el(2, "text", "About the job")
APPLY = el(3, "button", "Apply")
PAGE = screen(TEXT, SHORT, APPLY, areas=(Area("main content", (1, 2, Item("Apply " * 40, (), 3))),))


def test_only_long_texts_get_longer():
    short, long = listing.describe(PAGE), listing.describe(PAGE, more=listing.MORE)
    assert "hygiene passport" not in short.text and f'text "{LONG}"' in long.text
    assert short.ids == long.ids
    assert short.text.splitlines()[2:] == long.text.splitlines()[2:]  # titles stay short


def test_a_text_between_the_two_cuts_is_lengthened_without_a_full_one():
    said = "x" * 180 + " end"
    assert "end" in listing.describe(screen(el(1, "text", said)), more=listing.MORE).text


def test_the_extra_room_is_limited():
    texts = [el(i, "text", f"Part {i} " + "a" * 190, full=f"Part {i} " + "a" * 3000) for i in range(1, 6)]
    short, long = listing.describe(screen(*texts)), listing.describe(screen(*texts), more=listing.MORE)
    assert len(long.text) <= len(short.text) + listing.MORE
    assert [line[:12] for line in long.text.splitlines()] == [line[:12] for line in short.text.splitlines()]


def test_only_a_cloud_model_gets_them():
    for host, seen in (("", False), ("example.com", True)):
        model = FakeModel(call("answer", asked_to_know=True, content="Yes."))
        model.host = host
        run(FakeDesktop(PAGE), model=model)
        assert ("hygiene passport" in model.prompts[0]) == seen


def test_marks_find_words_beyond_the_cut():
    TEXT.handle = object()
    o = run(FakeDesktop(PAGE), call("answer", asked_to_know=True, content="Here.",
                                    marks=[mark(words="hygiene passport")]), draws=True).outcome
    assert [m.on for m in o.drawing.marks] == [TEXT.rect]


def test_a_text_that_grew_past_the_cut_is_a_change():
    before, after = screen(el(1, "text", CUT, full=LONG)), screen(el(1, "text", CUT, full=LONG + " And more."))
    said = changes(before, after)
    assert said.startswith("changed on screen: ") and said.endswith(" is longer now")
    assert changes(before, before) == "nothing visible changed"
    assert "longer" not in changes(after, before)

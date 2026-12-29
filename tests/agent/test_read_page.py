"""`read_page`: once, more of the text of a page than the Screen list has room for."""
from __future__ import annotations

from dataclasses import replace

from fake import FakeDesktop, Watched, call, changed_screen, el, run, screen

from jumpseat import listing
from jumpseat.agent.prompt import schema
from jumpseat.types import Address, Area, Column, Passage, Paused, Rect

TITLE = el(1, "text", "A long story", page=True)
PAGE = screen(TITLE, el(2, "link", "Next", page=True), url="https://example.com/a", address=Address.WEBSITE,
              areas=(Area("main content", (1, 2)),))
FAR = "the lighthouse keeper left in spring"


def column(*texts, more_below=False):
    where = Rect(0, 900, 100, 20)
    return Column(Rect(0, 0, 500, 500), [Passage(TITLE.name, TITLE, TITLE.rect)] + [
        Passage(t, el(0, "text", t[:200], page=True), where, "below", block=i) for i, t in enumerate(texts, 1)
    ], more_below=more_below)


class Page(FakeDesktop):
    def __init__(self, *args, texts=(), **more):
        super().__init__(*args, **more)
        self.texts = texts

    def column(self, element, seconds=0.25):
        return column(*self.texts)


LONG = [f"Paragraph {i}. " + "word " * 180 for i in range(20)] + [FAR]


def offered(model, i):
    return "read_page" in str(model.schemas[i])


def test_the_next_decision_gets_the_text_and_the_one_after_does_not():
    model = Watched(call("read_page"), call("scroll", direction="down"), call("answer", content="In spring."))
    result = run(Page(PAGE, texts=LONG), model=model, host="api.example.com")
    screens = [m[-1]["content"] for m in model.all_messages]
    assert [FAR in s for s in screens] == [False, True, False]
    assert [offered(model, i) for i in range(3)] == [True, False, True]
    assert result.outcome.answer == "In spring."


def test_not_offered_for_a_page_that_fits_or_to_a_local_model():
    short, local = Watched(call("finish")), Watched(call("answer", asked_to_know=True, content="x"))
    run(Page(PAGE, texts=[FAR]), model=short, host="api.example.com")
    run(Page(PAGE, texts=LONG), model=local)
    assert not offered(short, 0) and not offered(local, 0)
    assert "read_page" not in str(schema(cloud=True))


def test_another_page_meanwhile_gets_no_extra_text():
    other = replace(PAGE, url="https://example.com/b")
    desktop = Page(PAGE, texts=LONG)

    class Moving(Watched):
        def complete(self, *args, **more):
            answer = super().complete(*args, **more)
            desktop.now = other
            return answer

    model = Moving(call("read_page"), call("answer", content="I can't see it."))
    run(desktop, model=model, host="api.example.com")
    assert FAR not in model.all_messages[1][-1]["content"]
    assert "you did not get its text" in str(model.all_messages[1])


def test_a_pause_while_deciding_gives_the_text_again():
    class Interrupted(Watched):
        def complete(self, *args, **more):
            answer = super().complete(*args, **more)
            if len(self.all_messages) == 2:
                raise Paused("paused")
            return answer

    model = Interrupted(call("read_page"), call("answer", content="Lost."), call("answer", content="In spring."))
    result = run(Page(PAGE, texts=LONG), model=model, host="api.example.com")
    assert [FAR in m[-1]["content"] for m in model.all_messages] == [False, True, True]
    assert result.outcome.answer == "In spring."


def test_a_paragraph_that_does_not_fit_is_cut_and_not_left_out():
    seen = replace(PAGE, column=column("wall " * 4000))
    found = listing.describe(seen, more=listing.MORE)
    assert found.unread and found.text.count("wall") > 1000 and "(there is more)" in found.text
    assert len(found.text) < listing.MORE + 500
    assert not listing.describe(seen, more=listing.READ).unread


def test_a_long_text_in_view_is_whole_only_after_reading():
    whole = "start " * 1500 + "end of it"
    wall = replace(TITLE, name=whole[:199] + "…", full=whole[:3999] + "…")
    seen = changed_screen(PAGE, elements=[wall], areas=(Area("main content", (1,)),), column=Column(Rect(0, 0, 500, 500), [Passage(whole, wall, wall.rect)]))
    before, after = (listing.describe(seen, more=n) for n in (listing.MORE, listing.READ))
    assert before.unread and "end of it" not in before.text
    assert not after.unread and "end of it" in after.text

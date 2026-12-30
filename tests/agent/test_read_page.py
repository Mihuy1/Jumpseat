"""`read_page`: more of the text of a page than the Screen list has room for, kept until the Request ends."""
from __future__ import annotations

from dataclasses import replace

from fake import FakeDesktop, Watched, call, changed_screen, el, run, screen

from jumpseat import listing
from jumpseat.agent.loop import Agent
from jumpseat.agent.memory import Memory
from jumpseat.agent.pages import LIMIT
from jumpseat.agent.prompt import schema
from jumpseat.never import Never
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


def told(model, i):
    """All that a decision is told after the instructions."""
    return "\n".join(m["content"] for m in model.all_messages[i][1:])


class Site(FakeDesktop):
    """Page after page: each scroll goes to the next of `steps`, an address and its texts."""

    def __init__(self, *steps):
        self.steps = [(replace(PAGE, url=f"https://example.com/{name}", window=f"Page {name}"), texts)
                      for name, texts in steps]
        super().__init__(self.steps[0][0])

    def scroll(self, *args, **more):
        super().scroll(*args, **more)
        self.steps.pop(0)
        self.now = self.steps[0][0]

    def column(self, element, seconds=0.25):
        return column(*self.steps[0][1])


def long(*words, size=20):
    return [f"Paragraph {i}. " + "word " * 180 for i in range(size)] + list(words)


READ, ON = call("read_page"), call("scroll", direction="down")


def test_pages_that_were_read_are_kept_until_the_request_ends():
    desktop = Site(("a", long("the keeper left")), ("b", long("the lamp went out")), ("c", ["short"]))
    model = Watched(READ, ON, READ, ON, call("answer", content="Both."), call("answer", content="No."))
    model.host = "api.example.com"
    agent = Agent(desktop, model, on_event=lambda e: None, confirm=lambda q: True, memory=Memory())
    assert agent.run("compare the pages").answer == "Both."
    end = told(model, 4)
    first, second = end.index("the keeper left"), end.index("the lamp went out")
    assert first < second < end.index("Date and time")  # where they were read, before the screen as it is now
    assert "Page: Page a\nAddress: https://example.com/a" in end and "from an earlier decision" in end
    assert 'link "Next"' in end[:second] and '2 link "Next"' not in end[:second]
    assert "next screen only" not in str(model.all_messages[4]).split("read_page clicks nothing")[1]
    agent.run("and now?")
    assert "Both." in told(model, 5)  # the Request is remembered, its pages are not
    assert "the keeper left" not in told(model, 5) and "the lamp went out" not in told(model, 5)


def test_a_page_read_again_is_there_once_with_its_newest_text():
    desktop = Site(("a", long("ten comments")), ("a", long("twelve comments")), ("b", ["short"]))
    model = Watched(READ, ON, READ, ON, call("answer", content="Twelve."))
    run(desktop, model=model, host="api.example.com")
    assert "ten comments" in told(model, 2)
    for i in (3, 4):  # with the screen, then in the history
        assert "ten comments" not in told(model, i) and told(model, i).count("twelve comments") == 1


def test_the_oldest_page_is_dropped_whole_when_there_is_too_much():
    desktop = Site(*((name, long(size=40)) for name in "abc"), ("d", ["short"]))
    model = Watched(READ, ON, READ, ON, READ, ON, call("answer", content="Done."))
    run(desktop, model=model, host="api.example.com")
    two, three = told(model, 4), told(model, 6)
    assert "Page: Page a" in two and "Page: Page b" in two  # two of the longest fit
    assert "Page: Page a" not in three and "Page: Page b" in three and "Page: Page c" in three
    dropped = [line for line in three.splitlines() if "dropped to make room" in line]
    assert len(dropped) == 1 and '"Page a" (https://example.com/a)' in dropped[0]
    assert len(three.split("Date and time")[0]) < LIMIT + 3000


def test_a_page_outlasts_the_action_it_was_read_with():
    """Earlier Actions have a limit of their own, and the oldest go first."""
    desktop = Site(("a", long("the keeper left")), *((name, ["short"]) for name in "bcdefg"))
    model = Watched(READ, *[ON | {"extra": "x" * 3200}] * 6, call("answer", content="Done."))
    run(desktop, model=model, host="api.example.com")
    end = told(model, -1)
    assert '"read_page"' not in end and "the keeper left" in end


def test_the_text_comes_with_the_next_decision_and_is_kept_after_it():
    model = Watched(call("read_page"), call("scroll", direction="down"), call("answer", content="In spring."))
    result = run(Page(PAGE, texts=LONG), model=model, host="api.example.com")
    screens = [m[-1]["content"] for m in model.all_messages]
    assert [FAR in s for s in screens] == [False, True, False]
    assert FAR in told(model, 2)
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


def test_a_window_that_is_blocked_by_then_gives_no_text():
    desktop = Page(PAGE, texts=LONG)

    def read():
        desktop.now = replace(PAGE, url="https://mybank.example/")
        return call("read_page")

    model = Watched(read, call("open", name="Notes", url=""), call("answer", content="No."))
    run(desktop, model=model, host="api.example.com", never=Never(sites=("mybank.example",)))
    assert len(model.all_messages) > 1 and FAR not in str(model.all_messages)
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

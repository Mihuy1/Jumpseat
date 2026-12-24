"""Marked places are brought into view by code, on a pretend page that really scrolls. All content is made up."""
import json
from dataclasses import replace

import pytest
from fake import FakeDesktop, FakeModel, call, el, run, screen
from test_drawing import mark, shows

from openskydive import listing
from openskydive.never import Never
from openskydive.types import Area, Column, DesktopError, Passage, Rect, Written

LINE, VIEW = 20, Rect(400, 100, 500, 600)
TEXTS = [f"Paragraph {i} about bread." for i in range(100)]
TEXTS[60:64] = ["Recruitment process", "Week 3: Phone call — the pay.", "Week 4: Trial shift.", "Week 5: Coffee."]


class Page(FakeDesktop):
    """A column of lines, one every 30 points. `lands`: where in the view a text is put that was asked for."""

    def __init__(self, texts=TEXTS, lands=0.5, folded=(), wheel=True, reveals=True, **more):
        self.top, self.texts, self.lands, self.folded = 0.0, texts, lands, folded
        self.wheel, self.reveals, self.more = wheel, reveals, more
        self.things = [el(i + 1, "text", t, page=True) for i, t in enumerate(texts)]
        for e in self.things:
            e.handle = object()
        self.during = None
        super().__init__(self.look())

    def place(self, i):
        return Rect(VIEW.x, VIEW.y + 30 * i - self.top, 300, LINE)

    def shown(self, i):
        y = self.place(i).y
        return i not in self.folded and VIEW.y <= y and y + LINE <= VIEW.y + VIEW.h

    def look(self):
        for i, e in enumerate(self.things):
            place = self.place(i)
            e.rect = place if self.shown(i) else Rect(place.x, min(max(place.y, VIEW.y), VIEW.y + VIEW.h), 300, 0)
        seen = [replace(e) for i, e in enumerate(self.things) if self.shown(i)]
        return screen(*seen, areas=(Area("main content", tuple(e.id for e in seen)),), url="https://bread.test/a", **self.more)

    def observe(self):
        self.now = self.look()
        return self.now

    def column(self, element, seconds=0.25):
        self.look()
        found = []
        for i, e in enumerate(self.things):
            side = "above" if self.place(i).y < VIEW.y else "below"
            where = "" if self.shown(i) else "folded" if i in self.folded else side
            found.append(Passage(e.name, e, self.place(i), where, heading=e.name == "Recruitment process", block=i))
        return Column(VIEW, found)

    def written(self, element, words="", last=False):
        i = next((i for i, e in enumerate(self.things) if e.name == element.name), None)
        return Written((self.place(i),), self.shown(i)) if i is not None and words.casefold() in element.name.casefold() else None

    def move(self, by):
        self.top = min(max(self.top + by, 0), 30 * len(self.texts) - VIEW.h)
        if self.during:
            self.during()

    def reveal(self, element):
        self.stop.check()
        if not self.reveals:
            raise DesktopError("no")
        self.sent.append(("reveal", element.name))
        i = next(i for i, e in enumerate(self.things) if e.name == element.name)
        if not self.shown(i):
            self.move(self.place(i).center[1] - VIEW.y - self.lands * (VIEW.h - LINE))

    def scroll(self, direction, element=None, by=None):
        self.sent.append(("scroll", direction, round(by or 0)))
        if self.wheel:
            self.move((by or VIEW.h * 0.7) * (1 if direction == "down" else -1))


def show(page, *marks, **options):
    return run(page, shows(*marks), draws=True, **options).outcome


def height(outcome, n=0):
    return (outcome.drawing.marks[n].on.y - VIEW.y) / VIEW.h


@pytest.mark.parametrize("lands", [0.5, 1, 0])
def test_a_place_far_down_ends_up_in_the_upper_middle(lands):
    page = Page(lands=lands)
    o = show(page, mark(words="recruitment process", area="below, not on screen"))
    assert 0.1 <= height(o) <= 0.6 and o.status == "done"
    assert o.message == "Scrolled to it. Marked 1 thing on the screen." and o.steps == 1
    assert len(page.sent) <= 3 and all(what == "reveal" for what, *_ in page.sent)  # the mouse stays where it is


def test_further_up_works_the_same():
    page = Page()
    page.top = 2300
    assert 0.1 <= height(show(page, mark(words="Paragraph 5 about bread."))) <= 0.6


def test_at_the_edge_it_is_moved_and_in_comfort_it_is_not():
    page = Page()
    assert 0.1 <= height(show(page, mark(words="Paragraph 19 about bread."))) <= 0.6 and page.sent
    page = Page()
    show(page, mark(words="Paragraph 8 about bread."))
    assert not page.sent


@pytest.mark.parametrize("words", ["Paragraph 0 about bread.", "Paragraph 99 about bread."])
def test_at_an_end_of_the_page_readable_is_enough(words):
    o = show(Page(), mark(words=words))
    assert o.status == "done" and len(o.drawing.marks) == 1


def test_a_quote_over_several_texts_is_boxed_whole_and_all_of_it_is_watched():
    quote = "Recruitment process\nWeek 3: Phone call - the pay. Week 4: Trial shift. Week 5: Coffee."
    o = show(Page(), mark(words=quote, shape="box"), mark(words=quote, shape="underline"))
    box, underline = o.drawing.marks
    assert box.on.h == 3 * 30 + LINE and len(underline.lines) == 4 and not box.lines
    assert [len(group) for group in o.drawing.held] == [4, 4]


def test_the_wheel_is_only_used_when_the_app_cannot_do_it():
    page = Page(reveals=False)
    assert 0.1 <= height(show(page, mark(words="Recruitment process"))) <= 0.6
    assert page.sent == [("scroll", "down", 1620)]


def test_no_progress_ends_it_honestly():
    page = Page(reveals=False, wheel=False)
    o = show(page, mark(words="Recruitment process"))
    assert o.drawing is None and o.message == "I could not scroll to it, so I drew nothing." and o.status == "unverified"
    assert len(page.sent) == 1


def test_a_plain_question_never_moves_the_page():
    answer = call("answer", asked_to_know=True, content="Three weeks.", asked_to_show=False,
                  marks=[mark(words="Recruitment process")])
    page = Page()
    o = run(page, answer, draws=True).outcome
    assert (o.status, o.message, o.answer, o.drawing, page.sent) == ("done", "", "Three weeks.", None, [])


def test_marks_too_far_apart_are_told():
    o = show(Page(), mark(words="Paragraph 30 about bread."), mark(words="Paragraph 35 about bread."),
             mark(words="Paragraph 90 about bread."))
    assert len(o.drawing.marks) == 2 and "Marked 2 things on the screen. 1 more is further down." in o.message
    assert o.status == "done"


def test_folded_text_is_never_drawn_on_and_the_model_may_open_it_once():
    page = Page(folded=range(60, 64))
    page.top = 1700  # the end of the fold is in view
    asked = shows(mark(words="Recruitment process"))
    r = run(page, asked, asked, draws=True)
    assert r.outcome.drawing is None and "folded away" in r.outcome.message and not page.sent
    assert len(r.model.prompts) == 2 and "Open it first" in r.model.prompts[1]


class Fold(Page):
    """The lines from 60 to 99 are in a box that shows only the first 5 of them, and "more" at its end. What comes after it is
    written over the hidden ones. Asking for a hidden line scrolls the box inside, as Chrome does. `known`: it can be told that
    a line is in the fold while the fold is out of view."""

    def __init__(self, known=True):
        self.known, self.inside, self.box = known, 0, range(60, 100)
        super().__init__([*TEXTS[:60], *(f"Duty {i} of a baker." for i in range(40)), *(f"Fact {i}." for i in range(40))])

    def place(self, i):
        i = i - 35 if i >= 100 else i - self.inside if i in self.box else i
        return super().place(i)

    def hidden(self, i):
        return i in self.box and not 60 <= i - self.inside < 65

    def shown(self, i):
        return super().shown(i) and not self.hidden(i)

    def end(self):
        return Page.place(self, 65).y if not self.inside else -1  # of the box, where "more" is

    def column(self, element, seconds=0.25):
        column = super().column(element)
        seen = VIEW.y < Page.place(self, 60).y < VIEW.y + VIEW.h - 150
        for i, p in enumerate(column.passages):
            if self.hidden(i):
                p.where, p.tucked = ("folded", False) if seen else (p.where, self.known)
                edge = Page.place(self, 60 if i - self.inside < 60 else 65).y
                p.element.rect = Rect(400, edge if seen else p.element.rect.y, 300, 0)
        return column

    def reveal(self, element):
        i = next(i for i, e in enumerate(self.things) if e.name == element.name)
        if self.hidden(i):
            self.inside = min(max(i - 62, 0), 35)
        super().reveal(element)


@pytest.mark.parametrize("known", [True, False])
def test_a_fold_is_brought_into_view_and_never_left_scrolled_inside(known):
    page = Fold(known)
    asked = shows(mark(words="Duty 30 of a baker.", area="below, not on screen"))
    looked = []

    def second():
        looked.append((page.inside, page.end()))
        return asked

    r = run(page, asked, second, draws=True)
    assert len(r.model.prompts) == 2 and "Open it first" in r.model.prompts[1]
    (inside, end), = looked
    assert inside == 0 and VIEW.y < end < VIEW.y + VIEW.h  # "more" can be clicked
    assert r.outcome.drawing is None
    if known:
        assert not any("Duty" in name for _, name in page.sent)


@pytest.mark.parametrize("change", [{"url": "https://other.test/"}, {"window_key": "other"}])
def test_on_another_page_nothing_more_is_done(change):
    page = Page(lands=1)

    def leave():
        real = page.look
        page.look = lambda: _changed(real(), change)

    page.during = leave
    o = show(page, mark(words="Recruitment process"))
    assert o.drawing is None and "screen changed" in o.message and len(page.sent) == 1


def _changed(obs, change):
    for name, value in change.items():
        setattr(obs, name, value)
    return obs


def test_a_chapter_in_the_address_is_no_other_page():
    page = Page()
    page.during = lambda real=page.look: setattr(page, "look", lambda: _changed(real(), {"url": "https://bread.test/a#week"}))
    assert show(page, mark(words="Recruitment process")).drawing


@pytest.mark.parametrize("options", [{"max_actions": 0}, {"dry_run": True}, {"never": Never(sites=("bread.test",))}])
def test_the_page_stays_when_an_action_would_not_be_allowed(options):
    page = Page()
    assert show(page, mark(words="Recruitment process"), **options).drawing is None and not page.sent


def test_a_stop_ends_it_before_the_next_move():
    page = Page(lands=1)
    page.during = lambda: page.stop.stop("esc")
    o = show(page, mark(words="Recruitment process"))
    assert o.status == "stopped" and o.drawing is None and len(page.sent) == 1


def test_an_interrupted_scroll_is_told_and_decided_anew():
    page = Page(lands=1)

    def touch():
        page.during = None
        page.stop.pause(0.05)

    page.during = touch
    r = run(page, shows(mark(words="Recruitment process")), shows(mark(words="Recruitment process")), draws=True)
    assert "interrupted" in r.model.prompts[1] and r.outcome.drawing


def test_a_bar_over_the_place_counts_as_out_of_view():
    page = Page()
    page.top = 1800 - 0.12 * VIEW.h  # comfortable, were it not for the bar
    page.covered = lambda e, x, y: y < VIEW.y + 100
    assert height(show(page, mark(words="Recruitment process"))) * VIEW.h >= 90 and page.sent


def test_what_is_out_of_view_is_listed_for_a_cloud_model_only():
    for host, seen in (("", False), ("example.com", True)):
        model = FakeModel(call("answer", asked_to_know=True, content="Yes."))
        model.host = host
        page = Page()
        run(page, model=model)
        assert ("## below, not on screen\ntext" in model.prompts[0]) == seen == ("Recruitment process" in model.prompts[0])
        assert '61 text' not in model.prompts[0]


def test_the_page_is_not_read_further_in_a_blocked_place():
    model = FakeModel(call("answer", asked_to_know=False, content=""))
    model.host, page = "example.com", Page()
    page.column = lambda *a: pytest.fail("read")
    run(page, model=model, never=Never(sites=("bread.test",)))


def test_the_nearest_text_comes_first_and_then_headings():
    page = Page([f"Text {i} " + "x" * 140 for i in range(60)])
    page.top = 900
    obs = page.observe()
    obs.column = page.column(None)
    obs.column.passages[55].heading = obs.column.passages[2].heading = True
    said = listing.describe(obs, more=2500)
    assert len(said.text) < len(listing.describe(obs).text) + 2500
    above, below = said.text.split("## below, not on screen")
    above = above.split("## above, not on screen")[1]
    first = next(i for i in range(60) if page.shown(i))
    assert f"Text {first - 1} " in above and "Text 5 " not in above and "Text 2 " in above and "(there is more)" in above + below
    assert above.index(f"Text {first - 2} ") < above.index(f"Text {first - 1} ")  # as on the page
    assert said.ids == listing.describe(obs).ids


def test_a_headline_far_away_is_kept():
    page = Page([f"Text {i} " + "x" * 300 for i in range(60)])
    page.things[55].name = "How to apply"
    obs = page.observe()
    obs.column = page.column(None)
    obs.column.passages[55].heading = True
    assert "How to apply" in listing.describe(obs, more=4000).text


def test_a_text_that_is_cut_is_noted_for_a_cloud_model():
    page = Page()
    obs = page.observe()
    obs.column = page.column(None)
    obs.column.passages[3].cut, obs.column.passages[4].cut = "edge", "folded"
    said = listing.describe(obs, more=listing.MORE).text
    assert 'bread.", partly out of view' in said and 'bread.", partly folded away' in said
    assert "partly" not in listing.describe(obs).text


def test_a_small_scroll_is_no_scroll_that_did_nothing():
    page = Page()
    page.shown = lambda i: i < 20  # the same lines all along
    page.scroll = lambda direction, element=None, by=None: page.move(5)
    r = run(page, call("scroll", direction="down"), call("answer", asked_to_know=False, content=""))
    assert "it moved a little" in r.model.prompts[1] and r.outcome.status == "done"


def test_what_was_marked_is_remembered_in_the_words_of_code():
    from openskydive.agent.memory import Memory

    memory = Memory()
    show(Page(), mark(words="Recruitment process"), memory=memory)
    model = FakeModel(call("answer", asked_to_know=False, content=""))
    run(Page(), model=model, memory=memory)
    assert "Marked on the screen: “Recruitment process”" in model.prompts[0]
    show(Page(), mark(words="Sourdough"), memory=memory)
    model = FakeModel(call("answer", asked_to_know=False, content=""))
    run(Page(), model=model, memory=memory)
    assert "Marked" not in model.prompts[0]


def test_a_claim_is_dropped_and_an_answer_kept_when_nothing_was_drawn():
    claim = call("answer", asked_to_know=False, content="Highlighted it.", asked_to_show=True, marks=[mark(words="Sourdough")])
    o = run(Page(), claim, draws=True).outcome
    assert (o.message, o.answer) == ("I could not find the place, so I drew nothing.", "")
    fact = claim | {"asked_to_know": True, "content": "It pays 20 €."}
    assert run(Page(), fact, draws=True).outcome.answer == "It pays 20 €."


def test_the_field_is_only_there_when_somebody_draws():
    from openskydive.agent.prompt import schema

    assert "asked_to_show" in json.dumps(schema(draws=True)) and "asked_to_show" not in json.dumps(schema())

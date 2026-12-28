"""Marked places are brought into view by code, on a pretend page that really scrolls. All content is made up."""
from dataclasses import replace

import pytest
from fake import FakeDesktop, FakeModel, call, click, el, finish, run, screen
from test_drawing import mark, shows

from jumpseat import listing
from jumpseat.never import Never
from jumpseat.types import Area, Column, DesktopError, Passage, Position, Rect, Written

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

    def shift(self, by):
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
            self.shift(self.place(i).center[1] - VIEW.y - self.lands * (VIEW.h - LINE))

    def position(self, element, main=True):
        return Position(VIEW, self.top, max(0.0, self.place(len(self.texts) - 1).y + LINE - VIEW.y - VIEW.h))

    def move(self, element, far, main=True, wheel=False):
        """As the real one: the line nearest to where the middle should be, else the wheel."""
        self.stop.check()
        now = self.position(element)
        goal = VIEW.center[1] + min(max(far, -now.above), now.below)
        near = min(range(len(self.texts)), key=lambda i: abs(self.place(i).center[1] - goal))
        if not wheel and self.reveals and abs(self.place(near).center[1] - VIEW.center[1] - far) < abs(far) / 2:
            self.reveal(self.things[near])
            return "text"
        self.sent.append(("wheel", round(far)))
        if self.wheel:
            self.shift(far)
        return "wheel"

    def scroll(self, direction, element=None, by=None):
        self.sent.append(("scroll", direction, round(by or 0)))
        if self.wheel:
            self.shift((by or VIEW.h * 0.7) * (1 if direction == "down" else -1))


def show(page, *marks, **options):
    return run(page, shows(*marks), draws=True, **options).outcome


def height(outcome, n=0):
    return (outcome.drawing.marks[n].on.y - VIEW.y) / VIEW.h


@pytest.mark.parametrize("lands", [0.5, 0])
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


@pytest.mark.parametrize("content", ["", "The recruitment process has three phases."])
def test_cloud_answer_marks_bring_offscreen_text_into_view(content):
    page = Page()
    answer = call("answer", content=content, marks=[mark(words="Recruitment process")])
    o = run(page, answer, draws=True, host="model.test").outcome
    assert 0.1 <= height(o) <= 0.6
    assert (o.status, o.answer, o.message) == ("done", content, "Scrolled to it. Marked 1 thing on the screen.")
    assert page.sent and all(sent[0] == "reveal" for sent in page.sent)


def test_cloud_answer_without_marks_leaves_the_page_in_place():
    page = Page()
    answer = call("answer", content="Three weeks.", marks=[])
    o = run(page, answer, draws=True, host="model.test").outcome
    assert o.only_answered and o.answer == "Three weeks." and o.drawing is None and not page.sent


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


@pytest.mark.parametrize("change", [{"url": "https://other.test/"}])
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


def test_what_is_out_of_view_is_listed_for_a_cloud_model_only():
    for host, seen in (("", False), ("example.com", True)):
        model = FakeModel(call("answer", asked_to_know=True, content="Yes."))
        model.host = host
        page = Page()
        run(page, model=model)
        assert ("## below, not on screen\ntext" in model.prompts[0]) == seen == ("Recruitment process" in model.prompts[0])
        assert '61 text' not in model.prompts[0]


def test_the_page_is_not_read_further_in_a_blocked_place():
    model = FakeModel(finish())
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


def test_a_claim_is_dropped_and_an_answer_kept_when_nothing_was_drawn():
    claim = call("answer", asked_to_know=False, content="Highlighted it.", asked_to_show=True, marks=[mark(words="Sourdough")])
    o = run(Page(), claim, draws=True).outcome
    assert (o.message, o.answer) == ("I could not find the place, so I drew nothing.", "")
    fact = claim | {"asked_to_know": True, "content": "It pays 20 €."}
    assert run(Page(), fact, draws=True).outcome.answer == "It pays 20 €."


def test_a_cut_control_is_scrolled_to_before_it_is_asked_about_pointed_at_and_pressed_once():
    low = replace(el(1, "button", "Delete show", handle="show"), cut=True)
    high = replace(low, id=2, rect=Rect(10, 300, 100, 80), cut=False)
    desktop = FakeDesktop(screen(low), {("reveal", "Delete show"): screen(el(1, "text", "New here"), high)})
    desktop.look_at = lambda e: (next(o.rect for o in desktop.now.elements if o.handle == "show"), "")
    sent_when_asked = []
    r = run(desktop, click(1), allow=lambda: sent_when_asked.extend(desktop.sent) or True)
    assert r.sent == [("reveal", "Delete show"), ("click", "Delete show")]
    assert sent_when_asked == [("reveal", "Delete show")]
    assert [e.data["rect"] for e in r.events if e.kind == "highlight"] == [tuple(high.rect)]


def test_uncover_handles_cut_tab_close_button_and_skips_ready_checkbox():
    tab = el(1, "tab", "News", handle="tab")
    close_low = replace(el(2, "button", "Close", context="News", closes=1, handle="close"), cut=True)
    close_high = replace(close_low, rect=Rect(10, 200, 20, 20), cut=False)
    areas = (Area("tabs", (1,)),)
    desktop = FakeDesktop(screen(tab, close_low, areas=areas), {("reveal", "Close"): screen(tab, close_high, areas=areas)})
    desktop.look_at = lambda e: (next(o.rect for o in desktop.now.elements if o.handle == "close"), "")
    r = run(desktop, call("click", id=2, target="News"), allow=lambda: True, host="api.example")
    assert r.sent == [("reveal", "Close"), ("click", "Close")]

    box = replace(el(1, "checkbox", "Sync", checked=True, handle="box"), cut=True)
    r = run(FakeDesktop(screen(box)), call("set_checked", id=1, checked=True, last=True), host="api.example")
    assert r.sent == [] and r.outcome.status == "done"

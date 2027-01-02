"""`scroll_to_text`: a named place of a page is brought into view, and marked only with `highlight`. All content is made up."""
import pytest
from fake import FakeModel, call, finish, last, run
from test_drawing import mark, shows
from test_reveal import TEXTS, Page

from jumpseat.agent import prompt

PLACE = "Recruitment process"


def to(words, id=0, highlight=False):
    on = {"id": id, "words": words, "area": "below, not on screen"}
    return call("scroll_to_text", on=on, highlight=highlight)


def cloud(page, *answers, **options):
    return run(page, *answers, host="model.test", draws=True, **options)


def in_view(page, words=PLACE):
    return page.shown(page.texts.index(words))


def test_without_highlight_a_named_place_is_brought_into_view_and_nothing_is_drawn():
    page = Page()
    r = cloud(page, last(to(PLACE)))
    assert in_view(page) and all(what == "reveal" for what, *_ in page.sent)
    assert (r.outcome.status, r.outcome.message) == ("done", f"Scrolled to “{PLACE}”.")
    assert r.outcome.drawing is None and r.outcome.steps == 1 and len(r.model.prompts) == 1


def test_what_is_in_view_already_is_left_where_it_is():
    page = Page()
    r = cloud(page, last(to("Paragraph 8 about bread.")))
    assert not page.sent and r.outcome.message == "“Paragraph 8 about bread.” was in view already."
    assert r.outcome.status == "done"


def test_the_request_goes_on_when_more_is_asked():
    page = Page()
    r = cloud(page, to(PLACE), call("press_keys", keys="escape"), finish())
    assert page.sent[-1] == ("key", "escape") and r.outcome.steps == 2
    assert f"Scrolled to “{PLACE}”. Result: see the screen" in r.model.prompts[1]


def test_words_that_are_there_twice_are_told_and_other_words_may_be_tried():
    texts = [*TEXTS]
    texts[30] = texts[90] = "Rootbound Journal"
    page = Page(texts)
    r = cloud(page, last(to("Rootbound Journal")), last(to(PLACE)))
    assert "could not find it. Give words that are there only once" in r.model.prompts[1]
    assert (r.outcome.status, r.outcome.message) == ("done", f"Scrolled to “{PLACE}”.")


@pytest.mark.parametrize("answers", [
    [last(to("Sourdough")), finish()],
    [last(to("Sourdough")), call("answer", content="Sourdough was not found.", marks=[])],
    [last(to("Sourdough"))] * 3,  # the same again, until the agent ends it
    [last(to("", id=999)), finish()],  # a number that isn't on the list is a miss, not a broken answer
])
def test_a_place_not_found_is_never_done(answers):
    page = Page()
    r = cloud(page, *answers)
    assert not page.sent and r.outcome.status == "unverified"
    assert "I could not find" in r.outcome.message


def test_a_page_that_does_not_move_is_told():
    r = cloud(Page(reveals=False, wheel=False), last(to(PLACE)), finish())
    assert r.outcome.status == "unverified"
    assert r.outcome.message == f"I didn’t do anything. I could not scroll to “{PLACE}”."


def test_a_page_that_stops_short_is_told_and_not_done():
    page = Page(reveals=False)
    page.shift = lambda by, real=page.shift: real(by * 0.1)  # its wheel goes only a little of the way
    r = cloud(page, last(to(PLACE)), finish())
    assert page.top > 0 and not in_view(page) and r.outcome.status == "unverified"
    assert r.outcome.message == f"Tried to scroll to “{PLACE}”, but could not bring it into view."


def test_folded_text_is_to_be_opened_first():
    page = Page(folded=range(60, 64))
    page.top = 1700
    r = cloud(page, to(PLACE), finish())
    assert not page.sent and "Open it first" in r.model.prompts[1]
    assert r.outcome.status == "unverified" and "folded away" in r.outcome.message


@pytest.mark.parametrize("options", [{"max_actions": 0}, {"dry_run": True}])
def test_the_page_stays_when_an_action_would_not_be_allowed(options):
    page = Page()
    assert cloud(page, to(PLACE), **options).outcome.status == "unverified" and not page.sent


def test_a_stop_ends_it_before_the_next_move():
    page = Page(lands=1)
    page.during = lambda: page.stop.stop("esc")
    r = cloud(page, last(to(PLACE)))
    assert r.outcome.status == "stopped" and len(page.sent) == 1


@pytest.mark.parametrize("draws", [False, True])
def test_only_a_cloud_model_has_the_tool(draws):
    model, local = FakeModel(finish()), FakeModel(finish())
    cloud_run = run(Page(), model=model, host="model.test", draws=draws)
    run(Page(), model=local, draws=draws)
    assert "scroll_to_text" in str(cloud_run.model.schemas) and "scroll_to_text" in model.messages[0]["content"]
    assert "scroll_to_text" not in str(local.schemas) + local.messages[0]["content"]


def escape_does_something(page):
    """So that the key is seen to work."""
    def saved():
        page.more = {"window": "Saved"}
        return page.look()
    page.then[("key", "escape")] = saved
    return page


def marked(page, outcome):
    """The words of the lines of the page that have a mark."""
    return [page.texts[i] for m in outcome.drawing.marks for i in range(len(page.texts)) if page.place(i) == m.on]


@pytest.mark.parametrize("words", [PLACE, "Paragraph 8 about bread."])  # further down, and in view already
def test_highlight_marks_the_place(words):
    page = Page()
    r = cloud(page, last(to(words, highlight=True)))
    assert r.outcome.status == "done" and marked(page, r.outcome) == [words]
    assert r.outcome.message.endswith("Marked 1 thing on the screen.")


def test_a_highlight_waits_for_the_actions_after_it():
    page = escape_does_something(Page())
    r = cloud(page, to(PLACE, highlight=True), call("press_keys", keys="escape"), finish())
    assert r.outcome.status == "done" and marked(page, r.outcome) == [PLACE]
    assert "don't mark it again" in r.model.prompts[1]


def test_a_highlight_and_the_marks_of_an_answer_are_one_drawing():
    page = Page()
    both = shows(mark(words=PLACE, shape="box"), mark(words="Week 4: Trial shift."))
    r = cloud(page, to(PLACE, highlight=True), both)
    assert r.outcome.status == "done" and marked(page, r.outcome) == [PLACE, "Week 4: Trial shift."]


def test_what_a_later_action_moved_out_of_view_is_not_marked():
    page = Page()
    page.then[("key", "escape")] = lambda: page.shift(-page.top) or page.look()
    r = cloud(page, to(PLACE, highlight=True), call("press_keys", keys="escape"), finish())
    assert r.outcome.drawing is None and r.outcome.status == "unverified"
    assert f"I could not mark “{PLACE}”" in r.outcome.message


def test_a_miss_does_not_spoil_a_mark_that_needs_no_scrolling():
    page = escape_does_something(Page())
    seen = shows(mark(words="Paragraph 8 about bread."))
    r = cloud(page, call("press_keys", keys="escape"), to("Sourdough"), seen)
    assert r.outcome.status == "done" and marked(page, r.outcome) == ["Paragraph 8 about bread."]


def test_without_drawing_there_is_no_highlight():
    page = Page()
    r = run(page, last(to(PLACE, highlight=True)), host="model.test")
    assert r.outcome.status == "done" and r.outcome.drawing is None
    assert "highlight" not in str(r.model.schemas) and "highlight" not in r.model.messages[0]["content"].partition(
        prompt.NAMED_PLACES)[2]


def test_the_instructions_do_not_contradict_each_other():
    # A change to the wording of DRAWING must not leave scrolling a request to draw, or showing only a matter of marks.
    assert "scroll to something" not in prompt.DRAWING_CLOUD and "or scroll by itself)" not in prompt.DRAWING_CLOUD
    assert "scroll_to_text with highlight true" in prompt.DRAWING_CLOUD
    assert "ALWAYS include marks" not in prompt.DRAWING_CLOUD
    assert "answer with a mark on it at once" not in prompt.DRAWING_CLOUD
    assert "draws nothing" not in prompt.TEXT_TOOL_DRAWS
    assert prompt.NAMED_PLACES_DRAWS.count('"highlight": false') == 3


@pytest.mark.parametrize("later", [call("scroll", direction="down", screens=1, id=0),
                                   call("press_keys", keys="escape")])
def test_unrelated_success_does_not_clear_a_miss(later):
    r = cloud(escape_does_something(Page()), to("Reviews", highlight=True), later, finish())
    assert r.outcome.status == "unverified" and "Reviews" in r.outcome.message


def test_reused_text_node_is_not_highlighted():
    page = escape_does_something(Page())
    original = page.look_at

    def current(element):
        if element.name == PLACE and ("key", "escape") in page.sent:
            return element.rect, "Cookie settings"
        return original(element)

    page.look_at = current
    r = cloud(page, to(PLACE, highlight=True), call("press_keys", keys="escape"), finish())
    assert r.outcome.drawing is None and r.outcome.status == "unverified"


def test_a_pause_before_drawing_retries_without_repeating_the_action(monkeypatch):
    from jumpseat.agent.actions import marking
    from jumpseat.types import Paused

    original = marking._still_there
    attempts = []

    def interrupted(agent, now, marked):
        attempts.append(now)
        if len(attempts) == 1:
            raise Paused("paused")
        return original(agent, now, marked)

    monkeypatch.setattr(marking, "_still_there", interrupted)
    page = Page()
    r = cloud(page, last(to(PLACE, highlight=True)))
    assert r.outcome.status == "done" and marked(page, r.outcome) == [PLACE]
    assert len(attempts) == 2 and len(r.model.prompts) == 1


def test_visible_middle_of_a_long_passage_is_not_its_start():
    from test_reveal import VIEW

    from jumpseat.types import Rect, Written

    page = Page(reveals=False, wheel=False)
    original = page.written

    def tall(element, words="", last=False):
        if element.name == PLACE:
            return Written(tuple(Rect(VIEW.x, VIEW.y + i * 20, 200, 20) for i in range(-20, 30)), False)
        return original(element, words, last)

    page.written = tall
    r = cloud(page, last(to(PLACE)), finish())
    assert r.outcome.status == "unverified"


def test_an_absent_named_heading_cannot_be_replaced_by_an_unrelated_one():
    page = escape_does_something(Page())
    r = cloud(page, to("Reviews", highlight=True), to(PLACE, highlight=True),
              call("press_keys", keys="escape"), finish(), request="Highlight Reviews then press Escape")
    assert page.sent == [("key", "escape")]
    assert r.outcome.status == "unverified" and "Reviews" in r.outcome.message
    assert r.outcome.drawing is None


def test_a_named_site_that_occurs_twice_still_allows_retrying_with_its_title():
    texts = list(TEXTS)
    texts[30] = texts[90] = "Rootbound Journal"
    r = cloud(Page(texts), to("Rootbound Journal"), last(to(PLACE)), request="Go to Rootbound Journal")
    assert r.outcome.status == "done"


@pytest.mark.parametrize("request_text, guess, retry", [
    ("Highlight the part where they hire people for the team", "they hire people", last(to(PLACE, highlight=True))),
    ("Näytä kohta uusien työntekijöiden palkkaamisesta tähän tiimiin", "palkkaamisesta", shows(mark(words=PLACE, shape="box"))),
])
def test_a_description_is_not_the_name_of_the_passage(request_text, guess, retry):
    page = Page()
    r = cloud(page, to(guess, highlight=True), retry, request=request_text)
    assert r.outcome.status == "done" and marked(page, r.outcome) == [PLACE]


@pytest.mark.parametrize("said", ['Highlight the part that says "open positions" here', "scroll to open positions"])
def test_a_literal_destination_still_has_to_match(said):
    page = Page()
    r = cloud(page, to("Open positions"), shows(mark(words=PLACE)), request=said)
    assert r.outcome.status == "unverified" and r.outcome.drawing is None

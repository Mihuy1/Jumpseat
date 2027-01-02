"""“Again” and “a little more”, and what the next planning model learns of an Instant Action."""
from types import SimpleNamespace

import pytest
from fake import FakeDesktop, Watched, call, el, finish, run, screen
from test_instant_sites_tabs import APPS, browser
from test_reveal import VIEW, Page

from jumpseat.agent import memory as module
from jumpseat.agent.loop import Agent
from jumpseat.agent.memory import Memory
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Area, Element, Rect


@pytest.fixture(autouse=True)
def now(clock, monkeypatch):
    """`clock` for the waits of scrolling; this one for how long a Request is remembered."""
    now = SimpleNamespace(at=1000.0)
    monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: now.at))
    return now


@pytest.fixture
def talk():
    """Requests one after the other on the same page, each with an agent of its own, as in the app."""
    memory = Memory()
    desktop = Page()

    def talk(request, *answers, on=None, host="", **options):
        model = Watched(*(answers or [finish()]))
        model.host = host
        on = on or talk.desktop
        start = on.top if isinstance(on, Page) else 0
        r = run(on, model=model, request=request, memory=memory, **options)
        r.moved = (on.top - start) / VIEW.h if isinstance(on, Page) else 0
        return r

    talk.memory, talk.desktop = memory, desktop
    return talk


def near(moved, screens):
    return abs(moved - screens) <= 0.1


@pytest.mark.parametrize("first, more, again", [
    ("scroll down", "a little more", "again"), ("Vieritä alas", "vähän lisää", "uudestaan"),
    ("Scroll down", "Scroll a little bit more.", "again"),
    ("Skrolla ner", "lite till", "en gång till")])
def test_a_little_more_and_again(talk, first, more, again):
    assert near(talk(first).moved, 0.7)
    r = talk(more)
    assert near(r.moved, 0.25) and r.model.prompts == [] and r.outcome.instant
    r = talk(f"{again}.")  # the last eligible Action is the small one
    assert near(r.moved, 0.25) and r.model.prompts == []


@pytest.mark.parametrize("seconds, later, instant", [(120, 119, True), (120, 121, False), (10, 11, False)])
def test_within_the_window_only(talk, now, seconds, later, instant):
    talk.memory.seconds = seconds
    talk("scroll down")
    now.at += later
    r = talk("again")
    assert (not r.model.prompts) == instant and (r.moved > 0) == instant


def test_after_a_scroll_the_planning_model_chose(talk):
    talk("find the recipe", call("scroll", direction="down"), finish())
    r = talk("a little more")
    assert near(r.moved, 0.25) and r.model.prompts == []


@pytest.mark.parametrize("first, then", [("scroll to the top", "a little more"), ("scroll down", "go back again")])
def test_what_means_nothing_after_that(talk, first, then):
    talk(first)
    r = talk(then)
    assert r.moved == 0 and len(r.model.prompts) == 1


def test_another_page_service_or_blocked_list(talk):
    for changed in ({"on": Page(window="Elsewhere", window_key="Safari:2")}, {"host": "model.test"},
                    {"never": Never(sites=("mybank.example",))}):
        talk("scroll down")
        r = talk("again", **changed)
        assert r.moved == 0 and len(r.model.prompts) == 1, changed


def test_again_defers_when_a_sheet_replaces_an_in_page_dialog_with_the_same_caption(talk):
    assert talk("scroll down", on=Page(dialog="dialog", dialog_in_page=True)).outcome.instant
    r = talk("again", on=Page(dialog="dialog"))
    assert r.moved == 0 and len(r.model.prompts) == 1


def test_what_did_not_work_is_never_replayed(talk):
    stuck = Page(reveals=False, wheel=False)
    assert talk("scroll down", on=stuck).outcome.status == "unverified"
    stuck.sent.clear()
    r = talk("again", on=stuck)
    assert stuck.sent == [] and len(r.model.prompts) == 1


def test_the_planning_model_gets_what_was_done_and_not_the_words(talk):
    talk("Öö, tota, skrollaa alas.")
    r = talk("what did you do", call("answer", asked_to_know=True, content="I scrolled."))
    assert "What you did: “Scrolled down 0.7 screens in the main part.”" in r.model.given
    assert "It was finished." in r.model.given
    assert "skrollaa" not in r.model.given and "The user said" not in r.model.given


def test_a_request_that_had_to_wait_keeps_the_one_before_it(talk):
    talk("scroll down")
    waiting = Agent(talk.desktop, None, on_event=lambda _: None, confirm=lambda _: True, memory=talk.memory, host="")
    assert waiting.run("what was that").status == "needs_planner"
    assert near(talk("again").moved, 0.7)


def test_open_and_go_back_once_more():
    memory = Memory()
    apps = [AppRef("Bread", "test.bread")]
    opened = screen(app="Bread", app_id="test.bread", window="Loaf")
    desktop = FakeDesktop(screen(), {("open", "Bread"): opened}, apps=apps)
    for request, sent in (("open Bread", [("open", "Bread")]), ("again", [("open", "Bread")])):
        r = run(desktop, finish(), request=request, memory=memory)
        assert r.sent == sent and r.outcome.status == "done" and r.model.prompts == []

    def browser(title):
        back = Element(1, "button", "Back", Rect(10, 40, 28, 28))
        return screen(back, el(2, "text", title, page=True), areas=(Area("toolbar", (1,)), Area("main content", (2,))),
                      url=f"https://bread.test/{title}", address=Address.WEBSITE)

    pages = iter([browser("two"), browser("one")])
    desktop = FakeDesktop(browser("three"), {("click", "Back"): lambda: next(pages)})
    for request in ("go back", "again"):
        r = run(desktop, finish(), request=request, memory=memory)
        assert r.outcome.status == "done" and r.model.prompts == []
    assert desktop.sent == [("click", "Back")] * 2


@pytest.mark.parametrize("old,new", [
    ({"url": "https://example.test/#inbox"}, {"url": "https://example.test/#sent"}),
    ({"window": "Document 1"}, {"window": "Document 2"}),
])
def test_distinct_routes_and_numbered_documents_in_one_window(talk, old, new):
    first = screen(app="Finder", app_id="finder")
    after = screen(app="Bread", app_id="bread", **old)
    desktop = FakeDesktop(first, {("open", "Bread"): after}, apps=[AppRef("Bread", "bread")])
    assert talk("open Bread", on=desktop).outcome.status == "done"
    desktop.now = screen(app="Bread", app_id="bread", **new)
    desktop.sent.clear()
    r = talk("again", on=desktop)
    assert not r.sent and len(r.model.prompts) == 1 and not r.outcome.instant


def test_zero_seconds_disables_memory_even_with_a_frozen_clock(talk):
    talk.memory.seconds = 0
    talk("scroll down")
    r = talk("again")
    assert not r.moved and len(r.model.prompts) == 1 and "What you did" not in r.model.given


def test_instant_actions_have_places_of_their_own(talk, now):
    before, after = browser("Tom's bread", "Docs"), browser("Docs")
    closed = talk("close this tab", on=FakeDesktop(before, {("key", "cmd+w"): after}, apps=APPS), host="model.test")
    assert closed.outcome.instant and closed.outcome.status == "done"
    for request in ("one", "scroll down", "again", "scroll down", "two", "scroll up", "three", "scroll down", "four",
                    "five", "scroll up"):
        talk(request, host="model.test")
    now.at += 121
    r = talk("again", host="model.test")  # too late to do at once, but the planning model still knows them
    assert r.moved == 0 and len(r.model.prompts) == 1
    given = r.model.messages[1]["content"]
    told = [line for line in given.splitlines() if line.startswith(("The user said", "What you did: “"))]
    kinds = [next(w for w in ("one", "two", "three", "four", "five", "Tom's bread", "Scrolled down", "Scrolled up") if w in line)
             for line in told]
    assert kinds == ["Tom's bread", "one", "Scrolled down", "two", "Scrolled up", "three", "Scrolled down", "four", "five",
                     "Scrolled up"]
    assert "Pressed cmd+w to close the tab “Tom's bread”.”\nIt was finished." in given and "close this tab" not in given

    talk("scroll down", host="model.test")  # the sixth, and "again" was the sixth Request
    given = talk("what now", host="model.test").model.messages[1]["content"]
    assert "Tom's bread" not in given and "“one”" not in given and "“two”" in given and "“again”" in given
    now.at += 601
    assert "earlier_request" not in talk("what now", host="model.test").model.given


def test_no_places_means_no_instant_actions_either(talk):
    talk.memory.places = 0
    talk("one", host="model.test")
    talk("scroll down", host="model.test")
    r = talk("what now", host="model.test")
    assert "earlier_request" not in r.model.given
    talk("scroll down", host="model.test")
    assert talk("again", host="model.test").outcome.instant  # this doesn't involve the model


def test_again_is_only_the_very_last_request(talk):
    talk("scroll down", host="model.test")
    talk("what is 2 plus 2", host="model.test")
    r = talk("again", host="model.test")
    assert r.moved == 0 and len(r.model.prompts) == 1


@pytest.mark.parametrize("close", [call("press_keys", keys="cmd+w"), call("click", element="Tom's bread", id=21)])
def test_a_tab_the_planning_model_closed_is_told_by_name_too(talk, close):
    before, after = browser("Tom's bread", "Docs"), browser("Docs")
    r = talk("I don't need this one", close | {"request_complete": True}, host="model.test",
             on=FakeDesktop(before, {("key", "cmd+w"): after}, apps=APPS))
    assert r.outcome.message == "Pressed cmd+w."
    r = talk("open it again", host="model.test")
    assert "Pressed cmd+w to close the tab “Tom's bread”." in r.model.given

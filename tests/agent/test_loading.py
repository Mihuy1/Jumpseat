"""Waiting for a new page: as long as it is loading or hardly there, and never for the page that was there before."""
import json
import threading
import time
from dataclasses import replace

import pytest
from fake import Card, FakeDesktop, call, changed_screen, el, finish, run, screen

from jumpseat.agent.loop import (
    FILLING,
    LOADING,
    PART,
    THIN,
    Agent,
    _moved,
    _things,
    _unfilled,
)
from jumpseat.agent.trace import Trace
from jumpseat.desktop import macos_read
from jumpseat.desktop.macos_tree import Node
from jumpseat.never import Never
from jumpseat.types import MANY_TEXTS, Address, Area, Paused, Rect, Stopped

pytestmark = pytest.mark.real_wait
NEW = "https://site.test/results"


def page(n, url=NEW, loading=False, window="Results", first="Thing", **more):
    things = [el(i, "link", f"{first} {i}", page=True) for i in range(1, n + 1)]
    return screen(*things, url=url, window=window, address=Address.WEBSITE, loading=loading, **more)


OLD = page(20, "https://site.test/", window="Start", first="Old")


class Timed(FakeDesktop):
    """Shows each screen from its second on, once something was clicked. A callable makes a new one at each look."""

    def __init__(self, *shows, first=OLD):
        super().__init__(first)
        self.shows, self.began = shows, None

    def click(self, element, count=1):
        super().click(element, count)
        self.began = time.monotonic()

    def observe(self):
        if self.began is None:
            return self.now
        now = [s for at, s in self.shows if time.monotonic() - self.began >= at][-1]
        return now() if callable(now) else now


def settled(*shows, first=OLD, opening=False, enough=None):
    desktop = Timed(*shows, first=first)
    agent = Agent(desktop, None, on_event=lambda e: None, confirm=lambda q: False)
    desktop.click(first.elements[0])
    after = agent._settle(first, opening, enough=enough)
    return after, time.monotonic() - desktop.began


def test_one_look_that_is_enough_ends_the_wait():
    after, took = settled((0, page(30)), enough=lambda now: True)
    assert len(after.elements) == 30 and took < 0.35


def test_what_is_not_enough_waits_for_what_comes_later():
    focused = page(20, OLD.url, window="Start", first="Old")
    focused.elements[0].focused = True
    after, _ = settled((0, focused), (0.3, page(30)), enough=lambda now: now.url == NEW)
    assert after.url == NEW


def test_enough_still_waits_while_loading():
    after, took = settled((0, page(5, loading=True)), (0.6, page(30)), enough=lambda now: True)
    assert len(after.elements) == 30 and 0.5 < took < 1.2


def test_the_header_first_then_the_results():
    after, took = settled((0, page(5, loading=True)), (1.2, page(30)))
    assert len(after.elements) == 30 and took < 2


@pytest.mark.parametrize("accessibility", [True, False])
def test_the_old_page_shows_until_the_new_one_answers(accessibility):
    waiting = page(20, OLD.url, loading=accessibility, browser_loading=not accessibility, window="Start", first="Old")
    after, took = settled((0, waiting), (2.5, page(30, browser_loading=not accessibility)))
    assert after.url == NEW and took < 3.5


def test_a_page_that_never_finishes_but_has_a_lot():
    _, took = settled((0, page(30, loading=True)))
    assert PART <= took < PART + 0.8


@pytest.mark.parametrize("accessibility", [True, False])
def test_a_page_that_never_finishes_costs_nothing_afterwards(accessibility):
    first = page(30, loading=accessibility, browser_loading=not accessibility)
    changed = page(31, loading=accessibility, browser_loading=not accessibility)
    after, took = settled((0, changed), first=first)
    assert len(after.elements) == 31 and took < 0.8


def test_one_that_never_finishes_and_changes_all_over():
    ticks = iter(range(1000))
    _, took = settled((0, lambda: page(30, loading=True, first=f"Advert {next(ticks)}")))
    assert LOADING <= took < LOADING + 0.6


def test_one_that_is_there_at_once():
    assert settled((0, page(THIN)))[1] < 0.8


def test_a_script_that_fills_an_almost_empty_page():
    after, took = settled((0, page(5)), (0.8, page(30)))
    assert len(after.elements) == 30 and took < 1.8


def test_a_small_page_with_a_lot_of_text_goes_ahead():
    assert settled((0, page(5, texts=MANY_TEXTS)))[1] < 0.8


@pytest.mark.parametrize("things, texts", [(14, MANY_TEXTS - 1), (5, None)])
def test_one_with_little_text_waits_as_before(things, texts):
    assert FILLING <= settled((0, page(things, texts=texts)))[1] < FILLING + 0.8


def test_a_tab_that_was_open_already():
    def tabs(front, *names):
        return [el(50 + i, "tab", n + ("" if n == front else " - Memory usage - 90 MB"), selected=n == front)
                for i, n in enumerate(names)]

    first, then = page(20, "https://site.test/"), page(3)
    first = changed_screen(first, elements=first.elements + tabs("One", "One", "Two"))
    then = changed_screen(then, elements=then.elements + tabs("Two", "One", "Two"))
    assert settled((0, then), first=first)[1] < 0.8


@pytest.mark.real_time  # another thread interrupts a wait that is under way
@pytest.mark.parametrize("how, error", [("stop", Stopped), ("pause", Paused)])
def test_the_user_can_end_the_wait(how, error):
    desktop = Timed((0, page(5, loading=True)))
    agent = Agent(desktop, None, on_event=lambda e: None, confirm=lambda q: False)
    desktop.click(OLD.elements[0])
    threading.Timer(0.2, getattr(desktop.stop, how)).start()
    with pytest.raises(error):
        agent._settle(OLD, False)
    assert 0.15 < time.monotonic() - desktop.began < 0.8


def waited(tmp_path, *shows, url=NEW, acting=True, conceal=False, never=None):
    """What the trace says about one wait."""
    desktop = Timed(*shows)
    agent = Agent(desktop, None, on_event=lambda e: None, confirm=lambda q: False, **({"never": never} if never else {}))
    agent._trace = Trace(tmp_path)
    if conceal:
        agent._trace.conceal()
    if acting:
        agent._sent = time.monotonic()
        time.sleep(0.1)
    desktop.click(OLD.elements[0])
    agent._settle(OLD, False)
    agent._trace.close()
    return [json.loads(line) for line in agent._trace.path.read_text().splitlines()]


def test_nothing_about_a_blocked_place(tmp_path):
    assert waited(tmp_path, (0, page(30, texts=90)), never=Never(sites=("site.test",))) == []


def window(tooltip, *, in_page=""):
    place = Rect(0, 0, 100, 100)
    area = Node("AXWebArea", place, place, web=True, ref="page", kids=[Node("AXButton", place, place, help=in_page)])
    return [Node("AXWindow", place, place, kids=[Node("AXButton", place, place, title="Reload", help=tooltip), area])]


@pytest.mark.parametrize("tooltip, loaded, in_page, expected", [
    ("Reload this page", True, "", False), ("Reload this page", False, "", True),
    ("Stop loading this page", True, "", True), ("", None, "", None)])
def test_what_the_browser_says(monkeypatch, tooltip, loaded, in_page, expected):
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: loaded)
    assert macos_read.loading(window(tooltip, in_page=in_page)) is expected


def test_a_new_address_over_the_old_content_waits_and_then_says_so():
    def videos(url, *words):
        bar = [el(i, "link", f"{w} {i}", page=True) for i, w in enumerate(("Menu",) * 15 + words, 1)]
        old = [el(50 + i, "link", f"Video {i}", page=True) for i in range(5)]
        return screen(*bar, *old, url=url, address=Address.WEBSITE, loading=False, texts=30, areas=(
            Area("main content", tuple(e.id for e in old)), Area("top bar", tuple(e.id for e in bar))))

    after, took = settled((0, videos(NEW, "Idea", "Idea")), first=videos("https://site.test/"))
    assert FILLING <= took < FILLING + 0.8
    desktop = FakeDesktop(videos("https://site.test/"), {("click", "Menu 1"): after})
    r = run(desktop, call("click", id=1), finish())
    assert "The main content may still be loading" in r.model.prompts[1]


def test_unfilled_ignores_shrinking_old_results_sidebar_details_and_clocks():
    def view(url, names, role="link", side="before"):
        bar = [el(1, "link", "Side", page=True), el(2, "text", side, page=True)]
        main = [el(10 + i, role, name, page=True) for i, name in enumerate(names)]
        return screen(*bar, *main, url=url, address=Address.WEBSITE, loading=False, texts=35, areas=(
            Area("sidebar", (Card("Side", (side,), 1),)), Area("main content", tuple(e.id for e in main))))

    old = view("https://site.test/old", ["A", "B", "C"])
    assert _unfilled(old, view(NEW, ["A", "B"]))  # an old item going away is not new content
    assert not _unfilled(old, view(NEW, ["C", "A", "B"]))  # reordered is new
    assert _unfilled(old, view(NEW, ["A", "B", "C"], side="a long new detail inside the sidebar"))
    assert not _unfilled(old, view(NEW, ["Order confirmed"], role="text"))
    assert _unfilled(old, view(NEW, ["12:34"], role="text"))
    assert _unfilled(old, view(NEW, ["Loading…"], role="text"))


@pytest.mark.parametrize("until, url, least, most", [(2.0, NEW, 2.0, 2.7), (9, OLD.url, 2.3, 3.0)])
def test_the_moment_without_a_sign_while_the_pages_are_swapped(until, url, least, most):
    waiting, gap = (page(20, OLD.url, window="Start", first="Old", **says) for says in ({"browser_loading": True}, {"loading": None}))
    after, took = settled((0, waiting), (1.4, gap), (until, page(30)))
    assert after.url == url and least <= took < most


def test_things_with_the_same_name_have_not_moved():
    def feed(up, *more):
        posts = [replace(el(10 * i + n, role, name), rect=Rect(10, 200 * i + 30 * n - up, 90, 20))
                 for i in range(1, 4) for n, (role, name) in enumerate([("link", "Reply"), ("link", "Share"), ("text", "Offer")])]
        return screen(el(1, "button", "Menu"), *posts, *more)

    assert not _moved(feed(0), feed(0)) and not _moved(feed(0), feed(0, el(50, "link", "Reply"), el(51, "link", "Share")))
    assert _moved(feed(0), feed(120))


def shop(*more, button="\ue001 Add", enabled=True, focused=False, clock="10:00:00", field=False, text="Empty",
         price=("18.95 € -50%",)):
    clocks = el(2, "text", clock, page=True)
    clocks.rect = Rect(10, 60, 6 * len(clock), 20)  # its middle moves with its width
    return screen(el(1, "button", button, page=True, enabled=enabled, focused=focused, handle="add"), clocks,
                  el(3, "text", text, page=True), *[el(10 + i, "text", p, page=True) for i, p in enumerate(price)],
                  *[el(20 + i, "link", f"More {i % 2}", page=True) for i in range(4)], el(4, "textfield", "Code", page=True, focused=field), *more, url=OLD.url)


@pytest.mark.parametrize("things, comes, seen, least, most", [
    ({"focused": True, "clock": "9:59:11", "price": ("18.95 €", "-50%")}, 0.6, True, 0.6, 1.2),
    ({"focused": True, "enabled": False, "button": "\ue002 Add"}, 1.6, True, 1.6, 2.4),  # its icon changes too
    ({"focused": True, "enabled": False}, 9, False, 2.0, 2.5),
    ({"field": True}, 0.6, False, 0, 0.6), ({"text": "1 thing in the cart"}, 0.6, False, 0, 0.6)])
def test_what_is_no_reaction_to_a_click_yet(things, comes, seen, least, most):
    desktop = Timed((0, shop(**things)), (comes, shop(el(5, "link", "View cart", page=True), **things)), first=shop())
    waits = []

    def ticked():
        desktop.now = shop(clock="9:59:59")
        return call("click", id=1)

    def looked():
        waits.append(time.monotonic() - desktop.began)
        return finish()

    r = run(desktop, ticked, looked)
    assert ("View cart" in r.model.prompts[1]) is seen and least <= waits[0] < most


def test_what_changes_by_itself_is_known_per_page_and_a_late_change_is_forgotten():
    agent = Agent(FakeDesktop(OLD), None, on_event=lambda e: None, confirm=lambda q: False)
    agent._restless = []
    late = {"text": "1 thing in the cart"}
    for before, now in [("9:59:58", "9:59:59"), ("9:59:59", "10:00:00"), ("10:00:05", "10:00:06")]:
        agent._watch(shop(clock=before), shop(clock=now, **late))
        late = {}

    def reacted(a, b):
        return agent._reacted(None, True, a, b)

    assert reacted(shop(), shop(clock="10:00:07")) is False and reacted(shop(), shop(text="2 things in the cart"))
    assert agent._same_screen(_things(shop(clock="9:59:59")), _things(shop()))
    assert not agent._same_screen(_things(shop()), _things(shop(text="2 things in the cart")))
    elsewhere = [replace(shop(clock=c), url=NEW) for c in ("9:59:59", "10:00:00")]
    assert reacted(*elsewhere) and not agent._same_screen(*map(_things, elsewhere))


def test_a_button_that_was_off_for_a_moment_did_something():
    desktop = Timed((0, shop(enabled=False)), (0.8, shop()), first=shop())
    r = run(desktop, call("click", id=1), finish())
    assert r.outcome.status == "done" and "disabled for a moment" in r.model.prompts[1]

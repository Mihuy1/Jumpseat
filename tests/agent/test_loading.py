"""Waiting for a new page: as long as it is loading or hardly there, and never for the page that was there before."""
import threading
import time

import pytest
from fake import FakeDesktop, click, el, finish, run, screen

from openskydive.agent.loop import FILLING, LOADING, PART, THIN, Agent
from openskydive.desktop import macos_read
from openskydive.desktop.macos_tree import Node
from openskydive.types import Address, Paused, Rect, Stopped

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


def settled(*shows, first=OLD, opening=False):
    desktop = Timed(*shows, first=first)
    agent = Agent(desktop, None, on_event=lambda e: None, confirm=lambda q: False)
    desktop.click(first.elements[0])
    after = agent._settle(first, opening)
    return after, time.monotonic() - desktop.began


def test_the_header_first_then_the_results():
    after, took = settled((0, page(5, loading=True)), (1.2, page(30)))
    assert len(after.elements) == 30 and took < 2


def test_the_model_is_shown_the_results():
    r = run(Timed((0, page(5, loading=True)), (1, page(30))), click(1), finish())
    assert "Thing 30" in r.model.prompts[1] and r.outcome.status == "done"


def test_the_list_may_be_behind_the_word_loaded():
    after, _ = settled((0, page(20, loading=True)), (0.5, page(20)), (0.75, page(60)))
    assert len(after.elements) == 60


def test_the_old_page_shows_until_the_new_one_answers():
    waiting = page(20, OLD.url, loading=True, window="Start", first="Old")
    after, took = settled((0, waiting), (2.5, page(30)))
    assert after.url == NEW and took < 3.5


def test_a_page_that_never_finishes_with_only_a_header():
    after, took = settled((0, page(5, loading=True)))
    assert len(after.elements) == 5 and LOADING <= took < LOADING + 0.6


def test_a_page_that_never_finishes_but_has_a_lot():
    _, took = settled((0, page(30, loading=True)))
    assert PART <= took < PART + 0.8


def test_a_page_that_never_finishes_costs_nothing_afterwards():
    first = page(30, loading=True)
    changed = page(31, loading=True)
    after, took = settled((0, changed), first=first)
    assert len(after.elements) == 31 and took < 0.8


def test_one_that_keeps_changing():
    ticks = iter(range(1000))

    def clock():
        now = page(30)
        now.elements[0].name = f"It is {next(ticks)}"
        return now

    assert settled((0, clock))[1] < 0.8


def test_one_that_never_finishes_and_changes_all_over():
    ticks = iter(range(1000))
    _, took = settled((0, lambda: page(30, loading=True, first=f"Advert {next(ticks)}")))
    assert LOADING <= took < LOADING + 0.6


@pytest.mark.parametrize("opening", [False, True])
def test_one_that_is_there_at_once(opening):
    assert settled((0, page(THIN)), opening=opening)[1] < 0.8


def test_a_script_that_fills_an_almost_empty_page():
    after, took = settled((0, page(5)), (0.8, page(30)))
    assert len(after.elements) == 30 and took < 1.8


def test_a_small_page_waits_a_moment_only():
    assert FILLING <= settled((0, page(5)))[1] < FILLING + 0.8


def test_the_same_page_changed_by_a_script():
    small = page(4)
    after, took = settled((0, page(6)), first=small)
    assert len(after.elements) == 6 and took < 0.8
    assert settled((0, page(6, NEW + "#part")), first=small)[1] < 0.8


def test_a_browser_that_does_not_say():
    assert settled((0, page(5, loading=None)))[1] < 0.8


def test_a_tab_that_was_open_already():
    def tabs(front, *names):
        return [el(50 + i, "tab", n + ("" if n == front else " - Memory usage - 90 MB"), selected=n == front)
                for i, n in enumerate(names)]

    first, then = page(20, "https://site.test/"), page(3)
    first.elements += tabs("One", "One", "Two")
    then.elements += tabs("Two", "One", "Two")
    assert settled((0, then), first=first)[1] < 0.8


@pytest.mark.parametrize("how, error", [("stop", Stopped), ("pause", Paused)])
def test_the_user_can_end_the_wait(how, error):
    desktop = Timed((0, page(5, loading=True)))
    agent = Agent(desktop, None, on_event=lambda e: None, confirm=lambda q: False)
    desktop.click(OLD.elements[0])
    threading.Timer(1, getattr(desktop.stop, how)).start()
    with pytest.raises(error):
        agent._settle(OLD, False)
    assert 0.9 < time.monotonic() - desktop.began < 1.3


def window(tooltip, *, in_page=""):
    place = Rect(0, 0, 100, 100)
    area = Node("AXWebArea", place, place, web=True, ref="page", kids=[Node("AXButton", place, place, help=in_page)])
    return [Node("AXWindow", place, place, kids=[Node("AXButton", place, place, title="Reload", help=tooltip), area])]


@pytest.mark.parametrize("tooltip, loaded, in_page, expected", [
    ("Reload this page", True, "", False), ("Reload this page", False, "", True),
    ("Stop loading this page", True, "", True), ("", None, "", None), ("Seite neu laden", False, "", True),
    ("Reload this page", True, "Stop loading", False)])
def test_what_the_browser_says(monkeypatch, tooltip, loaded, in_page, expected):
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: loaded)
    assert macos_read.loading(window(tooltip, in_page=in_page)) is expected

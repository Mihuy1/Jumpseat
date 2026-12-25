"""Going to the bottom of a pretend page that loads more at its end: where it ends, what the user is told and what the model sees
next. All content is made up. The waits are in pretended time (the `clock` fixture)."""
from fake import call, el, finish, last, run
from test_reveal import TEXTS, VIEW, Page

from openskydive.agent import feeds


class Feed(Page):
    """Loads 40 more lines `delay` seconds after its end has come into view, `loads` times; None: without end. `esc`: the
    user presses Esc after so many seconds."""

    def __init__(self, clock, delay=0.0, loads=None, esc=None, **more):
        super().__init__(list(TEXTS), **more)
        self.clock, self.delay, self.left, self.since, self.loaded = clock, delay, loads, None, 0
        self.esc = None if esc is None else clock.now + esc

    def position(self, element, main=True):
        if self.esc is not None and self.clock.now >= self.esc:
            self.stop.stop()
        now = super().position(element, main)
        if not now.bottom or self.left == 0:
            self.since = None
        elif self.since is None:
            self.since = self.clock.now
        elif self.clock.now - self.since >= self.delay:
            self.since, self.loaded = None, self.loaded + 1
            self.left = None if self.left is None else self.left - 1
            for _ in range(40):
                self.texts.append(f"Post {len(self.texts)} about rye.")
                self.things.append(el(len(self.things) + 1, "text", self.texts[-1], page=True))
                self.things[-1].handle = object()
            now = super().position(element, main)
        return now


def to_bottom():
    return call("scroll_to", percent=100, id=0)


def test_a_feed_that_ends_is_followed_to_its_end(clock):
    page = Feed(clock, delay=0.3, loads=2)
    r = run(page, last(to_bottom()))
    assert page.loaded == 2 and page.position(None).bottom
    assert r.outcome.status == "done"
    assert r.outcome.message == ("Scrolled to the bottom of the main part. It loaded more on the way, then no more came: this is "
                                 "the end of what has loaded.")


def test_scrolling_by_screens_past_the_old_end_of_a_feed_does_not_overshoot(clock):
    page = Feed(clock, loads=1)
    page.top = start = page.position(None).below - 200
    r = run(page, last(call("scroll", direction="down", screens=2, id=0)))
    assert page.loaded == 1 and abs(page.top - start - 2 * VIEW.h) <= 60
    assert not [by for way, by in page.sent if way == "wheel" and by < 0]  # no overshoot that had to be taken back
    assert r.outcome.message == "Scrolled down 2 screens in the main part."


def test_an_endless_feed_stops_after_five_rounds_and_says_it_keeps_loading(clock):
    page = Feed(clock)
    r = run(page, to_bottom(), finish())
    assert len(page.sent) == 5 and clock.now < 6
    assert r.outcome.status == "done"
    assert "Scrolled to the bottom of the main part 5 times, and each time more loaded. It keeps loading more as it is scrolled" in r.model.prompts[1]


def test_a_slow_endless_feed_stops_at_the_time_limit(clock, monkeypatch):
    monkeypatch.setattr(feeds, "LIMIT", 2.0)
    page = Feed(clock, delay=0.4)
    r = run(page, last(to_bottom()))
    assert clock.now < 3 and 1 <= page.loaded < 5
    assert r.outcome.status == "done" and "It keeps loading more" in r.outcome.message


def test_esc_while_waiting_for_more_stops_at_once(clock):
    page = Feed(clock, delay=5, esc=0.8)  # after it got to the end, while it waits
    r = run(page, last(to_bottom()), finish())
    assert r.outcome.status == "stopped" and clock.now < 0.95
    assert page.loaded == 0 and len(r.model.prompts) == 1

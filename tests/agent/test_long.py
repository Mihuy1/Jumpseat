"""Many actions in a row: when they end, what is asked, what is told."""

import pytest
from fake import FakeDesktop, call, click, el, finish, last, run, screen

from jumpseat.types import Uncertain


def letters(text, submit=True):
    return call("type_keys", text=text, submit=submit)


def endless(*names):
    """Every click leads to a page that was not there before."""
    count = iter(range(1000))
    desktop = FakeDesktop(screen(*[el(i, "link", n) for i, n in enumerate(names, 1)]))

    def observe_next():
        return screen(*[el(i, "link", n) for i, n in enumerate(names, 1)], window=f"Page {next(count)}")

    desktop.then = {("click", n): observe_next for n in names}
    return desktop


def board(*rows, focus=None, **more):
    texts = [el(i, "text", r) for i, r in enumerate(rows, 1)]
    return screen(*texts, *([focus] if focus else []), window="Five Letters", **more)


# When it ends

def test_a_long_request_may_take_forty_actions():
    r = run(endless("Next"), *[click(1)] * 60)
    assert len(r.sent) == 40 and "40 actions" in r.outcome.message and r.outcome.status == "unverified"


def test_going_in_circles_ends():
    a, b = screen(el(1, "button", "A"), window="1"), screen(el(1, "button", "B"), window="2")
    r = run(FakeDesktop(a, {("click", "A"): b, ("click", "B"): a}), *[click(1)] * 30)
    assert [s[1] for s in r.sent] == ["A", "B", "A", "B"]
    assert "circles" in r.outcome.message and r.outcome.status == "unverified"
    assert "same screen before" in r.model.prompts[3] and "same screen before" not in r.model.prompts[2]


def test_a_clock_does_not_hide_a_circle():
    time = iter(range(1000))

    class Ticking(FakeDesktop):
        def observe(self):
            name = "A" if self.now.window == "1" else "B"
            return screen(el(1, "button", name), el(2, "text", f"12:{next(time):02}"), window=self.now.window)

    a, b = screen(window="1"), screen(window="2")
    r = run(Ticking(a, {("click", "A"): b, ("click", "B"): a}), *[click(1)] * 30)
    assert len(r.sent) <= 8 and "circles" in r.outcome.message


def test_pressing_plus_ten_times_is_no_circle():
    count = iter(range(1, 50))
    plus = FakeDesktop(screen(el(1, "button", "+"), el(2, "text", "0 apples")))
    plus.then = {("click", "+"): lambda: screen(el(1, "button", "+"), el(2, "text", f"{next(count)} apples"))}
    assert len(run(plus, *[click(1)] * 10, finish()).sent) == 10


# Stopping and pausing in the middle

def test_a_pause_in_the_middle_of_a_long_request():
    desktop = endless("Next")

    def touch():
        desktop.stop.pause(0.03)
        return click(1)

    r = run(desktop, *[click(1)] * 15, touch, *[click(1)] * 5, finish())
    assert len(r.sent) == 20 and r.outcome.status == "done" and "paused" in [e.kind for e in r.events]


# What is told and remembered

def test_what_went_wrong_early_is_still_told():
    desktop = endless("Next")
    first = desktop.then["click", "Next"]
    calls = []

    def unclear():
        calls.append(1)
        desktop.now = first()
        if len(calls) == 2:
            raise Uncertain("the app did not confirm")
        return desktop.now

    desktop.then = {("click", "Next"): unclear}
    r = run(desktop, *[click(1)] * 12, finish())
    assert r.outcome.message.endswith("Please check: clicked “Next”.")


# Letters without a field

GAME = board("1st letter, empty")


def test_a_word_is_one_action_and_asked_about_once():
    after = iter([board(f"guess {i}") for i in range(9)])
    r = run(FakeDesktop(GAME, {("key", "return"): lambda: next(after)}),
            letters("crane"), letters("pilot"), letters("mound"), finish())
    assert r.sent == [("type_keys", "crane"), ("key", "return"), ("type_keys", "pilot"), ("key", "return"),
                      ("type_keys", "mound"), ("key", "return")]
    assert len(r.asked) == 1 and "every key may be a command" in r.asked[0] and "crane" in r.asked[0]


def test_no_means_no():
    r = run(FakeDesktop(GAME), letters("crane"), allow=False)
    assert r.sent == [] and r.outcome.status == "stopped"


@pytest.mark.parametrize("second, place", [
    (letters("#", False), {}), (letters("pilot"), {"url": "https://other.example"}),
    (letters("pilot"), {"dialog": "Delete it?"}), (call("press_keys", keys="shift+i"), {}),
])
def test_a_yes_covers_only_letters_in_the_same_place(second, place):
    r = run(FakeDesktop(GAME, {("key", "return"): board("x", **place)}), letters("crane"), second, finish())
    assert len(r.asked) == 2


def test_a_yes_to_letters_does_not_cover_a_return_that_does_something_serious():
    send = board("x", focus=el(9, "button", "Send", focused=True))
    r = run(FakeDesktop(GAME, {("key", "return"): send}), letters("crane"), letters("pilot"), finish())
    assert len(r.asked) == 2 and "send" in r.asked[1]


@pytest.mark.parametrize("opened", [
    board("x", dialog="Delete 3 mails?"), board("x", focus=el(9, "textfield", "Search", focused=True)),
    board("x", focus=el(9, "button", "Delete", focused=True)),
    board("x", focus=el(9, "textfield", "", focused=True, secure=True, editable=False)), board("x", secure_input=True),
])
def test_no_return_into_what_the_letters_opened(opened):
    for mode in ("some", "nothing"):
        r = run(FakeDesktop(GAME, {("type_keys", "c"): opened}), letters("c"), finish(), mode=mode)
        assert r.sent == [("type_keys", "c")] and "did not press Return" in r.outcome.message


@pytest.mark.parametrize("now, status", [
    (board("x", focus=el(9, "textfield", "Password", focused=True, secure=True, editable=False)), "refused"),
    (board("x", secure_input=True), "refused"),
    (board("x", app="Terminal", app_id="com.apple.Terminal"), "refused"),
])
def test_letters_never_go_to_passwords_or_blocked_places(now, status):
    r = run(FakeDesktop(now), letters("crane"), mode="nothing")
    assert r.sent == [] and r.outcome.status == status


def test_letters_are_not_sent_when_a_field_took_the_keyboard_meanwhile():
    desktop = FakeDesktop(GAME)

    def allow():
        desktop.now = board("1st letter, empty", focus=el(9, "textfield", "To", focused=True))
        return True

    assert run(desktop, letters("crane"), finish(), allow=allow).sent == []


# Sliders

def slider(value, name="Volume", **more):
    more = {"low": 0.0, "high": 100.0} | more
    return screen(el(1, "slider", name, value=str(value), **more))


def slide(value):
    return call("set_slider", id=1, value=value)


@pytest.mark.parametrize("said, more, sent", [
    ("75%", {}, (75,)), ("40", {}, (40,)), ("50%", {"high": 1432.0}, (716,)),
    ("50%", {"low": -10.0, "high": 10.0}, (0,)),
    ("25%", {"low": None, "high": None}, (0.25, "share")),
])
def test_a_slider_is_set_in_one_action(said, more, sent):
    r = run(FakeDesktop(slider(30, **more), {("set_slider", "Volume", *sent): slider(75, **more)}), last(slide(said)))
    assert r.sent == [("set_slider", "Volume", *sent)]
    if "share" not in sent:
        assert (r.outcome.status, r.outcome.message) == ("done", f"Set “Volume” to {said}.") and len(r.model.prompts) == 1


@pytest.mark.parametrize("said, why", [("150%", "0 to 100"), ("120", "from 0 to 100"), ("louder", "a number")])
def test_a_slider_value_that_makes_no_sense(said, why):
    r = run(FakeDesktop(slider(30)), slide(said), finish())
    assert r.sent == [] and why in r.model.prompts[1]


def test_a_slider_that_does_something_serious_is_asked_about():
    r = run(FakeDesktop(slider(0, "Slide to pay")), slide("100%"), allow=False)
    assert r.sent == [] and "pay" in r.asked[0]


def test_unbounded_empty_numeric_slider_succeeds_and_reports_exact_value():
    before = slider("", "What is your age?", low=None, high=None)
    after = slider(25, "What is your age?", low=None, high=None)
    r = run(FakeDesktop(before, {("set_slider", "What is your age?", 25): after}), last(slide("25")))
    assert r.sent == [("set_slider", "What is your age?", 25)]
    assert (r.outcome.status, r.outcome.message) == ("done", "Set “What is your age?” to 25.")


def test_numeric_slider_failure_reports_tried_and_unverified():
    before = slider("", "What is your age?", low=None, high=None)

    def stays_empty():
        raise Uncertain("'What is your age?' is still empty")

    r = run(FakeDesktop(before, {("set_slider", "What is your age?", 25): stays_empty}), last(slide("25")), finish())
    assert r.outcome.status == "unverified"
    assert r.outcome.message == "Tried to set “What is your age?” to 25."
    assert "still empty" in r.model.prompts[1]


def test_clamped_numeric_slider_reports_actual_value_and_unverified():
    before = slider(30, "Age", low=18.0, high=89.0)
    clamped = slider(50, "Age", low=18.0, high=89.0)
    d = FakeDesktop(before, {("set_slider", "Age", 80): clamped})
    d.arrives = lambda to: 50.0
    r = run(d, last(slide("80")), finish())
    assert r.outcome.status == "unverified"
    assert r.outcome.message == "Tried to set “Age” to 80, but it is at 50."
    assert "it is at 50, not 80" in r.model.prompts[1]


def test_pause_while_a_slider_is_set():
    desktop = FakeDesktop(slider(30))

    def halfway():
        if desktop.sent.count(("set_slider", "Volume", 75)) == 1:
            desktop.now = slider(50)
            desktop.stop.pause(0.03)
            desktop.stop.check()
        return slider(75)

    desktop.then = {("set_slider", "Volume", 75): halfway}
    r = run(desktop, slide("75%"), slide("75%"), finish())
    assert len(r.sent) == 2 and "may be half done" in r.model.prompts[1] and "“Volume” to 75%" in r.outcome.message


# Numbers and names that don't fit

def test_the_thing_that_is_named_counts_when_the_number_is_of_something_else():
    page = screen(el(1, "button", "Tab search"), el(2, "link", "All cabins"))
    r = run(FakeDesktop(page), call("click", element="All cabins", id=1), finish())
    assert r.sent == [("click", "All cabins")]
    twice = screen(el(1, "button", "Tab search"), el(2, "link", "All cabins"), el(3, "link", "All cabins"))
    assert run(FakeDesktop(twice), call("click", element="All cabins", id=1), finish()).sent == [("click", "Tab search")]


def test_a_yes_to_a_serious_return_does_not_cover_later_letters():
    """Only a question that says so covers more letters."""
    send = board("1st letter, empty", focus=el(9, "button", "Send", focused=True))
    after = board("x", focus=el(8, "button", "Next", focused=True))
    r = run(FakeDesktop(send, {("key", "return"): after}), letters("crane"), letters("pilot"), finish())
    assert len(r.asked) == 2 and "send" in r.asked[0] and "every key" in r.asked[1]

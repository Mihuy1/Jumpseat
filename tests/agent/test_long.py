"""Many actions in a row: when they end, what is asked, what is told."""
import json

import pytest
from fake import FakeDesktop, FakeModel, call, click, el, finish, last, run, screen

from openskydive.agent import loop, prompt
from openskydive.agent.memory import Memory
from openskydive.model.client import Garbled, ModelError
from openskydive.never import Never
from openskydive.types import DesktopError, Kind, Uncertain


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


def test_going_back_several_pages_is_no_circle():
    pages = [screen(el(1, "link", "Next"), el(2, "link", "Back"), window=str(i)) for i in range(5)]
    at = [0]

    def go(by):
        at[0] += by
        return pages[at[0]]

    r = run(FakeDesktop(pages[0], {("click", "Next"): lambda: go(1), ("click", "Back"): lambda: go(-1)}),
            *[click(1)] * 4, *[click(2)] * 4, finish())
    assert len(r.sent) == 8 and r.outcome.status == "done"


def test_pressing_plus_ten_times_is_no_circle():
    count = iter(range(1, 50))
    plus = FakeDesktop(screen(el(1, "button", "+"), el(2, "text", "0 apples")))
    plus.then = {("click", "+"): lambda: screen(el(1, "button", "+"), el(2, "text", f"{next(count)} apples"))}
    assert len(run(plus, *[click(1)] * 10, finish()).sent) == 10


def test_different_actions_that_change_nothing_end():
    desktop = FakeDesktop(screen(*[el(i, "button", f"Button {i}") for i in range(1, 20)]))
    r = run(desktop, *[click(i) for i in range(1, 20)])
    assert len(r.sent) == loop.STUCK and "nothing changed" in r.outcome.message


def test_the_model_is_asked_whether_it_gets_anywhere():
    r = run(endless("Next"), *[click(1)] * 12, finish())
    assert "You have taken 10 steps" in r.model.prompts[10] and "You have taken" not in r.model.prompts[9]
    assert "thought may be longer" not in r.model.prompts[1]


def test_one_bad_answer_does_not_end_a_long_request():
    class Sometimes(FakeModel):
        bad = 1

        def complete(self, *args, **options):
            if len(self.prompts) == 2 and self.bad:
                self.bad -= 1
                raise Garbled("cut off")
            return super().complete(*args, **options)

    model = Sometimes(*[click(1)] * 4, finish())
    assert len(run(endless("Next"), model=model).sent) == 4
    model = Sometimes(*[click(1)] * 4)
    model.bad = 2
    r = run(endless("Next"), model=model)
    assert len(r.sent) == 2 and r.outcome.status == "failed" and "cut off" in r.outcome.message


def test_other_failures_of_the_model_are_not_asked_again():
    class Down(FakeModel):
        asked = 0

        def complete(self, *args, **options):
            self.asked += 1
            raise ModelError("no internet")

    model = Down()
    assert run(endless("Next"), model=model).outcome.status == "failed" and model.asked == 1


# Stopping and pausing in the middle

def test_stop_in_the_middle_of_a_long_request():
    desktop = endless("Next")

    def esc():
        desktop.stop.stop("esc")
        return click(1)

    r = run(desktop, *[click(1)] * 15, esc, *[click(1)] * 5)
    assert len(r.sent) == 15 and r.outcome.status == "stopped" and r.outcome.steps == 15


def test_a_pause_in_the_middle_of_a_long_request():
    desktop = endless("Next")

    def touch():
        desktop.stop.pause(0.03)
        return click(1)

    r = run(desktop, *[click(1)] * 15, touch, *[click(1)] * 5, finish())
    assert len(r.sent) == 20 and r.outcome.status == "done" and "paused" in [e.kind for e in r.events]


# What is told and remembered

def test_many_actions_are_told_shortly():
    memory = Memory()
    r = run(endless("Next", "More"), *[click(1)] * 20, click(2), finish(), memory=memory)
    assert r.outcome.message == "Did 21 actions: clicked 21 times. Last: clicked “Next”, then clicked “More”."
    kept = memory.take("", Never()).did
    assert kept.count("clicked “") == 4 and kept.endswith("clicked “More”.") and "21 actions" in kept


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


def test_earlier_actions_do_not_grow_without_end():
    answer = json.dumps({"thought": "t" * 600, "tool_call": {"tool_name": "type", "id": 1, "text": "x" * 500},
                         "request_complete": False})
    turns = [(answer, "r" * 500)] * 50
    said = prompt.messages("do it", turns, "screen")
    assert sum(len(m["content"]) for m in said[2:]) < 30_000  # of 60,000
    assert len(said) == 3 + 3 * 50 and "r" * 500 in said[-2]["content"]  # the newest is whole
    assert all(json.loads(m["content"]) for m in said if m["role"] == "assistant")
    few = prompt.messages("do it", [(answer, "r" * 500)] * 3, "screen")
    assert answer in few[3]["content"]


def test_the_state_of_a_board_is_readable_in_the_notes():
    row = "1st letter, C, correct; 2nd letter, R, absent; 3rd letter, A, present in another position; 4th letter, N, absent"
    r = run(FakeDesktop(board("empty"), {("key", "return"): board(row)}), letters("crane"), finish())
    assert row in r.model.prompts[1]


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


def test_approve_nothing_does_not_ask():
    r = run(FakeDesktop(GAME, {("key", "return"): board("x")}), letters("crane"), finish(), mode="nothing")
    assert len(r.sent) == 2 and r.asked == []


@pytest.mark.parametrize("second, place", [
    (letters("#", False), {}), (letters("e!", False), {}), (letters("pilot"), {"url": "https://other.example"}),
    (letters("pilot"), {"window_key": "Mail:2"}), (letters("pilot"), {"dialog": "Delete it?"}),
    (call("press_keys", keys="#"), {}), (call("press_keys", keys="shift+i"), {}),
])
def test_a_yes_covers_only_letters_in_the_same_place(second, place):
    r = run(FakeDesktop(GAME, {("key", "return"): board("x", **place)}), letters("crane"), second, finish())
    assert len(r.asked) == 2


def test_a_single_letter_key_is_asked_about_like_a_word():
    r = run(FakeDesktop(GAME, {("key", "e"): board("x")}), call("press_keys", keys="e"), finish())
    assert len(r.asked) == 1
    field = board("x", focus=el(9, "textfield", "Search", focused=True))
    for keys in ("e", "down", "cmd+c"):
        on = field if keys == "e" else GAME
        assert run(FakeDesktop(on), call("press_keys", keys=keys), finish()).asked == []


def test_a_yes_to_letters_does_not_cover_a_return_that_does_something_serious():
    send = board("x", focus=el(9, "button", "Send", focused=True))
    r = run(FakeDesktop(GAME, {("key", "return"): send}), letters("crane"), letters("pilot"), finish())
    assert len(r.asked) == 2 and "send" in r.asked[1]


@pytest.mark.parametrize("opened", [
    board("x", dialog="Delete 3 mails?"), board("x", focus=el(9, "textfield", "Search", focused=True)),
    board("x", focus=el(9, "button", "Delete", focused=True)), board("x", window_key="Mail:2"),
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


@pytest.mark.parametrize("text", ["", "x" * 31, "a\nb"])
def test_only_a_word_goes_without_a_field(text):
    r = run(FakeDesktop(GAME), letters(text), finish())
    assert r.sent == [] and "Not possible" in r.model.prompts[1]


def test_letters_are_refused_while_a_field_has_the_keyboard():
    r = run(FakeDesktop(board("x", focus=el(9, "textfield", "To", focused=True))), letters("crane"), finish())
    assert r.sent == [] and "“To” has the keyboard" in r.model.prompts[1] and r.asked == []


def test_letters_are_not_sent_when_a_field_took_the_keyboard_meanwhile():
    desktop = FakeDesktop(GAME)

    def allow():
        desktop.now = board("1st letter, empty", focus=el(9, "textfield", "To", focused=True))
        return True

    assert run(desktop, letters("crane"), finish(), allow=allow).sent == []


def test_letters_alone_never_end_a_request_unseen():
    r = run(FakeDesktop(GAME, {("key", "return"): board("x")}), last(letters("crane")), finish())
    assert len(r.model.prompts) == 2


# Sliders

def slider(value, name="Volume", **more):
    more = {"low": 0.0, "high": 100.0} | more
    return screen(el(1, "slider", name, value=str(value), **more))


def slide(value):
    return call("set_slider", id=1, value=value)


@pytest.mark.parametrize("said, more, sent", [
    ("75%", {}, (75,)), ("75 percent", {}, (75,)), ("40", {}, (40,)), ("50%", {"high": 1432.0}, (716,)),
    ("0.4", {"high": 1.0}, (0.4,)), ("50%", {"low": -10.0, "high": 10.0}, (0,)),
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


def test_only_sliders_can_be_set():
    both = screen(el(1, "slider", "Volume", value="3"), el(2, "button", "Mute"))
    r = run(FakeDesktop(both), finish())
    tools = {t["properties"]["tool_name"]["const"]: t for t in r.model.schemas[0]["properties"]["tool_call"]["anyOf"]}
    assert tools["set_slider"]["properties"]["id"] == {"enum": [1]}
    assert "set_slider" not in json.dumps(run(FakeDesktop(GAME), finish()).model.schemas)
    with pytest.raises(DesktopError):
        loop.slider_goal("3", both.elements[1])


@pytest.mark.parametrize("arrives, says, status", [
    (30, "Tried to set “Volume” to 75%, but it is at 30.", "unverified"),
    (80, "Tried to set “Volume” to 75%, but it is at 80.", "unverified"),
    (75.6, "Set “Volume” to 75% (it is at 75.6).", "done"),
    (None, "Set “Volume” to 75%, but could not check it.", "unverified"),
])
def test_it_is_told_where_a_slider_ended(arrives, says, status):
    desktop = FakeDesktop(slider(30), {("set_slider", "Volume", 75): slider(arrives or 31)})
    desktop.arrives = lambda to: arrives
    r = run(desktop, last(slide("75%")), finish())
    assert r.outcome.message.startswith(says) and r.outcome.status == status


def test_a_slider_that_does_something_serious_is_asked_about():
    r = run(FakeDesktop(slider(0, "Slide to pay")), slide("100%"), allow=False)
    assert r.sent == [] and "pay" in r.asked[0]


@pytest.mark.parametrize("stop", [True, False])
def test_stop_and_pause_while_a_slider_is_set(stop):
    desktop = FakeDesktop(slider(30))

    def halfway():
        if desktop.sent.count(("set_slider", "Volume", 75)) == 1:
            desktop.now = slider(50)
            desktop.stop.stop("esc") if stop else desktop.stop.pause(0.03)
            desktop.stop.check()
        return slider(75)

    desktop.then = {("set_slider", "Volume", 75): halfway}
    r = run(desktop, slide("75%"), slide("75%"), finish())
    if stop:
        assert r.outcome.status == "stopped" and len(r.sent) == 1
    else:
        assert len(r.sent) == 2 and "may be half done" in r.model.prompts[1] and "“Volume” to 75%" in r.outcome.message


def test_a_louder_slider_shows_in_the_notes():
    r = run(FakeDesktop(slider(30), {("set_slider", "Volume", 50): slider(50)}), slide("50"), finish())
    assert "“Volume” is at “50”" in r.model.prompts[1] and 'slider "Volume", value "30", range 0 to 100' in r.model.prompts[0]


# Numbers and names that don't fit

def test_the_thing_that_is_named_counts_when_the_number_is_of_something_else():
    page = screen(el(1, "button", "Tab search"), el(2, "link", "All cabins"))
    r = run(FakeDesktop(page), call("click", element="All cabins", id=1), finish())
    assert r.sent == [("click", "All cabins")]
    twice = screen(el(1, "button", "Tab search"), el(2, "link", "All cabins"), el(3, "link", "All cabins"))
    assert run(FakeDesktop(twice), call("click", element="All cabins", id=1), finish()).sent == [("click", "Tab search")]


def test_kinds_have_words():
    assert set(loop.DONE) == set(Kind) - {Kind.DONE, Kind.ASK}


def test_a_yes_to_a_serious_return_does_not_cover_later_letters():
    """Only a question that says so covers more letters."""
    send = board("1st letter, empty", focus=el(9, "button", "Send", focused=True))
    after = board("x", focus=el(8, "button", "Next", focused=True))
    r = run(FakeDesktop(send, {("key", "return"): after}), letters("crane"), letters("pilot"), finish())
    assert len(r.asked) == 2 and "send" in r.asked[0] and "every key" in r.asked[1]

"""What the review of the rebuild found. Each of these did the wrong thing before."""
import pytest
from fake import FakeDesktop, call, click, el, finish, run, screen

from openskydive.agent import approval
from openskydive.types import Action, Area, Item, Kind, Paused

TERMINAL = screen(el(1, "textarea", "shell", focused=True), app="Terminal", app_id="com.apple.Terminal")
MAIL = "https://mail.google.com/"
SEND = el(1, "button", "Send")


class Changing(FakeDesktop):
    """Shows something else from the nth look on."""

    def __init__(self, first, then, look):
        super().__init__(first)
        self.later, self.look, self.looks = then, look, 0

    def observe(self):
        self.looks += 1
        return self.later if self.looks >= self.look else self.now


def test_a_click_that_opens_a_terminal_is_not_typed_into():
    body = el(1, "textarea", "Body", value="Dear Anna")
    r = run(FakeDesktop(screen(body), {("click", "Body"): TERMINAL}),
            call("type", id=1, text="rm it", submit=True))
    assert r.sent == [("click", "Body")]


def test_a_spot_that_became_a_password_field_is_not_clicked():
    desktop = FakeDesktop(screen(el(1, "link", "Help")))

    def allow(_question):
        desktop.under = el(0, "textfield", "Password", secure=True)
        return True

    from fake import FakeModel

    from openskydive.agent.loop import Agent
    agent = Agent(desktop, FakeModel(call("look", target="Send"), finish()), on_event=lambda e: None, confirm=allow)
    agent.run("send it")
    assert desktop.sent == []


@pytest.mark.parametrize("mode", ["some", "nothing"])
def test_another_page_with_the_same_button(mode):
    here, there = screen(SEND, url=MAIL + "a"), screen(SEND, url=MAIL + "b")
    r = run(Changing(here, there, look=2), click(1), finish(), mode=mode)
    assert r.sent == []


def test_a_key_is_not_sent_to_another_field():
    one = screen(el(1, "textfield", "Search", focused=True), el(2, "textfield", "Name"))
    two = screen(el(1, "textfield", "Search"), el(2, "textfield", "Name", focused=True))
    assert run(Changing(one, two, look=2), call("press_keys", keys="return"), finish()).sent == []


def test_a_button_that_became_the_opener_still_asks():
    buy = el(1, "button", "Buy now")
    obs = screen(buy, areas=(Area("main", (Item("The new camera is here", (), 1),)),))
    assert approval.question(Action(Kind.CLICK, id=1), obs, buy)


def test_return_does_not_open_a_file():
    obs = screen(el(1, "textfield", "Address and search bar", value="file:///etc/passwd", focused=True))
    assert approval.blocked(Action(Kind.KEY, text="return"), obs)


@pytest.mark.parametrize("keys", ["meta+alt+delete", "super+option+backspace", "cmd+alt+delete"])
def test_every_name_of_a_key(keys):
    assert approval.question(Action(Kind.KEY, text=keys), screen(SEND))


def test_text_that_was_added_in_part_is_not_added_again():
    desktop = FakeDesktop(screen(el(1, "textarea", "Body", value="Dear Anna", focused=True)))

    def interrupted(text):
        desktop.sent.append(("type_text", text[:2]))
        desktop.stop.pause(0)
        raise Paused("paused")

    desktop.type_text = interrupted
    again = call("type", id=1, text="hello", submit=True)
    r = run(desktop, again, again, finish())
    assert desktop.sent == [("type_text", "he")] and "check what is there" in r.outcome.message


def test_a_return_that_was_not_pressed_is_not_claimed():
    field = el(1, "textfield", "Search")
    other = screen(el(1, "textfield", "Search", value="x"), el(9, "textfield", "Name", focused=True))
    r = run(FakeDesktop(screen(field), {("set_text", "Search", "x"): other}),
            call("type", id=1, text="x", submit=True), finish())
    assert r.sent == [("set_text", "Search", "x")]
    assert r.outcome.message == "Typed “x” into “Search”, but did not press Return."

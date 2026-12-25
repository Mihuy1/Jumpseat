"""The request before this one: known for a while, as background only."""
from types import SimpleNamespace

import pytest
from fake import FakeDesktop, Watched, call, click, el, finish, go_to, last, run, screen

from openskydive.agent import memory as module
from openskydive.agent.memory import Memory
from openskydive.agent.prompt import SYSTEM
from openskydive.never import Never
from openskydive.types import Address, AppRef

LIST = screen(el(1, "link", "First video"), el(2, "link", "Second video"), el(3, "button", "Send"))
VIDEO = screen(el(1, "button", "Pause"), window="First video")
THEN = {("click", "First video"): VIDEO}
NEVER = Never(("Discord",), ("mybank.example",), "~/config.toml")


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(at=1000.0)
    monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: now.at))
    return now


@pytest.fixture
def talk(clock):
    """Requests one after the other, each with an agent of its own, as in the app."""
    memory = Memory()

    def talk(request, *answers, desktop=None, host="", **options):
        model = Watched(*answers)
        model.host = host
        return run(desktop or FakeDesktop(LIST, THEN), model=model, request=request, memory=memory, **options)

    talk.memory = memory
    return talk


def told(r):
    """What the model got as the request."""
    return r.model.messages[1]["content"]


def test_the_next_request_knows_it_and_the_one_after_knows_only_that(talk):
    talk("play the first video", last(click(1)))
    r = talk("no, the other one", finish())
    before, new = told(r).split("The new request:\n")
    assert "“play the first video”" in before and "Clicked “First video”." in before
    assert "It was finished." in before and new == "no, the other one"
    assert r.model.messages[0]["content"] == SYSTEM and len(r.model.messages) == 3
    assert "first video”" not in told(talk("go back", finish()))


@pytest.mark.parametrize("later, known", [(119, True), (121, False)])
def test_gone_after_two_minutes(talk, clock, later, known):
    talk("play the first video", last(click(1)))
    clock.at += later
    assert ("earlier_request" in told(talk("the other one", finish()))) == known


def test_a_reply_to_a_question_of_ours(talk):
    talk("open the mail from Tom", call("ask", question="Which Tom?"))
    said = told(talk("Baker", finish()))
    assert "“open the mail from Tom”" in said and "You asked the user: “Which Tom?”" in said


def stopped(desktop):
    def answer():
        desktop.stop.stop("esc")
        return click(1)
    return answer


@pytest.mark.parametrize("before, reply", [
    (call("ask", question="Shall I send it?"), "yes"), (click(3), "yes, allow it")])
def test_it_is_never_an_approval(talk, before, reply):
    talk("send it", before, allow=False)
    r = talk(reply, click(3), allow=False)
    assert "earlier_request" in told(r) and len(r.asked) == 1 and r.sent == []


@pytest.mark.parametrize("request_text, answers", [
    ("type my password hunter2", [finish()]),
    ("what does it say", [call("answer", asked_to_know=True, content="Your PIN is 1234")]),
    ("log in", [call("type", id=4, text="hunter2", submit=False)])])
def test_nothing_is_kept_when_a_password_may_be_in_it(talk, request_text, answers):
    talk("play the first video", last(click(1)))
    secret = screen(*LIST.elements, el(4, "textfield", "Code", secure=True))
    talk(request_text, *answers, desktop=FakeDesktop(secret))
    assert "earlier_request" not in told(talk("again", finish()))


BANK = screen(el(1, "text", "HIDDEN"), window="HIDDEN", url="https://mybank.example/", address=Address.WEBSITE)


@pytest.mark.parametrize("answer", [
    go_to("my bank", "https://mybank.example")])
def test_a_refused_request_is_forgotten(talk, answer):
    apps = [AppRef("Discord", "com.hnc.Discord")]
    r = talk("open it", answer, desktop=FakeDesktop(LIST, apps=apps), never=NEVER)
    assert r.outcome.status == "refused" and talk.memory._kept is None


@pytest.mark.parametrize("end", [finish(), call("ask", question="What now?"),
                                 call("answer", asked_to_know=True, content="I can't see it.")])
def test_a_window_the_user_blocked_is_not_named(talk, end):
    first = talk("open the link", click(1), end, never=NEVER,
                 desktop=FakeDesktop(LIST, {("click", "First video"): BANK}))
    assert "mybank" in first.outcome.message  # the user is told
    r = talk("go on", finish(), never=NEVER)
    assert "Clicked “First video”" in told(r)
    assert not any(word in r.model.given for word in ("mybank", "HIDDEN", "never]", "own list"))


@pytest.mark.parametrize("first, then, known", [
    ("a.example", "a.example", True),
    ("", "a.example", False), ("a.example", "b.example", False)])
def test_only_for_the_service_that_heard_it(talk, first, then, known):
    talk("play the first video", last(click(1)), host=first)
    assert ("earlier_request" in talk("the other one", finish(), host=then).model.given) == known


def test_forgotten_when_the_blocked_list_changed(talk):
    talk("play the first video", last(click(1)))
    assert "earlier_request" not in talk("the other one", finish(), never=NEVER).model.given


@pytest.mark.parametrize("request_text, reply", [
    ("open login.mybank.example", click(99)),
    ("open Discord", None),
    ("where", call("answer", asked_to_know=True, content="Try My Bank.")),
    ("what now", call("ask", question="Open Discord?")),
    ("open this", last(click(1))),
    ("do it", click(2)),
])
def test_blocked_names_are_not_passed_on(talk, request_text, reply):
    desktop = FakeDesktop(screen(el(1, "link", "My Bank"), el(2, "button", "Send to Discord")))
    talk(request_text, reply or stopped(desktop), desktop=desktop, never=NEVER, allow=False)
    assert "earlier_request" not in told(talk("again", finish(), never=NEVER))


def test_a_numeric_site_is_private_too(talk):
    never = Never(sites=("192.168.1.1",))
    talk("open http://192.168.1.1/", finish(), never=never)
    assert "earlier_request" not in told(talk("again", finish(), never=never))


def test_secure_input_after_an_action_erases_the_request(talk, runs):
    desktop = FakeDesktop(LIST, {("click", "First video"): screen(secure_input=True)})
    talk("something private", click(1), finish(), desktop=desktop)
    assert "something private" not in next(runs.glob("*.jsonl")).read_text()
    assert "earlier_request" not in told(talk("again", finish()))


def test_a_word_on_the_screen_does_not_cost_the_log_and_the_memory(talk):
    page = screen(el(1, "button", "Pin message"), el(2, "link", "Forgot password?"))
    talk("read it", finish(), desktop=FakeDesktop(page))
    assert talk.memory._kept

"""The Requests before this one: known for a while, as background only. Holo gets the last one, a cloud model several."""
import json
from types import SimpleNamespace

import pytest
from fake import FakeDesktop, Watched, call, click, el, finish, go_to, last, run, screen
from test_reveal import Page

from jumpseat.agent import memory as module
from jumpseat.agent.memory import Memory
from jumpseat.agent.prompt import SYSTEM
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Stopped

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
    assert before == (  # measured with Holo in these words
        "<earlier_request>\nThe user said: “play the first video”\nWhat you did: “Clicked “First video”.”\n"
        "It was finished.\n</earlier_request>\nThat is over. Use it only to understand words like \"the other one\" or "
        "\"go back\" in the new request. Never repeat or continue it otherwise. ")
    assert new == "no, the other one"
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


@pytest.mark.parametrize("host", ["", "a.example"])
@pytest.mark.parametrize("before, reply", [
    (call("ask", question="Shall I send it?"), "yes"), (click(3), "yes, allow it")])
def test_it_is_never_an_approval(talk, before, reply, host):
    talk("send it", before, allow=False, host=host)
    r = talk(reply, click(3), allow=False, host=host)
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
    assert r.outcome.status == "refused" and talk.memory._last is None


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
    assert talk.memory._last


# --- Several, for a cloud model -------------------------------------------------------------------

CLOUD = "a.example"


def knows(r, *requests):
    """Exactly these, in this order."""
    said = [line.split("“", 1)[1][:-1] for line in told(r).splitlines() if line.startswith("The user said: ")]
    return said == [*requests]


def test_a_cloud_model_knows_the_last_five(talk, runs):
    desktop = FakeDesktop(LIST)
    talk("play the first video", last(click(1)), host=CLOUD)
    talk("how long is it", call("answer", content="Four minutes."), host=CLOUD)
    talk("open the mail from Tom", call("ask", question="Which Tom?"), host=CLOUD)
    talk("send it", click(3), allow=False, host=CLOUD)
    talk("play the second one", stopped(desktop), desktop=desktop, host=CLOUD)
    r = talk("no, the first", finish(), host=CLOUD)
    assert knows(r, "play the first video", "how long is it", "open the mail from Tom", "send it", "play the second one")
    before, new = told(r).split("The new request:\n")
    assert new == "no, the first"
    parts = before.split("</earlier_request>\n")
    for part, words in zip(parts, (
            ("Clicked “First video”.", "It was finished."), ("Your answer: “Four minutes.”",),
            ("You asked the user: “Which Tom?”",), ("The user did not allow this: ",), ("The user stopped it.",),
            ("Those are over", "Never repeat or continue them")), strict=True):
        assert all(w in part for w in words), part
    logged = [json.loads(line) for line in max(runs.glob("*.jsonl")).read_text().splitlines()]
    assert [e["text"] for e in logged if e["kind"] == "earlier"] == [told(r).removesuffix(new)]
    r = talk("go on", finish(), host=CLOUD)
    assert knows(r, "how long is it", "open the mail from Tom", "send it", "play the second one", "no, the first")


def test_each_is_forgotten_by_its_own_time(talk, clock):
    talk("play the first video", last(click(1)), host=CLOUD)
    clock.at += 400
    talk("play the second one", last(click(2)), host=CLOUD)
    clock.at += 199
    assert knows(talk("go back", finish(), host=CLOUD), "play the first video", "play the second one")
    clock.at += 2
    assert knows(talk("go back", finish(), host=CLOUD), "play the second one", "go back")


@pytest.mark.parametrize("request_text, answer", [
    ("what is on Discord", finish()), ("open it", go_to("my bank", "https://mybank.example")),
    ("type my password hunter2", finish())])
def test_one_that_is_not_kept_leaves_the_others(talk, request_text, answer):
    talk("play the first video", last(click(1)), host=CLOUD, never=NEVER)
    talk(request_text, answer, host=CLOUD, never=NEVER)
    assert knows(talk("go back", finish(), host=CLOUD, never=NEVER), "play the first video")


@pytest.mark.parametrize("changed", [{"host": "b.example"}, {"host": ""}, {"host": CLOUD, "never": NEVER}])
def test_another_service_or_blocked_list_clears_them_all(talk, changed):
    talk("play the first video", last(click(1)), host=CLOUD)
    talk("play the second one", last(click(2)), host=CLOUD)
    assert "earlier_request" not in talk("what is 2 plus 2", finish(), **changed).model.given
    assert knows(talk("go back", finish(), host=CLOUD))  # also not once it is changed back


def test_lower_places_and_known_apply_to_already_remembered_requests(talk, clock):
    talk("first", last(click(1)), host=CLOUD)
    clock.at += 120
    talk("second", last(click(2)), host=CLOUD)
    clock.at += 120
    talk("third", last(click(1)), host=CLOUD)
    clock.at += 60

    talk.memory.places = 2
    assert knows(talk("fourth", finish(), host=CLOUD), "second", "third")

    talk.memory.known = 90
    assert knows(talk("fifth", finish(), host=CLOUD), "third", "fourth")


def test_zero_requests_sends_nothing_from_before_while_again_still_works(talk):
    apps = [AppRef("Bread", "test.bread")]
    opened = screen(app="Bread", app_id="test.bread", window="Loaf")
    desktop = FakeDesktop(screen(), {("open", "Bread"): opened}, apps=apps)

    talk("play the first video", last(click(1)), host=CLOUD)
    talk.memory.places = 0
    assert "earlier_request" not in told(talk("no, the other one", finish(), host=CLOUD))

    # Even after an Instant Action, 0 Requests sends nothing to the model, while "again" still works.
    first = talk("open Bread", desktop=desktop, host=CLOUD)
    assert first.outcome.instant and first.sent == [("open", "Bread")]
    again = talk("again", desktop=desktop, host=CLOUD)
    assert again.outcome.instant and again.sent == [("open", "Bread")] and again.model.prompts == []
    assert "earlier_request" not in told(talk("what did you open", finish(), desktop=desktop, host=CLOUD))


# --- The model's own words: the Summary, or the last Note ----------------------------------------


def noted(answer, note):
    return answer | {"note": note}


def test_the_summary_goes_with_its_request_or_else_the_last_note(talk, runs):
    first = talk("play the first video", click(1), noted(call("finish", summary="Started the first."), "It plays."), host=CLOUD)
    talk("how long is it", noted(call("answer", content="Four minutes.", summary="Read its length."), "4:00."), host=CLOUD)
    talk("play the second one", noted(click(2), "Two are listed."), last(noted(click(1), "Opening the other one.")), host=CLOUD)
    desktop = FakeDesktop(LIST)
    talk("and the third", lambda: noted(stopped(desktop)(), "There is no third."), desktop=desktop, host=CLOUD)
    parts = told(talk("go back", finish(), host=CLOUD)).split("</earlier_request>\n")
    summary, note = "Your summary: ", "Your note from before the last action: "
    for part, words in zip(parts, (summary + "“Started the first.”", summary + "“Read its length.”",
                                   note + "“Opening the other one.”", note + "“There is no third.”"), strict=False):
        assert words in part and (summary in part) != (note in part), part
    assert "Started the first." in min(runs.glob("*.jsonl")).read_text()
    assert "Started" not in first.outcome.message + first.outcome.answer + "".join(e.text for e in first.events)


@pytest.mark.parametrize("answer", [
    call("finish", summary="Sent it on {}."), last(noted(click(1), "This is for {}."))])
@pytest.mark.parametrize("private", ["Discord", "the PIN 1234"])
def test_own_words_that_must_not_be_passed_on_drop_only_that_request(talk, answer, private):
    talk("play the first video", last(click(1)), host=CLOUD, never=NEVER)
    answer = json.loads(json.dumps(answer).replace("{}", private))
    talk("go on", click(2), answer, host=CLOUD, never=NEVER)
    assert knows(talk("go back", finish(), host=CLOUD, never=NEVER), "play the first video")


def test_the_summary_of_an_answer_that_was_sent_back_is_not_kept(talk):
    page = Page(folded=range(60, 64))
    page.top = 1700  # the end of the fold is in view
    mark = {"shape": "box", "on": {"id": 0, "words": "Recruitment process", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}
    answer = noted(call("answer", content="", marks=[mark], summary="Showed the process."), "It is on the page.")

    def esc():
        raise Stopped("esc")

    r = talk("show me the process", answer, esc, desktop=page, host=CLOUD, draws=True)
    assert "Open it first" in r.model.prompts[1] and r.outcome.status == "stopped"
    said = told(talk("go on", finish(), host=CLOUD))
    assert "Showed the process" not in said and "It is on the page." in said


def test_a_reply_after_an_instant_action_still_completes_the_question(talk):
    """What is opened may be only the start of what was asked for before."""
    desktop = FakeDesktop(LIST, {("open", "Bread"): screen(app="Bread", app_id="test.bread", window="Loaf")},
                          apps=[AppRef("Bread", "test.bread")])
    talk("play the first video", noted(call("ask", question="In which app?"), "Several apps have videos."), host=CLOUD)
    assert talk("scroll down", host=CLOUD).outcome.instant
    r = talk("Bread please", last(go_to("Bread")), finish(), desktop=desktop, host=CLOUD)
    assert "Your note: “Several apps" in told(r)  # written after what was done, not before it
    assert r.sent == [("open", "Bread")] and len(r.model.prompts) == 2

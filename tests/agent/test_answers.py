"""What the user asked to know is shown, and never taken for what was done."""
import json

import pytest
from fake import FakeDesktop, call, click, el, finish, last, run, screen

from jumpseat.types import DesktopError, Outcome
from jumpseat.ui import state as panel

LIST = screen(el(1, "link", "Mail from Tom"), el(2, "button", "Like"))
MAIL = screen(el(1, "text", "The ferry leaves at 9:40"), window="Mail from Tom")
TERMINAL = screen(app="Terminal", app_id="com.apple.Terminal")


def know(text):
    return call("answer", asked_to_know=True, content=text)


def test_an_answer_alone_is_a_success():
    o = run(FakeDesktop(LIST), know("It is  4.\n"), request="what's 2 plus 2").outcome
    assert (o.status, o.message, o.answer) == ("done", "", "It is 4.") and o.only_answered


@pytest.mark.parametrize("extra", [{"asked_to_know": False}])
def test_a_claim_without_an_action_is_not_repeated(extra):
    o = run(FakeDesktop(LIST), call("answer", content="Opened Reddit.", **extra)).outcome
    assert (o.status, o.message, o.answer) == ("unverified", "I didn’t do anything.", "")


def test_an_answer_after_an_action():
    r = run(FakeDesktop(LIST, {("click", "Mail from Tom"): MAIL}), click(1), know("A ferry at 9:40."))
    assert (r.outcome.status, r.outcome.message) == ("done", "Clicked “Mail from Tom”.")
    assert r.outcome.answer == "A ferry at 9:40." and not r.outcome.only_answered


def test_an_answer_does_not_hide_that_an_action_changed_nothing():
    o = run(FakeDesktop(LIST), click(2), know("You like it.")).outcome
    assert o.status == "unverified" and "could not see" in o.message and o.answer


def test_the_panel_says_why_to_check_and_not_what_was_done():
    mail = screen(el(2, "button", "Like"), window="Mail from Tom")
    o = run(FakeDesktop(LIST, {("click", "Mail from Tom"): mail}), click(1), click(2), finish()).outcome
    assert "Mail from Tom" in o.message
    shown = panel.finished(panel.started(panel.PanelState(), "like it"), o)
    assert (shown.title, shown.detail) == ("Please check", "I could not see that it changed anything.")
    # With nothing to add to an answer, the answer stands alone: an empty reason is not the message.
    o = Outcome("unverified", "Clicked “Like”.", steps=1, answer="Yes.", reason="")
    shown = panel.finished(panel.started(panel.PanelState(), "is it liked"), o)
    assert (shown.detail, shown.answer) == ("", "Yes.")


def test_a_question_while_a_blocked_window_is_in_front():
    o = run(FakeDesktop(TERMINAL), know("4")).outcome
    assert (o.status, o.answer) == ("done", "4") and "terminals" in o.message
    assert run(FakeDesktop(TERMINAL), finish()).outcome.status == "refused"
    o = run(FakeDesktop(LIST, {("click", "Like"): TERMINAL}), last(click(2)), know("4")).outcome
    assert (o.status, o.answer) == ("unverified", "4") and "terminals" in o.message


@pytest.mark.parametrize("fast_path", [False, True])
def test_cloud_finish_reports_verified_work(fast_path):
    desktop = FakeDesktop(LIST, {("click", "Mail from Tom"): MAIL})
    first = last(click(1)) if fast_path else click(1)
    r = run(desktop, first, last(finish()), host="model.test", request="Open the mail from Tom")
    assert (r.outcome.status, r.outcome.message, r.outcome.answer) == ("done", "Clicked “Mail from Tom”.", "")
    assert r.sent == [("click", "Mail from Tom")]
    assert len(r.model.prompts) == (1 if fast_path else 2)


def test_cloud_finish_cannot_claim_work_or_draw_anything():
    claim = last(call("finish", content="Opened Reddit.", marks=[{"shape": "box", "on": {"id": 1}}]))
    r = run(FakeDesktop(LIST), claim, host="model.test", draws=True, request="Click Like")
    o = r.outcome
    assert (o.status, o.message, o.answer, o.drawing, r.sent) == ("unverified", "I didn’t do anything.", "", None, [])


def finish_offered(model):
    """For every Decision, whether `finish` was in the schema. The reminder, if there is one, has to say the same."""
    out = []
    for shape, messages in zip(model.schemas, model.all_messages, strict=True):
        tools = {t["properties"]["tool_name"]["const"] for t in shape["properties"]["tool_call"]["anyOf"]}
        last = messages[-1]["content"]
        text = last if isinstance(last, str) else last[-1]["text"]
        reminder = text.split("</observation>")[1]
        assert "answer" in tools and bool(reminder) is (len(messages) > 3)
        assert ("use finish" in reminder) is ("finish" in tools and bool(reminder))
        out.append("finish" in tools)
    return out


def gone():
    raise DesktopError("the control moved")


@pytest.mark.parametrize("first, then", [
    (call("inspect_screen"), {}), (call("read_page"), {}), (click(2), {("click", "Like"): gone}),
], ids=["inspect_screen", "read_page", "failed"])
def test_cloud_finish_is_not_offered_before_an_action_has_run(first, then):
    desktop = FakeDesktop(LIST, {("click", "Mail from Tom"): MAIL, **then})
    r = run(desktop, first, click(1), last(finish()), host="model.test", request="Open the mail")
    assert finish_offered(r.model) == [False, False, True]
    assert r.outcome.message == "Clicked “Mail from Tom”."


def test_cloud_finish_is_offered_after_an_interrupted_action():
    def interrupted():
        desktop.stop.pause(0.03)
        desktop.stop.check()

    desktop = FakeDesktop(LIST, {("click", "Like"): interrupted})
    r = run(desktop, click(2), last(finish()), host="model.test", request="Click Like")
    assert finish_offered(r.model) == [False, True]
    assert r.outcome.status == "unverified" and "(interrupted)" in r.outcome.message


def test_cloud_answer_says_that_nothing_is_needed():
    r = run(FakeDesktop(LIST), last(call("answer", content="Mail is already open.")), host="model.test", request="Open Mail")
    assert (r.outcome.status, r.outcome.answer, r.sent) == ("done", "Mail is already open.", [])


def test_cloud_finish_cannot_override_a_failed_action():
    r = run(FakeDesktop(LIST), last(click(2)), last(finish()), host="model.test", request="Click Like")
    assert r.sent == [("click", "Like")] and len(r.model.prompts) == 2
    assert (r.outcome.status, r.outcome.answer) == ("unverified", "")
    assert "could not see" in r.outcome.message
    assert '"request_complete": true' not in r.model.prompts[-1]


def test_cloud_finish_cannot_reuse_verification_after_a_later_action_fails():
    def failed():
        raise DesktopError("the control moved")

    mail = screen(el(2, "button", "Mark unread"), window="Mail from Tom")
    desktop = FakeDesktop(LIST, {("click", "Mail from Tom"): mail, ("click", "Mark unread"): failed})
    r = run(desktop, click(1), click(2), last(finish()), host="model.test",
            request="Open the mail from Tom and mark it unread")
    assert "nothing was done: the control moved" in r.model.prompts[-1]
    assert (r.outcome.status, r.outcome.steps, r.outcome.answer) == ("unverified", 1, "")


def test_cloud_answer_can_follow_work_and_keeps_facts_separate():
    r = run(FakeDesktop(LIST, {("click", "Mail from Tom"): MAIL}), click(1),
            last(call("answer", content="A ferry at 9:40.")), host="model.test",
            request="Open the mail from Tom and tell me what it says")
    assert (r.outcome.status, r.outcome.message, r.outcome.answer) == (
        "done", "Clicked “Mail from Tom”.", "A ferry at 9:40."
    )


def test_empty_cloud_answer_is_retried():
    r = run(FakeDesktop(LIST), last(call("answer", content="", marks=[])),
            last(call("answer", content=0, marks=[])), host="model.test", draws=True, request="What is 4 minus 4?")
    assert len(r.model.prompts) == 2
    assert r.outcome.only_answered and r.outcome.answer == "0" and not r.sent


def test_cloud_answer_with_marks_does_not_hide_failed_action():
    mark = {"shape": "circle", "on": {"id": 2, "words": "", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}
    r = run(FakeDesktop(LIST), click(2), last(call("answer", content="Here it is.", marks=[mark])),
            host="model.test", draws=True, request="Click Like and show it")
    assert r.outcome.status == "unverified"
    assert r.outcome.answer == "Here it is."
    assert r.outcome.drawing is not None


def test_legacy_cloud_completion_text_cannot_become_a_factual_answer():
    claim = last(call("answer", asked_to_know=False, content="Clicked Like."))
    r = run(FakeDesktop(LIST), claim, last(finish()), host="model.test", request="Click Like")
    assert len(r.model.prompts) == 2 and not r.sent
    assert (r.outcome.status, r.outcome.answer) == ("unverified", "")


def test_the_answer_is_in_the_log_but_not_when_a_password_may_be_in_it(runs):
    run(FakeDesktop(LIST), know("It is FOUR"), request="what's 2 plus 2")
    log = next(runs.glob("*.jsonl"))
    assert json.loads(log.read_text().splitlines()[-1])["answer"] == "It is FOUR"
    log.unlink()
    o = run(FakeDesktop(LIST), know("It is HUNTER2"), request="what's the password in this note").outcome
    assert o.answer and "HUNTER2" not in next(runs.glob("*.jsonl")).read_text()


@pytest.mark.parametrize("reply", [know("Your PIN is 1234")])
def test_a_late_secret_erases_earlier_words_too(runs, reply):
    run(FakeDesktop(LIST), click(1), reply, request="read my note")
    log = next(runs.glob("*.jsonl")).read_text()
    assert "concealed" in log and all(word not in log for word in ("1234", "read my note", "Tom"))


def test_a_summary_that_overshoots_the_panel_ends_at_the_last_whole_sentence():
    fits = "The ferry runs daily. " * 28 + "They said “Even on Sunday.”"
    text = fits + " This last sentence is much too long to fit." * 4
    r = run(FakeDesktop(LIST), call("answer", content=text), host="model.test")
    assert r.outcome.answer == fits

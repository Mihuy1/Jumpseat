import pytest

from openskydive.types import Event, Outcome
from openskydive.ui import state as s
from openskydive.ui.panel_text import clean, soft

RUNNING = s.started(s.ready(s.PanelState()), "open the invoice")


def test_progress_shows_the_step_and_keeps_the_request():
    state = s.reduce(RUNNING, Event("action", "clicking “Save”"))
    assert (state.mode, state.heard, state.detail) == ("acting", "open the invoice",
                                                      "Clicking “Save”")


def test_late_progress_does_not_bring_a_finished_or_stopping_task_back():
    late = Event("action", "Clicking")
    for state in (s.ready(RUNNING), s.stopping(RUNNING), s.finished(RUNNING, Outcome("done", ""))):
        assert s.reduce(state, late) == state


@pytest.mark.parametrize("status, title", [
    ("done", "Done"), ("unverified", "Please check"), ("failed", "Couldn’t do it"),
    ("refused", "Not allowed"), ("stopped", "Stopped"), ("needs_user", "Needs you"),
    ("something new", "Couldn’t do it")])
def test_every_ending_has_its_own_words(status, title):
    assert s.finished(RUNNING, Outcome(status, "text")).title == title


def test_a_question_and_a_start_problem_stay_until_answered():
    assert s.finished(RUNNING, Outcome("needs_user", "Which one?")).lingers is None
    assert s.broken(RUNNING, "No internet").lingers is None


def test_countdown_rounds_up_and_ends_at_zero():
    state = s.confirm(RUNNING, "Send it?", now=10, timeout=25)
    assert [s.seconds_left(state, t) for t in (10, 34.5, 35, 99)] == [25, 1, 0, 0]


def test_hidden_and_reordering_characters_are_removed_from_quotes():
    assert clean("Pay \u202e5€\u200b\n now", 100) == "Pay 5€ now"
    assert clean("x" * 50, 10) == "x" * 9 + "…"


def test_long_words_can_wrap_without_changing_what_is_read():
    text = "see " + "a" * 60
    assert soft(text).replace("\u200b", "") == text
    assert "\u200b" in soft(text)


def test_a_pause_shows_and_ends_with_the_next_progress_but_never_hides_a_question():
    paused = s.reduce(RUNNING, Event("paused"))
    assert (paused.title, paused.running, paused.can_stop) == ("Paused", True, True)
    assert s.reduce(paused, Event("status", "Looking")).mode == "thinking"
    question = s.confirm(RUNNING, "Send it?", now=0, timeout=25)
    assert s.reduce(question, Event("paused")) == question


def test_an_answer_is_shown_apart_from_what_was_done():
    alone = s.finished(RUNNING, Outcome("done", "", answer="Opened Reddit."))
    assert (alone.title, alone.detail, alone.answer) == (s.ONLY_ANSWERED, "", "Opened Reddit.")
    after = s.finished(RUNNING, Outcome("done", "Clicked “Mail”.", steps=1, answer="a ferry."))
    assert (after.title, after.detail, after.answer) == ("Done", "Clicked “Mail”.", "Answer: a ferry.")
    assert alone.lingers > s.finished(RUNNING, Outcome("done", "")).lingers
    assert s.started(alone, "next").answer == ""


def test_what_takes_room_on_the_screen():
    ready = s.ready(s.PanelState())
    assert ready.hidden and not s.replace(ready, typing=True).hidden and not s.replace(ready, news=True).hidden
    small = [s.show(ready, s.Mode.LISTENING), s.show(ready, s.Mode.HEARING), RUNNING, s.stopping(RUNNING),
             s.reduce(RUNNING, Event("action", "Clicking")), s.reduce(RUNNING, Event("paused")),
             s.finished(RUNNING, Outcome("done", "Clicked “Save”.", steps=1)), s.finished(RUNNING, Outcome("stopped", "esc"))]
    assert all(state.small and not state.hidden for state in small)
    full = [s.confirm(RUNNING, "Send it?", 0, 25), s.broken(ready, "No internet"),
            *(s.finished(RUNNING, Outcome(status, "text")) for status in ("needs_user", "failed", "refused", "unverified")),
            s.finished(RUNNING, Outcome("done", "", answer="4"))]
    assert not any(state.small or state.hidden for state in full)


def test_longer_texts_stay_longer_and_a_mere_sign_hardly():
    def answer(length):
        return s.finished(RUNNING, Outcome("done", "", answer="x" * length)).lingers

    assert 5 <= answer(5) < answer(200) < answer(600) < 60
    assert s.finished(RUNNING, Outcome("done", "Clicked “Save”.")).lingers < 2
    assert s.finished(RUNNING, Outcome("failed", "No.")).lingers >= 10
    assert s.confirm(RUNNING, "Send it?", 0, 25).lingers is None

import pytest

from openskydive.types import Event, Outcome
from openskydive.ui import state as s
from openskydive.ui.panel_text import clean

RUNNING = s.started(s.ready(s.PanelState()), "open the invoice")


def test_late_progress_does_not_bring_a_finished_or_stopping_task_back():
    late = Event("action", "Clicking")
    for state in (s.ready(RUNNING), s.stopping(RUNNING), s.finished(RUNNING, Outcome("done", ""))):
        assert s.reduce(state, late) == state


@pytest.mark.parametrize("status, title", [
    ("unverified", "Please check"), ("something new", "Couldn’t do it")])
def test_every_ending_has_its_own_words(status, title):
    assert s.finished(RUNNING, Outcome(status, "text")).title == title


def test_a_question_and_a_start_problem_stay_until_answered():
    assert s.finished(RUNNING, Outcome("needs_user", "Which one?")).lingers is None
    assert s.broken(RUNNING, "No internet").lingers is None


def test_hidden_and_reordering_characters_are_removed_from_quotes():
    assert clean("Pay \u202e5€\u200b\n now", 100) == "Pay 5€ now"
    assert clean("x" * 50, 10) == "x" * 9 + "…"

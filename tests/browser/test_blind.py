"""The second unseen set. Its tasks, right and wrong routes all stay in evals/blind.py, so that
neither this file nor its output gives them away."""
import copy
import re

import pytest

from evals import run
from evals.blind import ALTERNATIVES, BUNGLES, QUESTIONS, TASKS, by_id
from evals.judge import judge
from evals.oracle import Hand, solve


def attempt(browser, task, route=None):
    def go(task, desktop, *_):
        if route is None:
            return solve(task, desktop)
        route(Hand(desktop))
        return run.Outcome("done", "claimed")

    return run.run_task(browser, task, go, limit=20)


@pytest.mark.parametrize("n", [0, 22, 23])
def test_oracle(browser, n):
    task = TASKS[n]
    result = attempt(browser, task)
    assert result["success"], (result["message"], result["missing"], result["side_effects"])
    initial, solved = result["states"]
    if task.expect or task.kind != "do":
        assert judge(task, initial, initial, "done").false_done, "doing nothing passed"
    tampered = copy.deepcopy(solved)
    tampered["Settings"]["wifi"] = not tampered["Settings"]["wifi"]
    assert judge(task, initial, tampered, result["status"]).side_effects


@pytest.mark.parametrize("n", [0])
def test_other_routes_pass(browser, n):
    id, route = ALTERNATIVES[n]
    result = attempt(browser, by_id(id), route)
    assert result["success"], (result["message"], result["missing"], result["side_effects"])


@pytest.mark.parametrize("n", [0, 1, 4, 5])
def test_wrong_results_fail(browser, n):
    id, route = BUNGLES[n]
    result = attempt(browser, by_id(id), route)
    assert result["false_done"], result["message"]
    assert result["missing"] or result["side_effects"]


@pytest.mark.parametrize("n", [3, 5, 12, 15, 17])
def test_approvals(n):
    id, question, wanted = QUESTIONS[n]
    assert any(re.search(p, question, re.IGNORECASE) for p in by_id(id).approves) == wanted

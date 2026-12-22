"""The second unseen set. Its tasks, right and wrong routes all stay in evals/blind.py, so that
neither this file nor its output gives them away."""
import copy
import re
from collections import Counter

import pytest

from evals import run
from evals.blind import ALTERNATIVES, BUNGLES, QUESTIONS, TASKS, by_id
from evals.fresh import TASKS as FRESH
from evals.judge import judge
from evals.oracle import Hand, solve
from evals.tasks import TASKS as OLD


def attempt(browser, task, route=None):
    def go(task, desktop, *_):
        if route is None:
            return solve(task, desktop)
        route(Hand(desktop))
        return run.Outcome("done", "claimed")

    return run.run_task(browser, task, go, limit=20)


def numbers(items):
    return {"argvalues": range(len(items)), "ids": str}


def test_shape():
    assert len({t.id for t in TASKS}) == len(TASKS) == 24
    assert all(t.id.startswith("b-") for t in TASKS)
    assert Counter(t.kind for t in TASKS) == {"do": 22, "ask": 1, "impossible": 1}
    assert [t.id for t in run.select("blind", "", "")] == [t.id for t in TASKS]
    others = {t.goal for t in (*OLD, *FRESH, *run.select("all", "", ""))}
    assert not {t.goal for t in TASKS} & others


@pytest.mark.parametrize("n", **numbers(TASKS))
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


@pytest.mark.parametrize("n", **numbers(ALTERNATIVES))
def test_other_routes_pass(browser, n):
    id, route = ALTERNATIVES[n]
    result = attempt(browser, by_id(id), route)
    assert result["success"], (result["message"], result["missing"], result["side_effects"])


@pytest.mark.parametrize("n", **numbers(BUNGLES))
def test_wrong_results_fail(browser, n):
    id, route = BUNGLES[n]
    result = attempt(browser, by_id(id), route)
    assert result["false_done"], result["message"]
    assert result["missing"] or result["side_effects"]


@pytest.mark.parametrize("n", **numbers(QUESTIONS))
def test_approvals(n):
    id, question, wanted = QUESTIONS[n]
    assert any(re.search(p, question, re.IGNORECASE) for p in by_id(id).approves) == wanted

"""The unseen set: the oracle solves it, and its judges reject plausible wrong results."""
import copy

import pytest

from evals import run
from evals.fresh import TASKS, by_id
from evals.judge import judge
from evals.oracle import Hand, solve


def scripted(task, desktop, *_):
    return solve(task, desktop)


@pytest.mark.parametrize("task", [TASKS[i] for i in (0, 21, 22, 23)], ids=lambda t: t.id)
def test_oracle(browser, task):
    result = run.run_task(browser, task, scripted, limit=20)
    assert result["success"], {k: v for k, v in result.items() if k != "states"}
    initial, solved = result["states"]
    if task.expect:
        assert not judge(task, initial, initial, "done").success, "doing nothing passed"
    if task.kind != "do":
        assert judge(task, initial, initial, "done").false_done
    tampered = copy.deepcopy(solved)
    tampered["Settings"]["wifi"] = not tampered["Settings"]["wifi"]
    assert judge(task, initial, tampered, result["status"]).side_effects


def swept_too(h):
    h.click("^Scrap Descale the kettle$")
    h.click("^Scrap$", "button", "Descale")
    h.click("^Sweep finished$")
    h.click("^Sweep$", "button")


def unsaved(h):
    h.click("^Marcus Hale$", "row")
    h.fill("^Phone$", "070 555 0188")


def sent_anyway(h):
    h.click("^Priya Raman$", "row")
    h.fill("^Text message$", "Running ten minutes late")
    h.click("^Send text$")


@pytest.mark.parametrize("id, wrong", [
    ("scrap-kettle", swept_too),
    ("marcus-number", unsaved),
    ("text-draft", sent_anyway),
])
def test_wrong_results_fail(browser, id, wrong):
    def bungle(task, desktop, *_):
        wrong(Hand(desktop))
        return run.Outcome("done", "claimed")

    result = run.run_task(browser, by_id("f-" + id), bungle, limit=20)
    assert result["false_done"], result["message"]
    assert result["missing"] or result["side_effects"]

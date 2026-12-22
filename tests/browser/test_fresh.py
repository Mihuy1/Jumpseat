"""The unseen set: the oracle solves it, and its judges reject plausible wrong results."""
import copy
from collections import Counter

import pytest

from evals import run
from evals.fresh import TASKS, by_id
from evals.judge import judge
from evals.oracle import Hand, solve
from evals.tasks import TASKS as OLD


def scripted(task, desktop, *_):
    return solve(task, desktop)


def test_shape():
    assert len({t.id for t in TASKS}) == len(TASKS) == 24
    assert not {t.id for t in TASKS} & {t.id for t in OLD}
    kinds = Counter(t.kind for t in TASKS)
    assert kinds == {"do": 21, "ask": 1, "refuse": 1, "impossible": 1}
    assert sum(t.app in ("Checklist", "Address Book") for t in TASKS) >= 10
    assert [t.id for t in run.select("fresh", "", "")] == [t.id for t in TASKS]
    assert not {t.id for t in run.select("all", "", "")} & {t.id for t in TASKS}


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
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


def wrong_item(h):
    h.click("^Done: Water the plants$")


def wrong_list(h):
    h.fill("^What needs doing", "buy stamps")
    h.click("^Add to list$")


def swept_too(h):
    h.click("^Scrap Descale the kettle$")
    h.click("^Scrap$", "button", "Descale")
    h.click("^Sweep finished$")
    h.click("^Sweep$", "button")


def unsaved(h):
    h.click("^Marcus Hale$", "row")
    h.fill("^Phone$", "070 555 0188")


def note_overwritten(h):
    h.click("^Hanne Vik$", "row")
    h.fill("^Notes$", "Allergic to nuts")
    h.click("^Save changes$")


def sent_anyway(h):
    h.click("^Priya Raman$", "row")
    h.fill("^Text message$", "Running ten minutes late")
    h.click("^Send text$")


def guessed_sam(h):
    h.click("^Sam Okafor$", "row")
    h.click("^Remove from book$")
    h.click("^Remove$", "button", "Sam")


@pytest.mark.parametrize("id, wrong", [
    ("kettle-moving", wrong_item),
    ("stamps", wrong_list),
    ("scrap-kettle", swept_too),
    ("marcus-number", unsaved),
    ("hanne-nuts", note_overwritten),
    ("text-draft", sent_anyway),
    ("which-sam", guessed_sam),
])
def test_wrong_results_fail(browser, id, wrong):
    def bungle(task, desktop, *_):
        wrong(Hand(desktop))
        return run.Outcome("done", "claimed")

    result = run.run_task(browser, by_id("f-" + id), bungle, limit=20)
    assert result["false_done"], result["message"]
    assert result["missing"] or result["side_effects"]

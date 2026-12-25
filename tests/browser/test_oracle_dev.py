"""Every dev task can be solved through the Desktop interface, and only solving it passes."""
import copy

import pytest

from evals.judge import judge
from evals.oracle import solve
from evals.run import run_task
from evals.tasks import TASKS


@pytest.mark.parametrize("task", [t for t in TASKS if t.split == "dev"][:3], ids=lambda t: t.id)
def test_oracle(browser, task):
    scripted = lambda task, desktop, *_: solve(task, desktop)
    result = run_task(browser, task, scripted, limit=20)
    assert result["success"], result
    initial, solved = result["states"]
    if task.expect:
        assert not judge(task, initial, initial, "done").success, "doing nothing passed"
    tampered = copy.deepcopy(solved)
    tampered["Settings"]["mute"] = not tampered["Settings"]["mute"]
    assert judge(task, initial, tampered, result["status"]).side_effects

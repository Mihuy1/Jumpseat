import re
import statistics
import time

import pytest
from decide_cases import CASES as DECIDE
from goal_cases import CASES as GOALS

from openskydive.agent import goal
from openskydive.agent.decide import decide
from openskydive.agent.safety import Policy
from openskydive.types import Kind

pytestmark = pytest.mark.model


def report(name, rows):
    for ok, seconds, text in rows:
        print(f"\n{'ok ' if ok else 'BAD'} {seconds:.2f}s {text}", end="")
    right, times = sum(r[0] for r in rows), [r[1] for r in rows]
    print(
        f"\n{name}: {right}/{len(rows)}, median {statistics.median(times):.2f} s, "
        f"max {max(times):.2f} s"
    )
    return right / len(rows)


def test_goals(model, held):
    rows = []
    for case in (c for c in GOALS if c.held == held):
        begun = time.monotonic()
        try:
            steps = [str(s) for s in goal.translate(case.request, model)[0]]
        except ValueError as e:
            steps = [str(e)]
        rest = list(steps)
        for line in case.lines:
            if hit := next((s for s in rest if re.fullmatch(line, s, re.IGNORECASE)), None):
                rest.remove(hit)
            else:
                rest.append(f"missing {line}")
        rows.append((not rest, time.monotonic() - begun, f"{case.request} -> {steps}"))
    assert report("goals", rows) >= 0.6


def test_next_action(model, held):
    rows = []
    for case in (c for c in DECIDE if c.held == held):
        begun = time.monotonic()
        d = decide(case.parsed, case.obs, [], [], [], Policy(case.request), model)
        target = (
            d.element.name
            if d.element
            else "none"
            if d.action and d.action.kind == Kind.LOOK
            else str(d.action)
        )
        ok = target in case.right
        if ok and target == "Add":  # three rows share this name
            ok = d.element.context.endswith("kettle")
        rows.append((ok, time.monotonic() - begun, f"{case.step} -> {target}"))
    assert report("next action", rows) >= 0.6

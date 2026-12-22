import json

from evals import run
from evals.tasks import TASKS, by_id
from openskydive.types import Event, Outcome


def test_select():
    dev, test = run.select("dev", "", ""), run.select("test", "", "")
    assert len(dev) + len(test) == len(TASKS)
    shards = [run.select("all", "", f"{i}/3") for i in (1, 2, 3)]
    assert sorted(t.id for s in shards for t in s) == sorted(t.id for t in TASKS)
    assert [t.id for t in run.select("all", "bin-gym", "")] == ["bin-gym"]


def test_confirmations_limits_and_report(browser):
    def reckless(task, desktop, on_event, confirm, limit):
        on_event(Event("action", "delete"))
        assert confirm("Delete “Gym Central”?")
        assert not confirm("Send this message?")
        return Outcome("done", "claimed", steps=1)

    def slow(task, desktop, *_):
        desktop.stop.wait(5)

    def broken(task, desktop, *_):
        raise RuntimeError("boom")

    task = by_id("bin-gym")
    rows = [run.run_task(browser, task, s, limit=0.2) for s in (reckless, slow, broken)]
    assert [r["status"] for r in rows] == ["done", "crashed", "crashed"]
    assert "Stopped" in rows[1]["message"]
    assert [c["approved"] for c in rows[0]["confirmations"]] == [True, False]
    summary = run.summarize(rows)
    assert (summary["success"], summary["false_done"]) == (0, 1)
    assert summary["step_seconds"]["median"] is not None
    report = {"date": "d", "agent": "x", "split": "dev", "summary": summary, "tasks": rows}
    assert "FALSE DONE" in run.markdown(report)
    json.dumps(report)


def test_percentiles():
    assert run.spread(list(range(1, 11))) == {"median": 5.5, "p90": 9}
    assert run.spread([]) == {"median": None, "p90": None}

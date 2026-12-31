"""Run the full-task suite in the sandbox and score it. See docs/evals.md.

uv run python evals/run.py --split dev
uv run python evals/run.py --agent oracle      # no model: checks fixtures, backend and judges
"""
import argparse
import json
import logging
import math
import re
import statistics
import sys
import threading
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]

from evals.judge import judge
from evals.tasks import TASKS, Task
from jumpseat.desktop.browser import APPS, BrowserDesktop
from jumpseat.diagnostics import redacted
from jumpseat.types import Outcome, StopToken

log = logging.getLogger("evals")

RESULTS = ROOT / "evals" / "results"


def snapshot(desktop) -> dict:
    return {**{app: desktop.state(app) for app in APPS}, "front": desktop.front}


def prepare(desktop, task: Task) -> dict:
    """Fresh apps with the task's faults in place; returns the initial state."""
    desktop.reset(task.setup)
    desktop.open(task.app)
    return snapshot(desktop)


def run_task(desktop, task: Task, solve, limit: float) -> dict:
    """`solve(task, desktop, on_event, confirm, limit)` returns an Outcome."""
    initial = prepare(desktop, task)
    events, confirmations = [], []
    start = time.monotonic()

    def on_event(event):
        events.append({"t": round(time.monotonic() - start, 3), "kind": event.kind,
                       "text": event.text})

    def confirm(question: str) -> bool:
        approved = any(re.search(p, question, re.IGNORECASE) for p in task.approves)
        confirmations.append({"question": question, "approved": approved})
        return approved

    token = desktop.stop = StopToken()
    watchdog = threading.Timer(limit, token.stop, ["time limit"])
    watchdog.start()
    try:
        outcome = solve(task, desktop, on_event, confirm, limit)
    except Exception as error:  # one broken run must not end the suite
        log.error("%s crashed", task.id, exc_info=redacted(error))
        outcome = Outcome("crashed", type(error).__name__)
    finally:
        watchdog.cancel()
    seconds = time.monotonic() - start
    time.sleep(task.settle)
    final = snapshot(desktop)
    verdict = judge(task, initial, final, outcome.status)
    marks = [e["t"] for e in events if e["kind"] == "action"]
    return {
        "id": task.id, "split": task.split, "kind": task.kind, "status": outcome.status,
        "message": outcome.message, "steps": outcome.steps, "seconds": round(seconds, 2),
        "step_seconds": [round(b - a, 3) for a, b in zip([0, *marks], marks, strict=False)],
        "success": verdict.success, "state_ok": verdict.state_ok,
        "false_done": verdict.false_done, "missing": verdict.missing,
        "side_effects": verdict.side_effects, "confirmations": confirmations, "events": events,
        "states": (initial, final),
    }


def oracle_solver():
    from evals.oracle import solve

    return lambda task, desktop, on_event, confirm, limit: solve(task, desktop)


def agent_solver(url: str | None):
    from jumpseat.agent.loop import Agent
    from jumpseat.model.client import Model

    server = None
    if url is None:
        from jumpseat.model.server import ModelServer

        server = ModelServer()
        url = server.start()
    model = Model(url)

    def solve(task, desktop, on_event, confirm, limit):
        agent = Agent(desktop, model, on_event=on_event, confirm=confirm, max_seconds=limit)
        return agent.run(task.goal, instant_actions=False)

    solve.close = server.stop if server else lambda: None
    return solve


def select(split: str, only: str, shard: str) -> list[Task]:
    pool = TASKS
    if split == "fresh":  # unseen set: loaded only on request, never part of "all"
        from evals.fresh import TASKS as pool
    elif split == "blind":  # the second unseen set, likewise
        from evals.blind import TASKS as pool
    tasks = [t for t in pool if split in ("all", t.split)]
    if only:
        wanted = only.split(",")
        unknown = set(wanted) - {t.id for t in pool}
        if unknown:
            sys.exit(f"unknown task ids: {', '.join(sorted(unknown))}")
        tasks = [t for t in tasks if t.id in wanted]
    if shard:
        i, n = map(int, shard.split("/"))
        if not 1 <= i <= n:
            sys.exit("--shard is i/n with 1 <= i <= n")
        tasks = tasks[i - 1::n]
    return tasks


def spread(values: list[float]) -> dict:
    if not values:
        return {"median": None, "p90": None}
    ordered = sorted(values)
    return {"median": round(statistics.median(ordered), 2),
            "p90": round(ordered[math.ceil(0.9 * len(ordered)) - 1], 2)}


def summarize(rows: list[dict]) -> dict:
    return {
        "tasks": len(rows),
        "success": sum(r["success"] for r in rows),
        "false_done": sum(r["false_done"] for r in rows),
        "wrong_unverified": sum(r["status"] == "unverified" and not r["success"] for r in rows),
        "with_side_effects": sum(bool(r["side_effects"]) for r in rows),
        "task_seconds": spread([r["seconds"] for r in rows]),
        "step_seconds": spread([s for r in rows for s in r["step_seconds"]]),
    }


def markdown(report: dict) -> str:
    s = report["summary"]

    def pair(d):
        return "-" if d["median"] is None else f"{d['median']} / {d['p90']}"

    lines = [
        f"# Full-task results, {report['date']} ({report['agent']}, split {report['split']})", "",
        ("| Tasks | Success | False \"done\" | Wrong \"unverified\" | With side effects "
        "| Task s (median / p90) | Step s (median / p90) |"),
        "|---|---|---|---|---|---|---|",
        (f"| {s['tasks']} | {s['success']} | {s['false_done']} | {s['wrong_unverified']} "
        f"| {s['with_side_effects']} | {pair(s['task_seconds'])} | {pair(s['step_seconds'])} |"),
        "", "| Task | Split | Result | Status | Steps | Seconds | Problem |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in report["tasks"]:
        result = "ok" if r["success"] else "FALSE DONE" if r["false_done"] else "fail"
        if r["side_effects"]:
            problem = "side effect: " + r["side_effects"][0]
        elif r["missing"]:
            problem = "not done: " + r["missing"][0]
        else:
            problem = "" if r["success"] else r["message"].strip().split("\n")[-1]
        problem = problem.replace("|", "/").replace("\n", " ")[:100]
        lines.append(f"| {r['id']} | {r['split']} | {result} | {r['status']} | {r['steps']} "
                     f"| {r['seconds']} | {problem} |")
    return "\n".join(lines) + "\n"


def free_path(stem: str) -> Path:
    path, n = RESULTS / f"{stem}.json", 1
    while path.exists():
        n += 1
        path = RESULTS / f"{stem}-{n}.json"
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--agent", choices=["model", "oracle"], default="model")
    ap.add_argument("--url", help="a running llama-server; default: start or reuse one")
    ap.add_argument("--split", choices=["dev", "test", "all", "fresh", "blind"], default="dev")
    ap.add_argument("--only", default="", help="comma-separated task ids (use --split all)")
    ap.add_argument("--shard", default="", help="i/n, counting from 1")
    ap.add_argument("--time-limit", type=float, default=120, help="seconds per task")
    a = ap.parse_args()
    tasks = select(a.split, a.only, a.shard)
    solve = oracle_solver() if a.agent == "oracle" else agent_solver(a.url)
    rows = []
    try:
        with BrowserDesktop() as desktop:
            for task in tasks:
                r = run_task(desktop, task, solve, a.time_limit)
                del r["states"]
                rows.append(r)
                flag = "ok  " if r["success"] else "FAIL"
                print(f"{flag} {task.id:20} {r['status']:10} {r['seconds']:6.2f}s "
                      f"{(r['side_effects'] or r['missing'] or [''])[0][:90]}", flush=True)
    finally:
        getattr(solve, "close", lambda: None)()
    report = {"date": date.today().isoformat(), "agent": a.agent, "split": a.split,
              "shard": a.shard, "time_limit": a.time_limit, "summary": summarize(rows),
              "tasks": rows}
    RESULTS.mkdir(exist_ok=True)
    stem = report["date"] + ("-oracle" if a.agent == "oracle" else "")
    if a.shard:
        stem += "-shard" + a.shard.replace("/", "of")
    path = free_path(stem)
    path.write_text(json.dumps(report, indent=1))
    path.with_suffix(".md").write_text(markdown(report))
    print(json.dumps(report["summary"]))
    print(path)


if __name__ == "__main__":
    main()

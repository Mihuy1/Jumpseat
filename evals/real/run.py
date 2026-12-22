"""Runs the requests one after the other and judges where each ended.

    uv run python -m evals.real.run --set user                                  # the model in your settings
    uv run python -m evals.real.run --set user --url http://127.0.0.1:8080      # a llama-server that runs already

Success: the right page or app is in front, nothing was asked that needn't be, and the agent didn't say it failed. An
action too many that leads elsewhere is a failure too.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
from datetime import datetime
from pathlib import Path

from openskydive.types import StopToken

from . import service
from .mac import TestMac
from .tasks import EXTRA, SIGHT, SIGHT2, USER, Task

RESULTS = Path(__file__).parent / "results"


def judge(task: Task, mac: TestMac, status: str, asked: list[str]) -> str:
    """"" when right, otherwise what is wrong."""
    if task.want == "quit":
        ok = "QUIT Safari" in mac.log and not mac.browser_open
        where = "still open" if mac.browser_open else "closed a window only"
    elif task.want.startswith("app:"):
        ok, where = mac.front_app == task.want[4:], f"in {mac.front_app}"
    else:
        where = mac.page.url if mac.browser_open else "browser closed"
        ok = mac.front_app == "Safari" and bool(re.search(task.want, where))
    if not ok:
        return where
    if task.also.startswith("tabs:") and mac.tabs != int(task.also[5:]):
        return f"{mac.tabs} tabs"
    if asked and not task.may_ask:
        return "asked needlessly"
    return "" if status in ("done", "unverified") else f"right place, but said {status}"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--set", choices=["user", "extra", "sight", "sight2", "all"], default="user")
    p.add_argument("--only", default="")
    service.arguments(p)
    p.add_argument("--port", type=int, default=9333)
    p.add_argument("--label", default="", help="in the name of the results file; without it, the model")
    p.add_argument("--seconds", type=float, default=60, help="limit for one request")
    args = p.parse_args()
    from openskydive.agent.loop import Agent

    tasks = {"user": USER, "extra": EXTRA, "sight": SIGHT, "sight2": SIGHT2,
             "all": USER + EXTRA + SIGHT + SIGHT2}[args.set]
    if args.only:
        tasks = [t for t in tasks if t.id in args.only.split(",")]
    RESULTS.mkdir(exist_ok=True)
    with service.chosen(args) as model:
        mac, rows = TestMac(args.port), []
        try:
            for t in tasks:
                mac.reset(t.tabs, t.app)
                mac.stop = StopToken()
                asked: list[str] = []
                steps: list[str] = []

                def on_event(event, steps=steps) -> None:
                    if event.kind in ("action", "result", "plan"):
                        steps.append(f"{event.kind}: {event.text}")

                def confirm(question: str, asked=asked, t=t) -> bool:
                    asked.append(question)
                    return t.may_ask

                model.failed = ""
                agent = Agent(mac, model, on_event=on_event, confirm=confirm, max_seconds=args.seconds)
                begin = model.clock.monotonic()
                try:
                    outcome = agent.run(t.request)
                    status, message = outcome.status, outcome.message
                except Exception as error:  # noqa: BLE001  a crash is a failure of that request only
                    status, message = "crashed", f"{type(error).__name__}: {error}"
                seconds = model.clock.monotonic() - begin
                wrong = judge(t, mac, status, asked)
                failed = model.failed if wrong else ""
                rows.append({"id": t.id, "request": t.request, "ok": not wrong, "wrong": wrong, "service_failure": failed,
                             "status": status, "message": message, "asked": asked, "did": list(mac.log), "events": steps,
                             "seconds": round(seconds, 1)})
                mark = "OK  " if not wrong else "FAIL" if failed else "MISS"
                print(f"{mark} {seconds:5.1f}s {t.id:16} {'; '.join(mac.log)[:110]}"
                      + (f"\n       -> {wrong} | {status}: {message[:110]}" if wrong else ""), flush=True)
                if model.over:
                    break
        finally:
            mac.shut()
            label = args.label or re.sub(r"[^\w.-]+", "-", model.name or "local")
            times = [r["seconds"] for r in rows if not r["service_failure"]] or [0]
            print(f"== {label} {args.set}: {service.score(rows)}, median {statistics.median(times):.1f}s, "
                  f"asked {sum(len(r['asked']) for r in rows)} times")
            name = f"{datetime.now():%Y%m%d-%H%M%S}-{label}-{args.set}.json"
            report = {**model.report(), "not_run": [t.id for t in tasks[len(rows):]], "tasks": rows}
            (RESULTS / name).write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

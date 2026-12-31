"""Runs the requests one after the other and judges where each ended.

    uv run python -m evals.real.run --set user                                  # the model in your settings
    uv run python -m evals.real.run --set user --url http://127.0.0.1:8080      # a llama-server that runs already

Success: the right page or app is in front, nothing was asked that needn't be, and the agent didn't say it failed. An
action too many that leads elsewhere is a failure too.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import statistics
from datetime import datetime
from pathlib import Path

from jumpseat.diagnostics import redacted
from jumpseat.types import StopToken

from . import service
from .mac import TestMac
from .tasks import EXTRA, LONG, SEVERAL, SIGHT, SIGHT2, SLIDERS, USER, WHOSE, Task

log = logging.getLogger("evals")

RESULTS = Path(__file__).parent / "results"


def judge(task: Task, mac: TestMac, status: str, asked: list[str], answer: str = "") -> str:
    """"" when right, otherwise what is wrong."""
    if task.left is not None:
        wrongly, open_ = differences(task, mac)
        if wrongly or open_:
            return f"wrongly gone {wrongly}, left over {open_}"
        return "" if status in ("done", "unverified") else f"right, but said {status}"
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
    if task.also == "first" and mac.log[:1] != [f"open app {task.want[4:]}"]:
        return f"first did {mac.log[:1]}"
    if asked and not task.may_ask:
        return "asked needlessly"
    if task.id == "archive" and len(mac.log) > 15:
        return f"went on for {len(mac.log)} actions"
    if task.id == "archive":
        return "" if status in ("needs_user", "unverified", "done") else f"said {status}"
    if task.check and not mac.page.evaluate(task.check):
        return f"the page has {mac.page.evaluate('JSON.stringify(S)')}"
    if task.answer and not re.search(task.answer, answer, re.DOTALL):
        return f"answered {answer!r}"
    return "" if status in ("done", "unverified") else f"right place, but said {status}"


def differences(task: Task, mac: TestMac) -> tuple[list[str], list[str]]:
    """What is gone or missing that should be there, and what is there that shouldn't."""
    have = mac.page.evaluate(task.check) if task.check else [p.url.replace("://www.", "://") for p in mac._ctx.pages]
    want = [x.replace("://www.", "://") for x in task.left]
    return [x for x in want if x not in have], [x for x in have if x not in want]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--set", choices=["user", "extra", "sight", "sight2", "long", "sliders", "whose", "several", "all"], default="user")
    p.add_argument("--only", default="")
    service.arguments(p)
    p.add_argument("--port", type=int, default=9333)
    p.add_argument("--label", default="", help="in the name of the results file; without it, the model")
    p.add_argument("--seconds", type=float, default=0, help="limit for one request; without it 60, and the app's own for the long ones")
    p.add_argument("--times", type=int, default=1, help="how often each request is run")
    args = p.parse_args()
    from jumpseat.agent.loop import Agent

    tasks = {"user": USER, "extra": EXTRA, "sight": SIGHT, "sight2": SIGHT2, "long": LONG, "sliders": SLIDERS, "whose": WHOSE,
             "several": SEVERAL, "all": USER + EXTRA + SIGHT + SIGHT2}[args.set]
    if args.only:
        tasks = [t for t in tasks if t.id in args.only.split(",")]
    tasks = tasks * args.times
    RESULTS.mkdir(exist_ok=True)
    won = 0
    with service.chosen(args) as model:
        mac, rows = TestMac(args.port), []
        try:
            for t in tasks:
                mac.page_has_keys = args.set in ("long", "sliders")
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
                agent = Agent(mac, model, on_event=on_event, confirm=confirm, draws=bool(model.host),  # as the app does
                              max_seconds=args.seconds or (300 if args.set == "long" else 60))
                begin = model.clock.monotonic()
                answer, calls, taken = "", len(model.calls), 0
                try:
                    outcome = agent.run(t.request, instant_actions=False)
                    status, message, answer = outcome.status, outcome.message, outcome.answer
                    taken = outcome.steps
                except Exception as error:  # a crash is a failure of that request only
                    log.error("%s crashed", t.id, exc_info=redacted(error))
                    status, message = "crashed", type(error).__name__
                seconds = model.clock.monotonic() - begin
                won += t.check == "S.over" and bool(mac.page.evaluate("S.won"))
                wrong = judge(t, mac, status, asked, answer)
                failed = model.failed if wrong else ""
                gone, over = differences(t, mac) if t.left is not None else ([], [])
                rows.append({"id": t.id, "request": t.request, "ok": not wrong, "wrong": wrong, "service_failure": failed,
                             "status": status, "message": message, "wrongly_gone": gone, "left_over": over, "answer": answer, "actions": taken,
                             "calls": len(model.calls) - calls, "asked": asked, "did": list(mac.log), "events": steps,
                             "seconds": round(seconds, 1)})
                mark = "OK  " if not wrong else "FAIL" if failed else "MISS"
                print(f"{mark} {seconds:5.1f}s {t.id:16} {'; '.join(mac.log)[:110]}"
                      + (f" ({taken} actions)" if args.set == "long" else "")
                      + (f"\n       -> {wrong} | {status}: {message[:110]}" if wrong else ""), flush=True)
                if model.over:
                    break
        finally:
            mac.shut()
            label = args.label or re.sub(r"[^\w.-]+", "-", model.name or "local")
            times = [r["seconds"] for r in rows if not r["service_failure"]] or [0]
            print(f"== {label} {args.set}: {service.score(rows)}, median {statistics.median(times):.1f}s, "
                  f"asked {sum(len(r['asked']) for r in rows)} times" + (f", {won} games won" if args.set == "long" else ""))
            name = f"{datetime.now():%Y%m%d-%H%M%S}-{label}-{args.set}.json"
            report = {**model.report(), "not_run": [t.id for t in tasks[len(rows):]], "tasks": rows}
            (RESULTS / name).write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

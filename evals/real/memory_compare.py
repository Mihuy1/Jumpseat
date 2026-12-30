"""The same nine Requests on one version of the app with one model, to compare versions. Real input in a Chrome window of its own, and
paid models, so only when the user asked for it. It waits until the Mac is idle, stops at any touch of mouse or keyboard, and answers
every question with no. Run it in the checkout of each version (a `git worktree` for the old one), by the path of this file:

    PYTHONPATH=. uv run python /path/to/evals/real/memory_compare.py chrome after luna runs/compare
    PYTHONPATH=. uv run python /path/to/evals/real/memory_compare.py sandbox after luna runs/compare   # three Requests, hidden browser

`rows.json` has the answers, times, tokens, Notes and what was sent along of earlier Requests. The answers are checked by hand.
Results: docs/research/request-notes.md.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from dataclasses import replace
from pathlib import Path

from evals.real import apps
from jumpseat.agent.loop import Agent
from jumpseat.agent.memory import Memory
from jumpseat.desktop.hotkeys_macos import InputWatcher
from jumpseat.desktop.macos import MacDesktop
from jumpseat.model.client import Model
from jumpseat.settings import OPENAI_ADDRESS, Cloud, load
from jumpseat.types import DesktopError, StopToken

BASE = Cloud(OPENAI_ADDRESS, "", "medium", "", "chatgpt")
MODELS = {"terra": replace(BASE, model="gpt-6.1-terra"), "luna": replace(BASE, model="gpt-6-luna")}
HN = "https://news.ycombinator.com/"
STEPS = [
    ("price", "Check on Oomi's website what electricity costs in Finland right now, and at 12pm today"),
    ("price later", "What about at 10pm"),
    ("margin 0", "Set the margin on this page to 0"),
    ("sum", "What's 12 times 12"),
    ("change back", "Change the margin back to what it was"),
    [HN + "user?id=pg"],
    ("two short pages", "How much karma do pg and tptacek have on Hacker News"),
    ("ordinary", "Go to the front page of Hacker News"),
    [HN + "item?id=30771928", HN + "item?id=4444708"],
    ("two long pages", ("Two of my tabs are comment threads about bicycles. Who do the comments say invented the pivoting rear wheel, and "
     "in what year? And how many bikes did somebody get stolen in Tokyo, over how many years?")),
    ("compare long pages", "Compare the two comment threads in my tabs. What are the three main things people talk about in each"),
]
used: list = []
_text = Model._extract_text


def counted(self, r, **kw):
    try:
        used.append(r.json().get("usage") or {})
    except ValueError:
        pass
    return _text(self, r, **kw)


Model._extract_text = counted


def one(desktop, model, request, memory, folder):
    asked = []
    used.clear()
    agent = Agent(desktop, model, on_event=lambda e: None, confirm=lambda q: bool(asked.append(q)), max_seconds=100,
                  runs=folder, draws=True, never=load().never, memory=memory)
    began = time.monotonic()
    out = agent.run(request, instant_actions=False)
    seconds = round(time.monotonic() - began, 1)
    path = max(folder.glob("*.jsonl"))
    log = [json.loads(x) for x in path.read_text().splitlines()]
    ds = [r for r in log if r["kind"] == "decision"]
    calls = []
    for d in ds:
        try:
            a = json.loads(d.get("answer") or "{}")
        except ValueError:
            a = {}
        calls.append({"note": a.get("note", a.get("thought", "")), "call": a.get("tool_call", {})})
    return {"request": request, "seconds": seconds, "status": out.status, "answer": out.answer, "message": out.message,
            "decisions": len(ds), "model_seconds": [d["model_seconds"] for d in ds], "tries": [d.get("tries", 1) for d in ds],
            "tokens_in": [u.get("prompt_tokens", 0) for u in used], "tokens_out": [u.get("completion_tokens", 0) for u in used],
            "calls": calls, "results": [r.get("text", "") for r in log if r["kind"] == "result"],
            "earlier": next((r.get("text", "") for r in log if r["kind"] == "earlier"), ""), "asked": asked, "log": path.name}


def show(row):
    print(f"  {row['seconds']:5.1f}s {row['decisions']}d in={sum(row['tokens_in'])} {row['status']:9} {row['request'][:70]}\n"
          f"      {(row['answer'] or row['message'])[:300]}  margin={row.get('margin', '-')}", flush=True)


class OnlyChrome(MacDesktop):
    def observe(self):
        obs = super().observe()
        if obs.app != "Google Chrome":
            raise DesktopError(f"{obs.app} is in front, which this test doesn't touch")
        return obs


def script(lines):
    r = subprocess.run(["osascript", "-e", f'tell application "Google Chrome"\n{lines}\nend tell'],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def front():
    return script("return id of front window")


def margin(desktop):
    try:
        return next((e.value or "" for e in desktop.observe().elements
                     if e.role == "slider" and e.name.casefold().startswith(("margin", "marginaali"))), "not in view")
    except DesktopError as error:
        return str(error)


def new_window(desktop):
    made = script('set w to make new window\nset URL of active tab of w to "about:blank"\nactivate\nreturn id of w')
    for _ in range(30):
        time.sleep(0.5)
        try:
            obs = desktop.observe()
        except DesktopError:
            continue
        tabs = [e for e in obs.elements if e.role == "tab" and not e.page]
        if len(tabs) == 1 and "about:blank" in f"{obs.url} {obs.window} {obs.addresses}" and made == front():
            return made
    raise SystemExit("A new Chrome window didn't come to the front, so nothing was sent.")


def chrome(args, folder):
    began = time.monotonic()
    while apps.idle() < args.idle:
        if time.monotonic() - began > 900:
            raise SystemExit("The Mac was never idle long enough. Nothing was done.")
        time.sleep(1)
    desktop, touched, rows = OnlyChrome(), [], []
    watcher = InputWatcher(lambda down: None, lambda what: (touched.append(what), desktop.stop.stop("touched")))
    watcher.start()
    model = Model.open_cloud(MODELS[args.model])
    print(f"\n== {args.version} {args.model} {time.strftime('%H:%M:%S')}", flush=True)
    try:
        desktop.stop = StopToken()
        ours, memory = new_window(desktop), Memory()
        for step in STEPS:
            if touched:
                raise SystemExit(f"Stopped: someone used the {touched[0]}.")
            if front() != ours:
                raise SystemExit("Another Chrome window is in front, so nothing more is done.")
            if args.until and time.time() > args.until:
                raise SystemExit("Out of time.")
            if isinstance(step, list):  # pages for the next Requests, in new tabs of our own window
                for url in step:
                    script(f'make new tab at end of tabs of window id {ours} with properties {{URL:"{url}"}}')
                    time.sleep(3)
                continue
            desktop.stop = StopToken()
            row = one(desktop, model, step[1], memory, folder)
            if touched:
                raise SystemExit(f"Stopped during {step[0]!r}: someone used the {touched[0]}.")
            desktop.stop = StopToken()
            time.sleep(1)
            row |= {"step": step[0], "version": args.version, "model": args.model, "url": script("return URL of active tab of front window")}
            if step[0] in ("price", "price later", "margin 0", "sum", "change back"):
                row["margin"] = margin(desktop)
            rows.append(row)
            show(row)
        script(f"close window id {ours}")
    finally:
        watcher.stop()
        desktop.close()
        (folder / "rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))


def sandbox(args, folder):
    from jumpseat.desktop.browser import BrowserDesktop
    rows = []
    with BrowserDesktop() as desktop:
        desktop.reset({})
        desktop.open("Settings")
        memory, model = Memory(), Model.open_cloud(MODELS[args.model])
        for request in ("Switch the language to Swedish", "What's 12 times 12", "Change the language back to what it was"):
            desktop.stop = StopToken()
            rows.append(one(desktop, model, request, memory, folder))
            show(rows[-1])
        print("  language now:", desktop.state("Settings")["language"])
    (folder / "rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("where", choices=["sandbox", "chrome"])
    p.add_argument("version")
    p.add_argument("model", choices=list(MODELS))
    p.add_argument("out", type=Path)
    p.add_argument("--idle", type=float, default=30)
    p.add_argument("--until", type=float, default=0)
    a = p.parse_args()
    folder = a.out / f"{a.where}-{a.version}-{a.model}"
    folder.mkdir(parents=True, exist_ok=True)
    (sandbox if a.where == "sandbox" else chrome)(a, folder)


if __name__ == "__main__":
    main()

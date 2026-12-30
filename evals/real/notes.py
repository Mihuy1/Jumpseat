"""Several Requests in a row with the app's own Memory: its Notes, Summaries, old values and earlier Requests. With the
Screen list, in the user's own Chrome.

    uv run python -m evals.real.notes sandbox luna       # one try in the hidden test browser, to see that it runs
    uv run python -m evals.real.notes chrome terra luna gemini --tries 3

The results so far, in docs/research/request-notes.md, are from before the app had any of this: the script added it then.

Real input in the user's own Chrome, and the text of its front window goes to the model, so only when the user asked for it. It waits
until the Mac is idle, stops at any touch of mouse or keyboard, and answers every question with no.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from jumpseat.agent import prompt
from jumpseat.agent.loop import Agent
from jumpseat.agent.memory import Memory
from jumpseat.desktop.hotkeys_macos import InputWatcher
from jumpseat.desktop.macos import MacDesktop
from jumpseat.model.client import Model
from jumpseat.settings import GEMINI_ADDRESS, OPENAI_ADDRESS, Cloud, load
from jumpseat.types import DesktopError, StopToken

from . import apps

CHATGPT = Cloud(OPENAI_ADDRESS, "", "medium", "", "chatgpt")
MODELS = {
    "terra": replace(CHATGPT, model="gpt-6.1-terra", tier="priority"),
    "terra-standard": replace(CHATGPT, model="gpt-6.1-terra"),
    "luna": replace(CHATGPT, model="gpt-6-luna"),
    "gemini": Cloud(GEMINI_ADDRESS, "gemini-3.8-flash", "medium", "", "key"),
}
REQUESTS = [
    "Check on Oomi's website what electricity costs in Finland right now, and at 12pm today",
    "What about at 10pm",
    "Set the margin on this page to 0",
    "What's 12 times 12",
    "Change the margin back to what it was",
]
IDLE, WAIT = 30, 900


def one(desktop, model, request: str, memory: Memory, folder: Path) -> dict:
    asked: list[str] = []
    agent = Agent(desktop, model, on_event=lambda e: None, confirm=lambda q: bool(asked.append(q)), max_seconds=90,
                  runs=folder, draws=True, never=load().never, memory=memory)
    began = time.monotonic()
    outcome = agent.run(request, instant_actions=False)
    seconds = round(time.monotonic() - began, 1)
    log = [json.loads(line) for line in max(folder.glob("*.jsonl")).read_text().splitlines()]
    decisions = [r for r in log if r["kind"] == "decision"]
    said = [prompt.own_words(r.get("answer", "")) for r in decisions if "error" not in r]  # nothing in a concealed log
    return {"request": request, "seconds": seconds, "status": outcome.status,
            "answer": outcome.answer, "message": outcome.message, "decisions": len(decisions),
            "model_seconds": [d["model_seconds"] for d in decisions], "notes": [note for _, note in said],
            "summary": said[-1][0] if said else "", "results": [r.get("text", "") for r in log if r["kind"] == "result"],
            "told": next((r.get("text", "") for r in log if r["kind"] == "earlier"), ""), "asked": asked}


def show(row: dict) -> None:
    print(f"  {row['seconds']:5.1f}s {row['decisions']} decisions  {row['status']:10} {row['request']}\n"
          f"        answer: {row['answer'] or '-'}\n        did: {row['message']}\n        summary: {row['summary'] or '-'}"
          + "".join(f"\n        note: {n}" for n in row["notes"]) + (f"\n        margin: {row['margin']}" if "margin" in row else "")
          + (f"\n        asked: {row['asked']}" if row["asked"] else ""), flush=True)


class OnlyChrome(MacDesktop):
    def observe(self):
        obs = super().observe()
        if obs.app != "Google Chrome":
            raise DesktopError(f"{obs.app} is in front, which this test doesn't touch")
        return obs


def script(lines: str) -> str:
    whole = f'tell application "Google Chrome"\n{lines}\nend tell'
    return subprocess.run(["osascript", "-e", whole], capture_output=True, text=True, check=True).stdout.strip()


def front() -> str:
    return script("return id of front window")


def margin(desktop) -> str:
    try:
        return next((e.value or "" for e in desktop.observe().elements
                     if e.role == "slider" and e.name.casefold().startswith(("margin", "marginaali"))), "not in view")
    except DesktopError as error:
        return str(error)


def chrome(names: list[str], tries: int, folder: Path) -> list[dict]:
    began = time.monotonic()
    while apps.idle() < IDLE:
        if time.monotonic() - began > WAIT:
            raise SystemExit("The Mac was never idle long enough. Nothing was done.")
        time.sleep(2)
    desktop, touched, rows = OnlyChrome(), [], []
    watcher = InputWatcher(lambda down: None, lambda what: (touched.append(what), desktop.stop.stop("touched")))
    watcher.start()
    models = {name: Model.open_cloud(MODELS[name]) for name in names}

    def window() -> str:
        """A new window with one empty tab, so that none of the user's tabs is read or closed. By Chrome itself, as `open
        --new-window` put a tab into the user's window. Returns Chrome's id for it."""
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

    try:
        for n in range(tries):
            for name in names[n % len(names):] + names[:n % len(names)]:  # each goes first once
                desktop.stop = StopToken()
                ours, memory = window(), Memory()
                print(f"\n== {name}, try {n + 1}", flush=True)
                for request in REQUESTS:
                    desktop.stop = StopToken()
                    row = one(desktop, models[name], request, memory, folder)
                    if touched:
                        raise SystemExit(f"Stopped during {request!r}: someone used the {touched[0]}.")
                    desktop.stop = StopToken()
                    time.sleep(1)
                    row |= {"model": name, "try": n + 1, "margin": margin(desktop)}
                    rows.append(row)
                    show(row)
                    if front() != ours:
                        raise SystemExit("Another Chrome window is in front, so nothing more is done.")
                script(f"close window id {ours}")
                time.sleep(1)
    finally:
        watcher.stop()
        desktop.close()
        out = folder / "rows.json"
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
        print(out)
    return rows


def sandbox(names: list[str], folder: Path) -> None:
    from jumpseat.desktop.browser import BrowserDesktop

    for name in names:
        with BrowserDesktop() as desktop:
            desktop.reset({})
            desktop.open("Settings")
            memory = Memory()
            print(f"\n== {name}")
            for request in ("Switch the language to Swedish", "What's 12 times 12", "Change the language back to what it was"):
                desktop.stop = StopToken()
                show(one(desktop, Model.open_cloud(MODELS[name]), request, memory, folder))
            print("  language now:", desktop.state("Settings")["language"])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("where", choices=["sandbox", "chrome"])
    p.add_argument("models", nargs="+", choices=list(MODELS))
    p.add_argument("--tries", type=int, default=1)
    args = p.parse_args()
    folder = Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}-notes"  # not in git
    folder.mkdir(parents=True)
    if args.where == "sandbox":
        sandbox(args.models, folder)
    else:
        chrome(args.models, args.tries, folder)


if __name__ == "__main__":
    main()

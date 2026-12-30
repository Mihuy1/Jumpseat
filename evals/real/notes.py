"""Notes and summaries that the model writes itself, in the normal agent with the Screen list, in the user's own Chrome.

    uv run python -m evals.real.notes sandbox luna       # one try in the hidden test browser, to see that it runs
    uv run python -m evals.real.notes chrome terra luna gemini --tries 3

What is tried is docs/research/request-notes.md: `note` takes the place of `thought`, `finish` and `answer` have a `summary`, and the
last 5 Requests go in front of a new one. The app itself has none of it.

Real input in the user's own Chrome, and the text of its front window goes to the model, so only when the user asked for it. It waits
until the Mac is idle, stops at any touch of mouse or keyboard, and answers every question with no.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from jumpseat.agent import loop, prompt
from jumpseat.agent.loop import Agent
from jumpseat.agent.memory import Last, Memory, background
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

NOTE = {"type": "string", "maxLength": 400}
OLD_RULE = "- Keep thought to one short sentence.\n"
RULES = """- You see only the newest screen. Your notes and the tool outputs are all you have of the earlier ones. Start every \
decision with note, one or two short sentences: whether your last action did what you wanted, as this screen shows it, and \
every fact in it that you need later, such as a name, a price or what is left to do.
"""
SUMMARIES = {
    "long": """- summary, when you end the request, is for later requests, such as "change it back" or "the other one": what you \
changed, what it was before, and where you left things. One to three short sentences. The user doesn't see it.
""",
    "short": "- Before responding to the user, write a short summary of your actions for future requests.\n",  # the user's words
}
wording = "long"


def schema(*args, **options) -> dict:
    made = prompt.schema(*args, **options)
    properties = {"note": NOTE, **{k: v for k, v in made["properties"].items() if k != "thought"}}
    tools = []
    for tool in properties["tool_call"]["anyOf"]:
        if tool["properties"]["tool_name"]["const"] in ("finish", "answer"):
            tool = prompt._object(**tool["properties"], summary=NOTE)
        tools.append(tool)
    properties["tool_call"] = {"anyOf": tools}
    return prompt._object(**properties)


def messages(*args, **options) -> list[dict]:
    said = prompt.messages(*args, **options)
    system = said[0]["content"]
    assert OLD_RULE in system
    said[0]["content"] = system.replace(OLD_RULE, RULES + SUMMARIES[wording]).replace("in thought what", "in note what")
    last = said[-1]
    if isinstance(last["content"], str):
        last["content"] = last["content"].replace(prompt.TRACK, "")
    return said


@dataclass
class Told:
    """The earlier Requests, in the place of the last one."""

    text: str
    request: str = ""
    asked: str = ""
    repeat: None = None


loop.schema, loop.messages = schema, messages
loop.background = lambda last: last.text if isinstance(last, Told) else background(last)


class Noting(Agent):
    def __init__(self, *args, earlier: deque, **options) -> None:
        super().__init__(*args, **options)
        self.earlier = earlier

    def _loop(self):
        found = [last for m in self.earlier if (last := m.take(self.model.host, self.never, peek=True))]
        end = "</earlier_request>"
        self.told = "\n".join(background(last).partition(end)[0] + end for last in found) + (
            "\nThose are over, the newest is the last one. Use them only to understand the new request, such as \"change it "
            "back\" or \"the other one\". Never repeat or continue them otherwise. The new request:\n") if found else ""
        self._before = Told(self.told) if self.told else None
        return super()._loop()

    def _slide(self, action, element, did):
        """The old value, told by code."""
        did, unclear = super()._slide(action, element, did)
        return (f"{did} from {element.value}" if element.value and not unclear else did), unclear

    def _remember(self, outcome, host) -> None:
        self.notes = [str(json.loads(a).get("note", "")) for a, _ in self._turns if a]
        self.summary = ""
        if getattr(self, "_answer", ""):
            said = json.loads(self._answer)
            self.summary = str(said["tool_call"].get("summary", "")).strip()
            if not self.notes or self.notes[-1] != said.get("note"):
                self.notes.append(str(said.get("note", "")))
        if outcome.status == "refused" or self._trace.concealed:
            return
        said = f"Your summary: {self.summary}" if self.summary else (
            f"Your note from before the last action: {self.notes[-1]}" if self.notes else "")
        did = " ".join(filter(None, [self._told_did(4), said]))
        memory = Memory(600)
        memory.keep(Last(self._request, did, outcome.status, outcome.answer, self._asked, self._denied), host, self.never)
        self.earlier.append(memory)


def one(desktop, model, request: str, earlier: deque, folder: Path) -> dict:
    asked: list[str] = []
    agent = Noting(desktop, model, earlier=earlier, on_event=lambda e: None, confirm=lambda q: bool(asked.append(q)),
                   max_seconds=90, runs=folder, draws=True, never=load().never)
    began = time.monotonic()
    outcome = agent.run(request, instant_actions=False)
    decisions = [r for line in agent_log(folder) if (r := json.loads(line))["kind"] == "decision"]
    return {"request": request, "seconds": round(time.monotonic() - began, 1), "status": outcome.status,
            "answer": outcome.answer, "message": outcome.message, "decisions": len(decisions),
            "model_seconds": [d["model_seconds"] for d in decisions], "notes": agent.notes, "summary": agent.summary,
            "told": getattr(agent, "told", ""), "asked": asked}


def agent_log(folder: Path) -> list[str]:
    return max(folder.glob("*.jsonl")).read_text().splitlines()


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
                ours, earlier = window(), deque(maxlen=5)
                print(f"\n== {name}, try {n + 1}", flush=True)
                for request in REQUESTS:
                    desktop.stop = StopToken()
                    row = one(desktop, models[name], request, earlier, folder)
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
            earlier: deque = deque(maxlen=5)
            print(f"\n== {name}")
            for request in ("Switch the language to Swedish", "What's 12 times 12", "Change the language back to what it was"):
                desktop.stop = StopToken()
                show(one(desktop, Model.open_cloud(MODELS[name]), request, earlier, folder))
            print("  language now:", desktop.state("Settings")["language"])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("where", choices=["sandbox", "chrome"])
    p.add_argument("models", nargs="+", choices=list(MODELS))
    p.add_argument("--tries", type=int, default=1)
    p.add_argument("--summary", choices=list(SUMMARIES), default="long", help="how the summary is asked for")
    args = p.parse_args()
    global wording
    wording = args.summary
    folder = Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}-notes"  # not in git
    folder.mkdir(parents=True)
    if args.where == "sandbox":
        sandbox(args.models, folder)
    else:
        chrome(args.models, args.tries, folder)


if __name__ == "__main__":
    main()

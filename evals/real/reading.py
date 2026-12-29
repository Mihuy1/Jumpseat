"""Long pages with and without `read_page`: a summary, or a passage to highlight. Real input in the user's Chrome.

    uv run python -m evals.real.reading runs/reading/tasks.json --out runs/reading/first     # only when asked for

`tasks.json`: [{"key", "place", "start", "text"}], `place` one of PLACES here. Each task is done with the tool and without it,
one right after the other, from the same start. Nothing is judged by code: `results.jsonl` has the answer, the tools, the time
and the tokens, and a picture shows the window with what was marked. All of it stays in `runs/`, as it holds page contents.

Clicking, typing and keys go through the guard of `listbench`, and only an address of the site itself may be in front.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from PIL import ImageDraw

from jumpseat import listing
from jumpseat.agent import prompt
from jumpseat.agent.loop import Agent
from jumpseat.desktop.grouping import main_text
from jumpseat.types import DesktopError, StopToken

from . import appbench, listbench
from .listguard import PLACES as KNOWN
from .listguard import Guard, _site
from .listmac import Browser, Timed, Watched

PLACES = {"reddit": KNOWN["reddit"], "x": KNOWN["x"], "bbc": _site("BBC", "bbc.com"), "cnn": _site("CNN", "edition.cnn.com")}
ARMS = ("with", "without")
SECONDS, ACTIONS = 90, 12
PROMPTS = ("SYSTEM_CLOUD", "SYSTEM_PLAIN_CLOUD", "SYSTEM_DRAWS", "SYSTEM_PLAIN_DRAWS")
MENTIONS = {" and read_page is not offered or did not show it": "",
            "use read_page if it is offered, otherwise scroll on": "scroll on"}
RULE = re.compile(r"- read_page clicks nothing.*?\n(?=- )", re.DOTALL)


@contextmanager
def without() -> Iterator[None]:
    """As if the tool didn't exist: neither offered nor mentioned."""
    describe, rules = listing.describe, {name: getattr(prompt, name) for name in PROMPTS}
    try:
        listing.describe = lambda *args, **more: replace(describe(*args, **more), unread=False)
        for name, text in rules.items():
            cut = RULE.sub("", text)
            for said, instead in MENTIONS.items():
                cut = cut.replace(said, instead)
            assert "read_page" not in cut
            setattr(prompt, name, cut)
        yield
    finally:
        listing.describe = describe
        for name, text in rules.items():
            setattr(prompt, name, text)


class ReadingDesktop(Watched):
    def observe(self):
        obs = super().observe()
        main = main_text(obs)
        if main is not None and not main.page:
            raise SystemExit("Chrome has a dialog or menu over the page. Stopped without touching it.")
        return obs


def picture(desktop: Watched, outcome, path: Path) -> None:
    """The window as it ended, with the marks as plain boxes."""
    capture = desktop.capture(alone=True)
    image, (x, y) = capture.image.convert("RGB"), capture.origin
    pen = ImageDraw.Draw(image)
    for mark in outcome.drawing.marks if outcome.drawing else ():
        r, s = mark.on, capture.scale
        pen.rectangle([(r.x - x) * s, (r.y - y) * s, (r.x + r.w - x) * s, (r.y + r.h - y) * s], outline="red", width=6)
    image.save(path)
    path.chmod(0o600)


def once(mac: appbench.Mac, browser: Browser, model: Timed, name: str, task: dict, arm: str, out: Path) -> dict:
    folder = out / "traces" / f"{task['key']}-{name}-{arm}-{int(time.time())}"  # a run done again gets its own
    desktop = None
    try:
        mac.check()
        mac.hands.stop = StopToken()
        window = browser.open(mac, task["start"])
        guard = Guard(PLACES[task["place"]], browser.bundle)
        desktop = mac.desktop = model.desktop = ReadingDesktop(guard, window, mac.prompts)
        model.begin()
        agent = model.agent = Agent(desktop, model, on_event=lambda e: None, confirm=lambda question: False, draws=True,
                                    max_actions=ACTIONS, max_seconds=SECONDS, runs=folder, screen_list="plain")
        began = time.monotonic()
        if arm == "without":
            with without():
                outcome = agent.run(task["text"], instant_actions=False)
        else:
            outcome = agent.run(task["text"], instant_actions=False)
        seconds = time.monotonic() - began - model.waited
        try:
            picture(desktop, outcome, out / f"{task['key']}-{name}-{arm}.png")
        except DesktopError:
            pass  # the page is no longer in front
        return {"seconds": round(seconds, 1), "status": outcome.status, "message": outcome.message, "answer": outcome.answer,
                "marks": len(outcome.drawing.marks) if outcome.drawing else 0,
                "tools": [c.get("tool_name") for c in appbench.tool_calls(folder)], "usage": model.calls,
                "refused": guard.refused, "halted": guard.halted, "incidents": model.incidents,
                "gave_up": model.gave_up, "prompt": guard.prompt}
    finally:
        mac.desktop = model.desktop = model.agent = None
        try:
            if desktop is not None:
                desktop.close()
        finally:
            browser.close()


def compare(mac: appbench.Mac, browser: Browser, tasks: list[dict], names: list[str], done: set[tuple], out: Path) -> None:
    models = {name: Timed.open_cloud(listbench.MODELS[name]) for name in names}
    for turn, task, name in ((t + m, task, name) for t, task in enumerate(tasks) for m, name in enumerate(models)):
        for arm in ARMS if turn % 2 == 0 else ARMS[::-1]:  # each model begins with either arm equally often
            label = f"{task['key']} {name} {arm}"
            if arm not in task.get("arms", ARMS) or (task["key"], name, arm) in done:
                continue
            while True:
                mac.quiet()
                try:
                    got = once(mac, browser, models[name], name, task, arm, out)
                except (appbench.NotRun, listbench.NotRun, listbench.SetupFailed) as error:
                    mac.log(f"{label}: not run, {error}")
                    if "permission" in str(error):
                        return  # left for the user
                    break
                except Exception:  # a touch can end it anywhere
                    if not (mac.touched or appbench.locked()):
                        raise
                    continue
                if got["halted"] == "captcha":
                    mac.log(f"{label}: stopped at a captcha")
                    return
                if got["prompt"]:
                    mac.log(f"{label}: macOS asks for a permission: stopped, left for the user")
                    return
                if mac.touched or appbench.locked():
                    continue
                if got["gave_up"]:  # says nothing about the tool, so it is not kept and can be done again
                    mac.log(f"{label}: not kept, the service: {got['gave_up']}")
                    break
                with (out / "results.jsonl").open("a") as f:
                    f.write(json.dumps({"key": task["key"], "model": name, "arm": arm, **got}, ensure_ascii=False) + "\n")
                mac.log(f"{label}: {got['status']} {got['seconds']} s {got['tools']}")
                break


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tasks", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--models", default="luna,flash38")
    args = parser.parse_args()
    tasks = json.loads(args.tasks.read_text())
    args.out.mkdir(parents=True, exist_ok=True, mode=0o700)
    results = args.out / "results.jsonl"
    done = {(r["key"], r["model"], r["arm"]) for r in map(json.loads, results.read_text().splitlines())} if results.exists() else set()
    awake = subprocess.Popen(["caffeinate", "-dims", "-w", str(os.getpid())])
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))  # so that things are put back
    mac, browser = appbench.Mac(args.out), Browser("chrome")
    mac.watcher.start()
    try:
        mac.quiet(first=True)
        mac.snapshot()
        try:
            appbench.sound("set volume output muted true")
            compare(mac, browser, tasks, args.models.split(","), done, args.out)
        finally:
            for _ in range(5):  # a touch interrupts this too
                mac.quiet()
                mac.hands.stop = StopToken()
                mac.restore()
                if not mac.touched:
                    break
    finally:
        mac.watcher.stop()
        mac.hands.close()
        awake.terminate()


if __name__ == "__main__":
    main()

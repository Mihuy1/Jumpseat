"""The list with screenshots as backup (the app) against screenshots alone, on the same requests.

    uv run python -m evals.real.sight_only sites      # five real websites, in Chrome
    uv run python -m evals.real.sight_only apps       # Discord, the theme, Chrome settings
    uv run python -m evals.real.sight_only gmail      # opens the latest mail in Chrome
    uv run python -m evals.real.sight_only sites apps gmail

Only the decision differs: screenshots alone gets a picture of the window and names a position. The loop, the
checks and how a click or text reaches the app are the app's own.

All of it is real input in the user's own apps, signed in as they are, and pictures and text of them are sent to the
model, so run it only when the user asked for it. It waits until the Mac has been idle, stops at any touch of mouse or keyboard, and answers every question with no.
"""
from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from jumpseat.agent import prompt
from jumpseat.agent.loop import Agent
from jumpseat.desktop.hotkeys_macos import InputWatcher
from jumpseat.desktop.macos import MacDesktop
from jumpseat.model.client import OVERVIEW_WIDTH, Garbled, ModelError
from jumpseat.types import Action, DesktopError, Kind, StopToken

from . import apps, live, service

SITES = ["click on the first video", "open the first story", "open the first repository", "go to sport",
         "search for Saimaa ringed seal"]
ALLOWED = frozenset({"Calculator", "Discord", "System Settings", "Google Chrome"})
IDLE, WAIT = 45, 900  # seconds without input before it starts, and how long to wait for that
GMAIL = "open up Gmail, open the latest email and tell me what it's about"

RULES = prompt.RULES
for old, new in [
    ("You get the open window as a list; the number in front of a thing is its id.",
     "You get a screenshot of the open window."),
    (("- Use click for anything in the list, also when the user says \"open\". Use open only for an app or website "
     "that is not in the list;"),
     ("- Use click for anything you can see, also when the user says \"open\", and give the position of its middle: x "
     "and y from 0 to 1000 across the width and height of the screenshot. Use open only for an app or website that "
     "is not on screen;")),
    (("- Only things with a number can be clicked by id. For text without a number, or something that should be in the "
     "window but is not in the list, use look: it is searched for on a screenshot and clicked. Never pick another id "
     "instead.\n"), ""),
    ("- set_slider takes a number in the slider's range, or a percentage such as \"40%\".\n", ""),
]:
    assert old in RULES, old
    RULES = RULES.replace(old, new)

AT = {"type": "integer", "minimum": 0, "maximum": 1000}


def schema() -> dict:
    submit = {"type": "boolean"}
    tools = [
        prompt._tool("click", element=prompt.NAME, x=AT, y=AT),
        prompt._tool("type", x=AT, y=AT, text=prompt.TEXT, submit=submit),
        prompt._tool("type_keys", text=prompt.NAME, submit=submit),
        prompt._tool("press_keys", keys=prompt.TEXT),
        prompt._tool("scroll", direction={"enum": ["up", "down"]}),
        prompt._tool("open", name=prompt.NAME, url=prompt.NAME),
        prompt._tool("ask", question=prompt.TEXT),
        prompt._tool("answer", asked_to_know={"const": True}, content=prompt.LOCAL_ANSWER),
        prompt._tool("answer", asked_to_know={"const": False}, content={"type": "string", "maxLength": 10}),
    ]
    return {"type": "object",
            "properties": {"thought": prompt.THOUGHT, "tool_call": {"anyOf": tools},
                           "request_complete": {"type": "boolean"}},
            "required": ["thought", "tool_call", "request_complete"], "additionalProperties": False}


class Pointed:
    """The model, except that a click by sight goes where its decision already said."""

    def __init__(self, model) -> None:
        self._model, self.at = model, (0, 0)

    def __getattr__(self, name: str):
        return getattr(self._model, name)

    def point(self, capture, target, *, stop=None):
        return capture.from_model(*self.at)


class Seeing(Agent):
    def __init__(self, desktop, model, **options) -> None:
        super().__init__(desktop, Pointed(model), **options)

    def _decide(self, obs, why):
        if why:  # a blocked window: no picture, as in the app
            return super()._decide(obs, why)
        capture = self.desktop.capture(alone=True)
        image = capture.image
        if image.width > OVERVIEW_WIDTH:
            height = round(OVERVIEW_WIDTH * image.height / image.width)
            image = image.resize((OVERVIEW_WIDTH, height), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "PNG", compress_level=1)
        url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        lines = [f"Open app: {obs.app}", f"Window: {obs.window}"]
        lines += [f"Address: {obs.url}"] if obs.url else []
        lines += [f"Dialog: {obs.dialog}"] if obs.dialog else []
        said = prompt.messages(self._request, self._turns, "\n".join(lines))
        said[0]["content"] = f"{RULES}\n<output_format>\n{json.dumps(schema())}\n</output_format>"
        said[-1]["content"] = [{"type": "image_url", "image_url": {"url": url}},
                               {"type": "text", "text": said[-1]["content"]}]
        began = time.monotonic()
        for again in (False, True):
            try:
                answer = self.model.complete(said, schema(), stop=self.desktop.stop)
                action = self._read(answer, obs, capture)
                break
            except (Garbled, AttributeError, KeyError, TypeError, ValueError) as error:
                if again:
                    raise ModelError("The model gave an answer I can’t use.") from error
        self._answer = prompt.not_complete(answer)
        self._trace.write("decision", app=obs.app, screen="(a screenshot)", answer=answer,
                          model_seconds=round(time.monotonic() - began, 2))
        return action

    def _read(self, answer, obs, capture):
        said = json.loads(answer)
        call = said["tool_call"]
        if call["tool_name"] in ("click", "type"):
            at = int(call["x"]), int(call["y"])
            if not all(0 <= v <= 1000 for v in at):
                raise ValueError("not a position")
        if call["tool_name"] == "click":
            self.model.at = at
            action = Action(Kind.LOOK, text=str(call["element"]).strip())
        elif call["tool_name"] == "type":
            point = capture.from_model(*at)
            fields = [e for e in obs.elements if e.editable and e.rect.contains(*point)]
            field = min(fields, key=lambda e: e.rect.w * e.rect.h, default=None) or next(
                (e for e in obs.elements if e.editable and e.focused), None)
            action = Action(Kind.TYPE, id=field.id if field else None, text=str(call["text"]),
                            submit=call["submit"] is True)
        else:
            action = prompt._action(call)
        action.last = said.get("request_complete") is True
        return action

    def _note(self, text):
        # What changed is described from the accessibility tree, which this one doesn't get.
        super()._note(re.sub(r"Result: (changed on screen:|some things disappeared).*", "Result: see the screenshot",
                             text, flags=re.DOTALL))


ARMS = {"list": Agent, "screenshot": Seeing}


def run(arm: str, desktop, model, request: str, seconds: float = 60):
    """One request: what came of it and what it cost."""
    asked: list[str] = []
    model.failed = ""
    agent = ARMS[arm](desktop, model, on_event=lambda e: None, max_seconds=seconds,
                      confirm=lambda q: bool(asked.append(q)))
    calls, began = len(model.calls), model.clock.monotonic()
    outcome = agent.run(request, instant_actions=False)
    took = model.clock.monotonic() - began
    made = model.calls[calls:]
    return outcome, {"arm": arm, "request": request, "seconds": round(took, 1), "calls": len(made),
                     "tokens_in": sum(c[1] for c in made), "tokens_out": sum(c[2] for c in made),
                     "status": outcome.status, "message": outcome.message, "answer": outcome.answer,
                     "asked": asked, "service_failure": model.failed}


def note(rows: list, row: dict, ok: bool, where: str) -> None:
    row.update(ok=ok and not row["service_failure"], where=where)
    rows.append(row)
    print(f"{'OK  ' if row['ok'] else 'MISS'} {row['arm']:10} {row['seconds']:5.1f}s {row['calls']} calls "
          f"{row['request']!r}\n       {row['status']}: {(row['answer'] or row['message'])[:400]}\n"
          f"       at {where[:110]!r}" + (f", asked {row['asked']}" if row["asked"] else "")
          + (f"\n       service: {row['service_failure']}" if row["service_failure"] else ""), flush=True)


class Guarded(MacDesktop):
    """Nothing of an app that isn't in ALLOWED is read, and a picture has only the front window in it."""

    def observe(self):
        obs = super().observe()
        if obs.app not in ALLOWED:
            raise DesktopError(f"{obs.app} is in front, which this test doesn't touch")
        return obs

    def capture(self, alone: bool = False):
        return super().capture(alone=True)


def locked() -> bool:
    return bool((apps.Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))


def host(url: str) -> str:
    return urlsplit(url).hostname or url


def right(request: str, truth: str) -> str:
    """What the final address must contain. The user's Chrome can't be asked, so the public page is."""
    if truth.startswith("="):
        return truth[1:]
    if request == "click on the first video":
        return "/watch?v="  # which video is in the window title; YouTube shows everyone their own results
    start, found = {"open the first story": (live.HN, r'class="titleline"><a href="([^"]+)"'),
                    "open the first repository": (live.GH, r'<h2 class="h3 lh-condensed">\s*<a[^>]*?href="(/[^"]+)"')}[request]
    with urllib.request.urlopen(urllib.request.Request(start, headers={"User-Agent": "test"}), timeout=20) as r:
        first = re.search(found, r.read().decode())[1].replace("&amp;", "&")
    return f"item?id={first.split('=')[-1]}" if first.startswith("item?") else first


def real(part: str, model, rows: list) -> None:
    began = time.monotonic()
    while locked() or apps.idle() < IDLE:
        if time.monotonic() - began > WAIT:
            raise SystemExit("The Mac was never idle long enough. Nothing was done.")
        time.sleep(2)
    desktop, touched = Guarded(), []
    watcher = InputWatcher(lambda down: None, lambda what: (touched.append(what), desktop.stop.stop("touched")))
    watcher.start()

    def fresh() -> None:
        if touched:
            raise SystemExit(f"Stopped: someone used the {touched[0]}.")
        desktop.stop = StopToken()

    def front(app: str) -> None:
        fresh()
        desktop.open(desktop.resolve_app(app))
        time.sleep(1.5)

    def window(url: str = "about:blank", wait: float = 1.5) -> None:
        """A new Chrome window, so that none of the tabs that are open is read."""
        fresh()
        subprocess.run(["open", "-na", "Google Chrome", "--args", "--new-window", url], check=True)
        time.sleep(wait)
        subprocess.run(["open", "-a", "Google Chrome"], check=True)
        time.sleep(1.5)
        wanted = url if url == "about:blank" else host(url)
        for _ in range(30):  # a browser that was just started takes a while to be readable
            try:
                obs = desktop.observe()
                if obs.app == "Google Chrome" and wanted in f"{obs.url} {obs.window}":
                    return
            except DesktopError:
                pass  # it is not in front yet
            time.sleep(0.5)
        raise SystemExit("A new Chrome window didn't come to the front, so nothing was sent.")

    def scored(arm: str, request: str, seconds: float = 60):
        fresh()
        _, row = run(arm, desktop, model, request, seconds)
        time.sleep(1.5)
        if touched:
            raise SystemExit(f"Stopped during {request!r}: someone used the {touched[0]}.")
        return row, desktop.observe()

    def close(where: str) -> None:
        """The tab, if it is still the one this test opened, so that the next run starts without it."""
        obs = desktop.observe()
        if where and obs.app == "Google Chrome" and where in obs.url:
            desktop.key("cmd+w")
            time.sleep(1)

    was = apps.theme()
    try:
        if part == "sites":
            for request, start, truth in (t for name in SITES for t in live.TASKS if t[0] == name):
                want = right(request, truth)
                for arm in ARMS:
                    window(start, 4)
                    row, after = scored(arm, request, 45)
                    note(rows, row, want.rstrip("/").casefold() in after.url.casefold(), f"{after.url} | {after.window}")
                    close(host(after.url))
            return
        if part == "gmail":
            for arm in ARMS:
                window()
                row, after = scored(arm, GMAIL, 90)
                opened = bool(re.search(r"mail\.google\.com/.*#[^/]+/\w{10,}", after.url))
                note(rows, row, opened and bool(row["answer"]), after.window)
            return
        for arm in ARMS:
            front("Discord")
            run("list", desktop, model, "go to Direct Messages")
            front("Calculator")
            row, after = scored(arm, "open Discord")
            note(rows, row, after.app == "Discord", after.window)
            home = after.window
            row, after = scored(arm, "open the first server")
            note(rows, row, after.app == "Discord" and after.window != home, after.window)
        print("theme before:", was)
        for arm in ARMS:
            fresh()
            subprocess.run(["pkill", "-x", "System Settings"], check=False)
            front("Calculator")
            row, after = scored(arm, "change my Mac's theme to dark mode")
            note(rows, row, apps.theme() == "Dark", f"{after.app}, theme {apps.theme()}")
            fresh()
            run("list", desktop, model, f"set the appearance to {was.lower()}")
            time.sleep(1)
            print("     theme put back to:", apps.theme(), flush=True)
        for arm in ARMS:
            window()
            row, after = scored(arm, "open Chrome settings and go to the security tab")
            note(rows, row, "settings/security" in after.url, after.url)
            close("chrome://settings")
    finally:
        watcher.stop()
        if part == "apps":
            print(f"theme at the end: {apps.theme()} (was {was})")


def main() -> None:
    parts = sys.argv[1:]
    if not parts or set(parts) - {"sites", "apps", "gmail"}:
        raise SystemExit("sites, apps or gmail")
    args = type("Args", (), {"url": None, "model": ""})()
    with service.chosen(args) as model:
        for part in parts:
            measured(part, model)


def measured(part: str, model) -> None:
    rows: list[dict] = []
    print(f"--- {part}", flush=True)
    try:
        real(part, model, rows)
    finally:
        for arm in ARMS:
            mine = [r for r in rows if r["arm"] == arm]
            if mine:
                print(f"== {arm}: {sum(r['ok'] for r in mine)}/{len(mine)}, {sum(r['seconds'] for r in mine):.1f} s "
                      f"in all, {sum(r['calls'] for r in mine)} calls, {sum(r['tokens_in'] for r in mine)} tokens "
                      f"in, {sum(r['tokens_out'] for r in mine)} out")
        out = Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}-sight-only-{part}.json"  # not in git
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({**model.report(), "tasks": rows}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

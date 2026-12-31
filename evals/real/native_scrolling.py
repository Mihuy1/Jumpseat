"""Scrolling in a native window: the real reading and moving of `MacDesktop`, pointed at a test window of our own that stays
behind the user's windows (`native_window.py`). No model: its answers are written here. The truth is what the window itself
says about how far each part is scrolled. The wheel is pretended: the test window moves itself when told where.

    uv run python -m evals.real.native_scrolling
    JUMPSEAT_CONFIG=... uv run python -m evals.real.native_scrolling --choice   # which tool the model picks, one call each
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

from PIL import Image

from jumpseat import listing
from jumpseat.agent import scrolling
from jumpseat.agent.loop import Agent
from jumpseat.agent.prompt import messages, observation, schema
from jumpseat.desktop import macos_ax as ax
from jumpseat.desktop import macos_read, macos_scroll
from jumpseat.desktop.macos import MacDesktop
from jumpseat.types import Capture, DesktopError, Observation, Position, Rect

from . import service

WINDOW = Path(__file__).with_name("native_window.py")


class Window:
    """The test window in its own process, and what it last said about its parts."""

    def __init__(self, layout: str) -> None:
        self.parts: dict[str, tuple[float, float]] = {}
        self.wheels: list[str] = []
        self.process = subprocess.Popen([sys.executable, str(WINDOW), layout, "60"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True)
        OURS.append(self.process.pid)
        ready = threading.Event()

        def read() -> None:
            for line in self.process.stdout:
                words = line.split()
                if words[:1] == ["READY"]:
                    ready.set()
                elif words[:1] == ["POS"]:
                    self.parts[words[1]] = float(words[2]), float(words[3])
                elif words[:1] == ["WHEEL"]:
                    self.wheels.append(words[1])

        threading.Thread(target=read, daemon=True).start()
        ready.wait(10)
        time.sleep(1.0)  # its first report, and accessibility catching up

    def share(self, name: str) -> float:
        """How far down a part is, 0 to 1. A table's header counts as above its first row."""
        above, room = self.parts[name]
        low = min(above, 0.0)
        return (above - low) / (room - low) if room - low > 0 else 0.0

    def send(self, line: str) -> None:
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()

    def close(self) -> None:
        self.process.kill()
        self.process.wait(5)


class NativeMac(MacDesktop):
    """Reads and scrolls the test window only. Anything else that would reach the screen or the user's apps is refused."""

    __test__ = False

    def __init__(self, window: Window) -> None:
        super().__init__()
        self.window, self.log = window, []

    def _front(self) -> Any:
        return macos_read.front(self.window.process.pid)

    def capture(self, alone: bool = False) -> Capture:
        return Capture(Image.new("RGB", (900, 560), "white"), (0, 0), 1)

    def element_at(self, x: float, y: float) -> None:
        return None

    def _free_point(self, area: Rect, pid: int) -> tuple[float, float]:
        return area.center  # other windows are in front of ours: the pretended wheel needs no free spot

    def _wheel(self, x: float, y: float, dx: float, dy: float) -> None:
        self.log.append(f"wheel {dy:.0f}")
        self.window.send(f"wheel {x} {y} {dy}")
        time.sleep(0.05)

    def _set_bar(self, bar: macos_scroll.Bar, far: float, now: Position | None = None) -> bool:
        did = super()._set_bar(bar, far, now)
        self.log.append(f"bar {far:.0f}" if did else "no bar")
        return did

    def _refuse(self, *args: Any, **kwargs: Any) -> None:
        raise DesktopError("the test only scrolls")

    click = click_at = key = set_text = type_text = type_keys = menu = open = set_slider = reveal = _refuse


class Scripted:
    host = "written.answers"  # as a cloud model, which is told where the main part is

    def __init__(self, call: dict) -> None:
        self.call, self.seen = call, []

    def complete(self, messages, schema, stop=None, **how) -> str:
        self.seen.append(messages[-1]["content"])
        call = self.call if len(self.seen) == 1 else {"tool_name": "finish"}
        return json.dumps({"thought": "", "tool_call": call, "request_complete": True})


@dataclass
class Case:
    name: str
    layout: str
    call: dict  # the model's answer; an "id" of a name is the number of the first thing with that name
    part: str  # that should move
    goal: float | None  # where it should end, 0 to 1; None: by `by` screens from where it began
    by: float = 0.0
    line: bool = True  # whether the model should be told where the main part is
    done: bool = True
    before: Callable[[NativeMac], None] | None = None
    wheel: bool = False  # whether the pretended wheel is to be used


def down(screens: float, id: int | str = 0) -> dict:
    return {"tool_name": "scroll", "direction": "down", "screens": screens, "id": id}


def to(percent: int, id: int | str = 0) -> dict:
    return {"tool_name": "scroll_to", "percent": percent, "id": id}


def no_bar(mac: NativeMac) -> None:
    mac._set_bar = lambda bar, far, now=None: mac.log.append("no bar") or False


CASES = [
    Case("half", "main", to(50), "text", 0.5),
    Case("quarter", "main", to(25), "text", 0.25),
    Case("bottom", "main", to(100), "text", 1.0),  # no wait for more here: under a second
    Case("top", "main", to(0), "text", 0.0),
    Case("two-screens", "main", {"tool_name": "scroll", "direction": "down", "screens": 2, "id": 0}, "text", None, 2),
    Case("a-bit-up", "main", {"tool_name": "scroll", "direction": "up", "screens": 0.3, "id": 0}, "text", None, -0.3),
    Case("sidebar-end", "main", to(100, "Sidebar 3"), "sidebar", 1.0),
    Case("dialog-half", "sheet", to(50), "choices", 0.5),
    Case("wheel-half", "main", to(50), "text", 0.5, before=no_bar, wheel=True),
    Case("wheel-screens", "main", down(2), "text", None, 2, before=no_bar, wheel=True),
    Case("at-end", "main", down(2), "", None, done=False, wheel=True),
    Case("dialog-screens", "sheet", down(2), "choices", None, 2),
    Case("dialog-button", "sheet", down(2, "Close"), "choices", None, 2),
    Case("unclear", "twin", to(50), "", None, line=False, done=False),
]


def number_of(mac: NativeMac, name: str) -> int:
    """Of what is called that. The words of a row in a list are the value of a field in it."""
    return next(e.id for e in mac.observe().elements if name in (e.name, e.value))


def run(case: Case, runs: Path) -> str:
    window = Window(case.layout)
    mac = NativeMac(window)
    try:
        if case.name == "top":
            mac.move(scrolling.anchor(mac.observe()), 5000)  # from the bottom
            time.sleep(0.4)
        if case.name == "at-end":
            mac.move(scrolling.anchor(mac.observe()), 100000)
            time.sleep(0.4)
        if case.name == "a-bit-up":
            mac.move(scrolling.anchor(mac.observe()), 3000)
            time.sleep(0.4)
        call = dict(case.call)
        if isinstance(call.get("id"), str):
            call["id"] = number_of(mac, call["id"])
        if case.before:
            case.before(mac)
        mac.log, began = [], dict(window.parts)
        model = Scripted(call)
        outcome = Agent(mac, model, on_event=lambda e: None, confirm=lambda q: False, runs=runs, max_actions=3).run("scroll", instant_actions=False)
        time.sleep(0.4)
        said = next((x for x in model.seen[0].splitlines() if x.startswith("Scrolled to:")), "")
        wrong = []
        moved = [n for n in window.parts if abs(window.parts[n][0] - began[n][0]) >= 1]
        if moved != ([case.part] if case.part else []):
            wrong.append(f"moved: {moved or 'nothing'}")
        if case.part:
            share = window.share(case.part)
            if case.goal is not None:
                far = abs(share - case.goal) * window.parts[case.part][1]
                if far > (2 if case.goal in (0, 1) else 0.05 * window.parts[case.part][1]):
                    wrong.append(f"ended at {share:.1%}")
            else:
                # The text's view, less the gap the window leaves for a table's header; the dialog's list, less its header.
                view = 540 if case.part == "text" else 240
                went = (window.parts[case.part][0] - began[case.part][0]) / view
                if abs(went - case.by) > 0.1:
                    wrong.append(f"went {went:.2f} screens")
        if bool(said) != case.line:
            wrong.append(f"line {said!r}")
        elif said and case.part:
            first = (began[case.part][0] - min(0.0, began[case.part][0])) / window.parts[case.part][1]
            told = said.split()[2].rstrip("%")
            if told.isdigit() and abs(int(told) / 100 - first) > 0.03:
                wrong.append(f"the line said {said!r}, but it was at {first:.1%}")
        if (outcome.status == "done") != case.done:
            wrong.append(f"status {outcome.status}")
        if any(w.startswith("wheel") for w in mac.log) != case.wheel:
            wrong.append("the wheel was not used" if case.wheel else "the wheel was used")
        print(f"{'OK  ' if not wrong else 'MISS'} {case.name:12} {outcome.seconds:4.1f}s; {'; '.join(mac.log)[:80]} | "
              f"{outcome.message} | first: {said or 'no line'}" + (f"\n       -> {', '.join(wrong)}" if wrong else ""),
              flush=True)
        return "; ".join(wrong)
    finally:
        mac.close()
        window.close()


def timings() -> None:
    """What reading the position costs before every question, and how long it takes when the app doesn't answer."""
    window = Window("main")
    mac = NativeMac(window)
    try:
        obs = mac.observe()
        took = []
        for _ in range(9):
            macos_scroll._kept = None  # each question comes after the last one was answered, so nothing is kept
            began = time.perf_counter()
            scrolling.where(mac, obs)
            took.append((time.perf_counter() - began) * 1000)
        window.send("hang 3")
        time.sleep(0.2)
        macos_scroll._kept = None
        began = time.perf_counter()
        hung = scrolling.where(mac, obs)
        slow = time.perf_counter() - began
        macos_scroll._kept = None
        began = time.perf_counter()
        bar = macos_scroll.native(scrolling.anchor(obs).handle.ref, True)
        alone = time.perf_counter() - began
        print(f"position: median {statistics.median(took):.1f} ms, at most {max(took):.1f}; while the app hangs "
              f"{slow * 1000:.0f} ms in all, {'no line' if hung is None else 'a line'}; the scroll bar's part alone "
              f"{alone * 1000:.0f} ms, {'nothing' if bar is None else 'found'}", flush=True)
        time.sleep(3)
    finally:
        mac.close()
        window.close()


def main_part(call: dict, obs: Observation) -> bool:
    """0, or the text that is the main part: the same in effect."""
    found = obs.by_id(call.get("id") or 0)
    return not call.get("id") or found is not None and found.role == "textarea"


CHOICES = [  # a request, and whether the model's answer is right in effect
    ("scroll down half way", lambda c, o: c.get("tool_name") in ("scroll_to", "scroll_to_percent") and 45 <= c.get("percent", -1) <= 55
     and main_part(c, o)),
    ("go all the way to the bottom", lambda c, o: c.get("tool_name") in ("scroll_to", "scroll_to_percent") and c.get("percent") == 100
     and main_part(c, o)),
    ("scroll the list on the left to the end", lambda c, o: c.get("tool_name") in ("scroll_to", "scroll_to_percent") and c.get("percent") == 100
     and (o.by_id(c.get("id") or 0) or SimpleNamespace(name="")).name.startswith("Sidebar")),
    ("scroll down a bit", lambda c, o: c.get("tool_name") == "scroll" and c.get("direction") == "down"
     and 0.05 <= c.get("screens", -1) <= 1 and main_part(c, o)),
]


def choice(show: bool) -> None:
    """One question to the model of the settings for each request, on the main layout from its top. Nothing is done."""
    window = Window("main")
    mac = NativeMac(window)
    right = 0
    try:
        obs: Observation = mac.observe()
        obs.position = scrolling.where(mac, obs)
        with service.chosen(SimpleNamespace(url="", model=""), frozenset({obs.app})) as model:
            cloud = bool(model.host)
            shown = listing.describe(obs, more=listing.MORE if cloud else 0)
            seen = observation(obs, shown.text, where=scrolling.line(obs.position))
            if show:
                print(seen[:900])
            for request, ok in CHOICES:
                answer = json.loads(model.complete(messages(request, [], seen, "", cloud, cloud),
                                                   schema(shown.ids, False, frozenset(), cloud, cloud), stop=mac.stop))
                call = {k: v for k, v in answer["tool_call"].items() if k != "marks" or v}
                good = ok(call, obs)
                right += good
                print(f"{'OK  ' if good else 'MISS'} {request!r}: {json.dumps(call)[:140]} complete={answer['request_complete']}",
                      flush=True)
    finally:
        mac.close()
        window.close()
    print(f"== {right}/{len(CHOICES)}")


OURS: list[int] = []  # the test windows' processes


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--choice", action="store_true", help="only which tool the model picks: one cloud call per request")
    p.add_argument("--list", action="store_true", help="with --choice: print the start of what the model reads")
    args = p.parse_args()
    if args.choice:
        choice(args.list)
        return
    right = 0
    watching, fronts = True, set()

    def watch() -> None:  # whether one of our windows ever came to the front; the user may switch apps meanwhile
        while watching:
            fronts.add(ax.frontmost_pid())
            time.sleep(0.03)

    threading.Thread(target=watch, daemon=True).start()
    try:
        with TemporaryDirectory() as runs:
            for case in CASES:
                right += not run(case, Path(runs))
                if fronts & set(OURS):
                    print("STOPPED: the test window came to the front", flush=True)
                    return
        timings()
    finally:
        watching = False
    print(f"{right} of {len(CASES)} right; a test window in front: {bool(fronts & set(OURS))}")


if __name__ == "__main__":
    main()

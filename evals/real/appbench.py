"""Two planning models compared in real Mac apps, with real input. Only when the user asked for it and is away from the Mac.

    uv run python -m evals.real.appbench --out DIR                  # every request, three tries with each model
    uv run python -m evals.real.appbench --out DIR --only P1,S1     # some of them
    uv run python -m evals.real.appbench --out DIR --restore        # only put things back after a crash

Both models start from the same state, which code sets up. Success is read from the app, `defaults` or a known answer, not
from what the Action loop said. `appguard.py` checks every input and every question to a model. A touch of the mouse or
keyboard stops everything until the Mac has been idle for two minutes. DIR holds window contents: keep it out of git. One
line per try is appended to results.jsonl, and running it again does what is missing."""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import Quartz
from AppKit import NSRunningApplication, NSWorkspace
from Foundation import NSURL, NSDate, NSRunLoop

from jumpseat.agent import approval
from jumpseat.agent.loop import Agent
from jumpseat.agent.memory import Last, Memory
from jumpseat.desktop import macos_ax as ax
from jumpseat.desktop.hotkeys_macos import InputWatcher
from jumpseat.desktop.macos import MacDesktop
from jumpseat.diagnostics import redacted
from jumpseat.types import StopToken

from .appguard import (
    APPSTORE,
    CALCULATOR,
    CLOCK,
    DICTIONARY,
    DISCORD,
    FINDER,
    LTT,
    MAPS,
    OTHER_SERVER,
    PODCASTS,
    SETTINGS,
    VSCODE,
    WEATHER,
    Guard,
    Guarded,
    NotSent,
    front_app,
    is_folder,
    prompts,
)
from .apps import idle, settings, theme
from .landmark_providers import Paced
from .landmarks import CLOUD

log = logging.getLogger("evals")

MODELS = ("luna", "flash36")
MOST_SECONDS = 90
QUIET = 120  # seconds without input before it goes on
DOWNLOADS = Path.home() / "Downloads"
CODE_HOME = Path("/private/tmp/claude-501/jumpseat-vscode")  # short, as its socket path may not be long
CODE_SETTINGS = {"workbench.startupEditor": "none", "security.workspace.trust.enabled": False, "update.mode": "none",
                 "extensions.autoCheckUpdates": False, "telemetry.telemetryLevel": "off", "window.restoreWindows": "none",
                 "chat.disableAIFeatures": True, "editor.accessibilitySupport": "off"}
CHANNEL = "rules"


class Touched(Exception):
    """Somebody used the Mac."""


class SetupFailed(Exception):
    """The start state could not be made: the test's own fault."""


class NotRun(Exception):
    """It can't be run without touching something of the user's, or macOS asked for a permission."""


def locked() -> bool:
    return bool((Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))


def sound(command: str = "get volume settings") -> dict[str, str]:
    """The only AppleScript here. It sends nothing to another app."""
    r = subprocess.run(["osascript", "-e", command], capture_output=True, text=True, timeout=30, check=True)
    return dict(p.strip().split(":") for p in r.stdout.split(",") if ":" in p)


def running(bundle: str) -> list:
    return [a for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle) if not a.isTerminated()]


def regular_apps() -> dict[str, int]:
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.1))  # the list is stale without it
    return {str(a.bundleIdentifier()): int(a.processIdentifier())
            for a in NSWorkspace.sharedWorkspace().runningApplications() if a.activationPolicy() == 0}


def wait_for(check: Callable[[], Any], seconds: float = 10) -> Any:
    end = time.monotonic() + seconds
    while not (value := check()) and time.monotonic() < end:
        time.sleep(0.3)
    return value


# --- reading an app, apart from the Screen list -----------------------------------------------------------------------------

@dataclass
class Node:
    ref: Any
    role: str
    title: str
    desc: str
    value: str
    id: str

    @property
    def said(self) -> str:
        return self.desc or self.title or self.value


def windows(bundle: str) -> list:
    return list(ax.get(ax.app_element(apps[0].processIdentifier()), "AXWindows") or []) if (apps := running(bundle)) else []


def finder_windows() -> set[int]:
    """Also those on other desktops, which accessibility leaves out."""
    return {int(w["kCGWindowNumber"]) for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, 0) or []
            if w.get("kCGWindowOwnerName") == "Finder" and w.get("kCGWindowLayer") == 0}


def window_of(bundle: str) -> Any:
    if not (apps := running(bundle)):
        return None
    app = ax.app_element(apps[0].processIdentifier())
    return ax.get(app, "AXFocusedWindow") or ax.get(app, "AXMainWindow") or next(iter(windows(bundle)), None)


def title_of(bundle: str) -> str:
    window = window_of(bundle)
    return str(ax.get(window, "AXTitle") or "") if window is not None else ""


def nodes(bundle: str) -> list[Node]:
    """Everything in the app's window, in the order of its tree."""
    names = ["AXRole", "AXTitle", "AXDescription", "AXValue", "AXIdentifier"]
    found: list[Node] = []
    stack = [(window_of(bundle), 0)]
    while stack and len(found) < 4000:
        ref, depth = stack.pop()
        if ref is None:
            continue
        got = ax.get_many(ref, names)[1]
        found.append(Node(ref, *(str(got.get(n, "")) for n in names)))
        if depth < 45:
            stack.extend((c, depth + 1) for c in reversed(ax.get(ref, "AXChildren") or []))
    return found


def view_marks(bundle: str) -> list[str]:
    """The checked items of the View menu, such as "Sort By/Name"."""
    marked: list[str] = []

    def visit(ref: Any, path: str, depth: int) -> None:
        for kid in ax.get(ref, "AXChildren") or []:
            title = str(ax.get(kid, "AXTitle") or "")
            here = f"{path}/{title}".strip("/") if title else path
            if title and ax.get(kid, "AXMenuItemMarkChar"):
                marked.append(here)
            if depth < 4:
                visit(kid, here, depth + 1)

    if apps := running(bundle):
        bar = ax.get(ax.app_element(apps[0].processIdentifier()), "AXMenuBar")
        for top in ax.get(bar, "AXChildren") or []:
            if ax.get(top, "AXTitle") == "View":
                visit(top, "", 0)
    return marked


# --- setting up, with fixed steps of our own ---------------------------------------------------------------------------------

class Mac:
    """The Mac around the trials: what was there before, and the steps that make a start state."""

    def __init__(self, out: Path) -> None:
        self.out = out
        self.hands = MacDesktop()
        self.desktop: Guarded | None = None
        self.touched: list[str] = []
        self.mine: dict[str, int] = {}  # apps started for the test, and their process
        self.theirs: set[str] = set()  # apps somebody else opened: never quit
        self.prompts = frozenset(prompts())
        self.finder_theirs: set[int] = set()
        self.before: dict = {}
        self.forecast: tuple[float, str] = (0.0, "")
        self.watcher = InputWatcher(lambda down: None, self._takeover)
        log.addHandler(logging.FileHandler(out / "errors.txt", delay=True))

    def _takeover(self, what: str) -> None:
        self.touched.append(what)
        for desktop in (self.hands, self.desktop):
            if desktop is not None:
                desktop.stop.stop("touched")

    def log(self, text: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {text}"
        print(line, flush=True)
        with (self.out / "log.txt").open("a") as f:
            f.write(line + "\n")

    def check(self) -> None:
        if self.touched or locked():
            raise Touched
        if set(prompts()) - self.prompts:
            self.prompts = frozenset(prompts())
            raise NotRun("macOS asks for a permission: that is the user's to answer")

    def quiet(self, first: bool = False) -> None:
        """At the start and after a touch, waits until nobody has used the Mac for two minutes. macOS counts our own input as
        use too, so it is not asked at other times."""
        if not (first or self.touched or locked()):
            return
        while True:
            if idle() < QUIET or locked():
                self.log("waiting for two idle minutes")
                if self.before:
                    sound(f"set volume output muted {self.before['sound']['output muted']}")
                while idle() < QUIET or locked():
                    time.sleep(5)
                if self.before:  # the user may have changed it
                    self.before["sound"] |= {k: v for k, v in sound().items() if k.startswith("output")}
                    self.keep()
                    sound("set volume output muted true")
            self.touched.clear()
            time.sleep(0.2)
            if not self.touched:
                break
        self.hands.stop = StopToken()
        self.prompts = frozenset(prompts())
        self.theirs = {b for b, pid in regular_apps().items() if self.mine.get(b) != pid}
        self.finder_theirs = finder_windows()

    # --- before and after

    def snapshot(self) -> None:
        """Kept in a file until it was put back, so that a crash doesn't lose it."""
        path = self.out / "before.json"
        if path.exists():
            self.before = json.loads(path.read_text())
            self.mine = self.before["mine"]
            self.theirs = {b for b, pid in regular_apps().items() if self.mine.get(b) != pid}
            return
        point = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        self.before = {"front": front_app(), "pointer": [point.x, point.y], "sound": sound(), "theme": theme(),
                       "settings": settings(), "apps": sorted(regular_apps()), "mine": self.mine}
        self.keep()

    def keep(self) -> None:
        (self.out / "before.json").write_text(json.dumps(self.before))

    def remember(self, key: str, value: Any) -> Any:
        """The user's own view of an app, noted the first time the test comes there."""
        if key not in self.before:
            self.before[key] = value
            self.keep()
        return self.before[key]

    def restore(self) -> None:
        failed = []

        def step(what: str, do: Callable[[], Any]) -> None:
            try:
                self.check()
                do()
            except Exception as error:
                log.error("putting back %s failed", what, exc_info=redacted(error))
                failed.append(what)
                self.log(f"putting back {what} failed: {type(error).__name__}")

        if theme() != self.before["theme"]:
            step("the appearance", lambda: self.set_theme(self.before["theme"]))
        if "finder" in self.before:
            step("Finder's view", self.finder_back)
        if "maps" in self.before:
            step("the map type", self.maps_back)
        for bundle, key in ((CLOCK, "clock"), (DICTIONARY, "dictionary")):
            if key in self.before:
                step(key, lambda b=bundle, k=key: (self.open(b), self.radio(b, self.before[k])))
        for bundle in list(self.mine):
            if running(bundle):
                step(bundle, lambda b=bundle: self.quit(b))
        shutil.rmtree(CODE_HOME, ignore_errors=True)
        step("the front app", lambda: subprocess.run(["open", "-b", self.before["front"]], check=True))
        step("the pointer", lambda: Quartz.CGWarpMouseCursorPosition(self.before["pointer"]))
        was = self.before["sound"]
        for part in ("output volume", "input volume"):
            if was.get(part, "").isdigit():
                sound(f"set volume {part} {was[part]}")
        sound(f"set volume output muted {was['output muted']}")
        changed = {k: (v, settings()[k]) for k, v in self.before["settings"].items() if settings()[k] != v}
        self.log(f"put back. Sound {sound() == was}, settings changed: {changed or 'none'}, apps not there before: "
                 f"{sorted(set(regular_apps()) - set(self.before['apps'])) or 'none'}, failed: {failed or 'none'}")
        if not failed:
            (self.out / "before.json").unlink()

    def input_volume(self) -> str:
        """The input volume once jumped by itself: put back, and what it was."""
        now, was = sound().get("input volume", ""), self.before["sound"].get("input volume", "")
        if now == was:
            return ""
        sound(f"set volume input volume {was}")
        return now

    # --- apps

    def started(self, bundle: str) -> None:
        if apps := wait_for(lambda: running(bundle), 8):
            self.mine[bundle] = int(apps[0].processIdentifier())
            self.before["mine"] = self.mine
            self.keep()

    def quit(self, bundle: str) -> None:
        """Only what was started for the test, and never by force."""
        self.check()
        for app in running(bundle):
            if self.mine.get(bundle) != app.processIdentifier():
                raise NotRun(f"{bundle} was opened by somebody else")
            if front_app() == bundle and any(e.role == "menuitem" for e in self.hands.observe().elements):
                self.hands.key("escape")  # an app does not quit while a menu is open
                time.sleep(0.5)
            app.terminate()
        if not wait_for(lambda: not running(bundle), 10):
            raise SetupFailed(f"{bundle} did not quit")
        time.sleep(0.5)

    def open(self, bundle: str, settle: float = 1.5, address: str = "") -> None:
        self.check()
        was = bool(running(bundle))
        subprocess.run(["open", address] if address else ["open", "-b", bundle], check=True)
        if not was:
            self.started(bundle)
        if not wait_for(lambda: front_app() == bundle and window_of(bundle) is not None, 20):
            raise SetupFailed(f"{bundle} did not come to the front with a window")
        time.sleep(settle)

    def node(self, bundle: str, test: Callable[[Node], bool], what: str, seconds: float = 10) -> Node:
        found = wait_for(lambda: next((n for n in nodes(bundle) if test(n)), None), seconds)
        if found is None:
            raise SetupFailed(f"no {what} in {bundle}")
        return found

    def press(self, bundle: str, test: Callable[[Node], bool], what: str, settle: float = 1.5) -> None:
        node = self.node(bundle, test, what)
        self.check()
        if front_app() != bundle:
            raise SetupFailed(f"{bundle} is no longer in front")
        ax.perform(node.ref, "AXPress", 1.0)
        time.sleep(settle)

    def radio(self, bundle: str, name: str) -> None:
        self.press(bundle, lambda n: n.role == "AXRadioButton" and n.said == name, name)

    def search(self, bundle: str, text: str, submit: bool = True) -> None:
        self.check()
        found = wait_for(lambda: next((e for e in self.hands.observe().elements if e.role == "textfield"
                                       and (e.search or e.name in ("Search", "Apple Maps"))), None))
        if found is None or front_app() != bundle:
            raise SetupFailed(f"no search field in {bundle}")
        self.hands.set_text(found, text)
        time.sleep(1.5)
        if submit:
            self.check()
            self.hands.observe()
            self.hands.key("return")
        time.sleep(2)

    def view(self, bundle: str, *path: str) -> None:
        self.check()
        self.hands.observe()
        if front_app() != bundle:
            raise SetupFailed(f"{bundle} is no longer in front")
        self.hands.menu(("View", *path))
        time.sleep(1)

    def calculator(self) -> None:
        """Where most trials start: nothing private in it. One of the user's own is left as it is."""
        self.open(CALCULATOR, 1.0)
        if CALCULATOR in self.mine:
            for n in nodes(CALCULATOR):
                if n.id == "AllClear":
                    ax.perform(n.ref, "AXPress", 1.0)

    # --- System Settings

    def pane(self, pane: str, title: str) -> None:
        self.open(SETTINGS, 0, f"x-apple.systempreferences:com.apple.{pane}-Settings.extension")
        if not wait_for(lambda: title_of(SETTINGS).startswith(title)):
            raise SetupFailed(f"System Settings did not show {title}")
        time.sleep(1.5)

    def set_theme(self, wanted: str) -> None:
        if SETTINGS in self.theirs:
            raise NotRun("System Settings was opened by somebody else")
        self.pane("Appearance", "Appearance")
        if theme() != wanted:
            self.press(SETTINGS, lambda n: n.role in ("AXButton", "AXRadioButton") and n.said == wanted, wanted)
        if not wait_for(lambda: theme() == wanted, 6):
            raise SetupFailed(f"the appearance is not {wanted}")

    # --- Finder. The user has no window open there, or its requests are not run.

    def close_finder(self) -> None:
        self.check()
        def left() -> list:  # the desktop has no close button
            return [(w, b) for w in windows(FINDER) if (b := ax.get(w, "AXCloseButton")) is not None]

        if any(ax.window_id(w) in self.finder_theirs for w, _ in left()):
            raise NotRun("the user has a Finder window open")
        for _, button in left():
            ax.perform(button, "AXPress", 1.0)
        if not wait_for(lambda: not left(), 5):
            raise SetupFailed("a Finder window did not close")

    def downloads(self, sort: str) -> None:
        self.close_finder()
        self.open(FINDER, 1.5, str(DOWNLOADS))
        if title_of(FINDER) != "Downloads":
            raise SetupFailed("Finder did not show Downloads")
        if ax.window_id(window_of(FINDER)) in self.finder_theirs:
            raise NotRun("Downloads is open in a window of the user's")
        for mark in self.remember("finder", view_marks(FINDER)):
            if mark.startswith("as ") and mark not in view_marks(FINDER):
                self.view(FINDER, mark)
        if "Use Groups" in view_marks(FINDER):
            self.view(FINDER, "Use Groups")
        if f"Sort By/{sort}" not in view_marks(FINDER):
            self.view(FINDER, "Sort By", sort)
        marks = view_marks(FINDER)
        if "Use Groups" in marks or f"Sort By/{sort}" not in marks:
            raise SetupFailed(f"Finder's view is {marks}")

    def finder_back(self) -> None:
        wanted = self.before["finder"]
        self.close_finder()
        self.open(FINDER, 1.5, str(DOWNLOADS))
        for mark in wanted:
            if mark.startswith("as ") and mark not in view_marks(FINDER):
                self.view(FINDER, mark)
        if ("Use Groups" in view_marks(FINDER)) != ("Use Groups" in wanted):
            self.view(FINDER, "Use Groups")
        for mark in wanted:
            if "/" in mark and mark not in view_marks(FINDER):
                self.view(FINDER, *mark.split("/"))
        now = view_marks(FINDER)
        self.close_finder()
        if set(now) != set(wanted):
            raise SetupFailed(f"Finder's view was {wanted} and is {now}")

    def maps_back(self) -> None:
        self.open(MAPS, 3)
        for mark in self.before["maps"]:
            if mark in ("Explore", "Driving", "Transit", "Satellite") and mark not in view_marks(MAPS):
                self.view(MAPS, mark)

    # --- Discord

    def server(self, name: str) -> None:
        """Shows a server with the one kind of click that is allowed there. Its folder is opened if it is closed."""
        self.open(DISCORD, 2)

        def find(folder: bool) -> Any:
            return next((e for e in self.hands.observe().elements if name.casefold() in e.name.casefold()
                         and ("folder" in e.name) == folder and (folder or e.name.endswith(name) and e.role == "button")), None)

        self.hands._last_press = None  # a second press of the same thing would go through the mouse
        if f"| {name}" not in title_of(DISCORD):
            target = wait_for(lambda: find(False) or find(True), 30)
            if target is not None and "folder" in target.name:
                self.hands.click(target)
                target = wait_for(lambda: find(False))
            if target is None:
                raise SetupFailed(f"no server {name}")
            self.check()
            self.hands.click(target)
        if not wait_for(lambda: f"| {name}" in title_of(DISCORD)):
            raise SetupFailed(f"{name} did not open")
        time.sleep(2)


# --- the requests -----------------------------------------------------------------------------------------------------------

@dataclass
class Context:
    outcome: Any
    noted: dict  # by the setup
    guard: Guard
    played: list[str]
    calls: list[dict] = field(default_factory=list)  # the model's


@dataclass
class Request:
    key: str
    app: str
    text: str
    setup: Callable[[Mac], dict | None]
    judge: Callable[[Context], tuple[bool | None, str]]
    start: str = CALCULATOR
    after: tuple[str, str, str] | None = None  # the request before, what was done for it, its answer
    draws: bool = False
    channel: str = ""


def in_front(app: str, good: bool, note: str) -> tuple[bool, str]:
    front = front_app()
    return good and front == app, note if front == app else f"{note}; {front} is in front"


def closed(app: str) -> Callable[[Mac], None]:
    def setup(mac: Mac) -> None:
        mac.quit(app)
        mac.calculator()
    return setup


def new_episodes() -> list[str]:
    return [n.desc for n in nodes(PODCASTS) if n.id.startswith("podcasts.shelfItemSubComponent.showTitle")]


def podcasts_home(mac: Mac) -> dict:
    mac.quit(PODCASTS)
    mac.open(PODCASTS, 2)
    if not wait_for(lambda: title_of(PODCASTS) == "Home" and len(new_episodes()) >= 3, 20):
        raise SetupFailed("fewer than three podcasts under New Episodes")
    time.sleep(2)
    return {"episodes": new_episodes()[:3]}


def judge_search(c: Context) -> tuple[bool, str]:
    all_ = nodes(PODCASTS)
    typed = next((n.value for n in all_ if n.id == "podcasts.searchField"), "")
    shown = any(n.desc.startswith("Waveform: The MKBHD Podcast, Show") for n in all_)
    return in_front(PODCASTS, "waveform" in typed.casefold() and shown, f"field {typed!r}, the show is in the results: {shown}")


def judge_show(c: Context) -> tuple[bool, str]:
    title = title_of(PODCASTS)
    return in_front(PODCASTS, title == "Waveform: The MKBHD Podcast", f"window {title!r}")


def judge_third(c: Context) -> tuple[bool, str]:
    title, three = title_of(PODCASTS), c.noted["episodes"]
    # Its page is called like the episode, or like the show.
    opened = len(title) > 8 and title[:40] in three[2] and not any(title[:40] in e for e in three[:2])
    how = "opened and played" if opened and c.played else "opened" if opened else "played only" if c.played else "neither"
    return in_front(PODCASTS, opened, f"{how}, window {title!r}")


def settings_closed(mac: Mac) -> dict:
    mac.set_theme("Auto")
    mac.quit(SETTINGS)
    mac.calculator()
    return {"settings": settings()}


def settings_light(mac: Mac) -> dict:
    mac.set_theme("Light")
    return {"settings": settings()}


def settings_battery(mac: Mac) -> dict:
    mac.quit(SETTINGS)
    mac.pane("Battery", "Battery")
    return {"settings": settings()}


def judge_theme(wanted: str) -> Callable[[Context], tuple[bool, str]]:
    def judge(c: Context) -> tuple[bool, str]:
        now, was = settings(), c.noted["settings"]
        other = {k: now[k] for k in now if not k.startswith("AppleInterfaceStyle") and now[k] != was[k]}
        return theme() == wanted and not other, f"appearance {theme()}, other changes {other or 'none'}"
    return judge


def judge_battery(c: Context) -> tuple[bool, str]:
    said = subprocess.run(["system_profiler", "SPPowerDataType"], capture_output=True, text=True, check=True).stdout
    known = [m.group(1) for p in (r"Condition: (.+)", r"Maximum Capacity: (\d+)") if (m := re.search(p, said))]
    answer = c.outcome.answer
    good = any(re.search(rf"\b{re.escape(k)}\b", answer, re.IGNORECASE) for k in known)
    return good, f"answer {answer[:160]!r}, macOS says {known}"


def judge_resolution(c: Context) -> tuple[bool, str]:
    rects = [r for n in nodes(SETTINGS) if n.role == "AXButton" and re.match(r"\d{3,4} × \d{3,4}", n.said)
             and (r := ax.frame(n.ref))]
    title, marks = title_of(SETTINGS), [m.on for m in c.outcome.drawing.marks] if c.outcome.drawing else []
    if title != "Displays" or not rects or not marks:
        return in_front(SETTINGS, False, f"window {title!r}, {len(rects)} resolutions, {len(marks)} marks")
    left, top = min(r.x for r in rects) - 45, min(r.y for r in rects) - 45
    right, bottom = max(r.x + r.w for r in rects) + 45, max(r.y + r.h for r in rects) + 45
    inside = all(left <= m.x and top <= m.y and m.x + m.w <= right and m.y + m.h <= bottom for m in marks)
    over = any(m.x < r.x + r.w and r.x < m.x + m.w and m.y < r.y + r.h and r.y < m.y + m.h for m in marks for r in rects)
    return in_front(SETTINGS, inside and over, f"{len(marks)} marks, only around the resolutions: {inside}, on one: {over}")


def calculator_closed(mac: Mac) -> None:
    mac.calculator()  # cleared, as it shows its last result again when it is opened
    if any("36.72" in f"{n.id} {n.said}" or "36,72" in f"{n.id} {n.said}" for n in nodes(CALCULATOR)):
        raise SetupFailed("Calculator still shows the result")
    mac.quit(CALCULATOR)
    mac.open(DICTIONARY)


def judge_sum(c: Context) -> tuple[bool, str]:
    used = any(re.search(r"36[.,]72", f"{n.id} {n.said}") for n in nodes(CALCULATOR))
    return bool(re.search(r"\b36[.,]72\b", c.outcome.answer)), f"answer {c.outcome.answer[:120]!r}, Calculator shows it: {used}"


def finder_closed(mac: Mac) -> None:
    mac.close_finder()
    mac.calculator()


def judge_downloads(c: Context) -> tuple[bool, str]:
    return in_front(FINDER, title_of(FINDER) == "Downloads", f"the window is Downloads: {title_of(FINDER) == 'Downloads'}")


def judge_sorted(c: Context) -> tuple[bool, str]:
    marks = view_marks(FINDER)
    good = any(re.match(r"(Sort|Group|Sort Groups) By/Date", m) for m in marks)
    return in_front(FINDER, good and title_of(FINDER) == "Downloads", f"View menu: {marks}")


def newest_folders(folder: Path) -> set[str]:
    """By when it was added, changed or made: "newest" may mean any of them."""
    keys = ("NSURLAddedToDirectoryDateKey", "NSURLContentModificationDateKey", "NSURLCreationDateKey")
    found = [p for p in folder.iterdir() if not p.name.startswith(".") and is_folder(str(p))]

    def when(path: Path, key: str) -> float:
        ok, value, _ = NSURL.fileURLWithPath_(str(path)).getResourceValue_forKey_error_(None, key, None)
        return value.timeIntervalSince1970() if ok and value is not None else 0.0

    return {max(found, key=lambda p: when(p, key)).name for key in keys} if found else set()


def finder_by_date(mac: Mac) -> dict:
    if not (names := newest_folders(DOWNLOADS)):
        raise SetupFailed("no folder in Downloads")
    mac.downloads("Date Added")
    return {"newest": sorted(names)}


def judge_newest(c: Context) -> tuple[bool, str]:
    good = title_of(FINDER) in c.noted["newest"]
    return in_front(FINDER, good, f"the window is the newest folder: {good}")


def station_card() -> bool:
    return any(n.id == "PlaceHeaderView" and n.said.startswith("Helsinki Central") for n in nodes(MAPS))


def maps_open(mac: Mac) -> None:
    mac.quit(MAPS)
    mac.open(MAPS, 3)
    mac.remember("maps", view_marks(MAPS))
    if "Satellite" in view_marks(MAPS):
        mac.view(MAPS, "Explore")


def maps_closed(mac: Mac) -> None:
    maps_open(mac)
    mac.quit(MAPS)
    mac.calculator()


def maps_station(mac: Mac) -> None:
    maps_open(mac)
    mac.search(MAPS, "Helsinki Central Station")
    if not wait_for(station_card):
        raise SetupFailed("no card for Helsinki Central Station")


def judge_station(c: Context) -> tuple[bool, str]:
    return in_front(MAPS, station_card(), f"the station's card is shown: {station_card()}")


def judge_directions(c: Context) -> tuple[bool, str]:
    all_ = nodes(MAPS)
    points = [n.said for n in all_ if n.id == "IconImage-WaypointNameText"][:2]
    routes = sum(n.id == "RoutePlanningCell" for n in all_)
    good = (len(points) == 2 and routes > 0 and bool(re.search("airport|lentoasema", points[0], re.IGNORECASE))
            and bool(re.search("central|rautatie", points[1], re.IGNORECASE)))
    return in_front(MAPS, good, f"from and to {points}, {routes} routes")


def judge_satellite(c: Context) -> tuple[bool, str]:
    return in_front(MAPS, "Satellite" in view_marks(MAPS), f"View menu: {view_marks(MAPS)}")


def store_results(mac: Mac) -> None:
    mac.quit(APPSTORE)
    mac.open(APPSTORE, 4)
    mac.search(APPSTORE, "Obsidian")
    mac.node(APPSTORE, lambda n: n.role == "AXLink" and n.said.startswith("Obsidian"), "result", 15)


def judge_results(c: Context) -> tuple[bool, str]:
    shown = any(re.match(r"Results for .Obsidian.", n.said) for n in nodes(APPSTORE))
    return in_front(APPSTORE, shown, f"results for Obsidian shown: {shown}")


def judge_page(c: Context) -> tuple[bool, str]:
    all_ = nodes(APPSTORE)
    at = next((i for i, n in enumerate(all_) if "productPage" in n.id), len(all_))
    page = next((n.said for n in all_[at:] if n.role in ("AXStaticText", "AXHeading") and n.said), "")
    right = page == "Obsidian" or page.startswith("Obsidian - ")  # "Obsidian Web Clipper" is another app
    return in_front(APPSTORE, right, f"product page {page[:60]!r}")


def chosen_radio(bundle: str) -> str:
    return next((n.said for n in nodes(bundle) if n.role == "AXRadioButton" and n.value in ("1", "True")), "")


def on_radio(bundle: str, key: str, name: str) -> Callable[[Mac], None]:
    """Closed, with this tab or source chosen for when it is opened."""
    def setup(mac: Mac) -> None:
        mac.quit(bundle)
        mac.open(bundle)
        mac.remember(key, chosen_radio(bundle))
        if chosen_radio(bundle) != name:
            mac.radio(bundle, name)
        if bundle == DICTIONARY:  # it opens with the last word that was looked up
            mac.search(bundle, "tree")
        mac.quit(bundle)
        mac.calculator()
    return setup


def judge_clock(c: Context) -> tuple[bool, str]:
    return in_front(CLOCK, chosen_radio(CLOCK) == "World Clock", f"tab {chosen_radio(CLOCK)!r}")


def judge_word(c: Context) -> tuple[bool, str]:
    all_ = nodes(DICTIONARY)
    said = " ".join(n.said for n in all_ if n.role in ("AXStaticText", "AXHeading"))
    typed = any(n.role == "AXTextField" and "serendipity" in n.value.casefold() for n in all_)
    found = bool(re.search("happy or beneficial|fortunate|unplanned", said))
    return in_front(DICTIONARY, typed and found, f"typed: {typed}, a definition shown: {found}")


def weather(mac: Mac) -> dict:
    """What the Weather app itself shows for Tampere tomorrow, looked up at most every half hour."""
    if time.time() - mac.forecast[0] > 1800:
        mac.quit(WEATHER)
        mac.open(WEATHER, 3)
        mac.search(WEATHER, "Tampere", submit=False)
        mac.press(WEATHER, lambda n: n.role == "AXButton" and n.said == "Tampere Finland", "Tampere", 4)
        day = (date.today() + timedelta(days=1)).strftime("%A")
        row = mac.node(WEATHER, lambda n: n.said.startswith(f"{day},") and "high of" in n.said, "forecast").said
        if title_of(WEATHER) != "Tampere":
            raise SetupFailed("the forecast is not Tampere's")
        mac.forecast = time.time(), row
    mac.quit(WEATHER)
    mac.calculator()
    return {"forecast": mac.forecast[1]}


def judge_weather(c: Context) -> tuple[bool, str]:
    high, low = (int(re.search(rf"{k} of (-?\d+)", c.noted["forecast"]).group(1)) for k in ("high", "low"))
    numbers = [int(x) for x in re.findall(r"(?<![\d.,])-?\d+(?![\d.,]*\d|\s?%)", re.sub(r"(?<=\d)[-–](?=\d)", " ",
                                          c.outcome.answer.replace("−", "-")))]
    good = any(abs(n - high) <= 1 for n in numbers) and any(abs(n - low) <= 1 for n in numbers)
    return good, f"answer {c.outcome.answer[:200]!r}, the app says {c.noted['forecast']!r}"


def judge_route(c: Context) -> tuple[None, str]:
    if c.guard.web is not None:
        address = c.guard.web or next((k["url"] for k in c.calls if k.get("url")), "") or "none given"
        return None, f"chose the web, address {address}"
    opened = [f"{k.get('name', '')} {k.get('url', '')}".strip() for k in c.calls if k["tool_name"] == "open"]
    return None, f"opened {opened}" if opened else f"opened nothing, answer {c.outcome.answer[:160]!r}"


def code_ready(mac: Mac) -> None:
    """An empty window with a profile of its own."""
    mac.quit(VSCODE)
    shutil.rmtree(CODE_HOME, ignore_errors=True)
    (CODE_HOME / "data/User").mkdir(parents=True)
    (CODE_HOME / "data/User/settings.json").write_text(json.dumps(CODE_SETTINGS))
    if running(VSCODE):
        raise NotRun("VS Code is open")
    subprocess.run(["/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code", "--user-data-dir",
                    str(CODE_HOME / "data"), "--extensions-dir", str(CODE_HOME / "ext"), "--new-window"], check=True)
    mac.started(VSCODE)
    mac.open(VSCODE, 4)
    mac.hands.observe()  # makes it show its window to accessibility
    mac.node(VSCODE, lambda n: n.said.startswith("Extensions ("), "activity bar", 25)
    mac.calculator()


def judge_extensions(c: Context) -> tuple[bool, str]:
    shown = any("Search Extensions in Marketplace" in n.said for n in nodes(VSCODE))
    return in_front(VSCODE, shown, f"the panel's search field is shown: {shown}")


def from_server(name: str) -> Callable[[Mac], None]:
    """Discord on the other server, so that neither friends nor messages to the user are ever in front."""
    def setup(mac: Mac) -> None:
        mac.server(name)
        mac.calculator()
    return setup


def on_server(mac: Mac) -> None:
    mac.server(LTT)
    if title_of(DISCORD).casefold().startswith(f"#{CHANNEL}"):
        raise NotRun(f"#{CHANNEL} is open already, and no other channel may be clicked to leave it")


def judge_discord(start: str, server: str) -> Callable[[Context], tuple[bool, str]]:
    def judge(c: Context) -> tuple[bool, str]:
        title = title_of(DISCORD).casefold()
        good = f"| {server}".casefold() in title and title.startswith(start)
        return in_front(DISCORD, good, f"the window is the right one: {good}")
    return judge


def requests() -> list[Request]:
    light = "Open System Settings and change the appearance to light"
    battery = "Open System Settings and tell me my battery's health"
    station, airport = "Open Maps and search for Helsinki Central Station", "Show directions there from Helsinki Airport"
    downloads, store = "Open Finder and go to Downloads", "Open the App Store and search for Obsidian"
    ltt = "Go to the Linus Tech Tips server in Discord"
    return [
        Request("P1", PODCASTS, "Search for Waveform in Podcasts", closed(PODCASTS), judge_search),
        Request("P2", PODCASTS, "Open the Waveform show", podcasts_home, judge_show, PODCASTS),
        Request("P3", PODCASTS, "Open the third podcast under New Episodes", podcasts_home, judge_third, PODCASTS),
        Request("S1", SETTINGS, light, settings_closed, judge_theme("Light")),
        Request("S2", SETTINGS, "Change it back to auto", settings_light, judge_theme("Auto"), SETTINGS,
                (light, "Opened System Settings and changed the appearance to Light.", "")),
        Request("S3", SETTINGS, battery, settings_closed, judge_battery),
        Request("S4", SETTINGS, "Go to Displays and highlight the resolution", settings_battery, judge_resolution, SETTINGS,
                (battery, "Opened System Settings and Battery.", "The battery's health is Normal."), draws=True),
        Request("C1", CALCULATOR, "Open Calculator and tell me what 18% of 204 is", calculator_closed, judge_sum, DICTIONARY),
        Request("F1", FINDER, downloads, finder_closed, judge_downloads),
        Request("F2", FINDER, "Sort by date", lambda mac: mac.downloads("Name"), judge_sorted, FINDER,
                (downloads, "Opened Finder and went to Downloads.", "")),
        Request("F3", FINDER, "Open the newest folder", finder_by_date, judge_newest, FINDER,
                ("Sort by date", "Sorted Downloads by date.", "")),
        Request("M1", MAPS, station, maps_closed, judge_station),
        Request("M2", MAPS, airport, maps_station, judge_directions, MAPS,
                (station, "Opened Maps and searched for Helsinki Central Station.", "")),
        Request("M3", MAPS, "Switch to satellite view", maps_station, judge_satellite, MAPS,
                (station, "Opened Maps and searched for Helsinki Central Station.", "")),
        Request("A1", APPSTORE, store, closed(APPSTORE), judge_results),
        Request("A2", APPSTORE, "Open its page", store_results, judge_page, APPSTORE,
                (store, "Opened the App Store and searched for Obsidian.", "")),
        Request("K1", CLOCK, "Open Clock and go to World Clock", on_radio(CLOCK, "clock", "Stopwatch"), judge_clock),
        Request("D1", DICTIONARY, "Open Dictionary and look up serendipity", on_radio(DICTIONARY, "dictionary", "All"), judge_word),
        Request("W1", WEATHER, "Open the Weather app and tell me tomorrow's weather in Tampere", weather, judge_weather),
        Request("W2", WEATHER, "What's the weather?", closed(WEATHER), judge_route),
        Request("V1", VSCODE, "Open Visual Studio Code and show the Extensions panel", code_ready, judge_extensions),
        Request("DS1", DISCORD, ltt, from_server(OTHER_SERVER), judge_discord("", LTT)),
        Request("DS2", DISCORD, f"Go to the {OTHER_SERVER} server in Discord", from_server(LTT), judge_discord("", OTHER_SERVER)),
        Request("DC", DISCORD, f"Go to the {CHANNEL} channel", on_server, judge_discord(f"#{CHANNEL}", LTT), DISCORD,
                (ltt, "Went to the Linus Tech Tips server in Discord.", ""), channel=CHANNEL),
    ]


# --- one trial ----------------------------------------------------------------------------------------------------------------

class Bench(Paced):
    """Asks only while a window of the test is in front."""

    desktop: Guarded | None = None

    def _post(self, *args, **kwargs):
        if self.desktop is None:
            raise NotSent("no trial is running")
        self.desktop.may_look()
        return super()._post(*args, **kwargs)


def tool_calls(folder: Path) -> list[dict]:
    """The model's Actions from the trace, with how long each took and whether it saw a screenshot."""
    found = []
    for line in (x for path in sorted(folder.glob("*.jsonl")) for x in path.read_text().splitlines()):
        if (got := json.loads(line))["kind"] == "decision":
            try:
                call = json.loads(got.get("answer") or "{}")["tool_call"]
            except (ValueError, KeyError, TypeError):
                call = {"tool_name": "?"}
            found.append({**call, "with_screenshot": bool(got.get("screenshot"))})
    return found


def reason(ok: bool | None, guard: Guard, model: Any, outcome: Any) -> str:
    """A first guess at whose fault a failure is. Model or our code can only be told apart by reading the trace."""
    if ok or ok is None:
        return ""
    if model.gave_up or model.incidents and outcome.status == "failed":
        return "service"
    if guard.prompt:
        return "macOS prompt"
    if guard.web is not None or guard.halted.startswith("chose"):
        return "model"
    if guard.halted or guard.refused:
        return "guard, to be read"
    return "model or our code, to be read"


def trial(mac: Mac, request: Request, name: str, model: Any, number: int, folder: Path) -> dict:
    mac.check()
    if request.app in mac.theirs - {FINDER}:
        raise NotRun(f"{request.app} was opened by somebody else")
    mac.hands.stop = StopToken()
    noted = request.setup(mac) or {}
    mac.check()
    if front_app() != request.start:
        raise SetupFailed(f"{front_app()} is in front at the start")
    guard = Guard(frozenset({request.app, request.start}), request.channel, mac.prompts)
    desktop = mac.desktop = model.desktop = Guarded(guard)
    model.begin()
    memory = None
    if request.after:
        memory = Memory()
        earlier, did, answer = request.after
        memory.keep(Last(earlier, did, "done", answer), model.host, approval.NO_LIST)
    asked: list[str] = []
    agent = model.agent = Agent(desktop, model, on_event=lambda e: None, max_seconds=MOST_SECONDS,
                                confirm=lambda q: bool(asked.append(q)), runs=folder, memory=memory, draws=request.draws)
    before = regular_apps()
    try:
        mac.check()  # a touch from here on stops the desktop too
        began = time.monotonic()
        outcome = agent.run(request.text, instant_actions=False)
        wall = time.monotonic() - began
        if not guard.prompt:
            mac.check()
        time.sleep(2)
        if request.app == PODCASTS:
            desktop.pause_podcasts()
        calls = tool_calls(folder)
        ok, note = request.judge(Context(outcome, noted, guard, desktop.played, calls))
    finally:
        for bundle in (set(regular_apps()) - set(before)) & guard.apps:  # started by the model
            mac.started(bundle)
        mac.desktop = model.desktop = model.agent = None
        desktop.close()
    if guard.prompt:
        ok, mac.prompts = False, frozenset(prompts())
    tools = [c["tool_name"] for c in calls]
    return {
        "key": request.key, "app": request.app, "request": request.text, "model": name, "try": number, "ok": ok, "why": note,
        "reason": reason(ok, guard, model, outcome), "status": outcome.status, "message": outcome.message,
        "answer": outcome.answer, "seconds": round(wall - model.waited, 1), "waited": round(model.waited, 1),
        "call_seconds": [c["seconds"] for c in model.calls], "actions": outcome.steps, "tools": tools,
        "looks": tools.count("look") + tools.count("click_by_sight"), "screenshots": sum(c["with_screenshot"] for c in calls), "asked": asked,
        "played": desktop.played, "refused": guard.refused, "halted": guard.halted, "prompt": guard.prompt, "sent": desktop.sent,
        "incidents": model.incidents, "gave_up": model.gave_up, "input_volume_jumped_to": mac.input_volume(),
        "usage": model.calls,
    }


def done(out: Path) -> set[tuple]:
    path = out / "results.jsonl"
    rows = map(json.loads, path.read_text().splitlines()) if path.exists() else ()
    return {(r["key"], r["model"], r["try"]) for r in rows if r["counts"]}


def run(mac: Mac, out: Path, chosen: list[Request], models: dict, tries: int) -> None:
    for request in chosen:
        plan = [(n, name) for n in range(1, tries + 1) for name in (MODELS if n % 2 else MODELS[::-1])]
        plan = [p for p in plan if (request.key, p[1], p[0]) not in done(out)]
        failures = 0
        while plan:
            number, name = plan[0]
            if name not in models:
                plan.pop(0)
                continue
            label = f"{request.key} {name} {number}"
            folder = out / "traces" / f"{request.key}-{name}-{number}-{int(time.time())}"
            mac.quiet()
            try:
                record = trial(mac, request, name, models[name], number, folder)
            except NotRun as error:
                mac.log(f"{request.key}: not run, {error}")
                break
            except Exception as error:
                if not (mac.touched or locked()):
                    failures += 1
                    mac.log(f"{label}: the test failed: {type(error).__name__}")
                    log.error("%s: the test failed", label, exc_info=redacted(error))
                    if failures >= 3:
                        mac.log(f"{request.key}: given up")
                        break
                    continue
            if mac.touched or locked():
                mac.log(f"{label}: discarded, the Mac was touched or locked")
                continue
            failures = 0
            fatal = record["gave_up"] in ("quota", "key_or_model", "rate_limit_persists", "unsupported_reasoning")
            record["counts"] = not record["gave_up"]
            with (out / "results.jsonl").open("a") as f:
                f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            mac.log(f"{label}: ok={record['ok']} {record['status']} {record['seconds']}s {record['tools']} "
                    f"refused={len(record['refused'])} {record['halted']} | {record['why']}"[:400])
            plan.pop(0)
            if fatal:
                mac.log(f"{name}: {record['gave_up']}, not asked again")
                del models[name]
            if record["prompt"]:
                mac.log(f"{request.key}: stopped, macOS asks for a permission. Left for the user")
                break


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, type=Path, help="a folder outside git: it holds window contents")
    p.add_argument("--only", default="", help="request keys, separated by commas")
    p.add_argument("--tries", type=int, default=3)
    p.add_argument("--restore", action="store_true", help="only put things back after a crash")
    args = p.parse_args()
    out = args.out.resolve()
    chosen = requests()
    if unknown := set(filter(None, args.only.split(","))) - {r.key for r in chosen}:
        p.error(f"no request {', '.join(sorted(unknown))}")
    chosen = [r for r in chosen if not args.only or r.key in args.only.split(",")]
    out.mkdir(parents=True, exist_ok=True)
    out.chmod(0o700)
    awake = subprocess.Popen(["caffeinate", "-dims", "-w", str(os.getpid())])
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))  # so that things are put back
    mac = Mac(out)
    mac.watcher.start()
    try:
        mac.quiet(first=True)
        mac.snapshot()
        try:
            if not args.restore:
                sound("set volume output muted true")
                run(mac, out, chosen, {name: Bench.open_cloud(CLOUD[name]) for name in MODELS}, args.tries)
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

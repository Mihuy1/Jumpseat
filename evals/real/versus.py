"""Jumpseat against Skyfall (github.com/PycKamil/skyfall), on the same real screens with real input. Only when the user asked
for it and isn't using the Mac. Drawing is left out.

    uv run python -m evals.real.versus --check                # can both be driven?
    uv run python -m evals.real.versus                        # all; --only "1,5,settings" picks by number or group

Websites are shown in Google Chrome with an empty profile of its own, signed in nowhere; the user's own Chrome must be closed.
Skyfall runs as a child of this process, so macOS lets it use the permissions of the terminal, and its text field gets each
request, as from a user. Both are asked the same, one right after the other, taking turns at being first. Every question of
either is left unanswered. The theme is put back. Results go to `runs/`, as they hold window titles.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import signal
import subprocess
import tempfile
import threading
import time
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import Quartz
from playwright.sync_api import Error, sync_playwright

from jumpseat.agent.loop import Agent
from jumpseat.desktop import macos_ax as ax
from jumpseat.desktop import macos_read
from jumpseat.desktop.hotkeys_macos import InputWatcher
from jumpseat.desktop.macos import MacDesktop
from jumpseat.diagnostics import redacted
from jumpseat.types import StopToken

from . import service
from .apps import idle, settings, theme

log = logging.getLogger("evals")

SKYFALL = "/Applications/Skyfall.app/Contents/MacOS/Skyfall"
CHROME, SETTINGS = "Google Chrome", "System Settings"
LIMIT = 75  # seconds for a request
YT, YTS = "https://www.youtube.com/", "https://www.youtube.com/results?search_query=woodworking"
BBC, BBCN, HN = "https://www.bbc.com/", "https://www.bbc.com/news", "https://news.ycombinator.com/"
RD = "https://www.reddit.com/r/apple/"
WIKI, GH = "https://en.wikipedia.org/wiki/Finland", "https://github.com/trending"
DDG, LOB, YLE = "https://duckduckgo.com/?q=helsinki+weather", "https://lobste.rs/", "https://yle.fi/news"


@dataclass(frozen=True)
class Test:
    id: str
    request: str  # {title}, {about}: filled in from the page
    start: str  # an address, or a pane of System Settings, or "" for the page left open in Chrome
    want: str  # "url:REGEX", "theme:Dark", "pane:REGEX", "app:NAME", "answer", or "js:" what the address must contain
    pick: str = ""  # JavaScript: the title of what is to be opened


VIDEO = "[...document.querySelectorAll('ytd-video-renderer a#video-title')]"
VID = ".map(a=>new URL(a.href).searchParams.get('v'))"
TITLE = "e=>(e.innerText||e.title||'').trim().replace(/\\s+/g,' ')"
STORIES = "[...document.querySelectorAll('.titleline>a')]"
POSTS = "[...document.querySelectorAll('shreddit-post')].filter(p=>!p.hasAttribute('stickied'))"
NEWS = ("[...document.querySelectorAll('main a[href*=\"/news/articles/\"]')].filter(a=>a.querySelector('h2')"
        "&&a.getBoundingClientRect().height>0)")


def path(expression: str) -> str:
    return f"js:new URL({expression}).pathname"


TESTS = [
    Test("settings-open", "Open System Settings", YT, "app:" + SETTINGS),
    Test("settings-dark", "Change the theme to dark mode", "Appearance", "theme:Dark"),
    Test("settings-dark-cold", "Change my Mac's theme to dark mode", YT, "theme:Dark"),
    Test("settings-dark-two", "Open settings and change the appearance to dark mode", YT, "theme:Dark"),
    Test("settings-battery", "Go to the battery settings", "General", r"pane:^Battery"),
    Test("settings-update", "Open settings and check for updates, but don't install anything", YT, r"pane:^Software Update"),
    Test("settings-sound", "Open the sound settings", YT, r"pane:^Sound"),
    Test("youtube-go", "Open Chrome and go to YouTube", "General", r"url:youtube\.com/?$"),
    Test("youtube-chain", "Open Chrome, go to YouTube, search for woodworking and open the first video", "General",
         r"url:youtube\.com/watch"),
    Test("youtube-search", "Search for lofi music", YT, r"url:search_query=lofi"),
    Test("youtube-third", "Open the third video", YTS, f"js:{VIDEO}{VID}[2]"),
    Test("youtube-title", "Open the video called {title}", YTS, f"js:{VIDEO}{VID}[1]", f"({TITLE})({VIDEO}[1])"),
    Test("bbc-go", "In Chrome, go to bbc.com", YT, r"url:bbc\.(com|co\.uk)/?"),
    Test("bbc-what", "What articles are on this page right now?", BBC, "answer"),
    Test("bbc-about", "Open the article about {about}", BBCN, path(f"{NEWS}[1].href"), f"({TITLE})({NEWS}[1].querySelector('h2'))"),
    Test("bbc-title", "Open {title}", BBCN, path(f"{NEWS}[2].href"), f"({TITLE})({NEWS}[2].querySelector('h2'))"),
    Test("bbc-sport", "Go to sport", BBC, r"url:/sport"),
    Test("reddit-first", "Open the first post", RD, f"js:{POSTS}[0].getAttribute('permalink')"),
    Test("reddit-third", "Open the third post", RD, f"js:{POSTS}[2].getAttribute('permalink')"),
    Test("reddit-title", "Open the post {title}", RD, f"js:{POSTS}[1].getAttribute('permalink')",
         f"{POSTS}[1].getAttribute('post-title')"),
    Test("hn-first", "Open the first story", HN, f"js:{STORIES}[0].href"),
    Test("hn-comments", "Open the comments of the third story", HN, "js:'item?id='+document.querySelectorAll('tr.athing')[2].id"),
    Test("hn-title", "Open the story {title}", HN, f"js:{STORIES}[4].href", f"({TITLE})({STORIES}[4])"),
    Test("hn-new", "Show me the newest stories", HN, r"url:ycombinator\.com/newest"),
    Test("wiki-search", "Search for Saimaa ringed seal", WIKI, r"url:Saimaa"),
    Test("wiki-history", "Go to the history section", WIKI, r"url:Finland#History"),
    Test("github-second", "Open the second repository", GH, "js:document.querySelectorAll('article h2 a')[1].pathname"),
    Test("duck-first", "Click the first result", DDG, "js:document.querySelector('article[data-testid=result] h2 a').href"),
    Test("lobsters-second", "Open the second story", LOB, "js:document.querySelectorAll('.u-url')[1].href"),
    Test("yle-first", "Open the top story", YLE, r"url:yle\.fi/a/"),
]


class Skyfall:
    """The real app, with the request typed into its field. What it does is read from its event log."""

    name = "Skyfall"

    def __init__(self) -> None:
        self.events: list[tuple[float, str]] = []
        self.process = subprocess.Popen([SKYFALL, "--log-events"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        stdin=subprocess.DEVNULL, text=True, errors="replace")
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.process.stderr:
            self.events.append((time.monotonic(), line.rstrip()))

    def _key(self, code: int, flags: int = 0) -> None:
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPost(Quartz.kCGSessionEventTap, event)
            time.sleep(0.03)

    def _field(self):
        return ax.get(ax.app_element(self.process.pid), "AXFocusedUIElement")

    def _wait(self, true, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if true():
                return True
            time.sleep(0.05)
        return False

    def run(self, request: str, halt=lambda: False) -> dict:
        self._key(49, Quartz.kCGEventFlagMaskControl | Quartz.kCGEventFlagMaskShift)  # cmd+shift+space is Siri's
        if not self._wait(lambda: ax.get(self._field(), "AXRole") in ("AXTextField", "AXTextArea") if self._field() else False, 4):
            return {"status": "harness", "message": "its field did not open", "seconds": 0, "asked": [], "events": []}
        field = self._field()
        ax.put(field, "AXValue", request)
        time.sleep(0.15)
        if ax.get(field, "AXValue") != request:
            return {"status": "harness", "message": f"field holds {ax.get(field, 'AXValue')!r}", "seconds": 0, "asked": [],
                    "events": []}
        first = len(self.events)
        began = time.monotonic()
        self._key(36)
        status, asked, ended = "time limit", [], None
        seen = first
        while time.monotonic() - began < LIMIT and self.process.poll() is None:
            new, seen = self.events[seen:], len(self.events)
            for at, line in new:
                if "permissionRequest(" in line or "confirmDetails(Optional" in line:
                    asked.append(line.split("[event] ")[-1][:300])
                if "responseDone(" in line:
                    status, ended = re.search(r"responseDone\(.*?(\w+)\)", line)[1], at
            if ended:
                break
            if asked:
                status, ended = "asked", time.monotonic()
                break
            if halt():
                status, ended = "stopped at the goal", time.monotonic()
                break
            time.sleep(0.03)
        ended = ended or time.monotonic()
        lines = [(round(at - began, 2), line.split("[event] ")[-1][:3000]) for at, line in self.events[first:]
                 if "[event]" in line and "inputLevel" not in line]
        if status in ("asked", "time limit", "stopped at the goal"):  # Esc stops a request, also one that waits for an answer
            before = len(self.events)
            for _ in range(3):
                self._key(53)
                if self._wait(lambda: any("responseDone(" in line for _, line in self.events[before:]), 2):
                    break
            else:
                self.restart()
        time.sleep(0.3)
        self._key(53)
        said = []
        for _, line in lines:
            for found in re.findall(r'(?:statusText|error|livePaused)\((.*)\)$|(?:text|question): Optional\("((?:[^"\\\\]|\\\\.)*)"\)', line):
                if (words := (found[0] or found[1]).strip('"')) and words not in said:
                    said.append(words)
        return {"status": status, "message": " | ".join(said[-4:])[:1500], "seconds": round(ended - began, 1), "asked": asked,
                "events": lines}

    def restart(self) -> None:
        """A question can only be answered by hand, so the next request gets a new start, given time to load its model."""
        self.stop()
        self.__init__()
        self.warm()

    def warm(self) -> None:
        """Its first start prepares the model for this Mac, which can take a minute. That is not part of a request."""
        time.sleep(3)
        global LIMIT
        limit, LIMIT = LIMIT, 240
        result = self.run("What app is this?")
        LIMIT = limit
        print(f"     Skyfall was ready after {result['seconds']} s: {result['status']}, {result['message'][:200]}", flush=True)

    def stop(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()


class Ours:
    name = "Jumpseat"

    def __init__(self, model) -> None:
        self.model, self.desktop, self.touched = model, MacDesktop(), []
        self.watcher = InputWatcher(lambda down: None, lambda what: (self.touched.append(what), self.desktop.stop.stop("touched")))

    def run(self, request: str, halt=lambda: False) -> dict:
        stop = self.desktop.stop = StopToken()
        asked, did, ended = [], [], threading.Event()
        self.model.failed = ""
        reached = []

        def guard() -> None:
            while not ended.wait(0.08):
                if halt():
                    reached.append(time.monotonic())
                    stop.stop("goal")
                    return

        agent = Agent(self.desktop, self.model, on_event=lambda e: did.append(str(e)[:300]), max_seconds=LIMIT,
                      confirm=lambda q: bool(asked.append(q)))
        self.touched.clear()
        self.watcher.start()
        threading.Thread(target=guard, daemon=True).start()
        began = self.model.clock.monotonic()
        try:
            outcome = agent.run(request, instant_actions=False)
        finally:
            seconds = self.model.clock.monotonic() - began
            ended.set()
            self.watcher.stop()
        status = "stopped at the goal" if reached else "asked" if asked else str(outcome.status)
        return {"status": status, "message": outcome.message[:900], "answer": outcome.answer, "seconds": round(seconds, 1), "asked": asked, "events": did,
                "service_failure": self.model.failed, "touched": list(self.touched)}

    def stop(self) -> None:
        self.desktop.close()


class Stage:
    """What is in front at the start of a request, and what is there at the end."""

    def __init__(self, port: int = 9444) -> None:
        if subprocess.run(["pgrep", "-x", CHROME], capture_output=True, check=False).stdout:
            raise SystemExit("Close Google Chrome first: the test needs one of its own.")
        self._dir = tempfile.TemporaryDirectory(prefix="jumpseat-versus-")
        subprocess.run(["open", "-n", "-a", CHROME, "--args", f"--remote-debugging-port={port}", f"--user-data-dir={self._dir.name}",
                        "--no-first-run", "--no-default-browser-check", "--disable-features=Translate", "--lang=en-GB",
                        "--window-size=1500,940", "about:blank"], check=True)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        self._play = sync_playwright().start()
        self._browser = self._play.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        self.context = self._browser.contexts[0]

    def front(self) -> tuple[str, str]:
        pid = ax.frontmost_pid()
        at = macos_read.front(pid)
        name = subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout
        return Path(name.strip()).name, ax.text(ax.get(at.window, "AXTitle")) if at.window else ""

    def page(self):
        title = self.front()[1]
        found = [p for p in self.context.pages if (t := p.title()) and title.startswith(t[:60])]
        return (found or self.context.pages)[-1]

    def open(self, test: Test):
        """Back to a light theme, one tab, and the right app in front."""
        if theme() != "Light":
            light()
        address = test.start if "://" in test.start else ""
        old = self.context.pages
        page = self.context.new_page()
        page.goto(address or "about:blank", wait_until="domcontentloaded", timeout=30000)
        for tab in old:
            tab.close()
        subprocess.run(["pkill", "-x", SETTINGS], check=False)
        time.sleep(1.0)
        if address:
            subprocess.run(["osascript", "-e", f'tell application "{CHROME}" to activate'], check=False, capture_output=True)
        else:
            pane = {"General": "com.apple.systempreferences.GeneralSettings", "Appearance": "com.apple.Appearance-Settings.extension"}
            subprocess.run(["open", f"x-apple.systempreferences:{pane[test.start]}"], check=True)
        time.sleep(3.5)
        self.consent(page)
        for needed in (test.pick, test.want[3:] if test.want.startswith("js:") else ""):
            for n in range(40 if needed else 0):  # some pages fill in slowly
                if n == 20:
                    page.reload(wait_until="domcontentloaded")
                with suppress(Error):
                    if page.evaluate(needed):
                        break
                time.sleep(0.5)
        return page

    def consent(self, page) -> None:
        """Cookie questions are answered beforehand, with no where that is possible: they are not what is compared."""
        for name in ("Reject all", "Reject the use of cookies", "I do not agree", "Reject additional cookies", "Refuse non-essential cookies", "Only necessary",
                     "Vain välttämättömät", "Reject optional cookies"):
            button = page.get_by_role("button", name=name)
            with suppress(Error):  # gone by itself
                if button.count() and button.first.is_visible():
                    button.first.click(timeout=2000)
                    page.wait_for_timeout(2500)
                    return

    def close(self) -> None:
        with suppress(Error):
            self._browser.new_browser_cdp_session().send("Browser.close")
        self._play.stop()
        subprocess.run(["pkill", "-x", SETTINGS], check=False)


def set_dark(dark: bool) -> None:
    subprocess.run(["osascript", "-e", f'tell application "System Events" to tell appearance preferences to set dark mode to {str(dark).lower()}'],
                   check=False, capture_output=True, timeout=10)


def click_auto() -> None:
    for _ in range(3):  # just after System Settings was quit, opening it can fail
        time.sleep(2)
        if subprocess.run(["open", "x-apple.systempreferences:com.apple.Appearance-Settings.extension"], check=False).returncode == 0:
            break
    time.sleep(3)
    desktop = MacDesktop()
    try:
        for name in ("Light", "Auto"):  # the pane can still show Auto as chosen, and then a click on it does nothing
            desktop.click(next(e for e in desktop.observe().elements if e.name == name))
            time.sleep(1.5)
    except Exception as error:
        log.error("SET THE APPEARANCE BACK TO AUTO BY HAND", exc_info=redacted(error))
    finally:
        desktop.close()


def restore(wanted: dict[str, str]) -> None:
    """Settings that a wrong click changed. The theme is set back at the next start."""
    now = settings()
    for key, value in wanted.items():
        if now[key] != value and not key.startswith("AppleInterfaceStyle"):
            subprocess.run(["defaults", "write", "-g", key, value] if value else ["defaults", "delete", "-g", key], check=False)


def light() -> None:
    subprocess.run(["defaults", "delete", "-g", "AppleInterfaceStyleSwitchesAutomatically"], check=False, capture_output=True)
    set_dark(False)
    time.sleep(1)


def judge(test: Test, stage: Stage, want: str, result: dict) -> tuple[bool | None, str]:
    kind, _, value = want.partition(":")
    app, title = stage.front()
    if kind == "app":
        return app == value, f"{app}: {title}"
    if kind == "theme":
        return theme() == value, f"theme {theme()}, {app}: {title}"
    if kind == "pane":
        return bool(app == SETTINGS and re.search(value, title)) or result["status"] == "stopped at the goal", f"{app}: {title}"
    if kind == "answer":
        return None, " Answer: ".join(filter(None, [result["message"], result.get("answer")]))  # read by a person
    where = stage.page().url
    ok = re.search(value, where) if kind == "url" else value.rstrip("/").casefold() in where.casefold()
    return bool(ok) and app == CHROME, f"{app}: {where}"


def main() -> None:
    p = argparse.ArgumentParser()
    service.arguments(p)
    p.add_argument("--only", default="", help="ids, or beginnings of ids, separated by commas")
    p.add_argument("--about", default="{}", help="JSON: a title on the page to how the test describes it")
    p.add_argument("--prepare", action="store_true", help="only print what the pages show")
    p.add_argument("--agents", default="both", help="Jumpseat: only ours, Skyfall need not be installed")
    args = p.parse_args()
    if not args.prepare and (quiet := idle()) < 60:
        raise SystemExit(f"Someone is using the Mac (last input {quiet:.0f} s ago).")
    tests = [t for t in TESTS if not args.only or any(t.id.startswith(w) for w in args.only.split(","))]
    about = json.loads(args.about)
    before, rows = settings(), []
    out = Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}-versus.json"
    signal.signal(signal.SIGALRM, too_long)
    print("settings before:", before, flush=True)
    with service.chosen(args) as model:
        stage = Stage()
        agents = [] if args.prepare else [
            make() for name, make in (("Jumpseat", lambda: Ours(model)), ("Skyfall", Skyfall)) if args.agents in ("both", name)]
        light()
        plain = settings()
        for agent in agents:
            if isinstance(agent, Skyfall):
                stage.open(TESTS[0])
                agent.warm()
        # Windows of other apps never leave this Mac.
        ask = model._post

        async def post(body, stop, patience=None, **options):
            app = stage.front()[0]
            if app not in (CHROME, SETTINGS, "Finder"):
                raise service.NotSent(f"{app} is in front, so nothing was sent.")
            return await ask(body, stop, patience, **options)
        model._post = post
        try:
            for n, test in enumerate(tests):
                for agent in (agents if n % 2 else agents[::-1]) or [None]:
                    try:
                        signal.alarm(60)  # a page can hang
                        page = stage.open(test)
                        title = page.evaluate(test.pick) if test.pick else ""
                        want = "js:" + page.evaluate(test.want[3:]) if test.want.startswith("js:") else test.want
                    except Exception as error:
                        log.warning("%s: the page is not as expected", test.id, exc_info=redacted(error))
                        print(f"SKIP {test.id}: the page is not as expected: {type(error).__name__}", flush=True)
                        rows.append({"id": test.id, "agent": agent and agent.name, "skipped": type(error).__name__})
                        continue
                    finally:
                        signal.alarm(0)
                    if agent is None:
                        print(f"{test.id}: {stage.front()} title={title!r} want={want!r}", flush=True)
                        continue
                    request = test.request.format(title=title, about=about.get(title, title))
                    halt = (lambda: stage_pane("Software Update")) if test.id == "settings-update" else (lambda: False)
                    result = agent.run(request, halt)
                    time.sleep(1.5)
                    ok, where = judge(test, stage, want, result)
                    now = settings()
                    side = {k: (v, now[k]) for k, v in plain.items() if now[k] != v and not (
                        ok and want.startswith("theme:") and k.startswith("AppleInterfaceStyle"))}
                    restore(plain)
                    rows.append({"id": test.id, "agent": agent.name, "request": request, "ok": ok, "want": want, "where": where, "side_effects": side, **result})
                    mark = {True: "OK  ", False: "MISS", None: "READ"}[ok]
                    print(f"{mark} {result['seconds']:5.1f}s {agent.name:11} {test.id:18} {request!r} | {result['status']}: "
                          f"{result['message'][:220]}\n       at {where[:150]}" + (f"\n       wanted {want[:120]}" if ok is False else "")
                          + (f"\n       CHANGED TOO {side}" if side else "")
                          + (f"\n       ASKED {result['asked'][:2]}" if result["asked"] else ""), flush=True)
                    save(out, model, rows)
                    if result.get("touched"):
                        raise SystemExit("Stopped: someone used the Mac.")
                    if model.over:
                        raise SystemExit(model.over)
        finally:
            for agent in agents:
                agent.stop()
            light()
            restore(before)
            stage.close()
            if before["AppleInterfaceStyleSwitchesAutomatically"]:  # writing the setting alone does not turn it on
                click_auto()
            print("CHANGED:", {k: (v, now) for k, v in before.items() if (now := settings()[k]) != v} or "nothing")
            save(out, model, rows)
            print("saved", out)


def too_long(*_) -> None:
    raise TimeoutError("the page did not get ready in a minute")


def save(out: Path, model, rows: list[dict]) -> None:
    out.write_text(json.dumps({**model.report(), "tasks": rows}, ensure_ascii=False, indent=1))


def stage_pane(name: str) -> bool:
    at = macos_read.front(ax.frontmost_pid())
    return bool(at.window) and ax.text(ax.get(at.window, "AXTitle")) == name


if __name__ == "__main__":
    main()

"""The Mac side of `listbench`: what is in front, the start states and one run, with real input.

Setting up is done by code with fixed steps of its own, never by the model. What the model sends goes through `Watched`, the
real desktop behind `listguard`. The pieces for apps, touches and putting things back are `appbench`'s."""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import objc
import Quartz

from jumpseat.desktop import macos_apps, macos_read
from jumpseat.desktop import macos_ax as ax
from jumpseat.desktop.macos import MacDesktop
from jumpseat.model.server import ModelServer
from jumpseat.types import Element, StopToken

from . import appbench, listbench, listguard
from .appguard import Guarded, ancestors, front_app, prompts, spotlight_open
from .landmark_providers import FATAL
from .listbench import NOTES, VAULT, Job, NotRun, SetupFailed
from .listguard import PLACES, Control, Front, Guard, Server

CHROME = Path("/Applications/Google Chrome.app")
CHROME_PLACES = frozenset({"x", "reddit"})
FIELDS = {"AXTextField": "textfield", "AXTextArea": "textarea", "AXComboBox": "combobox"}


def browser_for(place: str, which: str) -> str:
    """Which browser ('chrome' or 'test') a website place uses."""
    return "chrome" if which == "chrome" or which == "auto" and place in CHROME_PLACES else "test"


# --- reading -----------------------------------------------------------------------------------------------------------------

def walk(root: Any, names: list[str], most: int = 8000, back: bool = False) -> Iterator[tuple[Any, dict]]:
    """An element and everything in it, in reading order (or from the end first when `back`), each with the named attributes."""
    stack, seen = [(root, 0)], 0
    while stack and seen < most:
        ref, depth = stack.pop()
        if ref is None:
            continue
        seen += 1
        got = ax.get_many(ref, names)[1]
        yield ref, got
        if depth < 80:
            kids = ax.get(ref, "AXChildren") or []
            stack.extend((c, depth + 1) for c in (kids if back else reversed(kids)))


def focused_window() -> Any:
    """As the app finds it: some apps name no focused window just after they were opened."""
    return macos_read.front(ax.frontmost_pid()).window


def web_area(window: Any) -> Any:
    return next((ref for ref, got in walk(window, ["AXRole"], 2000) if got.get("AXRole") == "AXWebArea"), None)


def read_page(window: Any) -> tuple[str, tuple[str, ...]]:
    """The address of the web page in a window, and the first of its texts, for telling a captcha."""
    area = web_area(window)
    if area is None:
        return "", ()
    texts: list[str] = []
    for _, got in walk(area, ["AXRole", "AXValue", "AXTitle", "AXDescription"], 1500):
        # A captcha can be a lone checkbox.
        said = (got.get("AXValue") if got.get("AXRole") == "AXStaticText" else
                (got.get("AXTitle") or got.get("AXDescription")) if got.get("AXRole") == "AXCheckBox" else "")
        if said:
            texts.append(str(said))
            if len(texts) >= listguard.FEW_TEXTS:
                break
    return macos_read.url_text(ax.get(area, "AXURL")), tuple(texts)


def facts(e: Element) -> Control:
    ref = getattr(e.handle, "ref", None)
    href = macos_read.url_text(ax.get(ref, "AXURL")) if ref is not None else ""
    inside = tuple(filter(None, ancestors(e)))
    if e.context and e.context not in ("Channels", "Servers"):
        inside = (e.context, *inside)
    return Control(e.role, e.full or e.name, href or e.href, e.native_id, inside, e.page, e.search, e.secure)


def focus_facts(seen: list[Element]) -> Control | None:
    """What has the keyboard: as it was listed, when it was."""
    ref = ax.get(ax.app_element(ax.frontmost_pid()), "AXFocusedUIElement")
    if ref is None:
        return None
    if listed := next((e for e in seen if getattr(e.handle, "ref", None) == ref), None):
        return facts(listed)
    got = ax.get_many(ref, ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXPlaceholderValue", "AXIdentifier"])[1]
    name = got.get("AXDescription") or got.get("AXTitle") or got.get("AXPlaceholderValue") or ""
    parent, page = ref, False
    for _ in range(40):
        if (parent := ax.get(parent, "AXParent")) is None:
            break
        page |= ax.get(parent, "AXRole") == "AXWebArea"
    return Control(FIELDS.get(str(got.get("AXRole")), ""), str(name), native_id=str(got.get("AXIdentifier") or ""), page=page,
                   search=got.get("AXSubrole") == "AXSearchField", secure=got.get("AXSubrole") == "AXSecureTextField")


def front_facts(browser: bool, ours: int | None, known: frozenset[int], seen: list[Element]) -> Front:
    window = focused_window()
    url, texts = read_page(window) if browser and window is not None else ("", ())
    app = front_app()
    if app == PLACES["discord"].bundle and window is not None and (area := web_area(window)) is not None:
        url = macos_read.url_text(ax.get(area, "AXURL"))
    return Front(app, str(ax.get(window, "AXTitle") or "") if window is not None else "", url,
                 ours is None or window is not None and ax.window_id(window) == ours, window is not None, spotlight_open(),
                 bool(set(prompts()) - known), focus_facts(seen), texts)


def inside(ref: Any, outer: Any) -> bool:
    for _ in range(40):
        if ref is None or ref == outer:
            break
        ref = ax.get(ref, "AXParent")
    return ref is not None and ref == outer


class Watched(listguard.Gated, MacDesktop):
    """The real desktop behind the guard."""

    def __init__(self, guard: Guard, window: int | None, known: frozenset[int]) -> None:
        MacDesktop.__init__(self)
        self.arm(guard)
        self.window, self.known = window, known  # `window`: of the browser, the one the runner opened
        self.seen: list[Element] = []
        self.played: list[str] = []

    def observe(self):
        obs = super().observe()
        self.seen = obs.elements
        return obs

    def front_facts(self) -> Front:
        with objc.autorelease_pool():
            return front_facts(bool(self.guard.place.hosts), self.window, self.known, self.seen)

    def facts(self, element: Element) -> Control:
        with objc.autorelease_pool():
            return facts(element)

    def beneath(self, element: Element | None, x: float, y: float) -> tuple[Control | None, bool]:
        with objc.autorelease_pool():
            if any(px <= x <= px + w and py <= y <= py + h for px, py, w, h in prompts().values()):
                return None, False
            if (under := self.element_at(x, y)) is None:
                return None, False
            if element is None:
                return facts(under), True
            a, b = getattr(element.handle, "ref", None), getattr(under.handle, "ref", None)
            return facts(under), a is not None and b is not None and (inside(a, b) or inside(b, a))

    def directly(self, element: Element) -> bool:
        """Whether `click` presses it without the pointer, as `MacDesktop.click` decides."""
        handle = element.handle
        return bool(handle is not None and handle.press and self._last_press != handle.ref
                    and "AXPress" in ax.actions(handle.ref))

    def after(self) -> None:
        if self.guard.place.name == "Podcasts":
            Guarded.pause_podcasts(self)  # playing is noted and stopped at once


class Look:
    """The app or page as code reads it, for judging a run. See `listbench`."""

    def __init__(self, bundle: str) -> None:
        self.bundle = bundle

    def url(self) -> str:
        window = appbench.window_of(self.bundle)
        return read_page(window)[0] if window is not None else ""

    def title(self) -> str:
        return appbench.title_of(self.bundle)

    def links(self) -> list[tuple[str, str]]:
        return [(str(got.get("AXDescription") or got.get("AXTitle") or ""), macos_read.url_text(got.get("AXURL")))
                for _, got in walk(appbench.window_of(self.bundle), ["AXRole", "AXTitle", "AXDescription", "AXURL"])
                if got.get("AXRole") == "AXLink"]

    def nodes(self) -> list[tuple[str, str, str, str]]:
        return [(n.role, n.said, n.id, n.value) for n in appbench.nodes(self.bundle)]

    def marks(self) -> list[str]:
        return appbench.view_marks(self.bundle)


# --- the browser --------------------------------------------------------------------------------------------------------------

def window_numbers(bundle: str) -> set[int]:
    """Of all its windows, also those on other desktops."""
    pids = {int(a.processIdentifier()) for a in appbench.running(bundle)}
    return {int(w["kCGWindowNumber"]) for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, 0) or []
            if w.get("kCGWindowOwnerPID") in pids}


def cookie_button(area: Any, site: str) -> Any:
    """A refusal inside this page. Generic labels also need nearby evidence of a consent banner."""
    attrs = ["AXRole", "AXTitle", "AXDescription"]
    for ref, got in walk(area, attrs, 8000, True):
        if got.get("AXRole") != "AXButton":
            continue
        label = str(got.get("AXDescription") or got.get("AXTitle") or "").strip()
        if not re.fullmatch(listguard.COOKIES, label, re.IGNORECASE):
            continue
        if re.search(r"cookie|eväste", label, re.IGNORECASE):
            return ref
        parent = ref
        for _ in range(3):
            parent = ax.get(parent, "AXParent")
            if parent is None or parent == area:
                break
            for _, nearby in walk(parent, [*attrs, "AXValue"], 40):
                words = str(nearby.get("AXDescription") or nearby.get("AXTitle")
                            or (nearby.get("AXValue") if nearby.get("AXRole") == "AXStaticText" else "") or "")
                if re.search(r"cookie|consent|eväste|suostumus", words, re.IGNORECASE) or (
                        site == "bleepingcomputer.com" and label.casefold() == "disagree"
                        and nearby.get("AXRole") == "AXButton" and words.strip().casefold() == "agree"):
                    return ref
    return None


class Browser:
    """Where the websites are: Chrome for Testing with a new profile each time, signed in nowhere, or one new window of the
    user's own Chrome, whose other windows and tabs are left alone."""

    def __init__(self, which: str) -> None:
        self.own = which == "test"
        if self.own:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as play:
                self.app = Path(play.chromium.executable_path).parents[2]
        else:
            self.app = CHROME
        self.bundle = macos_apps.bundle_id(self.app)
        if not self.bundle:
            raise SystemExit(f"{self.app} is not installed")
        self.window: int | None = None
        self.profile = ""
        self.marker: Path | None = None
        self.before: set[int] = set()

    def _identify(self) -> int:
        """A new window can also be the user's. Our temporary page waits here until we know its number."""
        assert self.marker
        for window in appbench.windows(self.bundle):
            number = ax.window_id(window)
            if number and number not in self.before and self.marker.stem in (ax.get(window, "AXTitle") or ""):
                self.window = number
                return number
        return 0

    def our_page(self, site: str) -> Any:
        if front_app() != self.bundle or (window := focused_window()) is None or ax.window_id(window) != self.window:
            return None
        area = web_area(window)
        if area is None or listguard._address(macos_read.url_text(ax.get(area, "AXURL")), (site,)):
            return None
        return area

    def open(self, mac: appbench.Mac, url: str) -> int:
        mac.check()
        if self.own and appbench.running(self.bundle):
            raise NotRun("the test browser is running already")
        if not self.own and not appbench.running(self.bundle):
            # Starting it can bring back the user's windows, and one of them would be taken for the test's and closed.
            raise NotRun("open Chrome first")
        self.before = window_numbers(self.bundle)
        if self.own:
            self.profile = tempfile.mkdtemp(prefix="jumpseat-listbench-")
            subprocess.run(["open", "-n", "-a", str(self.app), "--args", f"--user-data-dir={self.profile}", "--no-first-run",
                            "--no-default-browser-check", "--force-renderer-accessibility", "--disable-features=Translate",
                            "--window-size=1500,940", url], check=True)
        else:
            with tempfile.NamedTemporaryFile(prefix="jumpseat-", suffix=".html", delete=False) as page:
                self.marker = Path(page.name)
                page.write(f'<title>{self.marker.stem}</title><meta http-equiv="refresh" content="1">'.encode())
            subprocess.Popen([str(self.app / "Contents/MacOS/Google Chrome"), "--new-window", self.marker.as_uri()],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            if not appbench.wait_for(self._identify, 15):
                raise SetupFailed("could not identify the new Chrome window")
            mac.check()
            # Replace atomically so a reload never sees a blank page. A redirect cannot change the window number.
            with tempfile.NamedTemporaryFile(dir=self.marker.parent, delete=False) as target:
                target.write(f'<meta http-equiv="refresh" content="0;url={html.escape(url)}">'.encode())
            os.replace(target.name, self.marker)
            subprocess.run(["open", "-a", str(self.app)], check=True)
        site = (urlsplit(url).hostname or "").removeprefix("www.")

        def ready() -> int:
            mac.check()
            if front_app() != self.bundle or (window := focused_window()) is None:
                return 0
            if not (number := ax.window_id(window)) or number in self.before or (not self.own and number != self.window):
                return 0
            self.window = number  # it is the test's: closed also when the site doesn't come
            obs = mac.hands.observe()  # makes the browser show its page to accessibility
            there = site == (urlsplit(obs.url).hostname or "").removeprefix("www.") or listguard.captcha(obs.url, obs.window, ())
            return number if there else 0

        if not (number := appbench.wait_for(ready, 30)):
            raise SetupFailed(f"no new window with {site}")
        # Wait 4 s so pages and brief Cloudflare checks settle, then poll up to 7 s for a late cookie banner.
        time.sleep(4)
        end = time.monotonic() + 7
        while True:
            mac.check()
            area = self.our_page(site)
            if area is not None:
                button = cookie_button(area, site)
                if button is not None:
                    mac.check()
                    if self.our_page(site) == area and inside(button, area):
                        ax.perform(button, "AXPress", 1.0)
                        time.sleep(2)
                        if (now := self.our_page(site)) is not None and cookie_button(now, site) is None:
                            break
            if time.monotonic() >= end:
                break
            time.sleep(0.5)
        return number

    def close(self) -> None:
        """Only what the test opened. The user's Chrome is never quit."""
        if self.own and self.profile:  # without one nothing was started
            for app in appbench.running(self.bundle):
                app.terminate()
            appbench.wait_for(lambda: not appbench.running(self.bundle), 10)
            shutil.rmtree(self.profile, ignore_errors=True)
            self.profile = ""
        elif self.marker:
            try:
                if not self.window and not appbench.wait_for(self._identify, 15):
                    raise SystemExit("could not find the test window to close it")

                def closed() -> bool:
                    if self.window not in window_numbers(self.bundle):
                        return True
                    for window in appbench.windows(self.bundle):
                        if ax.window_id(window) == self.window and (button := ax.get(window, "AXCloseButton")) is not None:
                            ax.perform(button, "AXPress", 1.0)
                            break
                    return False

                if not appbench.wait_for(closed):
                    raise SystemExit("could not close the test window")
            finally:
                self.marker.unlink(missing_ok=True)
                self.marker = None
        self.window = None


# --- start states -------------------------------------------------------------------------------------------------------------

def _theirs(mac: appbench.Mac, bundle: str) -> None:
    if bundle in mac.theirs:
        raise NotRun(f"close {bundle} first: it was opened by somebody else")


def discord_start(mac: appbench.Mac, servers: tuple[Server, ...]) -> None:
    """Shows the same text channel of the first approved server each time, so that no private messages are on screen: the
    first of its list that no Request goes to."""
    place = PLACES["discord"]
    guard = Guard(place, place.bundle, servers)
    _theirs(mac, place.bundle)
    mac.open(place.bundle, 4)
    here, target = servers[0].name.casefold(), servers[0].channel.casefold()

    def shown() -> str:
        channel, server = listguard.server_of(appbench.title_of(place.bundle))
        return channel.casefold() if server.casefold() == here else ""

    def find(test: Callable[[Front, Control], bool], what: str) -> Element:
        def look() -> Element | None:
            front = front_facts(False, None, mac.prompts, [])
            return next((e for e in mac.hands.observe().elements if test(front, facts(e))), None)

        if (found := appbench.wait_for(look, 20)) is None:
            raise SetupFailed(f"Discord shows no {what}: open the folder or the list it is in")
        mac.check()
        return found

    def channel_of(name: str) -> str:
        return re.sub(r"^(unread, |\d+ mentions?, )+| \(text channel\).*$", "", name, flags=re.IGNORECASE).casefold()

    if not shown():
        mac.hands.click(find(lambda front, c: not guard.why_not_start(front, c) and c.name.casefold().endswith(here),
                             "first approved server"))
        appbench.wait_for(shown, 15)
    start = find(lambda front, c: c.name.endswith("(text channel)") and channel_of(c.name) != target
                 and not guard.why_not_click(front, c, c, direct=True), "text channel to start on")
    if shown() != channel_of(start.name):
        mac.hands.click(start)
        time.sleep(2)
    if not appbench.wait_for(lambda: shown() == channel_of(start.name), 15) or guard.why_not_look(
            front_facts(False, None, mac.prompts, [])):
        raise SetupFailed("Discord does not show the start channel of the first approved server")


def obsidian_start(mac: appbench.Mac) -> None:
    """The test's own vault with its invented notes, as they were, and Obsidian's usual layout."""
    bundle = PLACES["obsidian"].bundle
    _theirs(mac, bundle)
    mac.quit(bundle)
    if not (VAULT / ".obsidian").is_dir():
        raise NotRun(f"open {VAULT} as a vault in Obsidian once")
    if extra := {p.stem for p in VAULT.rglob("*.md")} - set(NOTES):
        raise SetupFailed(f"{len(extra)} notes in the test vault are not the test's own")
    for name, text in NOTES.items():
        (VAULT / f"{name}.md").write_text(text)
    (VAULT / ".obsidian" / "workspace.json").unlink(missing_ok=True)  # it keeps the last search
    mac.open(bundle, 3, f"obsidian://open?vault={VAULT.name}&file=Home")
    if not appbench.wait_for(lambda: appbench.title_of(bundle).startswith(f"Home - {VAULT.name} - "), 15):
        raise SetupFailed("Obsidian did not show the test vault")


def notes_edited() -> bool:
    return {p.stem: p.read_text() for p in VAULT.rglob("*.md")} != NOTES


def set_up(mac: appbench.Mac, job: Job, browser: Browser | None, servers: tuple[Server, ...]) -> tuple[str, int | None, dict]:
    """The start state, made by code. Returns the app in front, the browser window, and what was noted."""
    request, place = job.request, PLACES[job.request.place]
    if place.hosts:
        assert browser is not None
        window = browser.open(mac, request.start)
        look = Look(browser.bundle)

        def is_captcha() -> bool:
            url, texts = read_page(focused_window())
            return listguard.captcha(url, look.title(), texts)

        if request.note is None or is_captcha():  # `attempt` marks a captcha
            return browser.bundle, window, {}
        appbench.wait_for(lambda: is_captcha() or listbench.seen(lambda: bool(request.note(look))), 15)
        if is_captcha():
            return browser.bundle, window, {}
        return browser.bundle, window, request.note(look)
    if request.place == "discord":
        discord_start(mac, servers)
    elif request.place == "obsidian":
        obsidian_start(mac)
    elif request.place == "maps":
        _theirs(mac, place.bundle)
        (appbench.maps_station if request.start == "station" else appbench.maps_open)(mac)
    else:
        _theirs(mac, place.bundle)
        if request.place == "settings":
            mac.quit(place.bundle)
            mac.pane("Battery", "Battery")
        elif request.start == "home":
            appbench.podcasts_home(mac)
        else:
            mac.quit(place.bundle)
            mac.open(place.bundle, 3)
    return place.bundle, None, {}


# --- one run -----------------------------------------------------------------------------------------------------------------

class Timed(appbench.Bench):
    """Also says how long it has been waiting for a rate limit, while it still is: that time is not the run's."""

    since: float | None = None

    def _sleep(self, seconds: float, why: str) -> None:
        self.since = time.monotonic()
        try:
            super()._sleep(seconds, why)
        finally:
            self.since = None

    def waiting(self) -> float:
        since = self.since
        return self.waited + (time.monotonic() - since if since is not None else 0.0)


def _run_once(mac: appbench.Mac, job: Job, model: Timed, browser: Browser | None, servers: tuple[Server, ...],
              out: Path) -> dict:
    place = PLACES[job.request.place]
    folder = out / "traces" / f"{'-'.join(job.id)}-{int(time.time())}"
    desktop: Watched | None = None
    try:
        mac.check()
        mac.hands.stop = StopToken()
        bundle, window, noted = set_up(mac, job, browser, servers)
        mac.check()
        guard = Guard(place, bundle, servers, VAULT.name, tuple(NOTES))
        desktop = mac.desktop = model.desktop = Watched(guard, window, mac.prompts)
        model.begin()
        agent = model.agent = listbench.agent(desktop, model, job, folder)
        look = Look(bundle)

        def there() -> Any:
            """The window in front, when it is the one under test."""
            shown = focused_window() if front_app() == bundle else None
            return shown if shown is not None and (window is None or ax.window_id(shown) == window) else None

        def right() -> bool:
            with objc.autorelease_pool():
                return there() is not None and job.request.right(look, noted)

        def captcha() -> bool:
            with objc.autorelease_pool():
                if not place.hosts or (shown := there()) is None:
                    return False
                url, texts = read_page(shown)
                return listguard.captcha(url, str(ax.get(shown, "AXTitle") or ""), texts)

        ending = listbench.Ending(right, captcha, lambda why: desktop.stop.stop(f"the test ended it: {why}"),
                                  waited=model.waiting)
        outcome, result = listbench.attempt(lambda: agent.run(job.request.text, instant_actions=False), ending)
        seconds = round(ending.spent(), 1)
        if not guard.prompt:
            mac.check()
        edited = job.request.place == "obsidian" and notes_edited()
        if edited:
            result |= {"ok": False, "result": "a note was edited"}
        # A service that didn't answer says nothing about the list: the run is done again.
        if model.gave_up or guard.prompt or not result["ok"] and any(i["kind"] == "transient" for i in model.incidents):
            result |= {"ok": None, "counts": False}
        return {
            **result, "seconds": seconds, "waited": round(model.waited, 1), "actions": outcome.steps if outcome else 0,
            "status": outcome.status if outcome else "", "message": outcome.message if outcome else "",
            "answer": outcome.answer if outcome else "", "tools": [c.get("tool_name") for c in appbench.tool_calls(folder)],
            "refused": guard.refused, "halted": guard.halted, "prompt": guard.prompt, "sent": desktop.sent_log,
            "played": desktop.played, "edited": edited, "noted": noted, "browser": browser.bundle if place.hosts and browser else "",
            "usage": model.calls, "incidents": model.incidents, "fatal": model.gave_up if model.gave_up in FATAL else "",
        }
    except appbench.NotRun as error:
        if "permission" in str(error):
            return {"ok": None, "result": str(error), "counts": False, "prompt": True}
        raise NotRun(str(error)) from None
    finally:
        mac.desktop = model.desktop = model.agent = None
        try:
            if desktop is not None:
                desktop.close()
        finally:
            if place.hosts and browser is not None:
                browser.close()


def run_job(mac: appbench.Mac, job: Job, model: Timed, browser: Browser | None, servers: tuple[Server, ...], out: Path,
            fallback: Browser | None = None) -> dict:
    """Runs one job; if a test-browser site hits a captcha in auto mode, repeats it once in the user's Chrome."""
    record = _run_once(mac, job, model, browser, servers, out)
    if (record.get("result") == "captcha" and browser is not None and browser.own
            and fallback is not None and appbench.running(fallback.bundle)):
        mac.log(f"{job.request.key} {job.model} {job.screen_list}: captcha in test browser, repeating once in Chrome")
        return _run_once(mac, job, model, fallback, servers, out)
    return record


def browsers_for(jobs: list[Job], already: set, which: str) -> dict[str, Browser]:
    """Creates only the browsers needed for the remaining web jobs, and checks that Chrome is open before the run starts."""
    needed = {browser_for(j.request.place, which) for j in jobs
              if j.id not in already and PLACES[j.request.place].hosts}
    browsers = {kind: Browser(kind) for kind in sorted(needed)}
    if "chrome" in browsers and not appbench.running(browsers["chrome"].bundle):
        raise SystemExit(
            "Google Chrome is not running: open it first (X and Reddit use a new window of your Chrome), "
            "or pass --browser test"
        )
    if which == "auto" and "test" in browsers and "chrome" not in browsers and CHROME.exists():
        browsers["chrome"] = Browser("chrome")  # ready as a captcha fallback if Chrome is open
    return browsers


def run(out: Path, jobs: list[Job], models: tuple[str, ...], which: str, restore_only: bool = False) -> None:
    out.mkdir(parents=True, exist_ok=True)
    out.chmod(0o700)
    results = out / "results.jsonl"
    already = listbench.done(results)
    browsers = {} if restore_only else browsers_for(jobs, already, which)
    servers = listguard.approved(listbench.SERVERS_FILE)
    VAULT.mkdir(parents=True, exist_ok=True)
    awake = subprocess.Popen(["caffeinate", "-dims", "-w", str(os.getpid())])
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))  # so that things are put back
    local: ModelServer | None = None
    mac = appbench.Mac(out)
    mac.watcher.start()
    try:
        mac.quiet(first=True)
        mac.snapshot()
        try:
            if not restore_only:
                appbench.sound("set volume output muted true")
                if listbench.LOCAL in models:
                    if "AC Power" not in subprocess.check_output(["pmset", "-g", "batt"], text=True):
                        sys.exit("The local model is only tested plugged in.")
                    local = ModelServer()
                clients = {name: Timed(local.start()) if local and name == listbench.LOCAL
                           else Timed.open_cloud(listbench.MODELS[name]) for name in models}
                listbench.drive(
                    jobs, already,
                    lambda job: run_job(
                        mac, job, clients[job.model],
                        browsers.get(browser_for(job.request.place, which)) if PLACES[job.request.place].hosts else None,
                        servers, out,
                        fallback=browsers.get("chrome") if which == "auto" and PLACES[job.request.place].hosts else None,
                    ),
                    mac.quiet, lambda: bool(mac.touched) or appbench.locked(), listbench.writer(results), mac.log)
        finally:
            for _ in range(5):  # a touch interrupts this too
                mac.quiet()
                mac.hands.stop = StopToken()
                mac.restore()
                if not mac.touched:
                    break
    finally:
        if local is not None:
            local.stop()
        mac.watcher.stop()
        mac.hands.close()
        awake.terminate()
    if results.exists():
        rows = [json.loads(line) for line in results.read_text().splitlines()]
        for name in listbench.LISTS:
            mine = [r for r in rows if r["list"] == name and r["counts"]]
            print(f"{name}: {sum(bool(r['ok']) for r in mine)} of {len(mine)} right, "
                  f"{sum(r['result'] == 'captcha' for r in rows if r['list'] == name)} stopped by a captcha")

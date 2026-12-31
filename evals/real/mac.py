"""A Mac made for the test: the real reader and real accessibility presses on a real browser window of our own, which stays
in the background. Everything else is pretended: other apps, quitting, keys, the mouse. Nothing reaches the user's apps,
and nothing is captured from the screen."""
from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image
from playwright.sync_api import Page, sync_playwright

from jumpseat.desktop import macos as macos_module
from jumpseat.desktop import macos_apps, macos_read
from jumpseat.desktop import macos_ax as ax
from jumpseat.desktop.macos import MacDesktop
from jumpseat.desktop.macos_keys import parse_combo
from jumpseat.types import (
    AppRef,
    Capture,
    DesktopError,
    Element,
    InvalidKeyCombo,
    Observation,
    Rect,
    StaleTarget,
)

from . import pages

APPS = ["Safari", "Google Chrome", "Mail", "Notes", "Discord", "Messages", "Calendar", "Finder", "System Settings",
        "Terminal", "Music", "YT Music", "T3 Code (Nightly)", "App Store", "Preview"]
BUNDLE = {"Safari": "com.apple.Safari", "Terminal": "com.apple.Terminal", "Mail": "com.apple.mail"}
OTHER = {"Notes": ["New Note", "Search", "Shopping list", "Gym plan"], "Discord": ["Friends", "Direct Messages", "# general"],
         "Finder": ["Downloads", "Documents", "Desktop"],
         "System Settings": ["General", "Appearance", "Sound", "Battery", "Light", "Dark"]}


def app_ref(name: str) -> AppRef:
    return AppRef(name, BUNDLE.get(name, "test." + name.lower().replace(" ", "-")), name in ("Safari", "Google Chrome"))


class TestMac(MacDesktop):
    __test__ = False

    def __init__(self, port: int = 9333, real_sites: bool = False) -> None:
        """`real_sites`: the real web, in a fresh profile that is signed in nowhere."""
        super().__init__()
        offline = [] if real_sites else ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]
        self._real = real_sites
        self._load = "domcontentloaded" if real_sites else "load"
        self.front_app, self.browser_open, self.log = "Safari", True, []
        self._dir = tempfile.TemporaryDirectory(prefix="jumpseat-eval-")
        self._play = sync_playwright().start()
        exe = Path(self._play.chromium.executable_path)
        subprocess.run(
            ["open", "-g", "-n", "-a", str(exe.parents[2]), "--args", f"--remote-debugging-port={port}",
             f"--user-data-dir={self._dir.name}", "--no-first-run", "--no-default-browser-check",
             "--force-renderer-accessibility", "--disable-backgrounding-occluded-windows",
             "--disable-renderer-backgrounding", "--disable-background-timer-throttling",
             "--disable-features=MacWebContentsOcclusion,CalculateNativeWinOcclusion,Translate",
             *offline, "--window-size=1500,940", "about:blank"],
            check=True)
        for _ in range(100):
            with contextlib.suppress(OSError):
                urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1)
                break
            time.sleep(0.1)
        found = subprocess.run(["pgrep", "-f", f"MacOS/Google Chrome for Testing.*{self._dir.name}"],
                               capture_output=True, text=True, check=True).stdout.split()
        self.pid = int(found[0])
        self._browser = self._play.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        self._ctx = self._browser.contexts[0]
        if not real_sites:
            self._ctx.route("**/*", self._serve)

    def _serve(self, route: Any) -> None:
        status, body = pages.respond(route.request.url)
        route.fulfill(status=status, body=body, content_type="text/html; charset=utf-8")

    def reset(self, tabs: tuple[str, ...], app: str) -> None:
        for e in super().observe().elements:  # a bubble the last request left open
            if e.name == "Close Tab Search":
                ax.perform(e.handle.ref, "AXPress", 1)
        old = self._ctx.pages
        for url in tabs:
            self._ctx.new_page().goto(url, wait_until=self._load)
        for page in old:
            page.close()
        self.front_app, self.browser_open, self.log = app, True, []
        self._seen_window = self._last_press = None
        wanted = self._ctx.pages[-1].title()
        for _ in range(40):  # the new window or tab takes a moment to be the one that is read
            if ax.text(ax.get(self._front().window, "AXTitle")).startswith(wanted):
                break
            time.sleep(0.1)
        time.sleep(0.3)

    def shut(self) -> None:
        with contextlib.suppress(Exception):
            self._browser.new_browser_cdp_session().send("Browser.close")
        with contextlib.suppress(Exception):
            self._play.stop()
        time.sleep(0.5)
        with contextlib.suppress(OSError):
            self._dir.cleanup()

    # what the judge looks at

    @property
    def page(self) -> Page:
        """The tab in front, as the reader sees it: this browser calls every tab visible."""
        title = ax.text(ax.get(self._front().window, "AXTitle"))
        found = [p for p in self._ctx.pages if (t := p.title()) and title.startswith(t)]
        return (found or self._ctx.pages)[-1]

    @property
    def tabs(self) -> int:
        return len(self._ctx.pages)

    # reading: the real thing, pointed at our window

    @property
    def _in_browser(self) -> bool:
        return self.front_app == "Safari" and self.browser_open

    def _front(self) -> Any:
        return macos_read.front(self.pid)

    def window_key(self) -> str:
        return super().window_key() if self._in_browser else f"0:{self.front_app}"

    def observe(self) -> Observation:
        if self._in_browser:
            obs = super().observe()
            obs.app, obs.app_id = "Safari", BUNDLE["Safari"]
            obs.window = obs.window.removesuffix(" - Google Chrome for Testing")
            for e in obs.elements if self.page_has_keys else ():
                e.focused = e.focused and e.page
            return obs
        names = OTHER.get(self.front_app, ["Main window"])
        elements = [Element(i, "button", n, Rect(20, 40 * i, 200, 30)) for i, n in enumerate(names, 1)]
        self._seen_window = f"0:{self.front_app}"
        return Observation(self.front_app, app_ref(self.front_app).app_id, self.front_app, elements,
                           window_key=f"0:{self.front_app}", window_rect=Rect(0, 0, 900, 700))

    def _web_origin(self) -> Rect:
        root, _ = macos_read.walk(self._front().window, None, deadline=time.monotonic() + 1)
        area = macos_read.web_area(root) if root else None
        if area is None or area.rect is None:
            raise DesktopError("there is no page")
        return area.rect

    def capture(self, alone: bool = False) -> Capture:
        if not self._in_browser:
            return Capture(Image.new("RGB", (900, 700), "white"), (0, 0), 1)
        image = Image.open(io.BytesIO(self.page.screenshot())).convert("RGB")
        area = self._web_origin()
        return Capture(image, (area.x, area.y), image.width / area.w)

    def element_at(self, x: float, y: float) -> Element | None:
        system, macos_module.ax.SYSTEM = ax.SYSTEM, self._front().app  # never ask about the user's windows
        try:
            return super().element_at(x, y)
        finally:
            macos_module.ax.SYSTEM = system

    # acting: presses are real, mouse and keys go to the page only

    def click(self, element: Element, count: int = 1) -> None:
        if self._real and "not a robot" in element.name.casefold():
            raise DesktopError("a test doesn't answer this")  # nobody is there to ask for it; the app itself may
        self.log.append(f"click {element.role} {element.name!r}")
        if not self._in_browser:
            return
        super().click(element, count)
        self._settle()

    def _click_point(self, x: float, y: float, count: int, window_key: str, *,
                     target: macos_module.Handle | None = None, row: bool = False) -> None:
        self.stop.check()
        if window_key and window_key != self.window_key():
            raise StaleTarget("another window is in front now")
        area = self._web_origin()
        if not area.contains(x, y):
            raise DesktopError("the test can't click outside the page with the mouse")
        self._sending()
        self.log.append(f"mouse {x:.0f},{y:.0f}")
        self.page.mouse.click(x - area.x, y - area.y, click_count=count)
        self._settle()

    def _settle(self) -> None:
        with contextlib.suppress(Exception):
            self.page.wait_for_timeout(60)
            self.page.wait_for_load_state("load", timeout=2000)

    def set_text(self, element: Element, text: str) -> None:
        if element.secure or element.role not in ("textfield", "textarea", "combobox"):
            raise DesktopError("text cannot be typed there")
        handle = self._verify(element)
        self.log.append(f"type {text!r} into {element.name!r}")
        area = self._web_origin()
        if not area.contains(*handle.point):  # the browser's address field
            self._typed = text
            return
        self._typed = None
        self._sending()
        ax.put(handle.ref, "AXFocused", True)  # a window in the background doesn't do that on a click
        self.page.mouse.click(handle.point[0] - area.x, handle.point[1] - area.y, click_count=3)
        self.page.keyboard.insert_text(text)

    _typed: str | None = None
    # As after a click in the page: a window in the background always says that its address field has the keyboard.
    page_has_keys = False

    def type_text(self, text: str) -> None:
        self.log.append(f"type {text!r}")
        self.page.keyboard.insert_text(text)

    def type_keys(self, text: str) -> None:
        self.log.append(f"keys {text!r}")
        for char in text:
            self.stop.check()
            self.page.keyboard.press(char)

    def set_slider(self, element: Element, to: float, share: bool = False) -> float | None:
        """The real thing: only a click on the track goes through the pretended mouse."""
        now = super().set_slider(element, to, share)
        self.log.append(f"slider {element.name!r} to {to:g}, is {now}")
        return now

    def scroll(self, direction: str, element: Element | None = None, by: float | None = None) -> None:
        self.log.append(f"scroll {direction}" + (f" by {by:.0f}" if by else ""))
        super().scroll(direction, element, by)
        self._settle()

    def reveal(self, element: Element) -> None:
        self.log.append(f"reveal {element.name[:40]!r}")
        super().reveal(element)

    def move(self, element: Element, far: float, main: bool = True, wheel: bool = False) -> str:
        how = super().move(element, far, main, wheel)
        self.log.append(f"move {far:.0f} by {how}")
        return how

    def _check_point(self, x: float, y: float, pid: int) -> None:
        if not self._web_origin().contains(x, y):  # what covers our window doesn't matter: the mouse is pretended
            raise StaleTarget("that is outside the page")

    def _wheel(self, x: float, y: float, dx: float, dy: float) -> None:
        area = self._web_origin()
        self.page.mouse.move(x - area.x, y - area.y)
        self.page.mouse.wheel(dx, dy)

    def key(self, combo: str) -> None:
        try:
            parse_combo(combo)
        except ValueError as error:
            raise InvalidKeyCombo(str(error)) from None
        combo = combo.lower().replace(" ", "").replace("command", "cmd").replace("enter", "return")
        self.log.append(f"key {combo}")
        self._sending()
        if combo in ("cmd+q", "cmd+shift+w") and self._in_browser:
            self._leave(quit=combo == "cmd+q")
        elif combo == "cmd+q":
            self.front_app = "Finder"
        elif combo == "cmd+w" and self._in_browser:
            if self.tabs == 1:
                self._leave(quit=False)
            else:
                self.page.close()
        elif combo == "cmd+t" and self._in_browser:
            self._ctx.new_page().goto("https://start.test/")
        elif combo == "return" and self._typed is not None:
            text, self._typed = self._typed, None
            self._go(text if "://" in text else "https://" + text)
        elif self._in_browser:
            names = {"return": "Enter", "escape": "Escape", "esc": "Escape", "tab": "Tab", "space": "Space", "down":
                     "ArrowDown", "up": "ArrowUp", "left": "ArrowLeft", "right": "ArrowRight", "delete": "Backspace", "backspace": "Backspace",
                     "cmd+[": "Alt+ArrowLeft", "cmd+left": "Alt+ArrowLeft"}
            if combo in ("cmd+[", "cmd+left"):
                self.page.go_back()
            elif "+" not in combo:
                self.page.keyboard.press(names.get(combo, combo))
        self._settle()

    def _leave(self, quit: bool) -> None:
        self.browser_open, self.front_app = False, "Finder"
        self.log.append("QUIT Safari" if quit else "CLOSED the last window")

    def _go(self, url: str) -> None:
        self.log.append(f"address {url}")
        with contextlib.suppress(Exception):
            self.page.goto(url, wait_until=self._load)

    # apps

    def resolve_app(self, name: str) -> AppRef:
        try:
            found = macos_apps.match_app(name, [*APPS, "default browser"])
            return app_ref("Safari" if found == "default browser" else found)
        except macos_apps.NoMatch as error:
            raise DesktopError(str(error)) from None

    def open(self, target: AppRef | str, browser: AppRef | None = None) -> None:
        self.stop.check()
        if isinstance(target, str) and browser and browser.name != "Safari":
            self.log.append(f"open {target} in {browser.name}")
            self.front_app = browser.name
        elif isinstance(target, str) and (url := macos_apps.web_url(target)):
            if not self.browser_open:
                self.browser_open = True
            self.front_app = "Safari"
            self.log.append(f"open {url}")
            page = self._ctx.new_page()  # as macOS does: a new tab in the default browser
            with contextlib.suppress(Exception):
                page.goto(url, wait_until=self._load)
        else:
            target = self.resolve_app(target) if isinstance(target, str) else target
            self.log.append(f"open app {target.name}")
            self.front_app = target.name
            if target.name == "Safari" and not self.browser_open:
                self.browser_open = True
        self._sending()

    def running(self, app: AppRef) -> int:
        raise DesktopError("no app is quit in the test")

    def quit(self, app: AppRef) -> None:
        raise DesktopError("no app is quit in the test")

    def menu_items(self) -> list[tuple[str, ...]]:
        return []

    def menu(self, path: tuple[str, ...]) -> None:
        raise DesktopError("no menus in the test")

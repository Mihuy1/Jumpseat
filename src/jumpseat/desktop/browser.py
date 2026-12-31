"""A headless Chromium page pretending to be a desktop, for tests and evals.

Each "app" is one local HTML fixture in its own tab; one of them is in front. Nothing here can
reach the network or the real screen.
"""
from __future__ import annotations

import io
import itertools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from ..types import (
    AppRef,
    Capture,
    DesktopError,
    Element,
    Line,
    ListInfo,
    Observation,
    Position,
    Rect,
    StaleTarget,
    StopToken,
    Uncertain,
)
from .browser_js import SCRIPT

FIXTURES = Path(__file__).resolve().parents[3] / "evals" / "fixtures"
APPS = {
    "Postbox": "mail.html",
    "Settings": "settings.html",
    "Jotter": "notes.html",
    "Cabinet": "files.html",
    "Datebook": "calendar.html",
    "Corner Market": "shop.html",
    "Humdrum": "music.html",
    "Lockbox": "login.html",
}
URLS = {
    "postbox.example": "Postbox",
    "cornermarket.example": "Corner Market",
    "lockbox.example": "Lockbox",
}
SCALE = 2
_MOVE_TOLERANCE = 8  # points an element may drift between observe and act
_OBSERVE_TIMEOUT = 1.5

_MODIFIERS = {"cmd": "Meta", "ctrl": "Control", "alt": "Alt", "option": "Alt", "shift": "Shift"}
_KEYS = {
    "return": "Enter", "enter": "Enter", "escape": "Escape", "esc": "Escape", "tab": "Tab",
    "space": "Space", "delete": "Backspace", "backspace": "Backspace", "forwarddelete": "Delete",
    "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
    "home": "Home", "end": "End", "pageup": "PageUp", "pagedown": "PageDown",
}


def _outline(elements: list[Element]) -> tuple[Line, ...]:
    """A line for each element, those next to each other in the same named container under its name."""
    lines: list[Line] = []
    for name, inside in itertools.groupby(elements, key=lambda e: e.context):
        written = tuple(Line(e.id, page=True) for e in inside)
        lines += [Line(kind="group", name=name, page=True, lines=written)] if name else written
    return tuple(lines)


class BrowserDesktop:
    """Implements `Desktop`. Safe to call from any thread: Playwright's sync API is thread bound,
    so every browser call is run on one private thread."""

    def __init__(
        self,
        *,
        fixtures: Path = FIXTURES,
        size: tuple[int, int] = (1280, 800),
        origin: tuple[int, int] = (116, 91),
        scripts: dict[str, str] | None = None,
    ) -> None:
        self.stop = StopToken()
        self.fixtures = fixtures
        self.size = size
        self.origin = origin
        self._scripts = dict(scripts or {})
        self._pages: dict = {}
        self._keys: dict[str, str] = {}
        self._front = ""
        self._loads = itertools.count(1)
        self._thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="browser-desktop")
        self._closed = False
        self._run(self._launch)

    # -- lifecycle and test access -------------------------------------------------------

    def close(self) -> None:
        def close() -> None:
            self._browser.close()
            self._playwright.stop()

        if self._closed:
            return
        self._closed = True
        self._run(close)
        self._thread.shutdown()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def reset(self, scripts: dict[str, str] | None = None) -> None:
        """Forget every app and its state. `scripts` run in an app's page after it loads."""

        def reset() -> None:
            self._context.close()
            self._scripts = dict(scripts or {})
            self._new_context()

        self._run(reset)
        self.stop = StopToken()

    def evaluate(self, app: str, js: str, arg=None):
        """Run JavaScript in an app's page, loading it (behind the front app) if needed."""
        return self._run(lambda: self._page(app).evaluate(js, arg))

    def state(self, app: str) -> dict:
        return self.evaluate(app, "() => window.state")

    @property
    def front(self) -> str:
        return self._front

    # -- Desktop -------------------------------------------------------------------------

    def observe(self) -> Observation:
        future = self._thread.submit(self._observe)
        try:
            return future.result(_OBSERVE_TIMEOUT)
        except FutureTimeout:
            return Observation(app=self._front, app_id=_app_id(self._front), window="",
                               elements=[], window_key=self._keys.get(self._front, ""),
                               truncated=True)

    def window_key(self) -> str:
        return self._keys.get(self._front, "")

    def capture(self, alone: bool = False) -> Capture:
        def capture() -> Capture:
            if not self._front:
                width, height = self.size
                blank = Image.new("RGB", (width * SCALE, height * SCALE), (40, 44, 52))
                return Capture(blank, self.origin, SCALE)
            png = self._pages[self._front].screenshot()
            return Capture(Image.open(io.BytesIO(png)).convert("RGB"), self.origin, SCALE)

        return self._run(capture)

    def element_at(self, x: float, y: float) -> Element | None:
        def element_at() -> Element | None:
            if not self._front or not self._window_rect().contains(x, y):
                return None
            raw = self._call("at", [x - self.origin[0], y - self.origin[1]])
            return self._element(0, raw) if raw else None

        return self._run(element_at)

    def same(self, element: Element, other: Element) -> bool:
        return element.handle is not None and element.handle == other.handle

    def control_state(self, element: Element) -> bool | None:
        return self._run(lambda: self._recheck(element).checked)

    def click(self, element: Element, count: int = 1) -> None:
        self._run(lambda: self._click(*self._recheck(element).rect.center, count))

    def click_at(self, x: float, y: float, count: int = 1, window_key: str = "", *,
                 target: Element | None = None) -> None:
        def click_at() -> None:
            if window_key and window_key != self.window_key():
                raise StaleTarget("that window is no longer in front")
            if not self._front or not self._window_rect().contains(x, y):
                raise DesktopError("that point is outside the window")
            self._click(x, y, count, target)

        self._run(click_at)

    def set_text(self, element: Element, text: str) -> None:
        def set_text() -> None:
            current = self._recheck(element)
            if current.secure or self._secure_focus():
                raise DesktopError("will not type into or around a password field")
            _, uid = element.handle
            if current.role in ("slider", "combobox"):
                self.stop.check()
                if not self._call("assign", [uid, text]):
                    raise DesktopError(f"{current.name} does not accept the value {text!r}")
                return
            if not current.editable:
                raise DesktopError(f"{current.name} is not a text field")
            self._click(*current.rect.center, 1)
            if not self._call("hasFocus", uid):
                raise Uncertain(f"clicked {current.name} but it did not take focus")
            self._chord(["ControlOrMeta"], "a")
            self._chord([], "Backspace")
            self._type(text)
            # A field that vanished was submitted by a newline in the text, which is fine.
            if self._call("connected", uid) and not self._call("hasFocus", uid):
                raise Uncertain("focus moved while typing")

        self._run(set_text)

    def caret_to_end(self, element: Element) -> None:
        self._run(lambda: self._chord(["ControlOrMeta"], "ArrowDown"))

    def type_text(self, text: str) -> None:
        def type_text() -> None:
            self._require_front()
            if self._secure_focus():
                raise DesktopError("a password field has focus")
            self._type(text)

        self._run(type_text)

    def type_keys(self, text: str) -> None:
        def type_keys() -> None:
            self._require_front()
            if self._secure_focus() or any(e.focused and e.editable for e in self._observe().elements):
                raise DesktopError("a text field has the keyboard")
            self._type(text)

        self._run(type_keys)

    def set_slider(self, element: Element, to: float, share: bool = False) -> float | None:
        def set_slider() -> float | None:
            current = self._recheck(element)
            if current.role != "slider" or share:
                raise DesktopError(f"{current.name} can't be set to that")
            uid = element.handle[1]
            self.stop.check()
            if not self._call("assign", [uid, str(to)]):
                raise DesktopError(f"{current.name} does not accept the value {to}")
            return float(self._call("check", uid)["value"])

        return self._run(set_slider)

    def key(self, combo: str) -> None:
        *names, last = combo.strip().lower().split("+")
        if any(n not in _MODIFIERS for n in names):
            raise DesktopError(f"unknown key combination {combo!r}")
        if last in _KEYS:
            key = _KEYS[last]
        elif len(last) == 1:
            key = last
        elif last.startswith("f") and last[1:].isdigit():
            key = last.upper()
        else:
            raise DesktopError(f"unknown key {last!r}")
        modifiers = [_MODIFIERS[n] for n in names]

        def press() -> None:
            self._require_front()
            enters_text = (len(key) == 1 or key == "Space") and (
                not set(modifiers) - {"Shift"} or key == "v")
            if enters_text and self._secure_focus():
                raise DesktopError("a password field has focus")
            self._chord(modifiers, key)

        self._run(press)

    def scroll(self, direction: str, element: Element | None = None, by: float | None = None) -> None:
        dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(
            direction, (None, None))
        if dx is None:
            raise DesktopError(f"unknown direction {direction!r}")

        def scroll() -> None:
            self._require_front()
            rect = self._recheck(element).rect if element else self._window_rect()
            x, y = rect.center
            page = self._pages[self._front]
            self.stop.check()
            page.mouse.move(x - self.origin[0], y - self.origin[1])
            self.stop.check()
            page.mouse.wheel(dx * (by or 400), dy * (by or 400))
            page.wait_for_timeout(150)  # wheel events are applied asynchronously

        self._run(scroll)

    def position(self, element: Element, main: bool = True) -> Position | None:
        return None  # the made-up apps are judged by their state, and none of them needs to be scrolled to a place

    def move(self, element: Element, far: float, main: bool = True, wheel: bool = False) -> str:
        raise DesktopError("these made-up apps can only be scrolled by screens")

    def resolve_app(self, name: str) -> AppRef:
        wanted = name.strip().casefold()
        app = next((a for a in APPS if a.casefold() == wanted), None)
        if app is None:
            raise DesktopError(f"no app called {name!r}")
        return AppRef(app, _app_id(app))

    def running(self, app: AppRef) -> int:
        raise DesktopError("these made-up apps can't be closed")

    def quit(self, app: AppRef) -> None:
        raise DesktopError("these made-up apps can't be closed")

    def open(self, target: AppRef | str, browser: AppRef | None = None) -> None:
        if isinstance(target, AppRef):
            if target.app_id != _app_id(target.name):
                raise DesktopError(f"no app {target.app_id!r}")
            target = target.name
        app = self._resolve(target)

        def open_() -> None:
            self.stop.check()
            page = self._page(app)
            page.bring_to_front()
            self._front = app

        self._run(open_)

    def menu_items(self) -> list[tuple[str, ...]]:
        def items() -> list[tuple[str, ...]]:
            if not self._front:
                return []
            paths = self._pages[self._front].evaluate("() => Object.keys(window.menubar || {})")
            return [tuple(p.split("/")) for p in paths]

        return self._run(items)

    def menu(self, path: tuple[str, ...]) -> None:
        def menu() -> None:
            self._require_front()
            self.stop.check()
            found = self._pages[self._front].evaluate(
                "p => { const f = (window.menubar || {})[p]; if (f) f(); return !!f }",
                "/".join(path))
            if not found:
                raise DesktopError(f"no menu item {' > '.join(path)}")

        self._run(menu)

    def permissions(self) -> dict[str, bool]:
        return {"accessibility": True, "screen": True, "microphone": False}

    # -- everything below runs on the browser thread -------------------------------------

    def _run(self, fn: Callable):
        try:
            return self._thread.submit(fn).result()
        except PlaywrightError as e:
            raise Uncertain(f"browser error: {e}") from e

    def _launch(self) -> None:
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch()
        self._new_context()

    def _new_context(self) -> None:
        width, height = self.size
        self._context = self._browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=SCALE,
            service_workers="block")
        self._context.route("**/*", lambda route: route.continue_()
                            if route.request.url.startswith("file:") else route.abort())
        self._context.add_init_script(SCRIPT)
        self._pages, self._keys, self._front = {}, {}, ""

    def _resolve(self, target: str) -> str:
        wanted = target.strip()
        parts = urlsplit(wanted)
        if parts.scheme in ("http", "https"):
            app = URLS.get((parts.hostname or "").removeprefix("www."))
            if app:
                return app
            raise DesktopError(f"no page is available at {target}")
        return self.resolve_app(wanted).name

    def _page(self, app: str):
        if app in self._pages:
            return self._pages[app]
        if app not in APPS:
            raise DesktopError(f"no app called {app!r}")
        page = self._context.new_page()
        page.on("dialog", lambda d: d.dismiss())
        try:
            page.goto((self.fixtures / APPS[app]).resolve().as_uri())
            if app in self._scripts:
                page.evaluate(self._scripts[app])
        except PlaywrightError as e:
            page.close()
            raise DesktopError(f"could not open {app}: {e}") from e
        self._pages[app] = page
        self._keys[app] = f"browser:{id(self)}:{next(self._loads)}"
        return page

    def _call(self, name: str, arg=None):
        return self._pages[self._front].evaluate(f"a => window.__jumpseat.{name}(a)", arg)

    def _require_front(self) -> None:
        if not self._front:
            raise DesktopError("no app is open")

    def _window_rect(self) -> Rect:
        return Rect(*self.origin, *self.size)

    def _element(self, id: int, raw: dict) -> Element:
        uid = raw.pop("uid")
        x, y, w, h = raw.pop("rect")
        rect = Rect(x + self.origin[0], y + self.origin[1], w, h)
        return Element(id=id, rect=rect, page=True, handle=(self.window_key(), uid), **raw)

    def _observe(self) -> Observation:
        if not self._front:
            return Observation(app="Desktop", app_id=_app_id("Desktop"), window="", elements=[],
                               window_rect=self._window_rect())
        page = self._pages[self._front]
        seen = self._call("observe")
        elements = [self._element(i, raw) for i, raw in enumerate(seen["elements"], 1)]
        observation = Observation(
            app=self._front, app_id=_app_id(self._front), window=seen["title"],
            elements=elements, window_key=self.window_key(), window_rect=self._window_rect(),
            dialog=seen["dialog"], secure_input=any(e.secure and e.focused for e in elements),
            shortened=seen["shortened"], outline=_outline(elements),
            lists={k: ListInfo(**v) for k, v in seen["lists"].items()})
        # Lets a fixture change between observe and act, deterministically.
        page.evaluate("() => window.onObserved && window.onObserved()")
        return observation

    def _recheck(self, element: Element) -> Element:
        if not element.handle or element.handle[0] != self.window_key() or not self._front:
            raise StaleTarget("that window is no longer in front")
        raw = self._call("check", element.handle[1])
        if raw is None:
            raise StaleTarget(f"{element.name!r} is gone or covered")
        current = self._element(element.id, raw)
        if (current.role, current.name) != (element.role, element.name):
            raise StaleTarget(f"{element.name!r} has changed")
        if not current.enabled:
            raise StaleTarget(f"{element.name!r} is disabled")
        moved = max(abs(a - b) for a, b in zip(current.rect.center, element.rect.center,
                                               strict=True))
        if moved > _MOVE_TOLERANCE:
            raise StaleTarget(f"{element.name!r} has moved")
        return current

    def _secure_focus(self) -> bool:
        return bool(self._front) and self._call("secureFocus")

    def _click(self, x: float, y: float, count: int, target: Element | None = None) -> None:
        mouse = self._pages[self._front].mouse
        self.stop.check()
        mouse.move(x - self.origin[0], y - self.origin[1])
        if target is not None:
            hit = self._call("at", [x - self.origin[0], y - self.origin[1]])
            if not hit or not self.same(target, self._element(0, hit)):
                raise StaleTarget("the target under the pointer changed")
        for n in range(1, count + 1):
            self.stop.check()
            mouse.down(click_count=n)
            mouse.up(click_count=n)

    def _chord(self, modifiers: list[str], key: str) -> None:
        keyboard = self._pages[self._front].keyboard
        held = []
        try:
            for name in [*modifiers, key]:
                self.stop.check()
                keyboard.down(name)
                held.append(name)
        finally:
            for name in reversed(held):
                keyboard.up(name)

    def _type(self, text: str) -> None:
        keyboard = self._pages[self._front].keyboard
        for char in text:
            self.stop.check()
            # Earlier characters may already have moved focus to a password field.
            if self._secure_focus():
                raise Uncertain("focus moved to a password field while typing")
            keyboard.type(char)


def _app_id(app: str) -> str:
    # The safety policy recognises messaging apps by id, as it would a real mail client.
    kind = "mail." if app == "Postbox" else ""
    return "sandbox." + kind + app.lower().replace(" ", "-")

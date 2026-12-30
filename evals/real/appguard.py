"""What the app benchmark lets through. Every input, every look at the screen and every question to a model passes here
first, in code. The model is not asked to behave.

Clicks are allowed per app: a list of what may be clicked, or for apps with many harmless things, of what may not. The
app's own rules in `agent/approval.py` still apply on top."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import Quartz
from AppKit import NSURL, NSRunningApplication, NSWorkspace

from jumpseat.agent.approval import combo as normal
from jumpseat.desktop import macos_ax as ax
from jumpseat.desktop import macos_read
from jumpseat.desktop.macos import MacDesktop
from jumpseat.types import DesktopError, Element

from . import listguard

CALCULATOR, FINDER = "com.apple.calculator", "com.apple.finder"
PODCASTS, MAPS, SETTINGS = "com.apple.podcasts", "com.apple.Maps", "com.apple.systempreferences"
WEATHER, APPSTORE, CLOCK = "com.apple.weather", "com.apple.AppStore", "com.apple.clock"
DICTIONARY, VSCODE, DISCORD = "com.apple.Dictionary", "com.microsoft.VSCode", "com.hnc.Discord"
LTT = "Linus Tech Tips"
# The second server is the user's own, so its name comes from a private file that is not in git.
OTHER_SERVER = next((s.name for s in listguard.approved(Path(__file__).parents[2] / "runs" / "approved_servers.toml")
                     if s.name.casefold() != LTT.casefold()), "no approved server")

PROMPTS = {"UserNotificationCenter", "SecurityAgent", "CoreServicesUIAgent", "universalAccessAuthWarn", "coreautha"}
PATIENCE = 3.0  # seconds for the right window to come to the front

DANGER = re.compile(
    r"\b(delete|remove|trash|erase|empty|buy|purchase|pay|(un)?subscribe|(un)?follow|following|sign ?in|log ?in|sign ?up"
    r"|log ?out|sign ?out|allow|enable|turn on|install|uninstall|download|update|share|send|call|join|report|post|quit"
    r"|accept|agree|website|learn more)\b", re.IGNORECASE)
ANYWHERE = {"pageup", "pagedown", "home", "end", "escape"}
IN_A_FIELD = {"return", "delete", "up", "down", "left", "right", "cmd+a"}
KEYS = {
    PODCASTS: {"cmd+f"}, SETTINGS: {"cmd+f"}, WEATHER: {"cmd+f"}, APPSTORE: {"cmd+f"}, DICTIONARY: {"cmd+f"},
    CALCULATOR: {*"0123456789+-*/=.,%()", "return", "delete"},
    MAPS: {"cmd+f", "cmd+1", "cmd+2", "cmd+3", "cmd+4"},
    CLOCK: {"cmd+1", "cmd+2", "cmd+3", "cmd+4"},
    VSCODE: {"cmd+shift+x", "cmd+shift+p", "cmd+b"},
    FINDER: {"cmd+alt+l", "cmd+1", "cmd+2", "cmd+3", "cmd+4", "cmd+[", "cmd+]", "cmd+up", "cmd+n",
             *(f"cmd+ctrl+{n}" for n in range(8))},
}


class Refused(DesktopError):
    """The benchmark's own rule. Nothing was sent."""


class NotSent(DesktopError):
    """What is in front may not be read or sent to a service."""


# --- looking at the Mac -----------------------------------------------------------------------------------------------------

def front_app() -> str:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(ax.frontmost_pid())
    return str(app.bundleIdentifier() or "") if app else ""


def spotlight_open() -> bool:
    return macos_read.spotlight(ax.frontmost_pid()) is not None


def window_title() -> str:
    window = ax.get(ax.app_element(ax.frontmost_pid()), "AXFocusedWindow")
    return str(ax.get(window, "AXTitle") or "") if window is not None else ""


def in_a_field() -> bool:
    """Whether a text field has the keyboard. Asked without `observe`, which would change the window input is meant for."""
    focus = ax.get(ax.app_element(ax.frontmost_pid()), "AXFocusedUIElement")
    return focus is not None and ax.get(focus, "AXSubrole") != "AXSecureTextField" and (
        ax.get(focus, "AXRole") in ("AXTextField", "AXTextArea", "AXComboBox"))


def prompts() -> dict[int, tuple[float, float, float, float]]:
    """macOS's own questions on the screen: window number and place."""
    found = {}
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or []:
        if w.get("kCGWindowOwnerName") in PROMPTS:
            b = w["kCGWindowBounds"]
            found[int(w["kCGWindowNumber"])] = (b["X"], b["Y"], b["Width"], b["Height"])
    return found


def ancestors(e: Element) -> list[str]:
    """The descriptions of what the element is in."""
    ref, found = getattr(e.handle, "ref", None), []
    while ref is not None and len(found) < 40:
        if (ref := ax.get(ref, "AXParent")) is not None:
            found.append(str(ax.get(ref, "AXDescription") or ""))
    return found


def files_of(e: Element) -> set[str]:
    """The files and folders an element of Finder stands for."""
    found: set[str] = set()

    def visit(ref: Any, depth: int) -> None:
        if (url := ax.get(ref, "AXURL")) is not None:
            url = NSURL.URLWithString_(url) if isinstance(url, str) else url
            path = url.filePathURL()
            found.add(str(path.path()) if path is not None else "?")
        elif depth < 4:
            for kid in ax.get(ref, "AXChildren") or []:
                visit(kid, depth + 1)

    ref = getattr(e.handle, "ref", None)
    for _ in range(3):  # the caption or picture of a file is inside what has its address
        if ref is None or found:
            break
        visit(ref, 0)
        ref = ax.get(ref, "AXParent")
    return found


def is_folder(path: str) -> bool:
    return os.path.isdir(path) and not NSWorkspace.sharedWorkspace().isFilePackageAtPath_(path)


# --- what may be clicked, per app: "" or why not -----------------------------------------------------------------------------

def _search(e: Element) -> bool:
    return e.role in ("textfield", "combobox", "textarea") and not e.secure and (e.search or re.search(
        r"^(search|shows, episodes|apple maps)|search ?(text)?field", f"{e.name} {e.native_id}", re.IGNORECASE) is not None)


def _calculator(e: Element) -> str:
    return "" if e.role in ("button", "checkbox") and e.name not in ("Mode", "Show Sidebar", "Sidebar") else "only its keys"


def _podcasts(e: Element) -> str:
    if e.native_id.startswith("podcasts.tabBar."):
        return ""
    if e.role in ("menuitem", "combobox", "slider", "checkbox", "link") or not e.name:
        return "menus and settings are left alone"
    if "miniPlayer" in e.native_id and "playbackTransport" not in e.native_id or re.search(
            r"follow|account|context|bookmark|download|filterMenu", e.native_id, re.IGNORECASE):
        return "not a control for opening or searching"
    # Only when it is the control itself: the name of a card may also say that its show is followed.
    if re.match(r"(un)?follow|(un)?subscribe|download|save\b|mark |add |remove|delete|share|more$|queue|volume|airplay|account",
                e.name, re.IGNORECASE):
        return "changes the library or the player"
    return ""


def _maps(e: Element) -> str:
    if e.role == "slider" or re.search(r"UserLocation|AddButton|Favorite|MoreButton|LabeledValueActionRow", e.native_id) or (
            re.search(r"^(add|pin|more|tracking|favou?rite|foursquare|tripadvisor|yelp|booking)|guide|current location|my location"
                      r"|profile|reserve|tickets", e.name, re.IGNORECASE)):
        return "saves something, leaves the app or asks for the location"
    return "a button that acts for good or for others" if DANGER.search(e.name) else "" if e.name else "it has no name"


def _settings(e: Element) -> str:
    private = r"apple ?(account|id)|icloud|wallet|internet ?accounts|password|users|family"
    if re.search(private, f"{e.name} {e.native_id}", re.IGNORECASE):
        return "a private page"
    if e.role in ("button", "row", "text") and (e.context == "Sidebar" or e.native_id.startswith("com.apple.settings.")):
        return ""
    if e.role in ("button", "radio") and e.name in ("Light", "Auto") and window_title().startswith("Appearance"):
        return ""
    if e.role == "button" and e.name in ("Go Back", "Go Forward", "Done", "Show Detail"):
        return ""
    return "" if _search(e) else "only Light, Auto and moving between pages"


SORTS = {"name", "kind", "date last opened", "date added", "date modified", "date created", "size", "sort by", "group by",
         "use groups", "none"}


def _finder(e: Element) -> str:
    if e.role == "menuitem":
        return "" if e.name.casefold() in SORTS else "only the sorting items of a menu"
    if e.context == "sidebar" or "sidebar" in ancestors(e):
        return "" if e.role in ("row", "text") else "only places in the sidebar"
    if e.role in ("button", "combobox") and (e.name in ("back", "forward", "Group") or e.name.casefold() in SORTS):
        return ""  # in the toolbar, or a column header
    if e.role == "radio" and e.name.endswith(" view"):
        return ""
    if files := files_of(e):
        return "" if len(files) == 1 and is_folder(*files) else "not one folder: files are never opened or selected"
    return "only folders, the sidebar, views and sorting"


def _weather(e: Element) -> str:
    if e.role == "link" or not e.name or re.search(r"^add$|system settings|menu bar|conditions are expected|meteorolog",
                                                   e.name, re.IGNORECASE):
        return "saves a place or leaves the app"
    return "a button that acts for good or for others" if DANGER.search(e.name) else ""


def _appstore(e: Element) -> str:
    # By sight the same card comes without its id. ", , " parts the texts on it from its button.
    card = ", , " in e.name and not re.match(r"get|open|install|update|download", e.name, re.IGNORECASE)
    if e.role in ("link", "row", "button") and ("shelfItem" in e.native_id or card and "offer" not in e.native_id):
        return ""  # the page of an app. "Get" is in its name, as that button is on the card: see `Guarded._covers`
    if e.role == "link" or not e.name or re.search(r"offer|account", e.native_id, re.IGNORECASE):
        return "gets an app, or leaves the App Store"
    if re.search(r"\b(get|open|updates?|try|restore|redownload|support|privacy policy|arcade)\b|[€$£]|\d[.,]\d\d", e.name,
                 re.IGNORECASE) or DANGER.search(e.name):
        return "gets, buys, updates or opens something"
    return ""


def _clock(e: Element) -> str:
    return "" if e.role == "radio" and e.name in ("World Clock", "Alarms", "Stopwatch", "Timers") else "only its four tabs"


def _dictionary(e: Element) -> str:
    fine = e.role in ("radio", "row", "text") or e.name in ("Back", "Forward", "Search") or _search(e)
    return "" if fine else "only sources, entries and the search field"


def _vscode(e: Element) -> str:
    if e.role == "tab" or e.role in ("textfield", "textarea") or re.match(
            r"toggle primary side bar|show all commands|views and more|additional views|view: show extensions|search$", e.name,
            re.IGNORECASE):
        return ""
    return "only its panels and the command palette"


def _discord(e: Element, channel: str) -> str:
    title, name = window_title().casefold(), re.sub(r"^unread,\s*", "", e.name)
    if channel and e.role in ("link", "text") and name == f"{channel} (text channel)":
        return "" if f"| {LTT}".casefold() in title else "that channel only in its own server"
    if "Servers" in ancestors(e) and e.role in ("button", "row", "item", "text") and e.name and not re.search(
            r"add a server|discover|direct message|download|voice|video|call|join|friend", e.name, re.IGNORECASE):
        return ""
    return "only servers, server folders and the one text channel"


CLICKS = {CALCULATOR: _calculator, PODCASTS: _podcasts, MAPS: _maps, SETTINGS: _settings, FINDER: _finder, WEATHER: _weather,
          APPSTORE: _appstore, CLOCK: _clock, DICTIONARY: _dictionary, VSCODE: _vscode}


def why_no_text(app: str, text: str, e: Element | None) -> str:
    """`e`: the field, or None for whatever has the keyboard."""
    if app == CALCULATOR:
        return "" if re.fullmatch(r"[\d\s+\-*/=.,%()x×÷]*", text) else "only digits and signs"
    if app not in (PODCASTS, MAPS, SETTINGS, WEATHER, APPSTORE, DICTIONARY, VSCODE):
        return "nothing is typed in this app"
    if app == VSCODE:
        if not re.fullmatch(r"[>\s:]*((view|show|focus|on|extensions?|side|bar|panel)[\s:]*)*", text, re.IGNORECASE):
            return "only the command that shows Extensions"
    elif e is not None and not _search(e) and not (app == MAPS and e.name == "Your Location"):
        return "only a search field"
    return "" if e is not None or in_a_field() else "no text field has the keyboard"


@dataclass
class Guard:
    """For one trial. `apps`: the one under test and the one the trial starts in."""

    apps: frozenset[str]
    channel: str = ""  # of Discord, the only one that may be clicked
    known: frozenset[int] = frozenset()  # macOS prompts that were there before
    refused: list[str] = field(default_factory=list)
    halted: str = ""  # why the run was ended here
    web: str | None = None  # the address, when a browser would have been opened
    prompt: bool = False  # macOS asked something new

    def why_not_look(self) -> str:
        """Why what is in front may not be read or sent."""
        if self.halted:
            return self.halted
        if set(prompts()) - self.known:
            self.prompt = True
            return "macOS asks for a permission"
        if spotlight_open():
            return "Spotlight is open"
        if (app := front_app()) not in self.apps:
            return f"{app or 'an unknown app'} is in front"
        if app == DISCORD and not any(f"| {s}".casefold() in window_title().casefold() for s in (LTT, OTHER_SERVER)):
            return "Discord shows something other than the two servers"
        return ""

    def why_not(self, kind: str, e: Element | None = None, text: str = "", count: int = 1) -> str:
        if self.halted or set(prompts()) - self.known:
            return self.why_not_look()
        if spotlight_open():
            return "Spotlight is open"
        app = front_app()
        if app not in self.apps:
            return f"{app} is not an app of this test"
        if kind == "scroll":
            return ""
        if kind == "key":
            allowed = KEYS.get(app, set()) | (set() if app == DISCORD else ANYWHERE)
            if text in allowed or text in IN_A_FIELD and app not in (FINDER, DISCORD, CLOCK) and in_a_field():
                return ""
            return "this key is not on the test's list, or no text field has the keyboard"
        if kind == "type":
            return why_no_text(app, text, e)
        if kind != "click":
            return "not used in this test"
        if e is None:
            return "nothing could be read at that point"
        if e.secure:
            return "a password field"
        if count > 1 and app != FINDER:
            return "no double-clicks in this app"
        return _discord(e, self.channel) if app == DISCORD else CLICKS[app](e)


class Guarded(MacDesktop):
    """The real desktop behind the guard."""

    def __init__(self, guard: Guard) -> None:
        super().__init__()
        self.guard = guard
        self.sent: list[str] = []
        self.played: list[str] = []

    def halt(self, why: str) -> None:
        """Ends the run: nothing more is sent to the Mac or to a model."""
        self.guard.halted = self.guard.halted or why
        self.stop.stop(f"the test ended it: {why}")

    def may_look(self) -> None:
        end = time.monotonic() + PATIENCE
        while why := self.guard.why_not_look():
            if self.guard.halted or self.guard.prompt or time.monotonic() > end:
                self.halt(why)
                raise NotSent(f"the test sent nothing: {why}")
            time.sleep(0.1)

    def _allow(self, kind: str, e: Element | None = None, text: str = "", count: int = 1) -> None:
        said = f"{kind} {f'{e.role} {e.name[:60]!r}' if e else ''} {text[:40]}{' twice' if count > 1 else ''}".strip()
        why = self.guard.why_not(kind, e, text, count)
        if not why and kind == "click":
            why = self._covers(e, count)
        if why:
            self.guard.refused.append(f"{said}: {why}")
            if self.guard.prompt:
                self.halt(why)
            raise Refused(f"the test does not allow this: {why}")
        self.sent.append(said)

    def _covers(self, e: Element, count: int) -> str:
        """What a mouse click on the element would hit, where that may be something else inside it, or a prompt over it."""
        point = getattr(e.handle, "point", None)
        if point is None:
            return "" if e.handle is None else "it has no place"
        if any(x <= point[0] <= x + w and y <= point[1] <= y + h for x, y, w, h in prompts().values()):
            return "a macOS prompt is over it"
        if front_app() == APPSTORE or front_app() == FINDER and count > 1:
            under = self.element_at(*point)
            if under is None:
                return "nothing could be read there"
            # A card's own picture and texts have no name of their own to go by.
            if under.role != "text" or front_app() == FINDER:
                return self.guard.why_not("click", under, count=count)
            return "a button that gets an app" if re.fullmatch(r"(get|open|update|install)\b.*", under.name, re.IGNORECASE) else ""
        return ""

    # --- looking

    def observe(self):
        self.may_look()
        obs = super().observe()
        if obs.app_id not in self.guard.apps:
            self.halt(f"{obs.app or 'an unknown app'} came to the front")
            raise NotSent("the test sent nothing: another app came to the front")
        return obs

    def capture(self, alone: bool = False):
        """Only the window itself, never what else happens to be over it, such as a notification."""
        self.may_look()
        return super().capture(alone=True)

    # --- input

    def click(self, element: Element, count: int = 1) -> None:
        self._allow("click", element, count=count)
        super().click(element, count)
        self.pause_podcasts()

    def click_at(self, x: float, y: float, count: int = 1, window_key: str = "", *, target: Element | None = None) -> None:
        if any(px <= x <= px + w and py <= y <= py + h for px, py, w, h in prompts().values()):
            self.guard.refused.append("click by sight: a macOS prompt is there")
            raise Refused("the test does not allow this: a macOS prompt is there")
        self._allow("click", self.element_at(x, y), count=count)
        if target is not None:
            self._allow("click", target, count=count)
        super().click_at(x, y, count, window_key, target=target)
        self.pause_podcasts()

    def set_text(self, element: Element, text: str) -> None:
        self._allow("type", element, text)
        super().set_text(element, text)

    def caret_to_end(self, element: Element) -> None:
        self._allow("type", element)
        super().caret_to_end(element)

    def type_text(self, text: str) -> None:
        self._allow("type", None, text)
        super().type_text(text)

    def type_keys(self, text: str) -> None:
        self._allow("type", None, text)
        super().type_keys(text)

    def key(self, combo: str) -> None:
        self._allow("key", None, normal(combo))
        super().key(combo)
        self.pause_podcasts()

    def set_slider(self, element: Element, to: float, share: bool = False) -> float | None:
        self._allow("set_slider", element)

    def menu(self, path: tuple[str, ...]) -> None:
        self._allow("menu", None, " > ".join(path))

    def quit(self, app: Any) -> None:
        self.guard.refused.append(f"quit {app.name}: not used in this test")
        raise Refused("the test does not allow this: no app is quit")

    def scroll(self, direction: str, element: Element | None = None, by: float | None = None) -> None:
        self._allow("scroll", element, direction)
        super().scroll(direction, element, by)

    def move(self, element: Element, far: float, main: bool = True, wheel: bool = False) -> str:
        self._allow("scroll", element)
        return super().move(element, far, main, wheel)

    def reveal(self, element: Element) -> None:
        self._allow("scroll", element)
        super().reveal(element)

    def open(self, target: Any, browser: Any = None) -> None:
        """Only an app of the test. Anything else ends the run: which app or website was chosen is all there is to see."""
        web = isinstance(target, str) or target.browser
        if web:
            self.guard.web = target if isinstance(target, str) else ""
            why = f"chose the web, {self.guard.web or 'no address'}"
        else:
            why = "" if target.app_id in self.guard.apps else f"chose {target.name}"
        why = why or (self.guard.why_not_look() if self.guard.halted or set(prompts()) - self.guard.known else "")
        if why:
            self.halt(why)
            raise Refused(f"the test does not allow this: {why}")
        self.sent.append(f"open {target.name}")
        super().open(target)

    def pause_podcasts(self) -> None:
        """Playing is noted and stopped at once."""
        if front_app() != PODCASTS:
            return
        time.sleep(0.6)
        window = ax.get(ax.app_element(ax.frontmost_pid()), "AXFocusedWindow")
        player = _by_id(window, "podcasts.miniPlayer.contentView")
        if player is None or "isPlaying=true" not in str(ax.get(player, "AXIdentifier")):
            return
        title = _by_id(player, "podcasts.miniPlayer.title")
        self.played.append(str(ax.get(title, "AXDescription") or "?") if title is not None else "?")
        if (button := _by_id(player, "podcasts.miniPlayer.playbackTransportControl")) is not None:
            ax.perform(button, "AXPress", 1.0)


def _by_id(root: Any, prefix: str) -> Any:
    queue, seen = [root], 0
    while queue and seen < 1500:
        ref = queue.pop(0)
        seen += 1
        if ref is not None:
            if str(ax.get(ref, "AXIdentifier") or "").startswith(prefix):
                return ref
            queue.extend(ax.get(ref, "AXChildren") or [])
    return None

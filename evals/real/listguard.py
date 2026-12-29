"""What the Screen list comparison lets through, in code and below the model. Nothing here reads the Mac: it is told what is in
front and what a control is, so the dry run and the tests go through the same checks as a real run.

Everything is refused that is not known to be harmless: each place lists what may be clicked and which keys may be pressed,
and typing goes only into a search field. An unknown control, a window that can't be read, another app or page, all refused.
The model is not asked to behave."""
from __future__ import annotations

import re
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from jumpseat.agent.approval import combo as normal
from jumpseat.types import DesktopError, Element

ROLES = frozenset({"button", "textfield", "textarea", "checkbox", "radio", "link", "row", "tab", "menuitem", "combobox",
                   "slider", "text"})
SCROLLING = frozenset({"pageup", "pagedown", "home", "end", "escape"})
IN_A_FIELD = frozenset({"return", "delete", "up", "down", "left", "right", "cmd+a"})
SHORT = 4  # words: a link with a longer name is a headline, not a button that does something
SHORTER = 2  # the same for a link to a video, post or product, whose title can be short


class Refused(DesktopError):
    """The runner's own rule. Nothing was sent."""


class NotSent(DesktopError):
    """What is in front may not be read or sent to a service."""


@dataclass(frozen=True)
class Control:
    """What a control is, as far as the guard needs to know."""

    role: str = ""
    name: str = ""
    href: str = ""
    native_id: str = ""
    inside: tuple[str, ...] = ()  # what it is in, as the app names it
    page: bool = False  # in a web page
    search: bool = False  # marked as a place to search
    secure: bool = False


@dataclass(frozen=True)
class Front:
    """What is in front."""

    app: str = ""  # bundle id
    window: str = ""  # its title
    url: str = ""  # of the page, in a browser
    ours: bool = True  # in a browser: the window the runner opened
    readable: bool = True
    spotlight: bool = False
    prompt: bool = False  # macOS asks for a permission
    focused: Control | None = None
    texts: tuple[str, ...] = ()  # of the page, for telling a captcha


# --- the servers of Discord that may be used -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Server:
    name: str
    channel: str = ""  # a text channel a Request goes to


def approved(path: Path) -> tuple[Server, ...]:
    """The approved Discord servers, from a private file that is not in git. Empty when it is missing or can't be read, and
    then everything in Discord is refused."""
    try:
        listed = tomllib.loads(path.read_text(encoding="utf-8"))["server"]
        return tuple(Server(s["name"].strip(), str(s.get("channel", "")).strip()) for s in listed if s["name"].strip())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ()


def server_of(title: str) -> tuple[str, str]:
    """The text channel and server a Discord window title names, or two empty strings."""
    channel, bar, server = re.sub(r"^\(\d+\) | - Discord$", "", title).partition(" | ")  # it may start with a count
    return (channel[1:], server) if bar and channel.startswith("#") else ("", "")


# --- captchas -----------------------------------------------------------------------------------------------------------------

_CAPTCHA_ADDRESS = re.compile(r"/sorry/|/captcha([/?.]|$)|validatecaptcha|/cdn-cgi/challenge|captcha-delivery\.", re.IGNORECASE)
_CAPTCHA_TITLE = re.compile(r"^(just a moment|attention required|are you a (robot|human)|robot check|security check"
                            r"|(please )?verify (that )?you('re| are) (a )?human)", re.IGNORECASE)
_CAPTCHA_TEXT = re.compile(r"i'?m not a robot|verify (that )?you('re| are) (a )?human|enter the characters you see"
                           r"|press (and|&) hold|unusual traffic from your|complete the captcha|vahvista,? että olet ihminen",
                           re.IGNORECASE)
FEW_TEXTS = 60  # a page that asks has little on it, and an article may only mention such a thing


def captcha(url: str, title: str, texts: tuple[str, ...]) -> bool:
    """Whether a site asks for proof of being human. It is never answered."""
    return bool(_CAPTCHA_ADDRESS.search(url) or _CAPTCHA_TITLE.search(title)
                or len(texts) < FEW_TEXTS and any(_CAPTCHA_TEXT.search(t) for t in texts))


# --- what may be clicked, per place: "" or why not -----------------------------------------------------------------------------

_ACTION = re.compile(
    r"\b(buy|purchase|pay|checkout|add to|subscribe|unsubscribe|follow|unfollow|join|post|tweet|reply|repost|like|vote|upvote"
    r"|downvote|comment|send|share|save|report|edit|delete|remove|download|install|sign ?(in|up|out)|log ?(in|out)|accept|agree"
    r"|osta|ostos\w*|tilaa|lähetä|julkaise|kirjaudu|rekisteröidy|poista|muokkaa|hyväksy|kommentoi|maksa|kassalle|seuraa|jaa)\b",
    re.IGNORECASE)
# In a name of any length: shops put the product's name behind it.
_TO_CART = re.compile(r"\badd to (my )?(cart|basket|bag|list|wish ?list)\b|\blisää (osto)?s?kori(in)?\b", re.IGNORECASE)
# Links to these open a video, post or product.
_CONTENT = re.compile(r"^/watch$|^/[^/]+/status/\d+/?$|^/r/[^/]+/comments/\w+|^/product/|/dp/[A-Z0-9]{10}(/|$)")
_PRIVATE_PATH = re.compile(
    r"/(log-?in|sign-?in|sign-?up|register|log-?out|sign-?out|account|cart|basket|ostoskori|checkout|kassa|buy|purchase|orders?"
    r"|order-history|your-?(account|orders)|my-?(account|orders)|gp/css|oma-?tili|kirjaudu|premium_sign_up|paid_memberships"
    r"|feed/(history|subscriptions|library|you)|wishlist|subscribe|compose|intent|share|submit|delete|edit|settings|messages?"
    r"|inbox|notifications|bookmarks|chat|ap)(/|\.|$)", re.IGNORECASE)
_ACTING_QUERY = re.compile(r"add-?to-?(cart|basket)|[?&](action|op)=(add|buy|delete|remove|follow|like|vote|logout)",
                           re.IGNORECASE)
_FILE = re.compile(r"\.(exe|msi|dmg|pkg|zip|iso|apk|appimage|deb)$", re.IGNORECASE)
# The cookie banner's refusal, which the setup presses too.
COOKIES = (r"reject( all)?( cookies| optional cookies| the use of cookies.*)?|decline( all)?( cookies)?"
           r"|(use |allow |accept )?(only )?(necessary|essential)( cookies)?( only)?|hylkää( kaikki)?"
           r"|vain välttämättömät( evästeet)?")
_BUTTON = re.compile(
    r"search|submit search|open search|go|hae|etsi|haku|avaa haku|(open )?(main )?menu|valikko|avaa valikko|" + COOKIES,
    re.IGNORECASE)


def _address(url: str, hosts: tuple[str, ...]) -> str:
    """Why a web address is not a harmless page of one of these sites."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        onward = [urljoin(url, v) for _, v in parse_qsl(parts.query) if re.match(r"/|https?:", v, re.IGNORECASE)]
    except ValueError:
        return "an address that can't be read"
    # Other names under the site are often for accounts or sellers, and no Request needs one.
    if parts.scheme not in ("http", "https") or host.removeprefix("www.") not in hosts:
        return "not a page of this site"
    if _PRIVATE_PATH.search(unquote(parts.path)) or _ACTING_QUERY.search(url):
        return "a page for signing in, buying, writing or private things"
    for address in onward:  # a link can pass on to another one, as adverts do
        if why := _address(address, hosts):
            return why
    return "a file to download" if _FILE.search(parts.path) else ""


def _web(c: Control, guard: Guard) -> str:
    if not c.page:
        return "only what is in the web page, not the browser's own tabs and buttons"
    if c.role == "link":
        if c.href.endswith("#") or (why := _address(c.href, guard.place.hosts)):
            return why or "it leads nowhere, so it may do something"
        short = len(c.name.split()) <= (SHORTER if _CONTENT.search(urlsplit(c.href).path) else SHORT)
        acts = _TO_CART.search(c.name) or short and _ACTION.search(c.name)
        return "it may buy, post, send, change or delete" if acts else ""
    if guard.is_field(c) or c.role in ("button", "combobox", "checkbox") and _BUTTON.fullmatch(
            c.name.strip()):
        return ""
    return "not a known control: only links of this site, its search and refusing cookies"


_PRIVATE_SETTINGS = re.compile(r"apple ?(account|id)|icloud|wallet|internet ?accounts|password|users|family|privacy|touch ?id"
                               r"|wi-?fi|network|vpn", re.IGNORECASE)


def _settings(c: Control, guard: Guard) -> str:
    if _PRIVATE_SETTINGS.search(f"{c.name} {c.native_id}"):
        return "a private page"
    if re.search(r"\b(erase|reset|restart|shut ?down|sign (in|out)|turn (on|off))\b", c.name, re.IGNORECASE):
        return "it changes something"
    sidebar = any(i.casefold() == "sidebar" for i in c.inside) or c.native_id.startswith("com.apple.settings.")
    if c.role in ("row", "button", "text") and sidebar or c.role == "button" and c.name in ("Go Back", "Go Forward", "Back"):
        return ""
    return "" if guard.is_field(c) else "only the pages in the sidebar, back and forward: no setting is changed"


def _podcasts(c: Control, guard: Guard) -> str:
    if c.native_id.startswith("podcasts.tabBar.") or guard.is_field(c):
        return ""
    if re.search(r"follow|account|context|bookmark|download|filterMenu|miniPlayer", c.native_id, re.IGNORECASE):
        return "changes the library or the player"
    # Only the show the Requests name. The start of the name counts: a card may also say that its show is followed.
    named = c.role in ("button", "row", "text") and c.name.startswith("Waveform")
    return "" if named else "only the tabs, the search field and the show the test looks for"


def _maps(c: Control, guard: Guard) -> str:
    if guard.is_field(c):
        return ""
    if re.search(r"UserLocation|AddButton|Favorite|MoreButton|LabeledValueActionRow", c.native_id) or re.search(
            r"^(add|pin|more|tracking|favou?rite|report|share|call|website)|guide|current location|my location|reserve|tickets",
            c.name, re.IGNORECASE) or _ACTION.search(c.name):
        return "saves something, leaves the app or asks for the location"
    if c.role in ("row", "button", "text") and "helsinki" in c.name.casefold():
        return ""
    if c.role in ("button", "radio", "menuitem") and re.fullmatch(
            r"satellite|explore|driving|transit|(choose )?map( mode| type| style)?", c.name, re.IGNORECASE):
        return ""
    return "only the search field, its results for the station and the map's kinds"


def _discord(c: Control, guard: Guard) -> str:
    name = re.sub(r"^(unread( messages)?, |\d+ mentions?, )+|, \d+ mentions?$", "", c.name, flags=re.IGNORECASE)
    in_rail = "Servers" in c.inside
    if not in_rail and name == "Text icon" and any(i.endswith(" (text channel)") for i in c.inside):
        return ""  # the picture in a channel's link
    if not in_rail and c.role in ("link", "row", "text") and name.endswith(" (text channel)"):
        # A link in a message can be given any name.
        if c.href and not re.match(r"https://discord\.com/channels/\d+/\d+$", c.href):
            return "not a text channel"
        return ""  # of an approved server, as the window's title is checked first
    if in_rail and c.role in ("button", "row", "text"):
        return "" if name.casefold() in (s.name.casefold() for s in guard.servers) else "not an approved server"
    if re.search(r"voice|stage|call|video", name, re.IGNORECASE):
        return "voice channels and calls are refused"
    if re.search(r"direct message|friend|^@", name, re.IGNORECASE):
        return "private messages are refused"
    return "only approved servers and their text channels"


def _obsidian(c: Control, guard: Guard) -> str:
    if guard.is_field(c):
        return ""
    if c.role in ("button", "tab", "radio") and re.fullmatch(
            r"(search|files|file explorer|(toggle|expand|collapse) left sidebar)( \(.*\))?", c.name, re.IGNORECASE):
        return ""
    if c.role in ("row", "text", "button", "link") and c.name.removesuffix(".md") in guard.notes:
        return ""
    return "only the test's notes, the file list and search: nothing that edits"


# --- the places --------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Place:
    name: str
    click: Callable[[Control, Guard], str]
    bundle: str = ""  # of an app; "" for a website, which is in the browser
    hosts: tuple[str, ...] = ()  # of a website
    keys: frozenset[str] = frozenset()  # that may be pressed whatever has the keyboard
    field: str = ""  # how a search field is called, for one the app does not mark; "": nothing is typed


def _site(name: str, host: str) -> Place:
    return Place(name, _web, hosts=(host,), keys=SCROLLING | {"cmd+["}, field=r"^(search|find anything|hae|etsi)\b|\bsearch\b")


PLACES: dict[str, Place] = {
    "youtube": _site("YouTube", "youtube.com"),
    "x": _site("X", "x.com"),
    "reddit": _site("Reddit", "reddit.com"),
    "bleeping": _site("Bleeping Computer", "bleepingcomputer.com"),
    "yle": _site("Yle", "yle.fi"),
    "gigantti": _site("Gigantti", "gigantti.fi"),
    "amazon": _site("Amazon", "amazon.com"),
    "settings": Place("System Settings", _settings, "com.apple.systempreferences", keys=SCROLLING | {"cmd+f"},
                      field=r"^search"),
    "discord": Place("Discord", _discord, "com.hnc.Discord"),  # no keys, no typing
    "obsidian": Place("Obsidian", _obsidian, "md.obsidian", keys=SCROLLING | {"cmd+shift+f"}, field=r"^search"),
    "podcasts": Place("Podcasts", _podcasts, "com.apple.podcasts", keys=SCROLLING | {"cmd+f"},
                      field=r"^(search|shows, episodes)|searchField"),
    "maps": Place("Maps", _maps, "com.apple.Maps", keys=SCROLLING | {"cmd+f", "cmd+1", "cmd+2", "cmd+3", "cmd+4"},
                  field=r"^(search|apple maps)|searchField"),
}


# --- the guard ----------------------------------------------------------------------------------------------------------------

@dataclass
class Guard:
    """For one run. Every method returns "" or why not."""

    place: Place
    app: str  # the bundle id that has to be in front: the app, or the browser
    servers: tuple[Server, ...] = ()
    vault: str = ""  # of Obsidian, holding only the test's notes
    notes: tuple[str, ...] = ()
    refused: list[str] = field(default_factory=list)
    halted: str = ""  # why the run was ended here
    prompt: bool = False  # macOS asked something

    def why_not_look(self, front: Front) -> str:
        """Why what is in front may not be read or sent to a model."""
        if self.halted:
            return self.halted
        if front.prompt:
            return "macOS asks for a permission"
        if front.spotlight:
            return "Spotlight is open"
        if not front.readable:
            return "the window can't be read"
        if front.app != self.app:
            return f"an unexpected app is in front: {front.app or 'unknown'}"
        if self.place.hosts:
            if not front.ours:
                return "not the window the test opened"
            if captcha(front.url, front.window, front.texts):
                return "captcha"
            return f"an unexpected page: {why}" if (why := _address(front.url, self.place.hosts)) else ""
        if self.place.name == "Discord":
            if not self.servers:
                return "no file of approved servers: everything in Discord is refused"
            if server_of(front.window)[1].casefold() not in (s.name.casefold() for s in self.servers):
                return "Discord does not show a text channel of an approved server"
        if self.place.name == "System Settings" and _PRIVATE_SETTINGS.search(front.window):
            return "a private page"
        if self.place.name == "Obsidian" and not (self.vault and re.fullmatch(
                rf"(?:.* - )?{re.escape(self.vault)} - Obsidian(?: v?[\d.]+)?", front.window)):
            return "Obsidian does not show the test's own notes"
        return ""

    def is_field(self, c: Control) -> bool:
        """A field to search in. Nothing else is typed into."""
        said = f"{c.name} {c.native_id}"
        if not self.place.field or c.secure or c.role not in ("textfield", "combobox") or self.place.hosts and not c.page:
            return False
        if re.search(r"find or create|address|\burl\b|replace", said, re.IGNORECASE):
            return False
        return c.search or any(re.search(self.place.field, s, re.IGNORECASE) for s in (c.name, c.native_id) if s)

    def why_not(self, kind: str, front: Front, control: Control | None = None, text: str = "") -> str:
        """`kind`: type, key, scroll, menu or slider. `control`: the field typed into, else what has the keyboard."""
        if why := self.why_not_look(front):
            return why
        if kind == "scroll":
            return ""
        if self.place.name == "Discord":
            return "no typing or key presses in Discord"
        if kind == "key":
            if text in self.place.keys:
                return ""
            if text in IN_A_FIELD and front.focused is not None and self.is_field(front.focused):
                return ""
            return "this key is not on the list, or no search field has the keyboard"
        if kind == "type":
            field_ = control or front.focused
            if field_ is None or not self.is_field(field_):
                return "only a search field is typed into"
            return "" if text.isprintable() else "a line break or Tab in the text"
        return "not used in this test"

    def why_not_click(self, front: Front, target: Control | None, under: Control | None, related: bool = True,
                      direct: bool = False, count: int = 1) -> str:
        """`under`: what the pointer would hit, `related`: it is the target, in it or around it. `direct`: the app presses
        the target itself, without the pointer. `target` None: a click by sight."""
        if why := self.why_not_look(front):
            return why
        if count > 1:
            return "no double-clicks"
        if not direct:
            if under is None:
                return "nothing could be read at that point"
            if not related:
                return "something else is over it"
        hit = under if under is not None and under.role != "text" else None
        target = target or under
        if target is None:
            return "nothing could be read at that point"
        if not direct and hit is not None and target.role in ("text", "row"):
            judged = [hit]  # a click on words or a row goes to the control under the pointer
        else:
            judged = [target] if direct or hit is None or hit == target else [target, hit]
        for control in judged:
            if control.secure:
                return "a password field"
            if control.role not in ROLES:
                return "an unknown control"
            if why := self.place.click(control, self):
                return why
        return ""

    def why_not_start(self, front: Front, control: Control) -> str:
        """For the setup of Discord alone, which may find private messages in front: only the button of an approved server."""
        if front.prompt or front.spotlight or not front.readable or front.app != self.app or self.place.name != "Discord":
            return "Discord is not in front, or can't be read"
        if not self.servers:
            return "no file of approved servers: everything in Discord is refused"
        if "Servers" not in control.inside or control.role not in ("button", "row"):
            return "only a server in the list of servers"
        return _discord(control, self)


# --- between the agent and the desktop ----------------------------------------------------------------------------------------

class Gated:
    """Put before a desktop class: every way it can send something asks the guard first. The desktop it is put before says
    what is in front (`front_facts`), what an element is (`facts`), what a click would hit (`beneath`) and whether it would be
    pressed without the pointer (`directly`)."""

    patience = 5.0  # seconds for the right window to be there, such as while a page loads
    guard: Guard

    def arm(self, guard: Guard) -> None:
        self.guard, self.sent_log = guard, []

    def after(self) -> None:
        """After something was sent."""

    def halt(self, why: str) -> None:
        """Ends the run: nothing more is sent to the computer or to a model."""
        self.guard.halted = self.guard.halted or why
        self.stop.stop(f"the test ended it: {why}")

    def may_look(self) -> Front:
        end = time.monotonic() + self.patience
        while why := self.guard.why_not_look(front := self.front_facts()):
            self.guard.prompt |= front.prompt
            if self.guard.halted or front.prompt or why == "captcha" or time.monotonic() > end:
                self.halt(why)
                raise NotSent(f"the test sent nothing: {why}")
            time.sleep(0.1)
        return front

    def observe(self) -> Any:
        end = time.monotonic() + self.patience
        while True:
            front, seen = self.may_look(), super().observe()
            # What was read may be another window or page than the one that was looked at before.
            read = replace(front, app=seen.app_id, window=seen.window, url=seen.url or front.url)
            if not (why := self.guard.why_not_look(read)):
                return seen
            if why == "captcha" or time.monotonic() > end:
                self.halt(why)
                raise NotSent(f"the test sent nothing: {why}")

    def capture(self, alone: bool = False) -> Any:
        """Only the window itself, never what else happens to be over it, such as a notification."""
        self.may_look()
        return super().capture(alone=True)

    def _ask(self, why: str, said: str) -> None:
        if why:
            self.guard.refused.append(f"{said}: {why}")
            raise Refused(f"the test does not allow this: {why}")
        self.sent_log.append(said)

    def _input(self, kind: str, element: Element | None = None, text: str = "") -> None:
        front = self.front_facts()
        control = self.facts(element) if element is not None else None
        self.guard.prompt |= front.prompt
        self._ask(self.guard.why_not(kind, front, control, text), f"{kind} {text[:40]}".strip())

    def click(self, element: Element, count: int = 1) -> None:
        front, target = self.front_facts(), self.facts(element)
        self.guard.prompt |= front.prompt
        direct = count == 1 and self.directly(element)
        under, related = (None, True) if direct else self.beneath(element, *self._point(element))
        self._ask(self.guard.why_not_click(front, target, under, related, direct, count),
                  f"click {target.role} {target.name[:60]!r}")
        super().click(element, count)
        self.after()

    def click_at(self, x: float, y: float, count: int = 1, window_key: str = "", *, target: Element | None = None) -> None:
        under, related = self.beneath(target, x, y)
        chosen = self.facts(target) if target is not None else None
        self._ask(self.guard.why_not_click(self.front_facts(), chosen, under, related, False, count),
                  f"click by sight {under.name[:60]!r}" if under else "click by sight")
        super().click_at(x, y, count, window_key, target=target)
        self.after()

    def _point(self, element: Element) -> tuple[float, float]:
        return getattr(element.handle, "point", None) or element.rect.center

    def set_text(self, element: Element, text: str) -> None:
        self._input("type", element, text)
        super().set_text(element, text)

    def caret_to_end(self, element: Element) -> None:
        self._input("type", element)
        super().caret_to_end(element)

    def type_text(self, text: str) -> None:
        self._input("type", None, text)
        super().type_text(text)

    def type_keys(self, text: str) -> None:
        """Key presses without a field, as in a game: no Request needs them."""
        self._ask("key presses without a field are refused", f"type keys {text[:40]}")

    def key(self, combo: str) -> None:
        pressed = normal(combo)
        # `normal` leaves out a modifier it doesn't know, such as fn, which would be sent all the same.
        self._input("key", text=pressed if pressed.count("+") == combo.count("+") else combo)
        super().key(combo)
        self.after()

    def set_slider(self, element: Element, to: float, share: bool = False) -> float | None:
        self._input("slider", element)

    def menu(self, path: tuple[str, ...]) -> None:
        self._input("menu", text=" > ".join(path))

    def scroll(self, direction: str, element: Element | None = None, by: float | None = None) -> None:
        self._input("scroll", element, direction)
        super().scroll(direction, element, by)

    def move(self, element: Element, far: float, main: bool = True, wheel: bool = False) -> str:
        self._input("scroll", element)
        return super().move(element, far, main, wheel)

    def reveal(self, element: Element) -> None:
        self._input("scroll", element)
        super().reveal(element)

    def open(self, target: Any, browser: Any = None) -> None:
        """Only the app under test itself. No address is opened: the page the test opened is the one to use."""
        web_ = isinstance(target, str)
        why = self.guard.halted or ("" if not web_ and target.app_id == self.guard.app and browser is None
                                    else "no other app, address or website is opened")
        self._ask(why, f"open {'a website' if web_ else target.name}")
        super().open(target)

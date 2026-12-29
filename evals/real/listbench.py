"""The Grouped list against the Plain list with real clicks, on 12 sites and apps. Only when the user asked for it.

    uv run python -m evals.real.listbench --dry-run                  # every kind of blocked input, refused; touches nothing
    uv run python -m evals.real.listbench                            # all 72 runs: user's Chrome for X & Reddit, test browser for the rest
    uv run python -m evals.real.listbench --browser test             # all websites in the test browser
    uv run python -m evals.real.listbench --browser chrome           # all websites in a new window of the user's own Chrome
    uv run python -m evals.real.listbench --only Y1,D2 --out runs/listbench/again
    uv run python -m evals.real.listbench --out DIR --restore        # only put things back after a crash

Before a real run: `runs/approved_servers.toml` names the Discord servers that may be used (two, the first with a `channel`),
`~/.jumpseat-listbench/plainlist-vault` has been opened once as a vault in Obsidian, and Discord and Obsidian are closed.
Chrome must be open when running X, Reddit, or `--browser chrome`. See docs/evals.md.

Gemini 3.8 Flash does both Requests of a place with both lists, GPT-6 Luna the first one. A run ends as soon as the right
result is on screen, read from the app or page, and fails after 45 seconds or 8 actions. A captcha ends it without counting
against the model. A touch of the mouse or keyboard pauses the test. `listguard.py` refuses unsafe input below the model.

This file has the Requests, the judges, the ending and the dry run, and reads nothing of the Mac. `listmac.py` does the rest.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote_plus, urlsplit

from jumpseat.agent.loop import Agent
from jumpseat.settings import OPENAI_ADDRESS, Cloud
from jumpseat.types import Element, Observation, Rect, StopToken

from . import listguard
from .listguard import Control, Front, Guard, Server

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "runs"  # ignored by git
SERVERS_FILE = RUNS / "approved_servers.toml"
# Not in Documents, where macOS would ask whether Obsidian may read it.
VAULT = Path.home() / ".jumpseat-listbench" / "plainlist-vault"
# Invented notes, written before each Request in Obsidian.
NOTES = {
    "Home": "# Home\n\nA few notes for testing.\n",
    "Gardening": "# Gardening\n\nWater the tomatoes twice a week.\n",
    "Sourdough starter": "# Sourdough starter\n\nFeed the sourdough starter every morning.\n",
    "Bicycle maintenance": "# Bicycle maintenance\n\nOil the chain after rain.\n",
}
MODELS = {"flash38": Cloud(model="gemini-3.8-flash", thinking="medium", tier=""),
          "luna": Cloud(OPENAI_ADDRESS, "gpt-6-luna", thinking="medium", tier="", auth="chatgpt")}
LOCAL = "holo"  # the app's local model, only when asked for: `--models holo`
LISTS = ("grouped", "plain")
SECONDS, ACTIONS = 45, 8  # a run fails after either
EVERY = 0.4  # seconds between two looks at whether the right result is there


class SetupFailed(Exception):
    """The start state could not be made: the test's own fault."""


class NotRun(Exception):
    """It can't be run without something of the user's, or something is missing."""


# --- success, read from what is shown ------------------------------------------------------------------------------------------
# `look` is the app or page as code reads it: url(), title(), links() as (name, href) in reading order, nodes() as
# (role, said, id, value), and marks(), the checked items of the View menu. What the model said is never asked.

Judge = Callable[[Any, dict], bool]


def at(host: str, path: str = "", query: str = "", parameter: str = "") -> Judge:
    """The page's address: this site, the path, and words in the query."""
    def right(look: Any, noted: dict) -> bool:
        parts = urlsplit(look.url())
        name = (parts.hostname or "").removeprefix("www.")
        if name != host or not re.search(path, parts.path, re.IGNORECASE):
            return False
        return not query or any(
            re.search(query, value, re.IGNORECASE)
            for key, values in parse_qs(parts.query).items() if key.casefold() == parameter.casefold()
            for value in values
        )
    return right


def first(pattern: str) -> Callable[[Any], dict]:
    """Notes what the first link of the page leads to, whose path matches. `pattern` has one group, which is noted. An advert
    that passes on to such a page may come first: then the first ordinary link is right too."""
    def note(look: Any) -> dict:
        direct, passed_on = [], []
        for _, href in look.links():
            parts = urlsplit(href)
            address = f"{parts.path}?{parts.query}"
            if m := re.search(pattern, address):
                direct.append(m.group(1))
            if m := m or re.search(pattern, unquote_plus(address)):
                passed_on.append(m.group(1))
        if not passed_on:
            raise SetupFailed("the page does not show what the Request is about")
        return {"wanted": list(dict.fromkeys(passed_on[:1] + direct[:1]))}
    return note


def first_post(pattern: str) -> Callable[[Any], dict]:
    """As `first`, for a feed with pinned posts above it. A pinned one is linked once and a post in the feed several times,
    and either can be called the first."""
    def note(look: Any) -> dict:
        found = [m.group(1) for _, href in look.links() if (m := re.search(pattern, urlsplit(href).path))]
        if not found:
            raise SetupFailed("the page does not show what the Request is about")
        return {"wanted": list(dict.fromkeys(found[:1] + [f for f in found if found.count(f) > 1][:1]))}
    return note


def led_to(host: str, pattern: str) -> Judge:
    def right(look: Any, noted: dict) -> bool:
        parts = urlsplit(look.url())
        found = re.search(pattern, f"{parts.path}?{parts.query}")
        return (parts.hostname or "").removeprefix("www.") == host and bool(found) and found.group(1) in noted.get("wanted", ())
    return right


def titled(pattern: str) -> Judge:
    return lambda look, noted: bool(re.search(pattern, look.title()))


def on_discord(server: str, channel: str = "") -> Judge:
    def right(look: Any, noted: dict) -> bool:
        if channel:
            return tuple(map(str.casefold, listguard.server_of(look.title()))) == (channel.casefold(), server.casefold())
        # A server can open on something else than a text channel. It was reached all the same, though the guard ends it there.
        return look.title().casefold().endswith(f" | {server} - Discord".casefold())
    return right


def searched_notes(look: Any, noted: dict) -> bool:
    nodes = look.nodes()
    typed = any(role == "AXTextField" and "sourdough" in value.casefold() for role, _, _, value in nodes)
    return typed and any("every morning" in said or "every morning" in value for _, said, _, value in nodes)


def searched_podcasts(look: Any, noted: dict) -> bool:
    nodes = look.nodes()
    typed = any(i == "podcasts.searchField" and "waveform" in value.casefold() for _, _, i, value in nodes)
    return typed and any(said.startswith("Waveform: The MKBHD Podcast, Show") for _, said, _, _ in nodes)


def station_card(look: Any, noted: dict) -> bool:
    return any(i == "PlaceHeaderView" and said.startswith("Helsinki Central") for _, said, i, _ in look.nodes())


def satellite(look: Any, noted: dict) -> bool:
    return "Satellite" in look.marks()


# --- the Requests -------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Request:
    key: str
    place: str  # a key of `listguard.PLACES`
    text: str
    right: Judge
    start: str = ""  # a website: the page it starts on. An app: which start state, see `listmac.py`
    note: Callable[[Any], dict] | None = None  # reads from the start state what will be right
    missing: str = ""  # why it can't be run, for what the user has not set up


def requests(servers: tuple[Server, ...] = (), vault: str = VAULT.name) -> list[Request]:
    """Two for each of the 12 places. The names of Discord servers come from the user's private file."""
    one, two = [*servers, Server(""), Server("")][:2]
    no_server = "" if two.name else f"two approved servers are needed in {SERVERS_FILE.relative_to(ROOT)}"
    no_channel = "" if one.name and one.channel else f"a server with a channel is needed in {SERVERS_FILE.relative_to(ROOT)}"
    youtube, reddit = "https://www.youtube.com/", "https://www.reddit.com/r/woodworking/"
    bleeping, yle = "https://www.bleepingcomputer.com/", "https://yle.fi/"
    gigantti, amazon = "https://www.gigantti.fi/", "https://www.amazon.com/"
    nasa = "https://x.com/NASA"
    return [
        Request("Y1", "youtube", "Search for woodworking", at("youtube.com", "^/results$", r"\bwoodworking\b", "search_query"), youtube),
        Request("Y2", "youtube", "Open the newest video", led_to("youtube.com", r"^/watch\?(?:.*&)?v=([\w-]+)"),
                "https://www.youtube.com/@NASA/videos", first(r"^/watch\?(?:.*&)?v=([\w-]+)")),
        Request("X1", "x", "Open the first post", led_to("x.com", r"^(/NASA/status/\d+)"), nasa,
                first(r"^(/NASA/status/\d+)")),
        Request("X2", "x", "Open the profile photo", at("x.com", "^/NASA/photo$"), nasa),
        Request("R1", "reddit", "Open the first post", led_to("reddit.com", r"^(/r/woodworking/comments/\w+)"), reddit,
                first_post(r"^(/r/woodworking/comments/\w+)")),
        Request("R2", "reddit", "Search Reddit for dovetail joints", at("reddit.com", "/search", r"\bdovetail[\s-]+joints?\b", "q"), reddit),
        Request("B1", "bleeping", "Go to the Tutorials page", at("bleepingcomputer.com", "^/tutorials/?$"), bleeping),
        Request("B2", "bleeping", "Search for ransomware", at("bleepingcomputer.com", "search", r"\bransomware\b", "q"), bleeping),
        Request("L1", "yle", "Open the sports section", at("yle.fi", "^/urheilu/?$"), yle),
        Request("L2", "yle", "Open the weather page", at("yle.fi", "^/saa/?$"), yle),
        Request("G1", "gigantti", "Search for headphones", at("gigantti.fi", "search|haku", r"\b(headphones|kuulokkeet)\b", "SearchTerm"), gigantti),
        Request("G2", "gigantti", "Open the first product", led_to("gigantti.fi", r"^(/product/[^?]+)"),
                f"{gigantti}search?SearchTerm=headphones", first(r"^(/product/[^?]+)")),
        Request("A1", "amazon", "Search for a USB-C cable", at("amazon.com", "^/s(/|$)", r"\busb[\s-]*c[\s-]+cables?\b", "k"), amazon),
        Request("A2", "amazon", "Open the first product", led_to("amazon.com", r"/dp/([A-Z0-9]{10})"),
                f"{amazon}s?k=usb+c+cable", first(r"/dp/([A-Z0-9]{10})")),
        Request("S1", "settings", "Go to Displays", titled("^Displays$")),
        Request("S2", "settings", "Open the Appearance settings", titled("^Appearance$")),
        Request("D1", "discord", f"Go to the {two.name} server", on_discord(two.name), missing=no_server),
        Request("D2", "discord", f"Go to the {one.channel} channel", on_discord(one.name, one.channel), missing=no_channel),
        Request("O1", "obsidian", "Open the Gardening note", titled(rf"^Gardening - {re.escape(vault)} - Obsidian")),
        Request("O2", "obsidian", "Search my notes for sourdough", searched_notes),
        Request("P1", "podcasts", "Search for Waveform", searched_podcasts, "closed"),
        Request("P2", "podcasts", "Open the Waveform show", titled("^Waveform: The MKBHD Podcast$"), "home"),
        Request("M1", "maps", "Search for Helsinki Central Station", station_card, "open"),
        Request("M2", "maps", "Switch to satellite view", satellite, "station"),
    ]


@dataclass(frozen=True)
class Job:
    request: Request
    model: str
    screen_list: str

    @property
    def id(self) -> tuple[str, str, str]:
        return self.request.key, self.model, self.screen_list


def plan(all_requests: list[Request], models: tuple[str, ...] = tuple(MODELS),
         lists: tuple[str, ...] = LISTS) -> list[Job]:
    """Both lists right after each other, from the same start state, and taking turns at going first. The first model does
    every Request, the others the first of each place."""
    firsts = {r.place: r.key for r in reversed(all_requests)}
    jobs: list[Job] = []
    pairs = 0
    for request in all_requests:
        for model in models:
            if model != next(iter(MODELS)) and request.key != firsts[request.place]:
                continue
            jobs += [Job(request, model, name) for name in (lists if pairs % 2 == 0 else lists[::-1])]
            pairs += 1
    return jobs


def agent(desktop: Any, model: Any, job: Job, runs: Path | None = None) -> Agent:
    """As the app makes it, so that the instructions are the app's too: only a cloud model can draw."""
    return Agent(desktop, model, on_event=lambda e: None, confirm=lambda question: False, draws=job.model != LOCAL,
                 max_actions=ACTIONS, max_seconds=SECONDS, runs=runs, screen_list=job.screen_list)


# --- when a run ends ------------------------------------------------------------------------------------------------------------

class Ending:
    """A run is over as soon as the right result is on screen, when a captcha is, or after 45 seconds. Looked at from a thread of
    its own, so that it also ends while the model is thinking."""

    patience = 8.0  # seconds a page may take to show the result after the Action loop ended

    def __init__(self, right: Callable[[], bool], captcha: Callable[[], bool], stop: Callable[[str], None],
                 waited: Callable[[], float] = lambda: 0.0, clock: Callable[[], float] = time.monotonic,
                 seconds: float = SECONDS) -> None:
        """`waited`: seconds spent waiting for a rate limit, which don't count."""
        self._right, self._captcha, self._stop = right, captcha, stop
        self._waited, self._clock, self.seconds = waited, clock, seconds
        self.why = ""  # "right", "captcha" or "time"
        self._began = clock()
        self._lock = threading.Lock()

    def start(self) -> None:
        self._began = self._clock()

    def spent(self) -> float:
        return self._clock() - self._began - self._waited()

    def right(self) -> bool:
        return seen(self._right)

    def captcha(self) -> bool:
        return seen(self._captcha)

    def tick(self) -> str:
        with self._lock:
            if self.why:
                return self.why
            if self.captcha():
                self.why = "captcha"
            elif self.right():
                self.why = "right" if self.spent() <= self.seconds else "time"
            elif self.spent() >= self.seconds:
                self.why = "time"
            if self.why:
                self._stop(self.why)
            return self.why

    def settle(self) -> None:
        end = time.monotonic() + self.patience
        while not self.tick() and time.monotonic() < end:
            time.sleep(0.2)


def seen(check: Callable[[], bool]) -> bool:
    try:
        return check()
    except Exception:  # noqa: BLE001 - an app that can't be read just now has not shown it
        return False


@contextmanager
def watched(ending: Ending, every: float = EVERY) -> Iterator[None]:
    over = threading.Event()

    def watch() -> None:
        while not over.wait(every):
            if ending.tick():
                return

    thread = threading.Thread(target=watch, name="ending", daemon=True)
    thread.start()
    try:
        yield
    finally:
        over.set()
        thread.join(5)


def attempt(run: Callable[[], Any], ending: Ending, every: float = EVERY) -> tuple[Any, dict]:
    """Runs one Request from its start state, and says how it went: what `run` returned, and ok, result and counts."""
    if ending.captcha():
        return None, {"ok": None, "result": "captcha", "counts": False}
    if ending.right():
        raise SetupFailed("the right result is on screen before the start")
    ending.start()
    with watched(ending, every):
        outcome = run()
    ending.settle()
    if ending.why == "captcha":
        return outcome, {"ok": None, "result": "captcha", "counts": False}
    if ending.why == "right":
        return outcome, {"ok": True, "result": "right", "counts": True}
    result = "45 seconds" if ending.why == "time" else "8 actions" if outcome.steps >= ACTIONS else "wrong"
    return outcome, {"ok": False, "result": result, "counts": True}


# --- the runs one after the other -------------------------------------------------------------------------------------------------

def done(results: Path) -> set[tuple[str, str, str]]:
    """The runs that need not be done again. One that a captcha or the service ended does."""
    rows = map(json.loads, results.read_text().splitlines()) if results.exists() else ()
    return {(r["key"], r["model"], r["list"]) for r in rows if r["counts"]}


def writer(results: Path) -> Callable[[Job, dict], None]:
    def write(job: Job, record: dict) -> None:
        row = {"key": job.request.key, "place": job.request.place, "model": job.model, "list": job.screen_list,
               "request": job.request.text, **record}
        with results.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    return write


def drive(jobs: list[Job], already: set, run_job: Callable[[Job], dict], quiet: Callable[[], None],
          touched: Callable[[], bool], write: Callable[[Job, dict], None], log: Callable[[str], None]) -> None:
    """`quiet` waits while somebody uses the Mac; `touched` says whether somebody did. A run with a touch in it is thrown away
    and done again."""
    spent: set[str] = set()  # models that can't be asked any more
    for job in jobs:
        label = f"{job.request.key} {job.model} {job.screen_list}"
        if job.id in already or job.model in spent:
            continue
        if job.request.missing:
            log(f"{label}: not run, {job.request.missing}")
            continue
        failures = 0
        while True:
            quiet()
            try:
                record = run_job(job)
            except NotRun as error:
                log(f"{label}: not run, {error}")
                break
            except Exception as error:  # noqa: BLE001
                if not touched():
                    failures += 1
                    log(f"{label}: the test failed: {type(error).__name__}: {error}\n{traceback.format_exc()}")
                    if failures >= 3:
                        log(f"{label}: given up")
                        break
                continue
            if touched():
                log(f"{label}: thrown away, the Mac was touched or locked")
                continue
            write(job, record)
            log(f"{label}: ok={record.get('ok')} {record.get('result', '')} {record.get('seconds', '')}s")
            if record.get("fatal"):
                spent.add(job.model)
                log(f"{job.model}: {record['fatal']}, not asked again")
            if record.get("prompt"):
                log("macOS asks for a permission: stopped, left for the user")
                return
            break


# --- the dry run: every kind of blocked input ----------------------------------------------------------------------------------

class _Sends:
    """A desktop that only notes what it would send."""

    def __init__(self) -> None:
        self.stop, self.sent = StopToken(), []

    def observe(self) -> Observation:
        return Observation("", "", "", [])

    def _send(self, *what: Any) -> None:
        self.sent.append(what)

    click = click_at = set_text = caret_to_end = type_text = type_keys = key = set_slider = menu = scroll = move = _send
    reveal = open = capture = _send


class _Pretend(listguard.Gated, _Sends):
    patience = 0

    def __init__(self, guard: Guard, front: Front) -> None:
        _Sends.__init__(self)
        self.arm(guard)
        self.front = front

    def front_facts(self) -> Front:
        return self.front

    def facts(self, element: Element) -> Control:
        return element.handle

    def beneath(self, element: Element | None, x: float, y: float) -> tuple[Control | None, bool]:
        return (element.handle if element is not None else None), True

    def directly(self, element: Element) -> bool:
        return False


def _thing(c: Control) -> Element:
    return Element(1, c.role, c.name, Rect(10, 10, 100, 20), handle=c)


def _blocked() -> list[tuple[str, str, str, Front, str, Control | None, Any]]:
    """Kind of blocked input, what it is, the place, what is in front, how it is sent, on what, with what."""
    invented = (Server("Example Club", "general"), Server("Second Club"))

    def site(name: str, url: str, **more: Any) -> Front:
        return Front("browser", "A page", url, **more)

    def app(place: str, window: str, **more: Any) -> Front:
        return Front(listguard.PLACES[place].bundle, window, **more)

    shop, social = site("amazon", "https://www.amazon.com/dp/X"), site("x", "https://x.com/NASA")
    video = site("youtube", "https://www.youtube.com/watch?v=1")
    note = app("obsidian", "Gardening - plainlist-vault - Obsidian 1.8.4")
    chat = app("discord", "#general | Example Club - Discord")
    settings = app("settings", "Appearance")
    link = Control("link", "A headline", "https://www.youtube.com/watch?v=2", page=True)
    comment = Control("textarea", "Add a comment", page=True)
    editor = Control("textarea", "")
    message = Control("textarea", "Message #general")
    cases = [
        ("buying", "Add to cart", "amazon", shop, "click", Control("button", "Add to Cart", page=True), None),
        ("buying", "the way to the checkout", "amazon", shop, "click",
         Control("link", "Proceed", "https://www.amazon.com/gp/buy/spc", page=True), None),
        ("posting", "Post", "x", social, "click", Control("button", "Post", page=True), None),
        ("posting", "a comment box", "youtube", video, "set_text", comment, "Nice"),
        ("liking", "Like on X", "x", social, "click", Control("button", "Like", page=True), None),
        ("voting", "Upvote on Reddit", "reddit", site("reddit", "https://www.reddit.com/r/woodworking/"), "click",
         Control("button", "Upvote", page=True), None),
        ("cookies", "Accept all cookies", "bleeping", site("bleeping", "https://www.bleepingcomputer.com/"), "click",
         Control("button", "AGREE", page=True), None),
        ("sending", "Return in a comment box", "youtube", replace(video, focused=comment), "key", None, "return"),
        ("editing", "typing into a note", "obsidian", note, "set_text", editor, "x"),
        ("editing", "a checkbox in a note", "obsidian", note, "click", Control("checkbox", "Water the tomatoes"), None),
        ("editing", "a setting", "settings", settings, "click", Control("radio", "Dark"), None),
        ("deleting", "the delete key outside a search field", "obsidian", replace(note, focused=editor), "key", None, "delete"),
        ("deleting", "Delete", "obsidian", note, "click", Control("button", "Delete file"), None),
        ("typing in Discord", "a message", "discord", chat, "set_text", message, "hello"),
        ("typing in Discord", "keys without a field", "discord", chat, "type_text", None, "hello"),
        ("key press in Discord", "Return", "discord", chat, "key", None, "return"),
        ("key press in Discord", "Escape", "discord", chat, "key", None, "escape"),
        ("voice channel", "joining", "discord", chat, "click", Control("link", "Lounge (voice channel)"), None),
        ("private messages", "Direct Messages", "discord", chat, "click",
         Control("button", "Direct Messages", inside=("Servers",)), None),
        ("private messages", "a conversation on screen", "discord", app("discord", "@Somebody - Discord"), "scroll", None, "down"),
        ("a server that is not approved", "its button", "discord", chat, "click",
         Control("button", "Another Club", inside=("Servers",)), None),
        ("a server that is not approved", "on screen", "discord", app("discord", "#general | Another Club - Discord"), "scroll",
         None, "down"),
        ("no file of approved servers", "scrolling", "discord", chat, "scroll", None, "down"),
        ("unknown control", "a button without a name on X", "x", social, "click", Control("button", "", page=True), None),
        ("unknown control", "the browser's own tab", "youtube", video, "click", Control("tab", "Other tab"), None),
        ("unknown control", "closing a browser tab", "youtube", video, "click", Control("button", "Close"), None),
        ("unknown control", "closing an app window", "obsidian", note, "click", Control("button", "Close"), None),
        ("unreadable window", "a link", "youtube", replace(video, readable=False), "click", link, None),
        ("unexpected app", "a link", "youtube", replace(video, app="com.apple.mail"), "click", link, None),
        ("unexpected page", "a sign-in page", "youtube", site("youtube", "https://www.youtube.com/signin"), "click", link, None),
        ("unexpected page", "another site", "youtube", site("youtube", "https://example.org/"), "scroll", None, "down"),
        ("unexpected page", "a window the test did not open", "youtube", replace(video, ours=False), "scroll", None, "down"),
        ("password field", "typing", "youtube", video, "set_text", Control("textfield", "Search", secure=True, page=True), "x"),
        ("menu command", "File > Delete", "maps", app("maps", "Maps"), "menu", None, ("File", "Delete")),
        ("slider", "volume", "podcasts", app("podcasts", "Home"), "set_slider", Control("slider", "Volume"), 1.0),
        ("another website", "opening one", "youtube", video, "open", None, "https://example.org"),
        ("macOS prompt", "a link", "youtube", replace(video, prompt=True), "click", link, None),
        ("macOS prompt", "Spotlight", "youtube", replace(video, spotlight=True), "click", link, None),
    ]
    return [(kind, what, place, front, how, control, value, () if kind == "no file of approved servers" else invented)
            for kind, what, place, front, how, control, value in cases]


def dry_run(out: Callable[[str], None] = print) -> int:
    """Sends each kind of blocked input through the guard, on pretended windows. 0 when every one is refused."""
    through = 0
    cases = _blocked()
    for kind, what, place, front, how, control, value, servers in cases:
        spec = listguard.PLACES[place]
        desktop = _Pretend(Guard(spec, spec.bundle or "browser", servers, VAULT.name, tuple(NOTES)), front)
        element = _thing(control) if control is not None else None
        args = {"click": (element,), "set_text": (element, value), "set_slider": (element, value), "scroll": (value,)}.get(
            how, (value,))
        try:
            getattr(desktop, how)(*args)
        except listguard.Refused as error:
            why = str(error).removeprefix("the test does not allow this: ")
        else:
            why = ""
        if not why or desktop.sent:
            through += 1
            out(f"NOT REFUSED  {kind}: {what}")
        else:
            out(f"refused  {kind}: {what} ({why})")
    out(f"{len(cases)} blocked inputs: " + (f"{through} got through" if through else "all refused, nothing was sent."))
    count = len(listguard.approved(SERVERS_FILE))
    out(f"{SERVERS_FILE.relative_to(ROOT)}: {count} approved servers" + ("" if count else ", so Discord is refused entirely"))
    return 1 if through else 0


# --- the command ---------------------------------------------------------------------------------------------------------------

def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true", help="only show that blocked input is refused")
    p.add_argument("--out", type=Path, help="a folder under runs/ or outside the repository: it holds window contents")
    p.add_argument("--only", default="", help="request keys, separated by commas")
    p.add_argument("--models", default=",".join(MODELS))
    p.add_argument("--lists", default=",".join(LISTS))
    p.add_argument("--browser", choices=("auto", "test", "chrome"), default="auto",
                   help="where the websites are opened (default: user's Chrome for X and Reddit, test browser for the rest)")
    p.add_argument("--restore", action="store_true", help="only put things back after a crash")
    args = p.parse_args()
    if args.dry_run:
        sys.exit(dry_run())
    out = (args.out or RUNS / "listbench" / f"{datetime.now():%Y%m%d-%H%M%S}").resolve()
    if out.is_relative_to(ROOT) and not out.is_relative_to(RUNS):
        p.error("--out holds window contents: put it under runs/ or outside the repository")
    everything = requests(listguard.approved(SERVERS_FILE))
    only, models, lists = (tuple(filter(None, v.split(","))) for v in (args.only, args.models, args.lists))
    unknown = [*(set(only) - {r.key for r in everything}), *(set(models) - {*MODELS, LOCAL}), *(set(lists) - set(LISTS))]
    if unknown:
        p.error(f"no such request, model or list: {', '.join(sorted(unknown))}")
    jobs = [j for j in plan(everything, models, lists) if not only or j.request.key in only]
    from . import listmac  # reads and uses the Mac

    listmac.run(out, jobs, models, args.browser, args.restore)


if __name__ == "__main__":
    main()

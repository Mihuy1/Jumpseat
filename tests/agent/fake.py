"""A pretend desktop and a pretend model. Nothing here touches the computer."""
from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import NamedTuple

from PIL import Image

from jumpseat.agent.loop import Agent
from jumpseat.types import (
    Address,
    AppRef,
    Area,
    Capture,
    DesktopError,
    Element,
    Line,
    Observation,
    Rect,
    StopToken,
    Written,
)


def el(id, role, name, **more):
    more.setdefault("editable", role in ("textfield", "textarea"))
    return Element(id, role, name, Rect(10, 30 * id, 100, 20), **more)


KINDS = {
    "main content": "main",
    "top bar": "banner",
    "sidebar": "complementary",
    "footer": "footer",
    "toolbar": "toolbar",
    "tool bar": "toolbar",
}


class Card(NamedTuple):
    """Short for a group in an area of a made-up screen; `plain` turns it into lines."""

    title: str
    details: tuple[str, ...]  # its texts, made up when the screen has none that says it
    open: int  # id of its main link or button
    parts: tuple[int, ...] = ()  # ids of what else is in it


def plain(obs):
    """The same screen as the desktop reads it: a line for every element, under the area it is in, and what a Card holds in
    a group with its title."""
    if obs.outline:
        return obs
    elements = list(obs.elements)
    by_id = {e.id: e for e in elements}
    assert len(by_id) == len(elements), "Duplicate element number"
    closers = {e.closes: e.id for e in elements if e.closes and e.closes in by_id}
    next_id = max(by_id, default=0) + 1
    if obs.tabs or obs.address is not Address.NONE:
        for tab in obs.elements:
            if tab.role == "tab" and not tab.page and tab.id not in closers:
                close = Element(next_id, "button", "Close", tab.rect, enabled=tab.enabled, context=tab.name,
                                handle=tab.handle, closes=tab.id, unshown=True)
                elements.append(close)
                closers[tab.id] = next_id
                next_id += 1
    placed, lines, areas = set(closers.values()), [], []

    def line(i):
        placed.add(i)
        return Line(i, page=by_id[i].page, lines=(Line(closers[i]),) if i in closers else ())

    for area in obs.areas:
        inside, flat = [], []
        for entry in area.entries:
            if isinstance(entry, Card):
                ids = [entry.open, *entry.parts]
                for detail in entry.details:
                    text = next((e for e in elements if e.role == "text" and e.name == detail
                                 and e.id not in placed and e.id not in ids), None)
                    if text is None:
                        text = el(next_id, "text", detail, page=by_id[entry.open].page)
                        elements.append(text)
                        by_id[next_id] = text
                        next_id += 1
                    ids.append(text.id)
                children = tuple(line(i) for i in ids)
                inside.append(Line(kind="group", name=entry.title, page=by_id[entry.open].page, lines=children))
                flat.extend(ids)
            elif entry not in placed:
                inside.append(line(entry))
                flat.append(entry)
        if inside:
            if area.name == "tabs":
                lines.extend(inside)
            else:
                lines.append(Line(kind=KINDS.get(area.name, area.name), page=all(l.page for l in inside),
                                  lines=tuple(inside)))
        areas.append(Area(area.name, tuple(flat)))
    lines += [line(e.id) for e in elements if e.id not in placed]
    page = tuple(l for l in lines if l.page)
    if page:
        lines = [l for l in lines if not l.page] + [Line(kind="page", lines=page)]
    return replace(obs, elements=elements, outline=tuple(lines), areas=tuple(areas))


def changed_screen(obs, **changes):
    """Rebuild the outline after changing the elements or areas of a screen."""
    return plain(replace(obs, outline=(), **changes))


def screen(*elements, app="Safari", app_id="com.apple.Safari", window="Start", **more):
    more.setdefault("window_key", f"{app}:1")
    return plain(Observation(app, app_id, window, list(elements), **more))


class FakeDesktop:
    """`then` maps what was sent to the screen that follows; a callable may do more."""

    def __init__(self, first, then=None, apps=()):
        self.stop = StopToken()
        self.now, self.then = first, then or {}
        # An app, or a pair of what it is called and the app.
        named = [a if isinstance(a, tuple) else (a.name, a) for a in apps]
        self.apps = {name.casefold(): app for name, app in named}
        self.sent, self.captures, self.capture_alone, self.under = [], 0, [], None
        self.open_apps = {}  # app id to how many instances run
        self.capture_image = None

    def _send(self, *what):
        self.stop.check()
        self.sent.append(what)
        following = self.then.get(what)
        if callable(following):
            following = following()
        self.now = following or self.now

    def observe(self):
        return self.now

    def window_key(self):
        return self.now.window_key

    def front_window(self):
        return self.now.window_key, self.now.window

    def look_at_window(self):
        return self.now.window_key, self.now.window_rect, self.now.window

    def look_at(self, element):
        return element.rect, element.name

    def written(self, element, words="", last=False):
        said = " ".join((element.full or element.name).casefold().split())
        return Written((element.rect,), True) if " ".join(words.casefold().split()) in said else None

    def column(self, element, seconds=0.25):
        return None

    def covered(self, element, x, y):
        return False

    def reveal(self, element):
        self._send("reveal", element.name)

    def position(self, element, main=True):
        return None

    def move(self, element, far, main=True, wheel=False):
        raise DesktopError("no page to scroll here")

    def capture(self, alone=False):
        self.captures += 1
        self.capture_alone.append(alone)
        image = self.capture_image or Image.new("RGB", (100, 100))
        return Capture(image, (0, 0), 1)

    def element_at(self, x, y):
        return self.under

    def same(self, element, other):
        return element.handle is not None and element.handle == other.handle

    def control_state(self, element):
        return None

    def click(self, element, count=1):
        self._send("click", element.name, *([count] if count != 1 else []))

    def click_at(self, x, y, count=1, window_key="", *, target=None):
        self._send("click_at", x, y, *([count] if count != 1 else []))

    def set_text(self, element, text):
        self._send("set_text", element.name, text)

    def caret_to_end(self, element):
        self.caret = element.name

    def type_text(self, text):
        self._send("type_text", text)

    def type_keys(self, text):
        self._send("type_keys", text)

    def set_slider(self, element, to, share=False):
        self._send("set_slider", element.name, to, *(["share"] if share else []))
        return self.arrives(to) if hasattr(self, "arrives") else to

    def key(self, combo):
        self._send("key", combo)

    def scroll(self, direction, element=None, by=None):
        self._send("scroll", direction, *([round(by)] if by else []))

    def resolve_app(self, name):
        if name.casefold() not in self.apps:
            raise DesktopError(f"no installed app called {name!r}")
        return self.apps[name.casefold()]

    def running(self, app):
        return self.open_apps.get(app.app_id, 0)

    def quit(self, app):
        self._send("quit", app.name)  # still running unless a screen in `then` says otherwise

    def open(self, target, browser=None):
        self.browser = browser
        self._send("open", target.name if isinstance(target, AppRef) else target)


class FakeModel:
    """Answers from a list; a callable answer runs first, for what happens meanwhile."""

    def __init__(self, *answers):
        self.answers, self.prompts, self.schemas = list(answers), [], []
        self.all_messages = []
        self.how = []  # what else each question came with

    def complete(self, messages, schema, stop=None, **how):
        self.messages = messages
        self.all_messages.append(messages)
        self.prompts.append("\n".join(
            m["content"] if isinstance(m["content"], str)
            else "\n".join(p["text"] for p in m["content"] if p.get("type") == "text")
            for m in messages[1:]
        ))
        self.schemas.append(schema)
        self.how.append(how)
        answer = self.answers.pop(0) if self.answers else finish()
        answer = dict(answer() if callable(answer) else answer)
        complete = answer.pop("request_complete", False)
        note = answer.pop("note", None)
        if answer == finish() and not getattr(self, "host", ""):
            answer = call("answer", asked_to_know=False, content="")
        payload = {"tool_call": answer, "request_complete": complete}
        if note is not None:
            payload = {"note": note, **payload}
        return json.dumps(payload)

    def point(self, capture, target, stop=None):
        return 50, 60


class Watched(FakeModel):
    """Keeps everything it is given."""

    def __init__(self, *answers):
        super().__init__(*answers)
        self.given, self.pictures = "", []

    def complete(self, messages, schema, stop=None, **how):
        self.given += json.dumps([messages, schema], ensure_ascii=False)
        return super().complete(messages, schema, stop, **how)

    def point(self, capture, target, stop=None):
        self.given += target
        self.pictures.append(capture)
        return super().point(capture, target, stop)


def call(tool, /, **arguments):
    return {"tool_name": tool, **arguments}


def click(id):
    return call("click", id=id)


def last(call):
    """The model says that this completes the request."""
    return call | {"request_complete": True}


def finish():
    return call("finish")


def go_to(name, url=""):
    return call("open", name=name, url=url)


def run(desktop, *answers, request="do it", allow=True, tmp=None, model=None, host="", **options):
    """Everything a test may want to look at. `host`: of a cloud model."""
    model = model or FakeModel(*answers)
    model.host = host or getattr(model, "host", "")
    asked, events = [], []

    def confirm(question):
        asked.append(question)
        return allow() if callable(allow) else allow

    agent = Agent(desktop, model, on_event=events.append, confirm=confirm, runs=tmp, **options)
    outcome = agent.run(request)
    return SimpleNamespace(outcome=outcome, asked=asked, events=events, model=model, agent=agent,
                           sent=desktop.sent)

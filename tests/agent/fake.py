"""A pretend mail app whose controls really change state, behind the `Desktop` interface.

Every observation hands out new ids and new Element objects, as real backends do. `later` delays
effects by a number of observations; `hooks` run before the nth observation to inject faults.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from PIL import Image

from openskydive.agent.loop import Agent
from openskydive.types import (
    AppRef,
    Capture,
    DesktopError,
    Element,
    ListInfo,
    Observation,
    Rect,
    StaleTarget,
    StopToken,
    Uncertain,
)


class FakeDesktop:
    def __init__(self) -> None:
        self.stop = StopToken()
        self.app, self.app_id = "Postbox", "test.postbox"
        self.apps = {"Postbox": "test.postbox", "Safari": "com.apple.Safari"}
        self.mails = {
            "Maja Lind, Trip photos": False,
            "Oskar Berg, Lunch on Thursday?": False,
            "Tom Reyes, Invoice 2291": False,
            "Gym Central, New opening hours": False,
        }
        self.selected = "Maja Lind, Trip photos"
        self.also_selected: set[str] = set()
        self.out_of_view: set[str] = set()  # mails that are there but scrolled away
        self.counts = True  # whether the app says how many rows are selected
        self.toggles = {"Dark mode": False, "Wi-Fi": True}
        self.fields: dict[str, str] = {}  # the compose form, when open
        self.search = ""
        self.focus = ""
        self.password = False
        self.sent: list[dict[str, str]] = []
        self.archived: list[str] = []
        self.deleted: list[str] = []
        self.log: list[str] = []  # every input that arrived
        self.menus: dict[tuple[str, ...], Callable[[], None]] = {
            ("File", "New Window"): lambda: self.log.append("new window opened"),
            ("Message", "Send"): self._send,
            ("Message", "Archive"): self._archive,
        }
        self.extra: list[Element] = []
        self.buttons: dict[str, Callable[[], None]] = {}  # what clicking an extra control does
        self.dialog = ""
        self.modal = True  # a dialog hides everything else
        self.dialog_buttons: dict[str, Callable[[], None]] = {}
        self.keys = {"shift+cmd+d": self._send, "cmd+backspace": self._delete}
        self.on_return: Callable[[], None] = lambda: None
        self.keys["return"] = lambda: self.on_return()
        self.later = 0
        self.uncertain: set[str] = set()  # control names whose click raises Uncertain
        self.broken: set[str] = set()  # control names whose click raises DesktopError
        self.hooks: dict[int, Callable[[], None]] = {}
        self.observations = 0
        self.hidden: dict[tuple[int, int], Element | None] = {}  # what sight finds
        self._pending: list[tuple[int, Callable[[], None]]] = []
        self._ids = 0
        self.window = "Inbox"

    # -- the pretend app --------------------------------------------------------------------

    def _archive(self) -> None:
        self._take_away(self.archived)

    def _delete(self) -> None:
        self._take_away(self.deleted)

    def _take_away(self, to: list[str]) -> None:
        """All that are selected, also those nobody sees."""
        for name in [m for m in self.mails if m in {self.selected, *self.also_selected}]:
            to.append(name)
            del self.mails[name]
        self.selected, self.also_selected = "", set()

    def _send(self) -> None:
        if self.fields:
            self.sent.append(dict(self.fields))
            self.fields = {}

    def _compose(self) -> None:
        self.fields = {"To": "", "Subject": "", "Message body": ""}
        self.focus = "To"

    def _press(self, name: str) -> None:
        self.log.append(f"click {name}")
        if self.dialog and name in self.dialog_buttons:
            effect = self.dialog_buttons[name]
            self.dialog = ""
            effect()
        elif name in self.mails:
            self.selected, self.also_selected = name, set()
        elif name.startswith("Star "):
            row = next(m for m in self.mails if m.startswith(name[5:]))
            self.mails[row] = not self.mails[row]
        elif name in self.toggles:
            self.toggles[name] = not self.toggles[name]
        elif name in self.fields or name == "Search mail":
            self.focus = name
        elif name in self.buttons:
            self.buttons[name]()
        else:
            {
                "New message": self._compose,
                "Archive": self._archive,
                "Delete": self._delete,
                "Send": self._send,
                "Discard": self.fields.clear,
            }.get(name, lambda: None)()

    def _apply(self, effect: Callable[[], None]) -> None:
        if self.later:
            self._pending.append((self.observations + self.later, effect))
        else:
            effect()

    # -- Desktop ----------------------------------------------------------------------------

    def observe(self) -> Observation:
        self.observations += 1
        if hook := self.hooks.pop(self.observations, None):
            hook()
        due = [p for p in self._pending if p[0] <= self.observations]
        for p in due:
            self._pending.remove(p)
            p[1]()
        found: list[Element] = []
        lists: dict[str, ListInfo] = {}
        self._ids += 7  # ids never mean the same thing twice

        def add(role: str, name: str, **more) -> None:
            found.append(
                Element(
                    self._ids + len(found), role, name, Rect(0, 30 * len(found), 200, 28), **more
                )
            )

        if self.app != "Postbox":
            add("textfield", "Address", value="", editable=True)
        elif self.dialog:
            add("text", self.dialog, context=self.dialog)
            for name in self.dialog_buttons:
                add("button", name, context=self.dialog)
        else:
            for name in ("New message", "Archive", "Delete"):
                add("button", name, context="Toolbar")
            add(
                "textfield",
                "Search mail",
                value=self.search,
                editable=True,
                focused=self.focus == "Search mail",
            )
            found_mails = [m for m in self.mails if self.search.casefold() in m.casefold()]
            lists["mails"] = ListInfo(
                len(self.selection() & set(found_mails)) if self.counts else None,
                len(self.out_of_view & set(found_mails)),
            )
            for name, starred in self.mails.items():
                if name in found_mails and name not in self.out_of_view:
                    add("row", name, selected=name in self.selection(), list="mails")
                    add("checkbox", "Star " + name.split(",")[0], checked=starred, context=name)
            for name, on in self.toggles.items():
                add("checkbox", name, checked=on)
            for name, value in self.fields.items():
                add(
                    "textarea" if "body" in name else "textfield",
                    name,
                    value=value,
                    editable=True,
                    focused=self.focus == name,
                    context="New message",
                )
            if self.fields:
                add("button", "Send", context="New message")
                add("button", "Discard", context="New message")
        if self.app == "Postbox" and not (self.dialog and self.modal):
            for e in self.extra:
                add(
                    e.role,
                    e.name,
                    value=e.value,
                    secure=e.secure,
                    editable=e.editable,
                    context=e.context,
                    focused=e.focused,
                    selected=e.selected,
                    checked=e.checked,
                    list=e.list,
                )
        return Observation(
            self.app,
            self.app_id,
            self.window,
            found,
            self.window_key(),
            dialog=self.dialog,
            secure_input=self.password,
            lists=lists,
        )

    def window_key(self) -> str:
        return f"{self.app}/{self.window}"

    def capture(self) -> Capture:
        return Capture(Image.new("RGB", (400, 300)), (0, 0), 1)

    def selection(self) -> set[str]:
        return {self.selected, *self.also_selected} - {""}

    def element_at(self, x: float, y: float) -> Element | None:
        return self.hidden.get((round(x), round(y)))

    def _check(self, element: Element) -> None:
        self.stop.check()
        now = self.observe().elements
        self.observations -= 1
        if not any(e.key == element.key and e.enabled for e in now):
            raise StaleTarget(f"{element.name} is gone")

    def click(self, element: Element, count: int = 1) -> None:
        self._check(element)
        if element.name in self.broken:
            raise DesktopError(f"{element.name} can't be pressed")
        self._apply(lambda: self._press(element.name))
        if element.name in self.uncertain:
            raise Uncertain("no answer from the app")

    def click_at(self, x: float, y: float, count: int = 1, window_key: str = "") -> None:
        self.stop.check()
        if window_key and window_key != self.window_key():
            raise StaleTarget("another window")
        self.log.append(f"click at {x:.0f},{y:.0f}")
        if e := self.hidden.get((round(x), round(y))):
            self._press(e.name)

    def set_text(self, element: Element, text: str) -> None:
        self._check(element)
        self.focus = element.name
        self.log.append(f"type {text} into {element.name}")
        typed = ""
        for c in text:
            self.stop.check()
            typed += c
            if element.name in self.fields:
                self.fields[element.name] = self.typed_as(element.name, typed)
        if element.name == "Search mail":
            self.search = typed

    def typed_as(self, field: str, text: str) -> str:
        """What a field shows once `text` was typed into it."""
        return text

    def type_text(self, text: str) -> None:
        self.stop.check()
        self.log.append(f"type {text}")
        if self.focus in self.fields:
            self.fields[self.focus] += text

    def key(self, combo: str) -> None:
        self.stop.check()
        self.log.append(f"key {combo}")
        self.keys.get(combo, lambda: None)()

    def scroll(self, direction: str, element: Element | None = None) -> None:
        self.stop.check()
        self.log.append(f"scroll {direction}")

    def resolve_app(self, name: str) -> AppRef:
        """Forgiving about prefixes, as the real one is: "Termina" is Terminal."""
        found = [a for a in self.apps if a.casefold() == name.casefold()] or [
            a for a in self.apps if a.casefold().startswith(name.casefold())
        ]
        if len(found) != 1:
            raise DesktopError(f"no app called {name}")
        return AppRef(found[0], self.apps[found[0]])

    def open(self, target: AppRef | str) -> None:
        self.stop.check()
        if isinstance(target, str):
            target = self.resolve_app(target)
        self.log.append(f"open {target.name}")

        def front() -> None:
            self.app, self.app_id = target.name, target.app_id

        self._apply(front)

    def menu_items(self) -> list[tuple[str, ...]]:
        return list(self.menus) if self.app == "Postbox" else []

    def menu(self, path: tuple[str, ...]) -> None:
        self.stop.check()
        self.log.append("menu " + " > ".join(path))
        self.menus[path]()

    def permissions(self) -> dict[str, bool]:
        return {}


class FakeModel:
    """Answers the goal prompt with `steps` and later prompts with `commands`, one by one. A
    command names its element, `click "Archive"`, and the id is looked up in the prompt."""

    def __init__(
        self, steps: str = "", commands: tuple[str, ...] = (), point: tuple[float, float] = (0, 0)
    ) -> None:
        self.steps, self.commands, self.at = steps, list(commands), point
        self.prompts: list[str] = []
        self.grammars: list[str] = []

    def complete(self, system: str, user: str, grammar: str, max_tokens: int = 90) -> str:
        if "CURRENT STEP" not in user:
            return self.steps
        self.prompts.append(user)
        self.grammars.append(grammar)
        command = self.commands.pop(0) if self.commands else "none"
        if m := re.fullmatch(r'(click|type) "(.+)"', command):
            line = re.search(rf'^(\d+) \w+ "{re.escape(m[2])}"', user, re.MULTILINE)
            assert line, f"{m[2]} is not offered in:\n{user}"
            assert f'"{line[1]}"' in grammar
            return f"{m[1]} {line[1]}"
        return command

    def point(self, capture: Capture, target: str) -> tuple[float, float]:
        return self.at


def extra(name: str, role: str = "button", **more) -> Element:
    """For `FakeDesktop.extra`; the desktop gives it an id and a place."""
    return Element(0, role, name, Rect(0, 0, 1, 1), **more)


class FastAgent(Agent):
    POLL, SETTLE, QUICK, OPENING = 0.001, 0.05, 0.02, 0.1


def run(
    desktop: FakeDesktop,
    request: str,
    steps: str = "",
    commands: tuple[str, ...] = (),
    confirm=lambda question: False,
    on_highlight=lambda: None,
    **options,
):
    """(outcome, events, model)"""
    model = options.pop("model", None) or FakeModel(steps, commands)
    runs = options.pop("runs", None)
    events: list = []

    def on_event(event) -> None:
        events.append(event)
        if event.kind == "highlight":
            on_highlight()

    agent = FastAgent(desktop, model, on_event=on_event, confirm=confirm, **options)
    agent.runs = runs
    return agent.run(request), events, model

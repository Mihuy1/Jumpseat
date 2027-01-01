"""A Mac that isn't there: fake accessibility and input for MacDesktop. The `world` fixture gives one."""
from __future__ import annotations

from types import SimpleNamespace

from jumpseat.desktop import macos, macos_ax, macos_read
from jumpseat.desktop.macos_tree import Handle
from jumpseat.types import Element, Rect

APP, OTHER = 11, 22
SPOT = Rect(10, 10, 100, 20)


class Ref:
    def __init__(self, pid=APP, **attrs):
        self.pid = pid
        self.attrs = {
            "AXPosition": SimpleNamespace(x=SPOT.x, y=SPOT.y),
            "AXSize": SimpleNamespace(width=SPOT.w, height=SPOT.h), **attrs,
        }


class DictRef(dict):
    """A pretend element that is only its attributes. Like a real one it can be in a set, and equals only itself."""

    __hash__ = object.__hash__

    def __eq__(self, other):
        return self is other

    def __ne__(self, other):
        return self is not other


class World:
    """Stands in for both `macos_ax` and `macos_input`. `sent` lists the input that went out, and
    `after[what]` runs right after that input or attribute change."""

    OK, INVALID_ELEMENT, ACTION_UNSUPPORTED = 0, macos_ax.INVALID_ELEMENT, -25206
    SYSTEM = "system"
    rect_from = staticmethod(macos_ax.rect_from)
    keeps_old = False  # a field that doesn't let its text be selected

    def __init__(self):
        self.front, self.window, self.secure = APP, 1, False
        self.apps = {pid: Ref(pid) for pid in (APP, OTHER)}
        self.sent, self.after, self.under = [], {}, None
        self.window_ref = Ref()

    def happened(self, what):
        self.after.pop(what, lambda: None)()

    def send(self, what):
        self.sent.append(what)
        self.happened(what)

    # macos_ax
    def frontmost_pid(self):
        return self.front

    def secure_input(self):
        return self.secure

    def app_element(self, pid):
        return self.apps[pid]

    def pid_of(self, ref):
        return ref.pid

    def window_id(self, ref):
        return 7

    def get(self, ref, name):
        return ref.attrs.get(name)

    def get_many(self, ref, names):
        return 0, {n: ref.attrs[n] for n in names if n in ref.attrs}

    def frame(self, ref):
        return self.rect_from(ref.attrs)

    def put(self, ref, name, value):
        self.happened(name)

    def make_range(self, start, length):
        return start, length

    def actions(self, ref):
        return ["AXPress"] if ref.attrs.get("AXPressable", True) else []

    def perform(self, ref, action, timeout):
        self.send("AXPress")
        return 0

    def at(self, root, x, y):
        return self.under

    # macos_input
    def press(self, key, stop):
        self.send({0: "cmd+a", 51: "delete", 36: "return", 12: "cmd+q"}[key.code])

    def type_chunk(self, chunk, stop):
        """Takes the place of what is selected, as in a real field."""
        focus = self.apps[self.front].attrs.get("AXFocusedUIElement")
        if focus and focus.attrs.get("AXValue") is not None:
            selected = self.keeps_old is False and self.sent[-1:] == ["cmd+a"]
            focus.attrs["AXValue"] = chunk if selected else focus.attrs["AXValue"] + chunk
        self.send(chunk)

    def click(self, x, y, count, stop, recheck):
        recheck()
        self.send("click")

    def scroll(self, *args):
        self.send("scroll")


def pretend(monkeypatch) -> World:
    w = World()
    monkeypatch.setattr(macos, "ax", w)
    monkeypatch.setattr(macos_read, "front", lambda pid: macos_read.Front(
        pid, w.apps[pid], w.window_ref, w.window
    ))
    monkeypatch.setattr(macos_read, "surfaces", lambda: [
        macos_read.Surface(w.front, w.window, 0, Rect(0, 0, 800, 600))
    ])
    monkeypatch.setattr(macos.macos_screen, "displays", lambda: {1: Rect(0, 0, 800, 600)})
    w.desktop = macos.MacDesktop()
    monkeypatch.setattr(macos, "macos_input", w)
    return w


def element(role="textfield", **attrs):
    attrs = {"AXPressable": role != "textfield"} | attrs  # most text fields don't offer it
    ref = Ref(AXRole="AXTextField", **attrs)
    handle = Handle(ref, SPOT, SPOT.center, "It", window_key=f"{APP}:1")
    return Element(1, role, "It", SPOT, handle=handle)


def focus(world, field, pid=APP):
    world.apps[pid].attrs["AXFocusedUIElement"] = field.handle.ref

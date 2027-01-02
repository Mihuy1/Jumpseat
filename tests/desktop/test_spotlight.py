"""Exercise Spotlight using AX, WindowServer, and keyboard doubles. No live input."""
import os
from types import SimpleNamespace

import pytest

pytest.importorskip("Quartz")

from jumpseat import listing
from jumpseat.desktop import macos, macos_ax, macos_input, macos_read
from jumpseat.types import DesktopError, Paused, Rect, StaleTarget, Stopped, Uncertain

pytestmark = pytest.mark.usefixtures("pretend_time")

FINDER, SPOTLIGHT = 51, 52
WINDOW = Rect(120, 80, 650, 400)
FIELD = Rect(150, 100, 550, 32)
TITLE = "Spotlight Search"
FINDER_WINDOW = macos_read.Surface(FINDER, 1, 0, Rect(0, 0, 900, 600))
SPOTLIGHT_WINDOW = macos_read.Surface(SPOTLIGHT, 2, 8, WINDOW)


class World:
    def __init__(self):
        self.foreground = FINDER
        self.overlay = True
        self.secure = False
        self.window_id = 2
        self.path = macos_read.SPOTLIGHT_PATH
        self.other_surfaces = []
        self.attrs = {
            "system": {"AXFocusedUIElement": "finder_field"},
            FINDER: {"AXFocusedWindow": "finder_window", "AXFocusedUIElement": "finder_field"},
            SPOTLIGHT: {"AXFocusedWindow": "spotlight_window", "AXFocusedUIElement": "search"},
            "finder_window": {"AXRole": "AXWindow"},
            "spotlight_window": {"AXRole": "AXWindow"},
            "finder_field": {"AXRole": "AXTextField"},
            "search": {
                "AXRole": "AXTextField", "AXSubrole": "AXSearchField", "AXWindow": "spotlight_window",
                "AXFocused": True, "AXValue": "", "AXPosition": SimpleNamespace(x=FIELD.x, y=FIELD.y),
                "AXSize": SimpleNamespace(width=FIELD.w, height=FIELD.h),
            },
        }
        self.events = []
        self.writes = []
        self.reads = []
        self.on_key = lambda: None
        self.selected = False

    def surfaces(self):
        return [*self.other_surfaces, *([SPOTLIGHT_WINDOW] if self.overlay else []), FINDER_WINDOW]

    def read(self, ref, attr):
        self.reads.append((ref, attr))
        value = self.attrs[ref].get(attr)
        return (0, value) if value is not None else (macos_ax.ATTRIBUTE_UNSUPPORTED, None)

    def many(self, ref, names):
        return 0, {attr: value for attr in names if (value := self.read(ref, attr)[1]) is not None}

    def put(self, ref, attr, value):
        self.writes.append((ref, attr))
        if attr == "AXSelectedTextRange":
            self.selected = True
            self.attrs[ref]["AXSelectedText"] = self.attrs[ref]["AXValue"]

    def post(self, pid, event):
        self.events.append((pid, event))
        if event.down:
            if pid == SPOTLIGHT and event.text:
                field = self.attrs["search"]
                field["AXValue"] = ("" if self.selected else field["AXValue"]) + event.text
                self.selected = False
            self.on_key()


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setattr(macos_read, "NSRunningApplication", SimpleNamespace(
        runningApplicationsWithBundleIdentifier_=lambda ident: [
            SimpleNamespace(
                bundleURL=lambda: SimpleNamespace(path=lambda: w.path),
                processIdentifier=lambda: SPOTLIGHT,
            ),
        ] if ident == macos_read.SPOTLIGHT_ID else [],
    ))
    monkeypatch.setattr(macos_read, "surfaces", w.surfaces)
    monkeypatch.setattr(macos_ax, "SYSTEM", "system")
    monkeypatch.setattr(macos_ax, "frontmost_pid", lambda: w.foreground)
    monkeypatch.setattr(macos_ax, "app_element", lambda pid: pid)
    monkeypatch.setattr(macos_ax, "pid_of", lambda ref: {
        "search": SPOTLIGHT, "spotlight_window": SPOTLIGHT, "finder_field": FINDER,
    }[ref])
    monkeypatch.setattr(macos_ax, "window_id", lambda ref: 1 if ref == "finder_window" else w.window_id)
    monkeypatch.setattr(macos_ax, "get", lambda ref, attr: w.read(ref, attr)[1])
    monkeypatch.setattr(macos_ax, "get_many", w.many)
    monkeypatch.setattr(macos_ax, "read", w.read)
    monkeypatch.setattr(macos_ax, "put", w.put)
    monkeypatch.setattr(macos_ax, "secure_input", lambda: w.secure)
    monkeypatch.setattr(macos_ax, "settable", lambda ref, attr: False)
    monkeypatch.setattr(macos.macos_screen, "displays", lambda: {1: FINDER_WINDOW.rect})
    monkeypatch.setattr(macos_input, "current_layout", lambda: macos_input.US_LAYOUT)
    monkeypatch.setattr(
        macos_input.Q, "CGEventCreateKeyboardEvent",
        lambda source, code, down: SimpleNamespace(code=code, down=down, text="", flags=0),
    )
    monkeypatch.setattr(macos_input.Q, "CGEventSetFlags", lambda event, flags: setattr(event, "flags", flags))
    monkeypatch.setattr(
        macos_input.Q, "CGEventKeyboardSetUnicodeString",
        lambda event, length, text: setattr(event, "text", text),
    )
    monkeypatch.setattr(macos_input.Q, "CGEventPostToPid", w.post)
    monkeypatch.setattr(macos_input.Q, "CGEventPost", lambda tap, event: w.post(None, event))
    w.desktop = macos.MacDesktop()
    return w


def test_numbered_spotlight_type_uses_owned_window_while_finder_is_foreground(world):
    world.attrs["search"]["AXValue"] = "old"
    obs = world.desktop.observe()
    [field] = obs.elements
    assert (obs.app, obs.app_id, obs.window, obs.window_key) == (
        "Spotlight", "com.apple.Spotlight", "Spotlight", f"{SPOTLIGHT}:2",
    )
    assert world.desktop.look_at_window() == (obs.window_key, WINDOW, "Spotlight")
    assert world.desktop.window_key() == field.handle.window_key == obs.window_key
    assert (field.id, field.name, field.role, field.focused, field.editable, field.search) == (
        1, TITLE, "textfield", True, True, True,
    )
    assert listing.describe(obs).ids == {field.id}
    world.desktop.set_text(field, "Microsoft\nEdge")
    assert world.writes == [("search", "AXSelectedTextRange")]
    assert [(pid, event.text, event.down) for pid, event in world.events] == [
        (SPOTLIGHT, "Microsoft Edge", True), (SPOTLIGHT, "Microsoft Edge", False),
    ]
    assert all(attr != "AXChildren" for _, attr in world.reads)


def test_system_focus_works_without_app_local_focus_or_app_activation(world):
    world.foreground = os.getpid()
    world.attrs["system"]["AXFocusedUIElement"] = "search"
    world.attrs[SPOTLIGHT].pop("AXFocusedUIElement")
    world.attrs["search"].pop("AXFocused")
    [field] = world.desktop.observe().elements
    world.desktop.set_text(field, "test")
    assert not world.writes
    assert world.events[0][0] == SPOTLIGHT


def test_single_visible_surface_matches_field_when_ax_lacks_window_number(world):
    world.window_id = 0
    assert world.desktop.observe().focused.name == TITLE


@pytest.mark.parametrize("reason", ["lost_focus", "wrong_window", "window_covered", "ambiguous_geometry"])
def test_unverified_spotlight_blocks_input_and_is_never_toggled(world, reason):
    if reason == "lost_focus":
        world.attrs["search"]["AXFocused"] = False
    elif reason == "wrong_window":
        world.window_id = 1
    elif reason == "window_covered":
        world.other_surfaces = [macos_read.Surface(99, 3, 10, WINDOW)]
    else:
        world.window_id = 0
        world.other_surfaces = [macos_read.Surface(SPOTLIGHT, 3, 10, WINDOW)]
    obs = world.desktop.observe()
    assert obs.app_id == "com.apple.Spotlight" and obs.truncated
    assert not obs.elements
    with pytest.raises(StaleTarget):
        world.desktop.type_text("test")
    world.desktop.key("command+space")
    assert not world.events
    assert not world.writes


@pytest.mark.parametrize("overlay,path", [(False, macos_read.SPOTLIGHT_PATH), (True, "/tmp/Spotlight.app")])
def test_no_overlay_without_a_visible_apple_window(world, overlay, path):
    world.overlay, world.path = overlay, path
    assert world.desktop.window_key() == f"{FINDER}:1"
    world.desktop.key("cmd+space")
    assert [(pid, event.code) for pid, event in world.events] == [(None, 49), (None, 49)]


def test_no_keyboard_input_after_overlay_closes(world):
    [field] = world.desktop.observe().elements
    world.overlay = False
    for action in (lambda: world.desktop.set_text(field, "test"), lambda: world.desktop.key("return")):
        with pytest.raises(StaleTarget):
            action()
    assert not world.events
    assert not world.writes


@pytest.mark.parametrize("change", ["closed", "focus_lost", "secure_input"])
def test_target_is_rechecked_before_each_text_chunk(world, change):
    [field] = world.desktop.observe().elements

    def shift():
        if change == "closed":
            world.overlay = False
        elif change == "focus_lost":
            world.attrs["search"]["AXFocused"] = False
        else:
            world.secure = True

    world.on_key = shift
    with pytest.raises(Uncertain, match="stopped while typing"):
        world.desktop.set_text(field, "a" * 40)
    assert [(pid, event.text, event.down) for pid, event in world.events] == [
        (SPOTLIGHT, "a" * 16, True), (SPOTLIGHT, "a" * 16, False),
    ]
    if change == "closed":
        with pytest.raises(StaleTarget):
            world.desktop.key("return")


def test_spotlight_allows_escape_but_cannot_activate_a_result(world):
    [field] = world.desktop.observe().elements
    assert world.desktop.element_at(*FIELD.center) is None
    for action in (
        lambda: world.desktop.key("return"),
        lambda: world.desktop.key("cmd+o"),
        lambda: world.desktop.key("cmd+q"),
        lambda: world.desktop.click_at(*FIELD.center),
        lambda: world.desktop.click(field),
        lambda: world.desktop.capture(),
    ):
        with pytest.raises(DesktopError, match="Spotlight"):
            action()
    world.desktop.key("cmd+space")
    assert not world.events
    world.desktop.key("escape")
    assert [(pid, event.code, event.down) for pid, event in world.events] == [
        (SPOTLIGHT, 53, True), (SPOTLIGHT, 53, False),
    ]


def test_password_field_is_not_read_or_typed_into(world):
    world.attrs["search"]["AXSubrole"] = "AXSecureTextField"
    [field] = world.desktop.observe().elements
    assert field.secure and not field.editable
    with pytest.raises(DesktopError, match="password"):
        world.desktop.type_text("test")
    with pytest.raises(DesktopError, match="password"):
        world.desktop.set_text(field, "test")
    assert ("search", "AXValue") not in world.reads
    assert not world.events
    assert not world.writes


@pytest.mark.parametrize("interrupt,error", [("stop", Stopped), ("pause", Paused)])
def test_interrupts_block_spotlight_typing_and_keys(world, interrupt, error):
    [field] = world.desktop.observe().elements
    getattr(world.desktop.stop, interrupt)()
    for action in (
        lambda: world.desktop.set_text(field, "test"),
        lambda: world.desktop.key("escape"),
        lambda: world.desktop.key("cmd+space"),
    ):
        with pytest.raises(error):
            action()
    assert not world.events


def test_generic_writable_field_is_not_a_search_target(world):
    world.attrs["search"]["AXSubrole"] = "AXOther"
    assert not world.desktop.observe().elements
    with pytest.raises(DesktopError):
        world.desktop.type_text("test")
    assert not world.events


@pytest.mark.parametrize("readback, match", [
    (None, "could not read back"),
    ("••••", "masked"),
    ("wrong", "something else"),
])
def test_spotlight_rejects_unverified_readback(world, monkeypatch, readback, match):
    [field] = world.desktop.observe().elements
    post = world.post

    def post_without_update(pid, event):
        post(pid, event)
        if event.down and pid == SPOTLIGHT and event.text:
            world.attrs["search"]["AXValue"] = readback

    monkeypatch.setattr(macos_input.Q, "CGEventPostToPid", post_without_update)
    with pytest.raises(Uncertain, match=match):
        world.desktop.set_text(field, "Mail")
    assert [(pid, event.text, event.down) for pid, event in world.events] == [
        (SPOTLIGHT, "Mail", True), (SPOTLIGHT, "Mail", False),
    ]


def test_spotlight_accepts_delayed_exact_readback(world, monkeypatch):
    [field] = world.desktop.observe().elements
    reads = 0
    read = world.read

    def delayed_read(ref, attr):
        nonlocal reads
        if ref == "search" and attr == "AXValue" and world.events:
            reads += 1
            return (0, None) if reads < 3 else (0, "Mail")
        return read(ref, attr)

    monkeypatch.setattr(macos_ax, "get", lambda ref, attr: delayed_read(ref, attr)[1])
    world.desktop.set_text(field, "Mail")
    assert reads == 3
    assert [(pid, event.text, event.down) for pid, event in world.events] == [
        (SPOTLIGHT, "Mail", True), (SPOTLIGHT, "Mail", False),
    ]


def test_the_front_window_is_told_without_reading_what_is_in_it(world, monkeypatch):
    world.overlay = False
    world.attrs["finder_window"]["AXTitle"] = "Downloads 3"
    world.reads.clear()
    assert world.desktop.front_window() == (f"{FINDER}:1", "Downloads 3")
    assert {attr for _, attr in world.reads} <= {"AXFocusedWindow", "AXTitle"}
    world.attrs["finder_window"]["AXTitle"] = "Downloads 4"  # another tab of the same window
    assert world.desktop.front_window() == (f"{FINDER}:1", "Downloads 4")
    del world.attrs["finder_window"]["AXTitle"]  # a window without one (ATTRIBUTE_UNSUPPORTED)
    assert world.desktop.front_window() == (f"{FINDER}:1", "")
    read = world.read
    monkeypatch.setattr(macos_ax, "read", lambda ref, attr: (
        (macos_ax.NO_VALUE, None) if attr == "AXTitle" else read(ref, attr)))
    assert world.desktop.front_window() == (f"{FINDER}:1", "")


def test_the_front_window_agrees_with_what_is_observed(world):
    obs = world.desktop.observe()
    assert world.desktop.front_window() == (obs.window_key, obs.window) == (f"{SPOTLIGHT}:2", "Spotlight")


@pytest.mark.parametrize("case", ["hangs", "no window", "password"])
def test_a_front_window_that_cannot_be_confirmed_is_not_guessed(world, monkeypatch, case):
    world.overlay = False
    world.attrs["finder_window"]["AXTitle"] = "Downloads"
    if case == "hangs":
        read = world.read
        monkeypatch.setattr(macos_ax, "read", lambda ref, attr: (
            (macos_ax.CANNOT_COMPLETE, None) if attr == "AXTitle" else read(ref, attr)))
    elif case == "no window":
        del world.attrs[FINDER]["AXFocusedWindow"]
    else:
        world.secure = True
    assert world.desktop.front_window() is None


def test_observe_surfaces_are_thread_local(world):
    import threading

    seen_on_other = []
    world.desktop._observe_surfaces = []

    def check():
        seen_on_other.append(world.desktop._observe_surfaces)

    thread = threading.Thread(target=check)
    thread.start()
    thread.join()
    assert world.desktop._observe_surfaces == []
    assert seen_on_other == [None]

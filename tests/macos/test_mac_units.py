"""Logic that needs the macOS modules to import, but no permissions and no input."""
from __future__ import annotations

import plistlib
import sys
import threading
import time
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

import Quartz as Q
from fake_mac import DictRef

from jumpseat.desktop import macos, macos_apps, macos_ax, macos_read
from jumpseat.desktop.hotkeys_macos import (
    MOVE_THRESHOLD,
    RIGHT_OPTION,
    InputWatcher,
    Interpreter,
    ReturnKey,
)
from jumpseat.desktop.macos_input import TAG, _source, is_ours
from jumpseat.desktop.macos_screen import _wait, pick_region
from jumpseat.desktop.macos_tree import Node
from jumpseat.types import Capture, DesktopError, Rect

pytestmark = pytest.mark.real_time  # its run loops and threads are real


def test_region_on_a_display_left_of_the_main_one():
    screens = {1: Rect(0, 0, 1728, 1117), 2: Rect(-1920, -200, 1920, 1080)}
    assert pick_region(Rect(-1000, 100, 500, 400), screens, 1) == (2, Rect(-1000, 100, 500, 400))
    # Mostly on display 1: only the part there is captured.
    assert pick_region(Rect(-100, 0, 500, 400), screens, 1) == (1, Rect(0, 0, 400, 400))
    assert pick_region(None, screens, 1) == (1, screens[1])
    assert pick_region(Rect(9000, 0, 10, 10), screens, 1) == (1, screens[1])


def test_retina_pixels_map_back_to_points():
    from PIL import Image

    shot = Capture(Image.new("RGB", (1000, 800)), (-1000, 100), 2)
    assert shot.to_screen(500, 400) == (-750, 300)
    assert shot.from_model(1000, 1000) == (-500, 500)


def test_a_missing_screen_recording_permission_is_told_in_plain_words():
    from types import SimpleNamespace

    declined = SimpleNamespace(code=lambda: -3801, localizedDescription=lambda: "The user declined TCCs")
    with pytest.raises(DesktopError, match="Screen Recording permission is missing"):
        _wait(lambda done: done(None, declined))


class Heard:
    def __init__(self):
        self.ptt, self.takeover, self.clicks = [], [], []
        self.it = Interpreter(self.ptt.append, self.takeover.append, lambda x, y: self.clicks.append((x, y)))


def key(code, down=True, source=None, flags=0):
    event = Q.CGEventCreateKeyboardEvent(source, code, down)
    Q.CGEventSetFlags(event, flags)
    return event


def moved(dx, dy=0):
    event = Q.CGEventCreateMouseEvent(None, Q.kCGEventMouseMoved, (5, 5), 0)
    Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventDeltaX, dx)
    Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventDeltaY, dy)
    return event


def test_push_to_talk_is_the_right_option_key_only():
    h = Heard()
    left, right = 0x80020, 0x80040
    h.it.handle(Q.kCGEventFlagsChanged, key(58, flags=left), 0)
    assert h.ptt == []
    h.it.handle(Q.kCGEventFlagsChanged, key(RIGHT_OPTION, flags=right), 0)
    h.it.handle(Q.kCGEventFlagsChanged, key(RIGHT_OPTION, flags=right), 0)
    h.it.handle(Q.kCGEventFlagsChanged, key(RIGHT_OPTION, flags=0), 1)
    assert h.ptt == [True, False] and h.takeover == []


def test_takeovers():
    takeover = []
    it = Interpreter(lambda down: None, takeover.append)  # on_click is optional
    it.handle(Q.kCGEventKeyDown, key(53), 0)
    it.handle(Q.kCGEventKeyDown, key(0), 0)
    it.handle(Q.kCGEventLeftMouseDown, moved(0), 0)
    assert takeover == ["esc", "keyboard", "mouse"]


def test_only_a_press_of_a_button_is_a_click():
    h = Heard()
    for kind in (Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown,
                 Q.kCGEventLeftMouseDragged, Q.kCGEventScrollWheel):
        h.it.handle(kind, moved(0), 0)
    h.it.handle(Q.kCGEventMouseMoved, moved(MOVE_THRESHOLD + 1), 0)
    assert h.clicks == [(5, 5)] * 3 and h.takeover == ["mouse"] * 6


def test_small_or_slow_mouse_movement_is_not_a_takeover():
    h = Heard()
    for i in range(20):
        h.it.handle(Q.kCGEventMouseMoved, moved(2), i * 0.5)
    h.it.handle(Q.kCGEventMouseMoved, moved(MOVE_THRESHOLD - 1), 20)
    assert h.takeover == []
    h.it.handle(Q.kCGEventMouseMoved, moved(5), 20.1)
    assert h.takeover == ["mouse"]


def test_our_own_events_are_ignored():
    h = Heard()
    ours = key(0, source=_source)
    assert is_ours(ours) and Q.CGEventGetIntegerValueField(ours, Q.kCGEventSourceUserData) == TAG
    h.it.handle(Q.kCGEventKeyDown, ours, 0)
    assert h.takeover == []


def repeated(code):
    event = key(code)
    Q.CGEventSetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat, 1)
    return event


def question(typed=None):
    """One that appeared at 10 s."""
    answer = ReturnKey(lambda: True)
    if typed:
        answer.typed(Q.kCGEventKeyDown, key(0), typed)
    answer.ask(True, 10)
    return answer


def test_only_a_deliberate_return_answers_a_question():
    assert not ReturnKey(lambda: True).takes(key(36), 11)  # nothing asked
    assert question().takes(key(36), 10.7) and question().takes(key(76), 10.7)
    assert not question().takes(key(36), 10.5)  # it has only just appeared
    assert not question(typed=9.8).takes(key(36), 10.7)  # typing from before the question
    assert question(typed=9.8).takes(key(36), 10.9)
    typing = question()
    assert not typing.takes(key(0), 11) and not typing.takes(key(36), 11.5)
    for flag in (Q.kCGEventFlagMaskCommand, Q.kCGEventFlagMaskShift,
                 Q.kCGEventFlagMaskAlternate, Q.kCGEventFlagMaskControl):
        assert not question().takes(key(36, flags=flag), 11)
    assert not question().takes(key(36, source=_source), 11)  # our own
    assert not question().takes(repeated(36), 11)  # held since before
    nobody = ReturnKey(lambda: False)  # the question ended as the key went down
    nobody.ask(True, 10)
    assert not nobody.takes(key(36), 11) and nobody.held is None


def test_a_held_return_stays_kept_back_after_its_question():
    answer = question()
    assert answer.takes(key(36), 11)
    answer.ask(False, 11)
    assert answer.takes(repeated(36), 11.5) and answer.wanted
    assert not answer.takes(key(36), 12) and not answer.wanted  # pressed anew


@pytest.fixture
def silent_tap(monkeypatch):
    """A real run loop around a port that never receives anything, instead of an event tap."""
    monkeypatch.setattr(
        Q, "CGEventTapCreate", lambda *a: Q.CFMachPortCreate(None, lambda *b: None, None, None)[0]
    )
    monkeypatch.setattr(Q, "CGEventTapEnable", lambda tap, on: None)
    monkeypatch.setattr(macos_ax, "secure_input", lambda: False)


def test_watcher_stopped_before_its_loop_runs_still_ends(silent_tap, monkeypatch):
    stopped, stop_loop = threading.Event(), Q.CFRunLoopStop

    def stop(loop):
        stop_loop(loop)
        stopped.set()

    class Ready(threading.Event):
        def set(self):
            super().set()
            stopped.wait(2)  # holds the watcher's thread just before its loop starts

    monkeypatch.setattr(Q, "CFRunLoopStop", stop)
    watcher = InputWatcher(lambda down: None, lambda what: None)
    watcher._ready = Ready()
    watcher.start()
    thread = watcher._thread
    watcher.stop()
    assert not thread.is_alive()


def test_the_second_tap_is_on_only_for_a_question_and_a_held_return(silent_tap, monkeypatch):
    switched, down = [], [True]
    monkeypatch.setattr(Q, "CGEventTapEnable", lambda tap, on: switched.append((tap, on)))
    monkeypatch.setattr(Q, "CGEventSourceKeyState", lambda source, code: down[0])
    watcher = InputWatcher(lambda down: None, lambda what: None, lambda: True)
    watcher.ask(True)  # before there is a tap
    watcher.start()
    tap = watcher._return_tap

    def on():
        return [value for switch, value in switched if switch is tap][-1]

    try:
        assert on()
        watcher.ask(False)
        assert not on()
        watcher.ask(True)
        watcher._return.held = 36
        watcher.ask(False)
        assert on()  # its repeats are still to come
        down[0] = False
        time.sleep(0.5)
        assert not on()
        watcher.ask(True)
        watcher._return.held = 36
        watcher.ask(False)
        assert on()
        assert watcher._return_callback(None, Q.kCGEventKeyDown, key(0), None) is not None
        assert not on()  # another key ended the hold before the poll saw the key up
        watcher.ask(True)
    finally:
        watcher.stop()
    assert not on()
    watcher.ask(True)  # after the end


def test_push_to_talk_ends_when_secure_input_hides_the_key_up(silent_tap, monkeypatch):
    heard = []
    watcher = InputWatcher(heard.append, lambda what: None)
    watcher.start()
    try:
        watcher._interpreter.set_talking(True)
        time.sleep(0.5)
        assert heard == [True]
        monkeypatch.setattr(macos_ax, "secure_input", lambda: True)
        time.sleep(0.5)
        assert heard == [True, False]
    finally:
        watcher.stop()


def install(folder, name, **info):
    contents = folder / f"{name}.app/Contents"
    contents.mkdir(parents=True, exist_ok=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": f"x.{name}", **info}))
    return folder / f"{name}.app"


def test_the_default_browser_is_found_without_looking_through_the_other_apps(tmp_path, monkeypatch):
    bundle = install(tmp_path, "Surfer", NSUserActivityTypes=["NSUserActivityTypeBrowsingWeb"])
    scans = []
    monkeypatch.setattr(macos_apps, "default_browser", lambda: bundle)
    monkeypatch.setattr(macos_apps, "installed", lambda folders: scans.append(folders) or {})
    desktop = SimpleNamespace(_app_folders=())
    for said in ("default browser", "Default Browser"):
        app = macos.MacDesktop.resolve_app(desktop, said)
        assert (app.name, app.app_id, app.browser) == ("Surfer", "x.Surfer", True)
    assert not scans
    monkeypatch.setattr(macos_apps, "default_browser", lambda: None)
    with pytest.raises(DesktopError):
        macos.MacDesktop.resolve_app(desktop, "default browser")


def test_names_are_read_once_per_installed_version_and_a_real_name_beats_a_running_apps_alias(tmp_path, monkeypatch):
    real, alias = install(tmp_path, "Brave"), install(tmp_path / "elsewhere", "Brave Browser", CFBundleName="Brave")
    monkeypatch.setattr(macos_apps, "SINGLE_APPS", ())
    monkeypatch.setattr(macos_apps, "default_browser", lambda: None)
    monkeypatch.setattr(macos_apps, "running", lambda: [alias])
    found = macos_apps.installed([tmp_path])
    assert found["Brave"] == real and found["Brave Browser"] == alias
    misses = macos_apps._read_names.cache_info().misses
    macos_apps._folder_entries.cache_clear()
    assert macos_apps.installed([tmp_path]) == found
    assert macos_apps._read_names.cache_info().misses == misses
    install(tmp_path, "Brave", Version="2")
    macos_apps._folder_entries.cache_clear()
    macos_apps.installed([tmp_path])
    assert macos_apps._read_names.cache_info().misses == misses + 1


def test_what_the_way_to_the_view_was_found_with_is_not_fetched_again(monkeypatch):
    def ref(role, *kids, height=20, **attrs):
        made = DictRef({"AXRole": role, "AXChildren": list(kids), "AXPosition": SimpleNamespace(x=0, y=0),
                        "AXSize": SimpleNamespace(width=100, height=height), **attrs})
        for kid in kids:
            kid["AXParent"] = made
        return made

    links = [ref("AXLink", AXTitle=f"Link {i}") for i in range(5)]
    flat = ref("AXGroup", *links, height=0)
    rest = [ref("AXGroup", height=0) for _ in range(100)]
    page = ref("AXWebArea", ref("AXGroup", *rest, flat, height=0), height=600)
    asked = []

    def get_many(r, names):
        assert "AXValue" not in names  # it could be a password
        asked.append(r)
        return 0, {n: r[n] for n in names if n in r}

    monkeypatch.setattr(macos_read, "ax", SimpleNamespace(
        CANNOT_COMPLETE=macos_ax.CANNOT_COMPLETE, rect_from=macos_ax.rect_from, text=macos_ax.text,
        get=lambda r, name: r.get(name), get_many=get_many, actions=lambda r: [], settable=lambda *_: False,
        attribute_names=lambda r: [], get_param=lambda *_: links))
    root, cut = macos_read.walk(page, Rect(0, 0, 800, 600), deadline=float("inf"))
    assert not cut and {n.title for n in root.walk() if n.title} == {f"Link {i}" for i in range(5)}
    assert [sum(r is one for r in asked) for one in (*links, flat)] == [1] * 6


def test_a_look_that_does_not_ask_the_browser_leaves_its_loading_unknown(monkeypatch):
    rect = Rect(0, 0, 800, 600)
    page = Node("AXWebArea", rect, rect, href="https://a.example/", web=True, ref="page")
    tab = Node("AXRadioButton", rect, rect, subrole="AXTabButton", title="A", value=True, selected=True, ref="tab")
    root = Node("AXWindow", rect, rect, kids=[tab, page], ref="window")
    app = SimpleNamespace(
        bundleURL=lambda: SimpleNamespace(path=lambda: "/Browser.app"), localizedName=lambda: "Browser",
        bundleIdentifier=lambda: "browser",
        launchDate=lambda: SimpleNamespace(timeIntervalSinceReferenceDate=lambda: 1.0))
    monkeypatch.setattr(macos, "NSRunningApplication", SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: app))
    monkeypatch.setattr(macos, "ax", SimpleNamespace(
        get=lambda *_: None, text=macos_ax.text, secure_input=lambda: False))
    monkeypatch.setattr(macos_apps, "shows_websites", lambda bundle: True)
    monkeypatch.setattr(macos_apps, "names", lambda bundle: ())
    monkeypatch.setattr(macos_read, "surfaces", list)
    monkeypatch.setattr(macos_read, "loading", lambda roots: False)
    monkeypatch.setattr(macos_read, "texts", lambda roots, deadline: 0)
    monkeypatch.setattr(macos.macos_screen, "usable", lambda window: rect)
    asked = []
    desktop = macos.MacDesktop.__new__(macos.MacDesktop)
    desktop._web = SimpleNamespace(enable=lambda pid, app: False)
    desktop._browsers = SimpleNamespace(loading=lambda *_: asked.append(1) or True)
    desktop._front = lambda: macos_read.Front(1, {}, "window", 1)
    desktop._read = lambda front, deadline: ([root], False)
    desktop._window_rect = lambda front: rect

    assert desktop.observe(loading=False).browser_loading is None and not asked
    assert desktop.observe().browser_loading is True and asked

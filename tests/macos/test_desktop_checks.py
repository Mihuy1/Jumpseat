"""What MacDesktop checks before and between inputs, against a fake accessibility and input layer.
Nothing here reads the screen or posts an event."""
from __future__ import annotations

import plistlib
import shutil
import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from jumpseat.desktop import macos, macos_ax, macos_read, plain
from jumpseat.desktop.macos_tree import Handle, Node
from jumpseat.types import (
    AppRef,
    DesktopError,
    Element,
    InvalidKeyCombo,
    Line,
    Rect,
    StaleTarget,
    Uncertain,
)

APP, OTHER = 11, 22
SPOT = Rect(10, 10, 100, 20)


class Ref:
    def __init__(self, pid=APP, **attrs):
        self.pid = pid
        self.attrs = {
            "AXPosition": SimpleNamespace(x=SPOT.x, y=SPOT.y),
            "AXSize": SimpleNamespace(width=SPOT.w, height=SPOT.h), **attrs,
        }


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


@pytest.fixture
def world(monkeypatch):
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


def test_text_goes_in_after_a_click_that_opened_another_window_of_the_app(world):
    field = element(AXValue="old")
    world.under = field.handle.ref

    def clicked():
        focus(world, field)
        world.window = 2

    world.after["click"] = clicked
    world.desktop.set_text(field, "new")
    assert world.sent == ["click", "cmd+a", "new"]


@pytest.mark.parametrize("before", ["", "old"])
def test_no_keys_when_another_app_comes_to_the_front_after_the_click(world, before):
    field = element(AXValue=before)
    world.under = field.handle.ref

    def clicked():
        focus(world, field)
        world.front = OTHER

    world.after["click"] = clicked
    with pytest.raises(Uncertain):
        world.desktop.set_text(field, "new")
    assert world.sent == ["click"]


def test_no_keys_when_a_dialog_of_the_app_takes_the_keyboard_after_the_click(world):
    field = element(AXValue="old")
    world.under = field.handle.ref

    def clicked():
        field.handle.ref.attrs["AXFocused"] = True  # still true in the window behind
        world.apps[APP].attrs["AXFocusedUIElement"] = Ref()
        world.window = 2

    world.after["click"] = clicked
    with pytest.raises(Uncertain):
        world.desktop.set_text(field, "new")
    assert world.sent == ["click"]


def test_old_text_that_stays_is_noticed(world):
    field = element(AXValue="old cats")
    focus(world, field)
    world.keeps_old = True
    with pytest.raises(Uncertain, match="old text"):
        world.desktop.set_text(field, "dogs")
    assert field.handle.ref.attrs["AXValue"] == "old catsdogs"


def test_the_caret_goes_behind_what_is_there(world):
    field, put = element("textarea", AXValue="Dear 👋"), []
    world.put = lambda ref, name, value: put.append((name, value))
    world.desktop.caret_to_end(field)
    assert put == [("AXSelectedTextRange", (7, 0))] and world.sent == []


@pytest.mark.parametrize("now, before, text, took", [
    ("dogs", "cats", "dogs", True), ("catsdogs", "cats", "dogs", False), ("dogscats", "cats", "dogs", False),
    ("1,000", "5", "1000", True), ("dogs and more", "cats", "dogs", True), ("cats", "cats", "dogs", False),
    ("cats", "cats", "cats", True), ("cats and dogs", "cats", "cats and dogs", True), (None, "cats", "dogs", False),
    ("••••", "", "dogs", False), ("👋", "", "👋", True)])
def test_what_a_field_holds_is_compared_with_what_was_typed(now, before, text, took):
    assert macos._took(now, before, text) == took


@pytest.mark.parametrize("now, before, text, status", [
    ("dogs", "cats", "dogs", "confirmed"),
    ("1,000", "5", "1000", "confirmed"),
    ("1 000", "5", "1000", "confirmed"),
    ("1.000", "5", "1000", "confirmed"),
    ("1,000", "5", "1,000", "confirmed"),
    ("1000", "5", "1,000", "confirmed"),
    ("(555) 123-4567", "", "5551234567", "confirmed"),
    ("dogs and more", "cats", "dogs", "confirmed"),
    ("cats", "cats", "cats", "confirmed"),
    ("cats and dogs", "cats", "cats and dogs", "confirmed"),
    ("👋", "", "👋", "confirmed"),
    ("hello 👋", "hello", "hello 👋", "confirmed"),
    ("hello 👋 world", "hello", "hello 👋", "confirmed"),
    ("...", "", "...", "confirmed"),
    ("!!!", "old", "!!!", "confirmed"),
    ("a•b", "", "a•b", "confirmed"),
    ("", "old", "", "confirmed"),
    ("", "", "", "confirmed"),
    ("catsdogs", "cats", "dogs", "mismatch"),
    ("dogscats", "cats", "dogs", "mismatch"),
    ("cats", "cats", "dogs", "mismatch"),
    ("cats", "cats", "cat", "mismatch"),
    ("••a", "", "a", "unavailable"),
    ("100", "", "-100", "mismatch"),
    ("1000", "", "100", "mismatch"),
    ("abc", "", "abc!", "mismatch"),
    ("hi👋", "", "hi👋👋", "mismatch"),
    ("51,000", "5", "1000", "mismatch"),
    ("1,000", "5", "2000", "mismatch"),
    ("old", "old", "", "mismatch"),
    ("", "old", "dogs", "mismatch"),
    ("👋", "", "🎉", "mismatch"),
    ("👋", "cats", "dogs", "mismatch"),
    ("hello 🎉", "hello", "hello 👋", "mismatch"),
    ("hello ", "hello", "hello 👋", "mismatch"),
    ("...", "cats", "dogs", "mismatch"),
    ("???", "", "...", "mismatch"),
    ("cats...", "cats", "...", "mismatch"),
    ("cats 👋", "cats", "👋", "mismatch"),
    ("—", "", "dogs", "mismatch"),
    ("100 $", "", "100 €", "mismatch"),
    (None, "cats", "dogs", "unavailable"),
    (None, "cats", "", "unavailable"),
    ("••••", "", "dogs", "unavailable"),
    ("••••", "••••", "dogs", "unavailable"),
    ("●●●●", "", "dogs", "unavailable"),
    ("····", "", "dogs", "unavailable"),
    ("••••", "", "••••", "unavailable"),
    ("••••", "old", "", "unavailable"),
    (object(), "cats", "dogs", "unavailable"),
])
def test_field_value_readback_distinguishes_confirmed_mismatch_and_unavailable(now, before, text, status):
    assert macos._check_value(now, before, text) == status


@pytest.mark.parametrize("before, readback, text, expected_sent, match", [
    ("cats", None, "dogs", ["cmd+a", "dogs"], "could not read back"),
    ("cats", "••••", "dogs", ["cmd+a", "dogs"], "masked"),
    ("old", None, "", ["cmd+a", "delete"], "could not read back"),
    ("old", "••••", "", ["cmd+a", "delete"], "masked"),
    ("cats", "cats", "dogs", ["cmd+a", "dogs"], "something else"),
    ("cats", "...", "dogs", ["cmd+a", "dogs"], "something else"),
    ("cats", "👋", "dogs", ["cmd+a", "dogs"], "something else"),
    ("old", "old", "", ["cmd+a", "delete"], "still has text"),
])
def test_set_text_raises_uncertain_when_value_is_unverified(world, before, readback, text, expected_sent, match):
    field = element(AXValue=before)
    focus(world, field)
    get = world.get

    def fixed_read(ref, name):
        if ref == field.handle.ref and name == "AXValue" and world.sent:
            return readback
        return get(ref, name)

    world.get = fixed_read
    with pytest.raises(Uncertain, match=match) as caught:
        world.desktop.set_text(field, text)
    assert world.sent == expected_sent
    if text:
        assert text not in str(caught.value)
    if isinstance(readback, str) and readback:
        assert readback not in str(caught.value)


@pytest.mark.parametrize("delayed", [None, "••••", "cats"])
def test_set_text_waits_for_delayed_readback_within_bound(world, delayed):
    field = element(AXValue="cats")
    focus(world, field)
    reads = 0
    get = world.get

    def delayed_read(ref, name):
        nonlocal reads
        if ref == field.handle.ref and name == "AXValue" and world.sent:
            reads += 1
            return delayed if reads < 3 else "dogs"
        return get(ref, name)

    world.get = delayed_read
    world.desktop.set_text(field, "dogs")
    assert world.sent == ["cmd+a", "dogs"]
    assert reads == 3


@pytest.mark.parametrize("before, typed, shown, expected_sent", [
    ("5", "1000", "1,000", ["cmd+a", "1000"]),
    ("", "👋", "👋", ["👋"]),
    ("", "...", "...", ["..."]),
    ("old", "", "", ["cmd+a", "delete"]),
])
def test_set_text_preserves_formatting_emoji_punctuation_and_clearing(world, before, typed, shown, expected_sent):
    field = element(AXValue=before)
    focus(world, field)
    get = world.get

    def formatted_read(ref, name):
        if ref == field.handle.ref and name == "AXValue" and world.sent:
            return shown
        return get(ref, name)

    world.get = formatted_read
    world.desktop.set_text(field, typed)
    assert world.sent == expected_sent


def test_set_text_stops_without_reading_value_if_field_becomes_secure(world):
    field = element(AXValue="old")
    focus(world, field)
    reads = []
    get = world.get

    def turn_secure():
        field.handle.ref.attrs["AXSubrole"] = "AXSecureTextField"
        field.handle.ref.attrs["AXValue"] = "super-secret"

    def tracking_read(ref, name):
        if ref == field.handle.ref and world.sent:
            reads.append(name)
        return get(ref, name)

    world.after["new"] = turn_secure
    world.get = tracking_read
    with pytest.raises(Uncertain, match="password field") as caught:
        world.desktop.set_text(field, "new")
    assert world.sent == ["cmd+a", "new"]
    assert "AXValue" not in reads
    assert "super-secret" not in str(caught.value)
    assert "new" not in str(caught.value)


@pytest.mark.parametrize("text", ["new", ""])
def test_no_keys_when_another_app_comes_to_the_front_while_selecting(world, text):
    field = element(AXValue="old")
    focus(world, field)
    world.after["AXSelectedTextRange"] = lambda: setattr(world, "front", OTHER)
    with pytest.raises(StaleTarget):
        world.desktop.set_text(field, text)
    assert world.sent == []


def test_refusal_after_the_click_is_uncertain(world):
    field = element()
    world.under = field.handle.ref

    def clicked():
        focus(world, field)
        world.secure = True

    world.after["click"] = clicked
    with pytest.raises(Uncertain):
        world.desktop.set_text(field, "new")
    assert world.sent == ["click"]


@pytest.mark.parametrize("text", ["new", ""])
def test_refusal_after_select_all_is_uncertain(world, text):
    field = element(AXValue="old")
    focus(world, field)
    world.after["cmd+a"] = lambda: setattr(world, "window", 2)
    with pytest.raises(Uncertain):
        world.desktop.set_text(field, text)
    assert world.sent == ["cmd+a"]


def test_typing_stops_when_a_password_field_takes_focus(world):
    focus(world, element())
    world.after["x" * 16] = lambda: focus(world, element(AXSubrole="AXSecureTextField"))
    with pytest.raises(Uncertain):
        world.desktop.type_text("x" * 40)
    assert world.sent == ["x" * 16]


def test_clearing_a_field_never_deletes_in_a_password_field(world):
    field = element(AXValue="old", AXSelectedText="old")
    focus(world, field)
    world.after["AXSelectedTextRange"] = lambda: focus(
        world, element(AXSubrole="AXSecureTextField")
    )
    with pytest.raises(DesktopError):
        world.desktop.set_text(field, "")
    assert world.sent == []


def test_scrolling_without_any_known_area_is_refused(world):
    world.window_ref = Ref()
    del world.window_ref.attrs["AXSize"]
    with pytest.raises(DesktopError):
        world.desktop.scroll("down", element("button"))
    assert world.sent == []


def _unverified_set_text(desktop):
    with pytest.raises(Uncertain):
        desktop.set_text(element(AXFocused=True, AXValue=None), "x")


@pytest.mark.parametrize("between", [
    lambda d: d.key("cmd+a"), lambda d: d.type_text("x"), lambda d: d.scroll("down"),
    _unverified_set_text,
])
def test_only_a_second_click_in_a_row_uses_the_mouse(world, between):
    button = element("button")
    world.under = button.handle.ref
    world.desktop.click(button)
    between(world.desktop)
    world.desktop.click(button)
    assert world.sent[-1] == "AXPress"
    world.desktop.click(button)
    assert world.sent[-1] == "click"


def test_element_of_a_covering_app_is_not_taken_for_the_front_window(world, monkeypatch):
    monkeypatch.setattr(macos_read, "walk", lambda ref, *a, **k: (
        Node("AXButton", SPOT, SPOT, title="Allow", ref=ref), False
    ))
    world.under = Ref(OTHER)
    with pytest.raises(DesktopError, match="another app"):  # its name could be private too
        world.desktop.element_at(*SPOT.center)
    # Web content can live in a helper process; its window tells whose it is.
    for ours in (Ref(), Ref(OTHER, AXWindow=world.window_ref)):
        world.under = ours
        assert world.desktop.element_at(*SPOT.center).handle.window_key == f"{APP}:1"


@pytest.fixture(scope="module")
def bundles(tmp_path_factory):
    """Folders that look like apps. Made once: macOS takes 0.1 s to look at each new one. Don't change them in a test."""
    folder = tmp_path_factory.mktemp("bundles")
    for name, app_id in {
        "Terminal": "com.apple.Terminal", "Passwords": "com.apple.Passwords",
        "Big Notes": "x.big", "Small Notes": "x.small", "Web": "x.web",
    }.items():
        contents = folder / f"{name}.app/Contents"
        contents.mkdir(parents=True)
        info = {"CFBundleIdentifier": app_id}
        if name == "Web":
            info["NSUserActivityTypes"] = ["NSUserActivityTypeBrowsingWeb"]
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    return folder


@pytest.fixture
def apps(world, monkeypatch, bundles):
    """A desktop with those apps; `world.launched` lists which of them would have started."""
    world.launched = []
    monkeypatch.setattr(macos.macos_apps, "running", list)
    monkeypatch.setattr(macos.macos_apps, "default_browser", lambda: None)
    monkeypatch.setattr(
        macos.macos_apps, "launch",
        lambda bundle, url="": world.launched.append(f"{bundle.stem} {url}".strip()) or APP
    )
    world.desktop._app_folders = (bundles,)
    return world


@pytest.mark.parametrize(("said", "app"), [
    ("terminal", AppRef("Terminal", "com.apple.Terminal")),
    ("Passwords app", AppRef("Passwords", "com.apple.Passwords")),
])
def test_an_app_name_resolves_to_the_app_that_would_open(apps, said, app):
    assert apps.desktop.resolve_app(said) == app
    assert apps.launched == []
    apps.desktop.open(app)
    apps.desktop.open(said)
    assert apps.launched == [app.name, app.name]


def test_a_website_opens_in_the_browser_that_was_given(apps, monkeypatch):
    default = []
    monkeypatch.setattr(macos.macos_apps, "open_url", lambda url: default.append(url) or True)
    web = apps.desktop.resolve_app("web")
    assert web.browser and not apps.desktop.resolve_app("terminal").browser
    apps.desktop.open("https://a.example", web)
    apps.desktop.open("https://b.example")
    assert (apps.launched, default) == (["Web https://a.example"], ["https://b.example"])


@pytest.mark.parametrize("name", ["notes", "photoshop", "", "/bin/sh", "https://example.com"])
def test_unknown_or_ambiguous_apps_do_not_resolve(apps, name):
    with pytest.raises(DesktopError):
        apps.desktop.resolve_app(name)


@pytest.mark.parametrize("app", [
    AppRef("Termina", "com.apple.Terminal"), AppRef("Terminal", "x.other"),
])
def test_only_exactly_the_resolved_app_opens(apps, app):
    with pytest.raises(DesktopError):
        apps.desktop.open(app)
    assert apps.launched == []


def test_launch_rechecks_the_cached_bundles_identity(apps, monkeypatch, bundles, tmp_path):
    catalog = macos.macos_apps
    shutil.copytree(bundles / "Terminal.app", tmp_path / "Terminal.app")
    apps.desktop._app_folders = (tmp_path,)
    monkeypatch.setattr(catalog, "time", SimpleNamespace(monotonic=lambda: 0))
    app = apps.desktop.resolve_app("Terminal")
    info = tmp_path / "Terminal.app/Contents/Info.plist"
    info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.replacement"}))
    with pytest.raises(DesktopError, match="Terminal is not installed"):
        apps.desktop.open(app)
    assert apps.launched == []


def test_folder_catalog_is_reused_while_running_apps_and_default_browser_stay_fresh(
    apps, monkeypatch, bundles, tmp_path,
):
    catalog = macos.macos_apps
    monkeypatch.setattr(catalog, "time", SimpleNamespace(monotonic=lambda: 0))
    misses = catalog._folder_entries.cache_info().misses
    assert catalog.installed([bundles])["Terminal"] == bundles / "Terminal.app"
    elsewhere = tmp_path / "outside" / "Terminal.app"
    monkeypatch.setattr(catalog, "running", lambda: [elsewhere])
    monkeypatch.setattr(catalog, "default_browser", lambda: elsewhere)
    refreshed = catalog.installed([bundles])
    assert refreshed["Terminal"] == refreshed["default browser"] == elsewhere
    assert catalog._folder_entries.cache_info().misses == misses + 1


def test_an_app_is_found_by_what_it_calls_itself(apps, tmp_path):
    """Brave Browser.app calls itself Brave, and so does everybody."""
    contents = tmp_path / "Brave Browser.app/Contents"
    contents.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.brave", "CFBundleName": "Brave"}))
    apps.desktop._app_folders = (tmp_path,)
    assert apps.desktop.resolve_app("brave").name == "Brave Browser"


@pytest.mark.parametrize("app_id, agrees, sent", [
    ("com.google.Chrome", True, ["quit"]), ("com.google.Chrome", False, ["quit", "cmd+q"]),
    ("com.apple.finder", True, ["cmd+q"])])
def test_quitting_does_not_depend_on_holding_the_keys(world, monkeypatch, app_id, agrees, sent):
    app = SimpleNamespace(bundleIdentifier=lambda: app_id, terminate=lambda: world.sent.append("quit") or agrees)
    monkeypatch.setattr(macos, "NSRunningApplication", SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: app))
    world.desktop.key("Command+Q")
    assert world.sent == sent


@pytest.mark.parametrize("combo, match", [
    ("word", "unknown key 'word' in 'word'"),
    ("bogus+a", "unknown modifier 'bogus' in 'bogus+a'"),
])
def test_invalid_key_combo_preserves_diagnostic_without_tool_advice_or_keys(world, combo, match):
    with pytest.raises(InvalidKeyCombo) as raised:
        world.desktop.key(combo)
    assert isinstance(raised.value, DesktopError)
    assert match in str(raised.value)
    assert "For a word" not in str(raised.value)
    assert "use type" not in str(raised.value)
    assert world.sent == []


def test_type_keys_invalid_char_is_not_invalid_key_combo(world):
    with pytest.raises(DesktopError) as raised:
        world.desktop.type_keys("é")
    assert not isinstance(raised.value, InvalidKeyCombo)
    assert world.sent == []


def test_a_view_the_app_drew_is_a_button_when_it_takes_a_press_and_text_when_not(monkeypatch):
    def node(role, y, *kids, **attrs):
        rect = Rect(0, y, 200, 100)
        return Node(role, rect, rect, kids=list(kids), **attrs)

    root = node("AXWindow", 0,
                node("AXHeading", 0, title="New Episodes"),
                node("AXGroup", 100, node("AXGenericElement", 100, desc="Biggest Stories", ref=["AXPress"])),
                node("AXGroup", 200, node("AXGenericElement", 200, desc="3 left", ref=["AXShowMenu"])))
    monkeypatch.setattr(macos_read, "ax", SimpleNamespace(actions=lambda ref: ref))
    macos_read._find_pressable(root, float("inf"))
    assert [(e.role, e.name) for e in plain.read([root], browser=False).elements] == [
        ("text", "New Episodes"), ("button", "Biggest Stories"), ("text", "3 left")]


@pytest.mark.parametrize("now, clicked", [("Jumpseat", True), ("semma", False)])
def test_a_row_is_known_again_when_its_text_counts_as_a_button_now(world, monkeypatch, now, clicked):
    """VS Code's folders: when the screen was read, there was no time left to ask what can be pressed."""
    ref = Ref(AXRole="AXRow")

    def row(name, pressable):
        text = Node("AXStaticText", SPOT, SPOT, value=name)
        return Node("AXRow", SPOT, SPOT, ref=ref, kids=[
            Node("AXGroup", SPOT, SPOT, desc=f"~/{name}", pressable=pressable, kids=[text])])

    [seen] = [e for e in plain.read([row("Jumpseat", False)], browser=False).elements if e.role == "row"]
    assert seen.name == "Jumpseat"
    seen.handle.window_key = f"{APP}:1"
    world.under = Ref(AXRole="AXStaticText", AXParent=Ref(AXRole="AXGroup", AXParent=ref))
    monkeypatch.setattr(macos_read, "walk", lambda *a, **k: (row(now, True), False))
    if clicked:
        world.desktop.click(seen)
    else:
        with pytest.raises(StaleTarget):
            world.desktop.click(seen)
    assert bool(world.sent) is clicked


def test_the_window_is_read_with_its_outline_and_areas(world, monkeypatch):
    link = Node("AXLink", Rect(20, 20, 100, 20), Rect(20, 20, 100, 20), title="Home")
    root = Node("AXWindow", Rect(0, 0, 800, 600), Rect(0, 0, 800, 600), title="Notes", kids=[link])
    monkeypatch.setattr(macos.MacDesktop, "_read", lambda self, front, deadline: ([root], False))
    monkeypatch.setattr(macos, "NSRunningApplication", SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: None))
    monkeypatch.setattr(world.desktop._web, "enable", lambda pid, app: False)
    monkeypatch.setattr(world, "text", lambda value: str(value or ""), raising=False)

    seen = world.desktop.observe()

    assert [(e.id, e.name, e.handle.window_key) for e in seen.elements] == [(1, "Home", f"{APP}:1")]
    assert seen.outline == (Line(1),)
    assert [a.name for a in seen.areas] == ["main content"]


def test_quit_rejects_a_renamed_copy_with_the_same_bundle_id(world, monkeypatch):
    running = SimpleNamespace(processIdentifier=lambda: OTHER, bundleIdentifier=lambda: "test.slack",
                              bundleURL=lambda: SimpleNamespace(path=lambda: "/Applications/Other.app"),
                              terminate=lambda: world.send("quit") or True)
    monkeypatch.setattr(world.desktop, "_instances", lambda app: [running])
    with pytest.raises(DesktopError):
        world.desktop.quit(AppRef("Slack", "test.slack"))
    assert not world.sent

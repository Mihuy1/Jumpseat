"""Setting sliders and typing without a field, against the fake layer of test_desktop_checks."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from test_desktop_checks import APP, OTHER, SPOT, Ref, element, focus, world  # noqa: F401

from jumpseat.desktop import macos, macos_read
from jumpseat.desktop.macos_tree import Handle
from jumpseat.types import (
    DesktopError,
    Element,
    Rect,
    Stopped,
    Uncertain,
)


class Slider:
    """Behaves like one kind of slider. `sets`: the value can be written; `step`: what one press does;
    `track`: a click on it works."""

    def __init__(self, world, monkeypatch, value=30.0,  # noqa: F811
                 low=0.0, high=100.0, *, sets=False, step=0.0, track=False,
                 rect=SPOT, parent=None):
        self.world, self.sets, self.step, self.track, self.rect = world, sets, step, track, rect
        self.low, self.high = low, high
        limits = {} if low is None else {"AXMinValue": low, "AXMaxValue": high}
        self.ref = Ref(AXRole="AXSlider", AXValue=value, **limits)
        self.ref.attrs["AXPosition"] = SimpleNamespace(x=rect.x, y=rect.y)
        self.ref.attrs["AXSize"] = SimpleNamespace(width=rect.w, height=rect.h)
        if parent:
            self.ref.attrs["AXParent"] = parent
            parent.attrs["AXChildren"] = [self.ref, *parent.attrs.get("AXChildren", [])]
        self.presses, self.clicks, self.meanwhile = 0, [], lambda n: None
        world.settable = lambda ref, name: True
        world.actions = lambda ref: ["AXIncrement", "AXDecrement"]
        world.put, world.perform, world.click = self.put, self.perform, self.click
        monkeypatch.setattr(macos_read, "ax", world)
        world.text = lambda value: value if isinstance(value, str) else ""
        self.element = Element(1, "slider", "Volume", rect, handle=Handle(
            self.ref, rect, rect.center, "Volume", window_key=f"{APP}:1"))

    @property
    def value(self):
        return self.ref.attrs["AXValue"]

    def move(self, value):
        low, high = (-1e9, 1e9) if self.low is None else (self.low, self.high)
        self.ref.attrs["AXValue"] = min(max(value, low), high)

    def put(self, ref, name, value):
        if self.sets:
            self.move(value)
        return 0  # Chromium says yes and does nothing

    def perform(self, ref, action, timeout):
        self.presses += 1
        self.meanwhile(self.presses)
        if self.step:
            self.move(self.value + (self.step if action == "AXIncrement" else -self.step))
        return 0

    def click(self, x, y, count, stop, recheck):
        recheck()
        self.clicks.append((x, y))
        if self.track:
            r = self.rect if self.rect.w != self.rect.h else self.world.frame(self.ref.attrs["AXParent"])
            part = (x - r.x) / r.w if r.w > r.h else 1 - (y - r.y) / r.h
            self.move(self.low + part * (self.high - self.low))


@pytest.mark.parametrize("to", [75, 0])
def test_a_slider_that_takes_a_value(world, monkeypatch, to):  # noqa: F811
    s = Slider(world, monkeypatch, sets=True)
    assert world.desktop.set_slider(s.element, to) == to and s.presses == 0 and s.clicks == []


@pytest.mark.parametrize("step, to, ends", [(5, 75, 75), (10, 74, 70), (1, 3, 3)])
def test_a_slider_that_only_takes_steps(world, monkeypatch, step, to, ends):  # noqa: F811
    s = Slider(world, monkeypatch, step=step)
    s.track = False
    assert world.desktop.set_slider(s.element, to) == ends


@pytest.mark.parametrize("rect", [Rect(10, 10, 300, 20), Rect(10, 10, 20, 300)])
@pytest.mark.parametrize("part", [0.2])
def test_a_slider_that_only_takes_the_mouse(world, monkeypatch, rect, part):  # noqa: F811
    s = Slider(world, monkeypatch, 60.0, 0.0, 1432.0, track=True, rect=rect)
    assert world.desktop.set_slider(s.element, 1432 * part) == pytest.approx(1432 * part, abs=8)
    assert 1 <= len(s.clicks) <= 3


@pytest.mark.parametrize("beside, clicked", [([], True), (["button"], False)])
def test_a_knob_is_moved_on_the_track_it_lies_in(world, monkeypatch, beside, clicked):  # noqa: F811
    track = Ref(AXRole="AXGroup", AXChildren=beside)
    track.attrs["AXPosition"], track.attrs["AXSize"] = SimpleNamespace(x=10, y=16), SimpleNamespace(width=300, height=8)
    s = Slider(world, monkeypatch, track=True, rect=Rect(90, 10, 20, 20), parent=track)
    if clicked:
        assert world.desktop.set_slider(s.element, 75) == pytest.approx(75, abs=1)
    else:  # a click beside it could hit something else
        assert world.desktop.set_slider(s.element, 75) == 30
    assert bool(s.clicks) is clicked


def test_a_slider_that_never_moves_is_reported_where_it_is(world, monkeypatch):  # noqa: F811
    s = Slider(world, monkeypatch)
    assert world.desktop.set_slider(s.element, 75) == 30 and s.presses == 1 and len(s.clicks) == 1


def test_another_window_in_the_middle_ends_the_steps(world, monkeypatch):  # noqa: F811
    s = Slider(world, monkeypatch, step=1)
    s.meanwhile = lambda n: setattr(world, "front", OTHER) if n == 10 else None
    with pytest.raises(Uncertain):
        world.desktop.set_slider(s.element, 75)
    assert s.presses == 10


def test_esc_in_the_middle_ends_the_steps(world, monkeypatch):  # noqa: F811
    s = Slider(world, monkeypatch, step=1)
    s.meanwhile = lambda n: world.desktop.stop.stop("esc") if n == 10 else None
    with pytest.raises(Stopped):
        world.desktop.set_slider(s.element, 75)
    assert s.presses == 10


class Incrementor:
    """Simulates a Chromium <input type=number> (web=True) or native NSStepper (web=False)."""

    def __init__(self, world, monkeypatch, value="", low=None, high=None, *,  # noqa: F811
                 web=True, name="What is your age?", settable=True,
                 accepts_str=True, accepts_float=False, accepts_type=True,
                 can_focus=True, step=0.0, clamp=None, reject=False, subrole=""):
        self.world = world
        self.low, self.high = low, high
        self.settable, self.accepts_str, self.accepts_float = settable, accepts_str, accepts_float
        self.accepts_type, self.can_focus, self.step = accepts_type, can_focus, step
        self.clamp, self.reject = clamp, reject
        limits = {"AXMinValue": 0, "AXMaxValue": 0} if low is None else {"AXMinValue": low, "AXMaxValue": high}
        self.ref = Ref(AXRole="AXIncrementor", AXValue=value, **limits)
        if web:
            self.ref.attrs["AXWindow"] = world.window_ref
        if subrole:
            self.ref.attrs["AXSubrole"] = subrole
        self.ref.attrs["AXPosition"] = SimpleNamespace(x=SPOT.x, y=SPOT.y)
        self.ref.attrs["AXSize"] = SimpleNamespace(width=140, height=22)
        self.puts, self.presses, self.clicks, self.typed = [], 0, [], []
        world.settable = lambda ref, attr: self.settable if attr == "AXValue" else True
        world.actions = lambda ref: ["AXIncrement", "AXDecrement", "AXPress"]
        world.put, world.perform, world.click = self.put, self.perform, self.click
        world.type_chunk = self.type_chunk
        world.press = self.press
        world.under = self.ref
        world.desktop._layout = macos.parse_combo.__defaults__[0]
        monkeypatch.setattr(macos_read, "ax", world)
        world.text = lambda v: v if isinstance(v, str) else ""
        self.element = Element(
            1, "slider", name, Rect(10, 10, 140, 22),
            value="" if value == "" else str(value), page=web, low=low, high=high,
            handle=Handle(self.ref, Rect(10, 10, 140, 22), (80, 21), name, web=web, window_key=f"{APP}:1"),
        )

    def _apply(self, num: float) -> None:
        if self.reject:
            self.ref.attrs["AXValue"] = ""
            return
        if self.clamp is not None:
            num = min(max(num, self.clamp[0]), self.clamp[1])
        self.ref.attrs["AXValue"] = float(num)

    def put(self, ref, attr, value):
        self.puts.append((attr, value))
        if attr == "AXFocused" and value is True and self.can_focus:
            self.world.apps[self.world.front].attrs["AXFocusedUIElement"] = ref
            ref.attrs["AXFocused"] = True
            return 0
        if attr == "AXSelectedTextRange":
            raw = ref.attrs.get("AXValue")
            text = "" if raw in (None, "") else str(int(raw) if isinstance(raw, float) and raw == int(raw) else raw)
            ref.attrs["AXSelectedText"] = text[: value[1]]
            return 0
        if attr == "AXValue":
            ok_str = isinstance(value, str) and self.accepts_str
            ok_num = isinstance(value, (int, float)) and not isinstance(value, bool) and self.accepts_float
            if ok_str or ok_num:
                self._apply(float(value))
        return 0

    def press(self, key, stop):
        self.world.send("cmd+a")

    def type_chunk(self, chunk, stop):
        self.typed.append(chunk)
        if self.accepts_type:
            self._apply(float(chunk))
        self.world.send(chunk)

    def perform(self, ref, action, timeout):
        self.presses += 1
        if self.step and isinstance(ref.attrs.get("AXValue"), (int, float)):
            delta = self.step if action == "AXIncrement" else -self.step
            self._apply(float(ref.attrs["AXValue"]) + delta)
        return 0

    def click(self, x, y, count, stop, recheck):
        recheck()
        self.clicks.append((x, y))


@pytest.mark.parametrize("initial, to, expected_str", [
    ("", 25.0, "25"), ("", 0.0, "0"), ("", -12.5, "-12.5"), (42.0, 99.0, "99"),
])
def test_web_numeric_input_uses_string_axvalue(world, monkeypatch, initial, to, expected_str):  # noqa: F811
    n = Incrementor(world, monkeypatch, value=initial)
    assert world.desktop.set_slider(n.element, to) == to
    assert ("AXValue", expected_str) in n.puts
    assert n.clicks == [] and n.presses == 0 and n.typed == []


def test_web_numeric_input_bounded_and_clamped(world, monkeypatch):  # noqa: F811
    n = Incrementor(world, monkeypatch, value=30.0, low=18.0, high=89.0, clamp=(18.0, 50.0))
    assert world.desktop.set_slider(n.element, 99.0) == 50.0
    assert n.clicks == [] and n.presses == 0


def test_web_numeric_input_already_at_target_sends_nothing(world, monkeypatch):  # noqa: F811
    n = Incrementor(world, monkeypatch, value=25.0)
    assert world.desktop.set_slider(n.element, 25.0) == 25.0
    assert n.puts == [] and n.typed == [] and n.presses == 0


@pytest.mark.parametrize("initial, to, expected", [("", 25.0, "25"), (42.0, 25.0, "25")])
def test_web_numeric_input_falls_back_to_focus_and_typing(world, monkeypatch, initial, to, expected):  # noqa: F811
    n = Incrementor(world, monkeypatch, value=initial, accepts_str=False, accepts_type=True)
    assert world.desktop.set_slider(n.element, to) == to
    assert n.typed == [expected] and n.clicks == [] and n.presses == 0


def test_web_numeric_input_staying_empty_raises_uncertain(world, monkeypatch):  # noqa: F811
    n = Incrementor(world, monkeypatch, value="", reject=True)
    with pytest.raises(Uncertain, match="still empty"):
        world.desktop.set_slider(n.element, 25.0)


def test_incrementor_refuses_track_percentage_with_nothing_sent(world, monkeypatch):  # noqa: F811
    for web in (True, False):
        n = Incrementor(world, monkeypatch, value="", web=web)
        with pytest.raises(DesktopError, match="no track"):
            world.desktop.set_slider(n.element, 0.5, share=True)
        assert n.puts == [] and n.clicks == [] and n.typed == []


def test_aria_spinbutton_falls_through_to_steps_without_track_click(world, monkeypatch):  # noqa: F811
    n = Incrementor(
        world, monkeypatch, value=5.0, low=0.0, high=10.0,
        accepts_str=False, can_focus=False, step=1.0,
    )
    assert world.desktop.set_slider(n.element, 8.0) == 8.0
    assert n.presses == 3 and n.clicks == [] and n.typed == []


def test_native_stepper_preserves_float_axvalue_and_never_types(world, monkeypatch):  # noqa: F811
    n = Incrementor(world, monkeypatch, value=10.0, web=False, accepts_str=False, accepts_float=True)
    assert world.desktop.set_slider(n.element, 25.0) == 25.0
    assert ("AXValue", 25.0) in n.puts
    assert n.typed == [] and n.clicks == []


def test_web_numeric_input_refuses_secure_field_and_secure_input(world, monkeypatch):  # noqa: F811
    sec = Incrementor(world, monkeypatch, value="", subrole="AXSecureTextField")
    with pytest.raises(DesktopError, match="password"):
        world.desktop.set_slider(sec.element, 25.0)
    assert sec.puts == [] and sec.typed == []

    n = Incrementor(world, monkeypatch, value="", settable=False)
    world.secure = True
    with pytest.raises(DesktopError, match="password"):
        world.desktop.set_slider(n.element, 25.0)
    assert n.typed == []


# Letters without a field

@pytest.fixture
def keys(world, monkeypatch):  # noqa: F811
    names = {8: "c", 15: "r", 0: "a"}
    monkeypatch.setattr(world, "press", lambda key, stop: world.send(names[key.code] + ("^" if key.flags else "")))
    world.desktop._layout = macos.parse_combo.__defaults__[0]
    return world


def test_letters_are_real_key_presses(keys):
    keys.desktop.type_keys("cRa")
    assert keys.sent == ["c", "r^", "a"]


def test_a_character_without_a_key_sends_nothing(keys):
    with pytest.raises(DesktopError):
        keys.desktop.type_keys("ca漢")
    assert keys.sent == []


@pytest.mark.parametrize("happens", [
    lambda w: focus(w, element()), lambda w: focus(w, element(AXSubrole="AXSecureTextField")),
    lambda w: setattr(w, "front", OTHER), lambda w: setattr(w, "window", 2), lambda w: setattr(w, "secure", True),
])
def test_letters_stop_when_the_keyboard_goes_elsewhere(keys, happens):
    keys.desktop._seen_window = f"{APP}:1"
    keys.after["c"] = lambda: happens(keys)
    with pytest.raises(Uncertain):
        keys.desktop.type_keys("cra")
    assert keys.sent == ["c"]
    keys.sent.clear()
    keys.desktop._seen_window = f"{APP}:1"
    with pytest.raises(DesktopError):
        keys.desktop.type_keys("cra")
    assert keys.sent == []

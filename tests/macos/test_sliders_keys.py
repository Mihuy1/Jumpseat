"""Setting sliders and typing without a field, against the fake layer of test_desktop_checks."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from test_desktop_checks import APP, OTHER, SPOT, Ref, element, focus, world  # noqa: F401

from openskydive.desktop import macos, macos_read
from openskydive.desktop.macos_tree import Handle
from openskydive.types import (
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

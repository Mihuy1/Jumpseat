"""Focus, pointer, and control state checks against fake accessibility and input."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from test_desktop_checks import OTHER, SPOT, Ref, element, focus, world  # noqa: F401

from jumpseat.desktop import macos_read
from jumpseat.types import StaleTarget, Stopped, Uncertain


def test_same_window_focus_change_while_reading_value_stops_input(world):  # noqa: F811
    field = element(AXValue="", AXFocused=True)
    focus(world, field)
    get = world.get

    def read(ref, attr):
        if ref == field.handle.ref and attr == "AXValue":
            focus(world, element())
        return get(ref, attr)

    world.get = read
    with pytest.raises(StaleTarget, match="keyboard"):
        world.desktop.set_text(field, "new")
    assert world.sent == []


@pytest.mark.parametrize(("selected", "text"), [(False, "new"), (True, ""), (True, "new")])
def test_same_window_focus_change_during_selection_stops_input(world, selected, text):  # noqa: F811
    field = element(AXValue="old", AXSelectedText="old" if selected else "", AXFocused=True)
    focus(world, field)
    other = element(AXValue="keep")
    world.after["AXSelectedTextRange"] = lambda: focus(world, other)

    with pytest.raises(StaleTarget, match="keyboard"):
        world.desktop.set_text(field, text)
    assert world.sent == []
    assert other.handle.ref.attrs["AXValue"] == "keep"


@pytest.mark.parametrize("text", ["new", ""])
def test_same_window_focus_change_after_select_all_is_uncertain(world, text):  # noqa: F811
    field = element(AXValue="old")
    focus(world, field)
    world.after["cmd+a"] = lambda: focus(world, element())

    with pytest.raises(Uncertain, match="keyboard"):
        world.desktop.set_text(field, text)
    assert world.sent == ["cmd+a"]


def test_same_window_focus_drift_after_first_chunk_is_uncertain(world):  # noqa: F811
    field = element(AXValue="")
    focus(world, field)
    world.after["x" * 16] = lambda: focus(world, element())

    with pytest.raises(Uncertain, match="keyboard"):
        world.desktop.set_text(field, "x" * 40)
    assert world.sent == ["x" * 16]


def test_same_window_focus_drift_during_append_is_uncertain(world):  # noqa: F811
    focus(world, element())
    world.after["x" * 16] = lambda: focus(world, element())

    with pytest.raises(Uncertain, match="keyboard"):
        world.desktop.type_text("x" * 40)
    assert world.sent == ["x" * 16]


def test_stop_after_first_chunk_propagates(world):  # noqa: F811
    field = element(AXValue="")
    focus(world, field)
    world.after["x" * 16] = world.desktop.stop.stop

    with pytest.raises(Stopped):
        world.desktop.set_text(field, "x" * 40)
    assert world.sent == ["x" * 16]


@pytest.mark.parametrize("child", [False, True])
def test_mouse_fallback_refuses_a_control_uncovered_by_hover(world, child):  # noqa: F811
    target = element("button")
    target.handle.ref.attrs["AXRole"] = "AXButton"
    world.under = target.handle.ref
    neighbor = Ref(AXRole="AXButton", AXParent=target.handle.ref if child else None)
    click = world.click

    def redirected(*args):
        world.under = neighbor
        click(*args)

    world.click = redirected
    world.desktop.click(target)
    with pytest.raises(StaleTarget, match="pointer"):
        world.desktop.click(target)
    assert world.sent == ["AXPress"]


def test_mouse_fallback_accepts_a_passive_child(world):  # noqa: F811
    target = element("button")
    world.under = Ref(AXRole="AXStaticText", AXParent=target.handle.ref)
    world.actions = lambda ref: []
    world.desktop.click(target)
    assert world.sent == ["click"]


def test_set_text_refuses_hover_redirect_before_clicking(world):  # noqa: F811
    field = element(AXValue="")
    world.under = field.handle.ref
    click = world.click

    def redirected(*args):
        world.under = Ref(AXRole="AXButton")
        click(*args)

    world.click = redirected
    with pytest.raises(StaleTarget, match="pointer"):
        world.desktop.set_text(field, "new")
    assert world.sent == []


@pytest.mark.parametrize(("role", "ax_role", "value", "selected", "state"), [
    ("checkbox", "AXCheckBox", 1, None, True),
    ("checkbox", "AXCheckBox", "0", None, False),
    ("checkbox", "AXCheckBox", 2, None, None),
    ("checkbox", "AXCheckBox", None, None, None),
    ("radio", "AXRadioButton", 1, None, True),
    ("tab", "AXRadioButton", 1, False, True),
    ("tab", "AXRadioButton", None, True, True),
    ("tab", "AXRadioButton", None, False, False),
    ("tab", "AXRadioButton", None, None, None),
])
def test_control_state_reads_only_the_target(world, role, ax_role, value, selected, state):  # noqa: F811
    target = element(role, AXTitle="It", AXValue=value, AXSelected=selected)
    target.handle.ref.attrs.update(AXRole=ax_role, AXSubrole="AXTabButton" if role == "tab" else "")
    get_many = world.get_many
    reads = []

    def read(ref, names):
        reads.append(ref)
        return get_many(ref, names)

    world.get_many = read
    assert world.desktop.control_state(target) is state
    assert reads == [target.handle.ref]
    assert world.sent == []


@pytest.mark.parametrize("changed", ["front", "window", "role", "name", "id", "position", "gone"])
def test_control_state_is_unknown_when_identity_is_uncertain(world, changed):  # noqa: F811
    target = element("checkbox", AXTitle="It", AXValue=1, AXIdentifier="toggle")
    target.native_id = "toggle"
    attrs = target.handle.ref.attrs
    attrs.update(AXRole="AXCheckBox", AXWindow=world.window_ref)
    if changed == "front":
        world.window = 2
    elif changed == "window":
        attrs["AXWindow"] = Ref()
    elif changed == "role":
        attrs["AXRole"] = "AXRadioButton"
    elif changed == "name":
        attrs["AXTitle"] = "Something else"
    elif changed == "id":
        attrs["AXIdentifier"] = "different"
    elif changed == "position":
        attrs["AXPosition"] = SimpleNamespace(x=SPOT.x + 50, y=SPOT.y)
    else:
        attrs.clear()
    assert world.desktop.control_state(target) is None


def test_control_state_accepts_native_tab_without_subrole(world):  # noqa: F811
    target = element("tab", AXTitle="It", AXValue=0, AXParent=Ref(AXRole="AXTabGroup"))
    target.handle.ref.attrs["AXRole"] = "AXRadioButton"
    assert world.desktop.control_state(target) is False


def test_web_checkbox_without_a_window_cannot_be_read_or_pressed(world):  # noqa: F811
    target = element("checkbox", AXTitle="It", AXValue=1, AXWindow=world.window_ref)
    target.handle.web = True
    attrs = target.handle.ref.attrs
    attrs["AXRole"] = "AXCheckBox"
    assert world.desktop.control_state(target) is True
    del attrs["AXWindow"]  # Chrome keeps the other attributes available in a background tab.
    assert world.desktop.control_state(target) is None
    with pytest.raises(StaleTarget, match="not in a window"):
        world.desktop.click(target)
    assert world.sent == []
    target.handle.web = False
    assert world.desktop.control_state(target) is True
    world.desktop.click(target)
    assert world.sent == ["AXPress"]


def test_visual_double_click_rechecks_after_hover(world):  # noqa: F811
    target = element("button")
    target.handle.ref.attrs["AXRole"] = "AXButton"
    world.under = target.handle.ref
    click = world.click

    def redirected(*args):
        world.under = Ref(AXRole="AXButton")
        click(*args)

    world.click = redirected
    with pytest.raises(StaleTarget, match="pointer"):
        world.desktop.click_at(*SPOT.center, count=2, window_key=target.handle.window_key, target=target)
    assert world.sent == []


@pytest.mark.parametrize("works", [True, False])
def test_a_field_that_takes_no_focus_is_pressed_before_the_mouse_is_tried(world, works):  # noqa: F811
    """In Apple Podcasts the hit test names another control for the search field."""
    field = element(AXValue="", AXPressable=True)
    world.under = Ref(AXRole="AXButton")
    if works:
        world.after["AXPress"] = lambda: focus(world, field)
        world.desktop.set_text(field, "new")
        assert world.sent == ["AXPress", "new"]
    else:  # the mouse is refused, but "nothing was done" would no longer be true
        with pytest.raises(Uncertain, match="pointer"):
            world.desktop.set_text(field, "new")
        assert world.sent == ["AXPress"]


def test_clicking_a_field_presses_it_only_when_the_hit_test_alone_refuses(world, monkeypatch):  # noqa: F811
    field = element(AXPressable=True)
    field.handle.press = False  # as for every text field
    world.under = Ref(AXRole="AXButton")
    world.after["AXPress"] = lambda: focus(world, field)
    world.desktop.click(field)
    assert world.sent == ["AXPress"]

    world.under = Ref(OTHER)
    monkeypatch.setattr(macos_read, "surfaces", lambda: [macos_read.Surface(OTHER, 5, 0, SPOT)])
    with pytest.raises(StaleTarget, match="covers"):
        world.desktop.click(field)
    assert world.sent == ["AXPress"]

"""Old values written by code for cloud models: checkboxes, switches, option buttons, sliders and dropdowns."""
import json
from dataclasses import replace

import pytest
from fake import FakeDesktop, Watched, call, click, el, finish, last, run, screen

from jumpseat.agent.memory import Memory
from jumpseat.agent.prompt import SYSTEM
from jumpseat.types import Line

HOST = "model.test"


def _log_results(runs):
    lines = max(runs.glob("*.jsonl")).read_text().splitlines()
    return "\n".join(r.get("text", "") for line in lines if (r := json.loads(line))["kind"] == "result")


def _told(r):
    return r.model.messages[1]["content"]


def test_slider_checkbox_radio_and_dropdown_record_old_values_for_cloud(runs):
    # 1. Slider: Margin 0.6 -> 0, ending with its last Action
    memory = Memory()
    slider = el(1, "slider", "Margin", value="0.6", low=0.0, high=2.0)
    r1 = run(FakeDesktop(screen(slider)), last(call("set_slider", id=1, value="0")),
             request="set margin to 0", memory=memory, tmp=runs, host=HOST)
    assert r1.outcome.status == "done"
    assert "from 0.6" not in r1.outcome.message
    assert "Set “Margin” to 0 from 0.6" in _log_results(runs)
    # Cloud system prompt tells the model that Jumpseat's recorded line counts if it disagrees.
    system = r1.model.messages[0]["content"]
    assert "from" in system and "counts" in system

    # Next Request gets the old value in <earlier_request>
    r2 = run(FakeDesktop(screen(replace(slider, value="0"))), finish(),
             request="change it back", memory=memory, tmp=runs, host=HOST)
    assert "Set “Margin” to 0 from 0.6" in _told(r2)

    # 2. Checkbox / switch via set_checked: off -> on (seen both within Request and in next Request)
    box = el(1, "checkbox", "Dark mode", checked=False, handle="box")
    box_on = replace(box, checked=True)
    r3 = run(FakeDesktop(screen(box), {("click", "Dark mode"): screen(box_on)}),
             call("set_checked", id=1, checked=True), finish(),
             request="turn on dark mode", memory=memory, tmp=runs, host=HOST)
    assert r3.outcome.status == "done"
    assert "from off" not in r3.outcome.message
    assert "Set “Dark mode” to on from off" in r3.model.prompts[1]
    assert "Set “Dark mode” to on from off" in _log_results(runs)
    r4 = run(FakeDesktop(screen(box_on)), finish(), request="undo", memory=memory, tmp=runs, host=HOST)
    assert "Set “Dark mode” to on from off" in _told(r4)

    # 3. Option button (radio) in its own group, alongside another group on the same screen
    light = el(1, "radio", "Light", checked=True, context="Appearance", handle="light")
    dark = el(2, "radio", "Dark", checked=False, context="Appearance", handle="dark")
    small = el(3, "radio", "Small", checked=True, context="Text size", handle="small")
    large = el(4, "radio", "Large", checked=False, context="Text size", handle="large")
    before_radio = screen(light, dark, small, large)
    after_radio = screen(replace(light, checked=False), replace(dark, checked=True), small, large)
    r5 = run(FakeDesktop(before_radio, {("click", "Dark"): after_radio}),
             click(2), finish(), request="pick dark", memory=memory, tmp=runs, host=HOST)
    assert r5.outcome.status == "done"
    assert "from “Light”" not in r5.outcome.message
    assert "Set “Appearance” to “Dark” from “Light”" in r5.model.prompts[1]
    assert "Set “Appearance” to “Dark” from “Light”" in _log_results(runs)
    r6 = run(FakeDesktop(after_radio), finish(), request="change it back", memory=memory, tmp=runs, host=HOST)
    assert "Set “Appearance” to “Dark” from “Light”" in _told(r6)

    # 4. Dropdown via select_option: English -> Svenska
    dd = el(1, "combobox", "Language", value="English", handle="lang")
    menu = screen(el(2, "menuitem", "English"), el(3, "menuitem", "Svenska"), menu_items=2)
    after_dd = screen(replace(dd, value="Svenska"))
    r7 = run(FakeDesktop(screen(dd), {("click", "Language"): menu, ("click", "Svenska"): after_dd}),
             call("select_option", id=1, value="Svenska"), finish(),
             request="switch to Swedish", memory=memory, tmp=runs, host=HOST)
    assert r7.outcome.status == "done"
    assert "from “English”" not in r7.outcome.message
    assert "Set “Language” to “Svenska” from “English”" in r7.model.prompts[1]
    assert "Set “Language” to “Svenska” from “English”" in _log_results(runs)
    r8 = run(FakeDesktop(after_dd), finish(), request="change it back", memory=memory, tmp=runs, host=HOST)
    assert "Set “Language” to “Svenska” from “English”" in _told(r8)


def test_radio_group_found_from_outline_container_without_context(runs):
    light = el(1, "radio", "Light", checked=True, handle="light")
    dark = el(2, "radio", "Dark", checked=False, handle="dark")
    small = el(3, "radio", "Small", checked=True, handle="small")
    large = el(4, "radio", "Large", checked=False, handle="large")
    outline = (
        Line(kind="group", name="Theme", lines=(Line(1), Line(2))),
        Line(kind="group", name="Size", lines=(Line(3), Line(4))),
    )
    before = replace(screen(light, dark, small, large), outline=outline)
    after = replace(screen(replace(light, checked=False), replace(dark, checked=True), small, large), outline=outline)
    r = run(FakeDesktop(before, {("click", "Dark"): after}), click(2), finish(), tmp=runs, host=HOST)
    assert "Set “Theme” to “Dark” from “Light”" in r.model.prompts[1]
    assert "from “Light”" not in r.outcome.message


def test_set_checked_many_records_old_value_only_for_changed_boxes(runs):
    memory = Memory()
    a = el(1, "checkbox", "Notifications", checked=False, handle="a")
    b = el(2, "checkbox", "Sounds", checked=True, handle="b")
    c = el(3, "checkbox", "Badges", checked=False, handle="c")
    step1 = screen(replace(a, checked=True), b, c)
    step2 = screen(replace(a, checked=True), b, replace(c, checked=True))
    desktop = FakeDesktop(screen(a, b, c), {("click", "Notifications"): step1, ("click", "Badges"): step2})
    picks = [{"id": 1, "title": "Notifications"}, {"id": 2, "title": "Sounds"}, {"id": 3, "title": "Badges"}]
    r1 = run(desktop, call("set_checked_many", targets=picks, checked=True), finish(),
             request="turn them all on", memory=memory, tmp=runs, host=HOST)
    assert r1.outcome.status == "done"
    assert r1.outcome.message == "Set “Notifications” and “Badges” to on. “Sounds” was already on."
    expected = "Set “Notifications” and “Badges” to on from off. “Sounds” was already on"
    assert expected in r1.model.prompts[1]
    assert expected in _log_results(runs)
    r2 = run(FakeDesktop(step2), finish(), request="change back", memory=memory, tmp=runs, host=HOST)
    assert expected in _told(r2)


def test_old_value_omitted_when_unreadable_or_unconfirmed(runs):
    # Slider with unreadable old value
    no_val = el(1, "slider", "Margin", value=None, low=0.0, high=2.0)
    r1 = run(FakeDesktop(screen(no_val)), call("set_slider", id=1, value="0"), finish(), tmp=runs, host=HOST)
    assert " from " not in r1.model.prompts[1]

    # Slider whose change could not be confirmed
    slider = el(1, "slider", "Margin", value="0.6", low=0.0, high=2.0)
    desktop = FakeDesktop(screen(slider))
    desktop.arrives = lambda to: 0.6
    r2 = run(desktop, call("set_slider", id=1, value="0"), finish(), tmp=runs, host=HOST)
    assert " from " not in r2.model.prompts[1]

    # Dropdown with unreadable old value
    dd = el(1, "combobox", "Language", value=None, handle="lang")
    menu = screen(el(2, "menuitem", "Svenska"), menu_items=1)
    after_dd = screen(replace(dd, value="Svenska"))
    r3 = run(FakeDesktop(screen(dd), {("click", "Language"): menu, ("click", "Svenska"): after_dd}),
             call("select_option", id=1, value="Svenska"), finish(), tmp=runs, host=HOST)
    assert " from " not in r3.model.prompts[1]

    # Checkbox with unknown state before click
    box = el(1, "checkbox", "Dark mode", checked=None, handle="box")
    r4 = run(FakeDesktop(screen(box), {("click", "Dark mode"): screen(replace(box, checked=True))}),
             click(1), finish(), tmp=runs, host=HOST)
    assert " from " not in r4.model.prompts[1]

    # Radio button with no previously selected option in its group
    r_a = el(1, "radio", "Light", checked=False, context="Theme", handle="a")
    r_b = el(2, "radio", "Dark", checked=False, context="Theme", handle="b")
    r5 = run(FakeDesktop(screen(r_a, r_b), {("click", "Dark"): screen(r_a, replace(r_b, checked=True))}),
             click(2), finish(), tmp=runs, host=HOST)
    assert " from " not in r5.model.prompts[1]


def test_text_fields_and_password_fields_never_record_old_values(runs):
    memory = Memory()
    field = el(1, "textfield", "Search", value="private draft", editable=True, handle="f")
    after = screen(replace(field, value="weather"))
    r1 = run(FakeDesktop(screen(field), {("set_text", "Search", "weather"): after}),
             call("type_in_field", id=1, existing="replace", text="weather", submit=False), finish(),
             request="search weather", memory=memory, tmp=runs, host=HOST)
    assert "private draft" not in r1.model.prompts[1] and " from " not in r1.model.prompts[1]
    assert "private draft" not in _log_results(runs)
    r2 = run(FakeDesktop(after), finish(), request="next", memory=memory, tmp=runs, host=HOST)
    assert "private draft" not in _told(r2) and " from " not in _told(r2)

    # Editable combobox typed into is a text field too
    combo = el(1, "combobox", "City", value="Helsinki", editable=True, handle="c")
    after_combo = screen(replace(combo, value="Turku"))
    r3 = run(FakeDesktop(screen(combo), {("set_text", "City", "Turku"): after_combo}),
             call("type_in_field", id=1, existing="replace", text="Turku", submit=False), finish(),
             request="type Turku", memory=memory, tmp=runs, host=HOST)
    assert "Helsinki" not in r3.model.prompts[1] and " from " not in r3.model.prompts[1]

    # Password field is refused and nothing is recorded
    pw = el(1, "textfield", "Password", value="s3cr3t", secure=True, editable=True, handle="p")
    r4 = run(FakeDesktop(screen(pw)), call("type_in_field", id=1, existing="replace", text="abc", submit=False),
             request="enter password", memory=memory, tmp=runs, host=HOST)
    assert r4.outcome.status == "refused"
    assert "s3cr3t" not in max(runs.glob("*.jsonl")).read_text()
    r5 = run(FakeDesktop(screen(pw)), finish(), request="next", memory=memory, tmp=runs, host=HOST)
    told = _told(r5)
    assert "search weather" in told and "type Turku" in told
    assert "enter password" not in told and "s3cr3t" not in told


@pytest.mark.parametrize("control, action_call, after_control", [
    (el(1, "slider", "Margin", value="0.6", low=0.0, high=2.0),
     call("set_slider", id=1, value="0"),
     el(1, "slider", "Margin", value="0", low=0.0, high=2.0)),
    (el(1, "checkbox", "Dark mode", checked=False, handle="b"),
     click(1),
     el(1, "checkbox", "Dark mode", checked=True, handle="b")),
])
def test_holo_messages_are_unchanged(control, action_call, after_control, runs):
    memory = Memory()
    then = {("click", control.name): screen(after_control)} if control.role == "checkbox" else {}
    m1 = Watched(action_call, finish())
    r1 = run(FakeDesktop(screen(control), then), model=m1, request="change it", memory=memory, tmp=runs, host="")
    assert r1.model.messages[0]["content"] == SYSTEM
    assert " from " not in r1.model.prompts[1]
    assert " from " not in _log_results(runs)
    m2 = Watched(finish())
    r2 = run(FakeDesktop(screen(after_control)), model=m2, request="change it back", memory=memory, tmp=runs, host="")
    assert " from " not in _told(r2)


@pytest.mark.parametrize("direct", [True, False])  # the last Action is checked by reading the control itself
@pytest.mark.parametrize("small_after", [True, None])
def test_an_option_button_never_gets_the_value_of_another_group(direct, small_after):
    """Nothing on the screen says that there are two groups, and none was selected in the one that is changed."""
    light, dark, small = (el(i, "radio", name, checked=i == 3, handle=name) for i, name in enumerate(("Light", "Dark", "Small"), 1))
    after = screen(light, replace(dark, checked=True), *([small] if small_after else []))

    class Desktop(FakeDesktop):
        def control_state(self, element):
            return next((e.checked for e in self.now.elements if e.handle == element.handle), None) if direct else None

    memory = Memory()
    run(Desktop(screen(light, dark, small), {("click", "Dark"): after}), last(click(2)), request="dark", memory=memory, host=HOST)
    r = run(FakeDesktop(after), finish(), request="change it back", memory=memory, host=HOST)
    assert "Clicked “Dark”" in _told(r) and "from “Small”" not in _told(r)

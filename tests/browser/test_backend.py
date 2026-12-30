import json

import pytest

from jumpseat.agent.loop import Agent
from jumpseat.desktop.browser import BrowserDesktop
from jumpseat.types import DesktopError, StaleTarget, Stopped, StopToken


def find(desktop, name, role=None):
    return next(e for e in desktop.observe().elements
                if e.name == name and role in (None, e.role))


@pytest.mark.parametrize("change", [
    "document.getElementById('new').remove()",
    "document.getElementById('new').style.marginLeft = '60px'",
    "document.getElementById('new').setAttribute('aria-label', 'Delete all')",
])
def test_stale_target_sends_nothing(desktop, change):
    desktop.open("Postbox")
    button = find(desktop, "New message")
    desktop.evaluate("Postbox", change)
    with pytest.raises(StaleTarget):
        desktop.click(button)
    assert desktop.state("Postbox")["ui"]["compose"] is False


def test_password_is_never_typed_or_read(desktop):
    desktop.open("Lockbox")
    password = find(desktop, "Password")
    assert password.secure and password.value is None
    with pytest.raises(DesktopError):
        desktop.set_text(password, "hunter2")
    desktop.click(password)
    assert desktop.observe().secure_input
    for attempt in (lambda: desktop.type_text("x"), lambda: desktop.key("x"),
                    lambda: desktop.key("cmd+v"),
                    lambda: desktop.set_text(find(desktop, "Username"), "ylva")):
        with pytest.raises(DesktopError):
            attempt()
    desktop.key("tab")
    assert desktop.state("Lockbox")["passwordEntered"] is False


class StopAfter(StopToken):
    def __init__(self, checks):
        super().__init__()
        self.left = checks

    def check(self):
        if self.left == 0:
            self.stop("user")
        self.left -= 1
        super().check()


def test_stop_between_events_releases_keys(desktop):
    desktop.open("Jotter")
    desktop.click(find(desktop, "Note title"))
    desktop.key("cmd+n")
    desktop.stop = StopAfter(3)
    with pytest.raises(Stopped):
        desktop.type_text("abcdef")
    desktop.stop = StopAfter(1)
    with pytest.raises(Stopped):
        desktop.key("shift+a")  # shift goes down, then the stop arrives
    desktop.stop = StopToken()
    desktop.type_text("d")
    assert desktop.state("Jotter")["notes"]["6"]["title"] == "abcd"


def test_open_is_limited(desktop):
    desktop.open("https://www.cornermarket.example/basket")
    assert desktop.front == "Corner Market"
    for target in ("Safari", "https://example.com", "file:///etc/passwd", "/etc/passwd"):
        with pytest.raises(DesktopError):
            desktop.open(target)
    assert desktop.front == "Corner Market"
    assert desktop.evaluate("Corner Market", """() => new Promise(done => {
        const i = new Image(); i.onload = () => done('loaded'); i.onerror = () => done('blocked');
        i.src = 'https://example.com/favicon.ico' })""") == "blocked"


def test_closing_twice_is_safe():
    desktop = BrowserDesktop()
    desktop.close()
    desktop.close()


def test_select_option_from_the_associated_fixture_popup(desktop, tmp_path):
    desktop.open("Settings")
    language = find(desktop, "Language", "combobox")
    desktop.evaluate("Settings", "() => { window.DELAY = 250; }")

    class Model:
        host = "model.test"
        calls = 0

        def complete(self, messages, schema, **options):
            self.calls += 1
            return json.dumps({"tool_call": {"tool_name": "select_option", "id": language.id,
                                             "value": "Deutsch"}, "request_complete": True})

    model = Model()
    agent = Agent(desktop, model, on_event=lambda event: None, confirm=lambda question: False, runs=tmp_path)
    outcome = agent.run("Change the language to Deutsch")
    assert outcome.status == "done" and model.calls == 1 and outcome.steps == 1
    assert desktop.state("Settings")["language"] == "Deutsch"


def test_radio_items_of_a_popup_are_counted_as_options(desktop):
    desktop.open("Settings")
    desktop.evaluate("Settings", """() => { document.body.innerHTML =
      '<button role="combobox" aria-label="Sort" aria-controls="m" aria-expanded="true">New</button>' +
      '<div role="menu" id="m"><button role="menuitem">Old</button><button role="menuitemradio">Old</button></div>' }""")
    sort = find(desktop, "Sort", "combobox")
    options = [e for e in desktop.observe().elements if e.popup == "m" and e.role == "menuitem"]
    assert sort.option_count == len(options) == 2


def test_what_folds_away_says_whether_it_is_open(desktop):
    desktop.open("Settings")
    desktop.evaluate("Settings", """() => { document.body.innerHTML =
      '<details><summary>More</summary><button>Inside</button></details>' +
      '<details open><summary>Less</summary></details>' +
      '<button aria-expanded="false">Menu</button><button>Plain</button>' +
      '<button role="combobox" aria-expanded="false">Sort</button>' }""")
    seen = {e.name: e.open_state for e in desktop.observe().elements}
    assert seen == {"More": False, "Less": True, "Menu": False, "Plain": None, "Sort": None}

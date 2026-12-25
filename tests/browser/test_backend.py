
import pytest

from openskydive.desktop.browser import BrowserDesktop
from openskydive.types import DesktopError, StaleTarget, Stopped, StopToken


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

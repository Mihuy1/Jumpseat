import threading

import pytest

from openskydive.desktop.browser import BrowserDesktop
from openskydive.types import DesktopError, StaleTarget, Stopped, StopToken


def find(desktop, name, role=None):
    return next(e for e in desktop.observe().elements
                if e.name == name and role in (None, e.role))


def test_elements(desktop):
    desktop.open("postbox")
    seen = desktop.observe()
    assert seen.app == "Postbox" and seen.window_key == desktop.window_key() != ""
    assert [e.id for e in seen.elements] == list(range(1, len(seen.elements) + 1))
    star = find(desktop, "Star Oskar Berg")
    assert (star.role, star.checked, star.context) == (
        "checkbox", False, "Oskar Berg, Lunch on Thursday?")
    assert find(desktop, "Maja Lind, Trip photos").selected
    assert find(desktop, "Archive", "button").context == "Toolbar"
    assert all(seen.window_rect.contains(*e.rect.center) for e in seen.elements)


def test_values_and_hidden_things(desktop):
    desktop.open("Settings")
    assert find(desktop, "Device name").value == "Studio Mac"
    assert find(desktop, "Language").value == "English"
    # aria-hidden visual labels are not listed, and neither are other pages' controls
    names = [e.name for e in desktop.observe().elements]
    assert "Dark mode" not in names and names.count("Start at login") == 1


def test_modal_covers_the_page(desktop):
    desktop.open("Jotter")
    button = find(desktop, "New note")
    desktop.click(find(desktop, "Delete note"))
    seen = desktop.observe()
    assert seen.dialog == "Delete “Packing list”?"
    assert "New note" not in [e.name for e in seen.elements]
    with pytest.raises(StaleTarget):
        desktop.click(button)


def test_canvas_exposes_nothing(desktop):
    desktop.open("Humdrum")
    assert desktop.observe().elements == []
    x, y = desktop.origin[0] + 640, desktop.origin[1] + 708
    assert desktop.element_at(x, y) is None
    desktop.click_at(x, y, window_key=desktop.window_key())
    assert desktop.state("Humdrum")["playing"] is False


def test_capture_and_element_at(desktop):
    desktop.open("Postbox")
    capture = desktop.capture()
    assert capture.image.size == (2560, 1600)
    assert capture.from_model(0, 0) == desktop.origin
    archive = find(desktop, "Archive", "button")
    assert desktop.element_at(*archive.rect.center).name == "Archive"
    assert desktop.element_at(1, 1) is None


@pytest.mark.parametrize("change", [
    "document.getElementById('new').remove()",
    "document.getElementById('new').disabled = true",
    "document.getElementById('new').style.marginLeft = '60px'",
    "document.getElementById('new').setAttribute('aria-label', 'Delete all')",
    "document.getElementById('new').style.visibility = 'hidden'",
])
def test_stale_target_sends_nothing(desktop, change):
    desktop.open("Postbox")
    button = find(desktop, "New message")
    desktop.evaluate("Postbox", change)
    with pytest.raises(StaleTarget):
        desktop.click(button)
    assert desktop.state("Postbox")["ui"]["compose"] is False


def test_other_window_is_stale(desktop):
    desktop.open("Postbox")
    button = find(desktop, "New message")
    key = desktop.window_key()
    desktop.open("Jotter")
    with pytest.raises(StaleTarget):
        desktop.click(button)
    with pytest.raises(StaleTarget):
        desktop.click_at(*button.rect.center, window_key=key)


def test_typing_and_keys(desktop):
    desktop.open("Jotter")
    desktop.set_text(find(desktop, "Note title"), "Renamed")
    desktop.key("cmd+n")
    desktop.type_text("Fresh")
    notes = desktop.state("Jotter")["notes"]
    assert notes["1"]["title"] == "Renamed" and notes["6"]["title"] == "Fresh"
    assert ("File", "New Note") in desktop.menu_items()
    desktop.menu(("File", "New Note"))
    assert len(desktop.state("Jotter")["notes"]) == 7
    with pytest.raises(DesktopError):
        desktop.menu(("File", "Nope"))
    with pytest.raises(DesktopError):
        desktop.key("hyper+x")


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


def test_scroll_reveals(desktop):
    desktop.open("Jotter")
    desktop.evaluate("Jotter", """() => { const list = document.getElementById('list');
        for (let i = 0; i < 40; i++) { const r = document.createElement('div');
        r.className = 'row'; r.setAttribute('role', 'row'); r.textContent = 'Filler ' + i;
        list.append(r) } }""")
    rows = lambda: [e.name for e in desktop.observe().elements if e.name.startswith("Filler")]
    before = rows()
    assert "Filler 39" not in before
    desktop.scroll("down", find(desktop, "Ideas", "row"))
    assert rows() != before


def test_lists_report_what_is_out_of_view(desktop):
    desktop.open("Postbox")
    desktop.evaluate("Postbox", """() => { const list = document.getElementById('list');
        for (let i = 0; i < 40; i++) { const r = document.createElement('div');
        r.setAttribute('role', 'row'); r.setAttribute('aria-selected', i == 39);
        r.style.minHeight = '40px'; r.textContent = 'Filler ' + i; list.append(r) } }""")
    seen = desktop.observe()
    rows = [e for e in seen.elements if e.role == "row"]
    assert sum(e.selected for e in rows) == 1 and len({e.list for e in rows}) == 1
    info = seen.lists[rows[0].list]
    assert info.selected == 2 and info.unseen > 0
    assert desktop.observe().lists == seen.lists


def test_a_long_page_keeps_its_rows(desktop):
    desktop.open("Jotter")
    desktop.evaluate("Jotter", """() => { const m = document.getElementById('list');
        m.innerHTML = ''; m.style.lineHeight = '1px'; m.style.fontSize = '1px';
        for (let i = 0; i < 100; i++) for (let j = 0; j < 5; j++) {
          const b = document.createElement('button');
          b.style.cssText = 'padding:0;border:0;width:20px;height:5px;float:left';
          b.textContent = 'b' + i + '-' + j; m.append(b) }
        const r = document.createElement('div'); r.setAttribute('role', 'row');
        r.style.cssText = 'height:30px;clear:both'; r.textContent = 'Last row'; m.append(r) }""")
    seen = desktop.observe()
    assert seen.shortened and not seen.truncated
    assert "Last row" in [e.name for e in seen.elements]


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


def test_usable_from_any_thread(desktop):
    seen = []
    worker = threading.Thread(target=lambda: (desktop.open("Postbox"),
                                              seen.append(desktop.observe())))
    worker.start()
    worker.join(10)
    assert seen and seen[0].elements


def test_closing_twice_is_safe():
    desktop = BrowserDesktop()
    desktop.close()
    desktop.close()

"""Reads and drives the AppKit test app. Each test leaves the window usable for the next."""
from __future__ import annotations

import os
import signal
import threading
import time

import pytest

from openskydive.types import DesktopError, StaleTarget, Stopped

pytestmark = pytest.mark.live


def test_elements_are_named_and_not_repeated(app):
    seen = app.desktop.observe()
    names = [(e.role, e.name) for e in seen.elements]
    for expected in [
        ("button", "Save"), ("button", "Compose"), ("textfield", "Subject"),
        ("textfield", "Find people"), ("textfield", "Password"), ("checkbox", "Dark mode"),
        ("combobox", "Colour"), ("slider", "Volume"), ("row", "Invoice Tom 1"),
        ("textarea", "Notes"),
    ]:
        assert names.count(expected) == 1, expected
    assert ("text", "Subject:") not in names
    assert [e.id for e in seen.elements] == list(range(1, len(names) + 1))
    assert names.index(("button", "Save")) < names.index(("textfield", "Subject"))
    assert app.desktop.find("Archive", context="Invoice Omar 3")
    assert not app.desktop.find("Unavailable").enabled
    assert app.desktop.find("Invoice Tom 1").enabled
    password = app.desktop.find("Password")
    assert password.secure and password.value is None and not password.editable
    assert seen.app_id == "local.paperwork.testbed" and seen.dialog == ""


def test_timings(app):
    def median_ms(call, n=7):
        times = []
        for _ in range(n):
            start = time.perf_counter()
            call()
            times.append((time.perf_counter() - start) * 1000)
        return sorted(times)[n // 2]

    d = app.desktop
    took = {n: median_ms(getattr(d, n)) for n in ("window_key", "observe", "menu_items", "capture")}
    print("\nmedian ms:", {k: round(v, 1) for k, v in took.items()})
    assert took["observe"] < 300 and took["window_key"] < 20


def test_press_checkbox_and_popup(app):
    d = app.desktop
    d.click(d.find("Save"))
    app.wait(lambda s: "pressed Save" in s["log"])
    d.click(d.find("Dark mode"))
    app.wait(lambda s: s.get("dark") is True)
    assert d.find("Dark mode").checked is True

    d.click(d.find("Colour"))
    time.sleep(0.3)
    choices = d.observe().elements
    assert [e.name for e in choices] == ["Red", "Green", "Blue"]
    assert {e.role for e in choices} == {"menuitem"}
    d.click(choices[2])
    app.wait(lambda s: s.get("colour") == "Blue")
    time.sleep(0.3)
    assert d.find("Colour").value == "Blue"


def test_second_press_of_the_same_button_uses_the_mouse(app):
    d = app.desktop
    d.click(d.find("Compose"))
    app.wait(lambda s: s["log"].count("pressed Compose") == 1)
    d.click(d.find("Compose"))
    app.wait(lambda s: s["log"].count("pressed Compose") == 2)


def test_typing(app):
    d = app.desktop
    text = "héllo 👋🏽 שלום 'quoted' and a longer tail"
    d.set_text(d.find("Subject"), text)
    app.wait(lambda s: s.get("subject") == text)
    assert d.find("Subject").value == text
    d.set_text(d.find("Subject"), "replaced\nsafely")
    app.wait(lambda s: s.get("subject") == "replaced safely")
    d.type_text("!")
    app.wait(lambda s: s.get("subject") == "replaced safely!")
    d.set_text(d.find("Subject"), "")
    app.wait(lambda s: s.get("subject") == "")
    d.set_text(d.find("Notes"), "line one\nline two")
    app.wait(lambda s: s.get("notes") == "line one\nline two")
    d.key("cmd+a")
    d.type_text("again")
    app.wait(lambda s: s.get("notes") == "again")


def test_passwords_are_off_limits(app):
    d = app.desktop
    with pytest.raises(DesktopError):
        d.set_text(d.find("Password"), "x")
    d.click(d.find("Password"))
    time.sleep(0.3)
    assert d.observe().secure_input
    with pytest.raises(DesktopError):
        d.type_text("x")
    with pytest.raises(DesktopError):
        d.key("return")
    d.set_text(d.find("Find people"), "Lea")  # moving on to a normal field works
    app.wait(lambda s: s.get("search") == "Lea")


def test_rows_scrolling_and_reused_rows(app):
    d = app.desktop
    d.click(d.find("Invoice Anna 2", "row"))
    app.wait(lambda s: s.get("selected") == "Invoice Anna 2")
    assert d.find("Invoice Anna 2", "row").selected
    d.click(d.find("Archive", context="Invoice Lea 4"))
    app.wait(lambda s: "archived Invoice Lea 4" in s["log"])

    row = d.find("Invoice Omar 3", "row")
    archive = d.find("Archive", context="Invoice Omar 3")
    d.click(d.find("Shuffle rows"))
    app.wait(lambda s: "shuffled" in s["log"])
    time.sleep(0.2)
    for stale in (row, archive):
        with pytest.raises(StaleTarget):
            d.click(stale)

    first = next(e for e in d.observe().elements if e.role == "row")
    d.scroll("down", first)
    offset = app.wait(lambda s: s.get("scrolled", 0) > 50)["scrolled"]
    time.sleep(0.2)
    rows = [e for e in d.observe().elements if e.role == "row"]
    assert rows and first.name not in [r.name for r in rows]
    d.scroll("up", rows[2])
    app.wait(lambda s: s["scrolled"] < offset)


def test_a_selected_row_out_of_view_is_counted(app):
    d = app.desktop
    d.click(d.find("Select two"))
    app.wait(lambda s: "selected two" in s["log"])
    time.sleep(0.2)
    seen = d.observe()
    letters = [e for e in seen.elements if e.role == "row" and e.name.startswith("Letter")]
    invoices = [e for e in seen.elements if e.role == "row" and e.name.startswith("Invoice")]
    assert [e.name for e in letters if e.selected] == ["Letter Tom 1"]
    info = seen.lists[letters[0].list]
    assert info.selected == 2 and info.unseen == 20 - len(letters) > 10
    assert len({e.list for e in letters}) == len({e.list for e in invoices}) == 1
    assert letters[0].list != invoices[0].list
    assert seen.lists[invoices[0].list].unseen == 40 - len(invoices)
    assert d.observe().lists.keys() == seen.lists.keys()  # the ids last
    d.click(d.find("Letter Anna 2", "row"))
    time.sleep(0.2)
    seen = d.observe()
    info = seen.lists[letters[0].list]
    assert info.selected == 1 and info.focused
    assert d.find("Letter Anna 2", "row").selected


def test_sheet_blocks_the_window_and_answers(app):
    d = app.desktop
    save = d.find("Save")
    d.click(d.find("Show sheet"))
    time.sleep(0.6)
    seen = d.observe()
    assert "Delete the draft?" in seen.dialog
    assert {"Delete", "Cancel"} <= {e.name for e in seen.elements}
    assert "Save" not in {e.name for e in seen.elements}
    with pytest.raises(StaleTarget):
        d.click(save)
    d.click(d.find("Cancel"))
    app.wait(lambda s: any(x.startswith("sheet") for x in s["log"]))
    time.sleep(0.4)
    assert d.observe().dialog == ""


def test_press_that_opens_a_blocking_dialog_returns(app):
    d = app.desktop
    started = time.monotonic()
    d.click(d.find("Blocking alert"))
    assert time.monotonic() - started < 1.5
    time.sleep(0.3)
    assert app.state["log"].count("alert open") == 1
    assert "Empty the trash?" in d.observe().dialog
    d.key("escape")
    app.wait(lambda s: any(x.startswith("alert 1") for x in s["log"]))
    time.sleep(0.2)


def test_popover(app):
    d = app.desktop
    d.click(d.find("Show popover"))
    time.sleep(0.6)
    d.click(d.find("Share link"))
    app.wait(lambda s: "pressed Share link" in s["log"])
    d.key("escape")
    time.sleep(0.4)


def test_menus_and_shortcuts(app):
    d = app.desktop
    items = d.menu_items()
    assert ("File", "New Item…") in items and ("File", "Not Now") not in items
    d.menu(("file", "new item"))
    app.wait(lambda s: s["log"].count("new item") == 1)
    d.key("cmd+n")
    app.wait(lambda s: s["log"].count("new item") == 2)
    with pytest.raises(DesktopError):
        d.menu(("File", "Not Now"))
    with pytest.raises(DesktopError):
        d.menu(("File", "Nope"))


def test_capture_matches_the_elements(app):
    d = app.desktop
    seen, shot = d.observe(), d.capture()
    assert shot.origin == (seen.window_rect.x, seen.window_rect.y)
    assert shot.image.width == round(seen.window_rect.w * shot.scale)
    # A field differs in colour from the window around it: compare across its left edge.
    field = d.find("Find people").rect

    def pixel(x, y):
        left, top = shot.origin
        return shot.image.getpixel((round((x - left) * shot.scale), round((y - top) * shot.scale)))

    middle = field.center[1]
    assert pixel(field.x + 6, middle) != pixel(field.x - 8, middle)


def test_element_at_and_click_at(app):
    d = app.desktop
    save = d.find("Save")
    hit = d.element_at(*save.rect.center)
    assert (hit.role, hit.name) == ("button", "Save")
    archive = d.find("Archive", context="Invoice")
    assert d.element_at(*archive.rect.center).context == archive.context
    before = app.state["log"].count("pressed Save")
    d.click_at(*save.rect.center, window_key=d.window_key())
    app.wait(lambda s: s["log"].count("pressed Save") == before + 1)
    with pytest.raises(StaleTarget):
        d.click_at(*save.rect.center, window_key="1:1")
    with pytest.raises(DesktopError):
        d.click_at(-9000, -9000)


def test_our_own_overlay_does_not_block_clicks_or_show_in_captures(app):
    from AppKit import NSApplication, NSBackingStoreBuffered, NSColor, NSMakeRect, NSPanel, NSScreen

    d = app.desktop
    NSApplication.sharedApplication().setActivationPolicy_(1)
    save = d.find("Save")
    clean = d.capture().image.tobytes()
    top = NSScreen.screens()[0].frame().size.height
    r = save.rect
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(r.x - 5, top - r.y - r.h - 5, r.w + 10, r.h + 10), 1 << 7,
        NSBackingStoreBuffered, False,
    )
    panel.setLevel_(25)
    panel.setIgnoresMouseEvents_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setBackgroundColor_(NSColor.redColor())
    panel.orderFrontRegardless()
    panel.display()
    try:
        time.sleep(0.3)
        assert d.capture().image.tobytes() == clean
        assert d.element_at(*r.center).name == "Save"
        before = app.state["log"].count("pressed Save")
        d.click_at(*r.center)
        app.wait(lambda s: s["log"].count("pressed Save") == before + 1)
    finally:
        panel.close()


def test_stop_takes_effect_between_keystrokes(app):
    d = app.desktop
    field = d.find("Notes")
    threading.Timer(0.35, lambda: d.desktop.stop.stop("test")).start()
    with pytest.raises(Stopped):
        d.set_text(field, "0123456789abcdef" * 200)
    time.sleep(0.3)
    typed = app.state["notes"]
    time.sleep(0.2)
    assert 0 < len(typed) < 3200 and app.state["notes"] == typed


def test_watcher_ignores_our_events_only(app):
    import Quartz

    from openskydive.desktop.hotkeys import InputWatcher

    d, owner, noticed = app.desktop, app.owner, []
    watcher = InputWatcher(lambda down: None, noticed.append)
    watcher.start()
    try:
        d.set_text(d.find("Subject"), "ours")
        d.click_at(*d.find("Subject").rect.center)
        time.sleep(0.2)
        assert noticed == []
        d.check()
        owner.expecting_untagged = True
        for down in (True, False):  # untagged, so it looks like the user
            Quartz.CGEventPost(
                Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            )
        time.sleep(0.2)
        assert noticed == ["keyboard"]
    finally:
        owner.expecting_untagged = False
        watcher.stop()


def test_hung_app_is_reported_quickly(app):
    pid = app.state["pid"]
    save = app.desktop.find("Save")
    os.kill(pid, signal.SIGSTOP)
    try:
        started = time.monotonic()
        seen = app.desktop.observe()
        took = time.monotonic() - started
        with pytest.raises(DesktopError):
            app.desktop.click(save)
    finally:
        os.kill(pid, signal.SIGCONT)
    print(f"\nobserve with a hung app: {took:.2f} s")
    assert seen.truncated and took < 1.6
    time.sleep(0.5)
    assert app.desktop.find("Save")

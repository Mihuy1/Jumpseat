"""What is known about the address of a page, from a pretend accessibility tree."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from openskydive.desktop import macos, macos_apps, macos_read, macos_screen
from openskydive.desktop.macos_tree import Node
from openskydive.types import Address, DesktopError, Rect

BOX = SimpleNamespace(x=0, y=0), SimpleNamespace(width=800, height=600)
WHOLE, HALF = Rect(0, 0, 800, 600), Rect(0, 0, 300, 600)


def ref(role, *kids, **attrs):
    return {"AXRole": role, "AXChildren": list(kids), "AXPosition": BOX[0], "AXSize": BOX[1], **attrs}


def page(address, rect=WHOLE, kids=()):
    return Node("AXWebArea", rect, rect, kids=list(kids), ref=ref("AXWebArea", AXURL=address))


def window(*kids):
    return Node("AXWindow", WHOLE, WHOLE, kids=list(kids))


@pytest.fixture
def desktop(monkeypatch):
    fake = SimpleNamespace(
        CANNOT_COMPLETE=-25204, rect_from=macos_read.ax.rect_from,
        get=lambda r, name: r.get(name), read=lambda r, name: (0, r.get(name)),
        get_many=lambda r, names: (0, {n: r[n] for n in names if n in r}),
        frame=lambda r: macos_read.ax.rect_from(r))
    monkeypatch.setattr(macos_read, "ax", fake)
    monkeypatch.setattr(macos, "ax", fake)
    monkeypatch.setattr(macos_apps, "shows_websites", lambda bundle: bundle.stem == "Browser")
    return macos.MacDesktop.__new__(macos.MacDesktop)


def state(desktop, roots, app="Browser", of=None, window_id=1):
    front = macos_read.Front(1, {}, of, window_id)
    return desktop._address(front, roots, Path(f"/{app}.app"))


@pytest.mark.parametrize("address, app, url, expected", [
    ("https://a.example/", "Browser", "https://a.example/", Address.WEBSITE),
    ("chrome://newtab/", "Browser", "", Address.OTHER),
    ("about:blank", "Browser", "", Address.OTHER),
    ("file:///tmp/a.html", "Browser", "", Address.OTHER),
    (None, "Browser", "", Address.UNREADABLE), ("", "Browser", "", Address.UNREADABLE),
    (None, "Mail", "", Address.NONE), ("https://a.example/", "Mail", "https://a.example/", Address.WEBSITE),
])
def test_a_page(desktop, address, app, url, expected):
    assert state(desktop, [window(page(address))], app)[:2] == (url, expected)


def test_an_address_object_is_read_too(desktop):
    url = SimpleNamespace(absoluteString=lambda: "https://a.example/")
    assert state(desktop, [window(page(url))])[0] == "https://a.example/"


def test_pages_side_by_side_all_count(desktop):
    small = page("https://b.example/", HALF)
    seen = state(desktop, [window(page("https://a.example/"), small)])
    assert seen == ("https://a.example/", Address.WEBSITE, ("https://a.example/", "https://b.example/"))
    text = Node("AXStaticText", HALF, HALF)
    seen = state(desktop, [window(page("https://a.example/"), page(None, HALF, [text]))])
    assert seen[:2] == ("https://a.example/", Address.UNREADABLE)
    assert state(desktop, [window(page("https://a.example/"), page(None, HALF))])[1] is Address.WEBSITE


def test_frames_inside_a_page_do_not_count(desktop):
    outer = page("https://a.example/", kids=[page(None, HALF, [Node("AXStaticText")])])
    assert state(desktop, [window(outer)])[2] == ("https://a.example/",)


@pytest.mark.parametrize("sheet", [False, True])
def test_the_page_behind_a_menu_or_sheet_is_found(desktop, sheet):
    whole = ref("AXWindow", ref("AXGroup", ref("AXWebArea", AXURL="https://a.example/")))
    front = ref("AXSheet", AXParent=whole) if sheet else whole
    over = Node("AXSheet" if sheet else "AXMenu", HALF, HALF)
    assert state(desktop, [over], of=front)[:2] == ("https://a.example/", Address.WEBSITE)


@pytest.mark.parametrize("typed, expected", [
    ("", Address.OTHER), ("mybank.example", Address.UNREADABLE), (None, Address.UNREADABLE)])
def test_a_browser_window_without_a_page(desktop, typed, expected):
    field = ref("AXTextField", AXIdentifier=macos_read.SAFARI_ADDRESS, AXValue=typed)
    assert state(desktop, [window()], of=ref("AXWindow", ref("AXToolbar", field)))[1] is expected
    assert state(desktop, [window()], of=ref("AXWindow"))[1] is Address.UNREADABLE


def test_a_browser_without_a_window_hides_nothing(desktop):
    assert state(desktop, [], window_id=0)[1] is Address.NONE
    assert state(desktop, [], window_id=5)[1] is Address.UNREADABLE  # one that can't be read


def test_websites_installed_as_apps_count_as_browsers(monkeypatch):
    monkeypatch.setattr(macos_apps, "is_browser", lambda bundle: False)
    monkeypatch.setattr(macos_apps, "bundle_id", lambda bundle: bundle.stem)
    for app_id, expected in {"com.google.Chrome.app.abc": True, "com.apple.Safari.WebApp.1-2": True,
                             "com.brave.Browser.beta.app.abc": True, "com.apple.mail": False}.items():
        assert macos_apps.shows_websites(Path(f"/{app_id}.app")) == expected


def test_a_picture_of_the_window_alone(monkeypatch, desktop):
    menu = macos_read.MENU_LAYER
    on_screen = [(1, 7, menu), (2, 8, 0), (1, 5, 0), (1, 6, 0)]  # front to back; 6 is behind
    monkeypatch.setattr(macos_read, "surfaces", lambda: [
        macos_read.Surface(pid, id, layer, WHOLE) for pid, id, layer in on_screen])
    front = macos_read.Front(1, {}, None, 5)
    desktop._front = lambda: front
    taken = []
    monkeypatch.setattr(macos_screen, "capture", lambda area, only=None: taken.append(only))
    desktop.capture()
    desktop.capture(alone=True)
    assert taken == [None, {7, 5}]
    front.window_id = 0
    with pytest.raises(DesktopError):
        desktop.capture(alone=True)

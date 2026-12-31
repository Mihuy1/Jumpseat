"""What is known about the address of a page, from a pretend accessibility tree."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from jumpseat.desktop import macos, macos_apps, macos_read, macos_screen, plain
from jumpseat.desktop.macos_tree import Node
from jumpseat.types import Address, DesktopError, Rect

BOX = SimpleNamespace(x=0, y=0), SimpleNamespace(width=800, height=600)
WHOLE, HALF = Rect(0, 0, 800, 600), Rect(0, 0, 300, 600)


def ref(role, *kids, **attrs):
    return {"AXRole": role, "AXChildren": list(kids), "AXPosition": BOX[0], "AXSize": BOX[1], **attrs}


def page(address, rect=WHOLE, kids=()):
    return Node("AXWebArea", rect, rect, kids=list(kids), ref=ref("AXWebArea", AXURL=address))


def window(*kids):
    return Node("AXWindow", WHOLE, WHOLE, kids=list(kids))


def test_the_preview_of_a_tab_does_not_stop_the_question_whether_the_page_is_loading():
    """It is a window of Chrome's over the one in front. Another window with a page, or two pages side by side, does."""
    front, preview, other = window(page("a")), window(), window(page("b"))
    front.ref, preview.ref, other.ref = "front", "preview", "other"
    assert macos._only_page_is_in("front", [preview, front])
    assert not macos._only_page_is_in("front", [other, front])
    front.kids.append(page("c", HALF))
    assert not macos._only_page_is_in("front", [front])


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
    (None, "Browser", "", Address.UNREADABLE),
    (None, "Mail", "", Address.NONE),
])
def test_a_page(desktop, address, app, url, expected):
    assert state(desktop, [window(page(address))], app)[:2] == (url, expected)


def test_an_address_object_is_read_too(desktop):
    url = SimpleNamespace(absoluteString=lambda: "https://a.example/")
    assert state(desktop, [window(page(url))])[0] == "https://a.example/"


def test_link_address_is_carried_into_the_element(desktop, monkeypatch):
    monkeypatch.setattr(macos_read.ax, "text", lambda value: value or "", raising=False)
    destination = SimpleNamespace(absoluteString=lambda: "https://a.example/article#notes")
    link = ref("AXLink", AXTitle="Article", AXURL=destination)
    root, _ = macos_read.walk(ref("AXWebArea", link), WHOLE, deadline=float("inf"))
    elements = plain.read([root], WHOLE, browser=True).elements
    assert [(e.role, e.name, e.href) for e in elements] == [("link", "Article", "https://a.example/article#notes")]


def test_separators_do_not_make_a_menu_incomplete():
    def item(title, y, rect=True):
        place = Rect(0, y, 100, 20) if rect else None
        return Node("AXMenuItem", place, place, title=title)

    menu = Node("AXMenu", WHOLE, WHOLE, kids=[item("PNG", 0), item("", 20), item("JPEG", 40)])
    named = [e for e in plain.read([menu], WHOLE, browser=False).elements if e.name]
    assert macos._menu_items([menu]) == len(named) == 2
    menu.kids.append(item("Scrolled away", 0, rect=False))
    assert macos._menu_items([menu]) == 3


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
    ("", Address.OTHER), ("mybank.example", Address.UNREADABLE)])
def test_a_browser_window_without_a_page(desktop, typed, expected):
    field = ref("AXTextField", AXIdentifier=macos_read.SAFARI_ADDRESS, AXValue=typed)
    assert state(desktop, [window()], of=ref("AXWindow", ref("AXToolbar", field)))[1] is expected
    assert state(desktop, [window()], of=ref("AXWindow"))[1] is Address.UNREADABLE


def test_a_picture_of_the_window_alone(monkeypatch, desktop):
    menu = macos_read.MENU_LAYER
    # Front to back: a tooltip, a menu, another app, a tab's preview, a popover, the window, one behind.
    on_screen = [(1, 10, menu), (1, 7, menu), (2, 8, 0), (1, 9, 0), (1, 4, 0), (1, 5, 0), (1, 6, 0)]
    monkeypatch.setattr(macos_read, "surfaces", lambda: [
        macos_read.Surface(pid, id, layer, Rect(id, 0, 0, 0)) for pid, id, layer in on_screen])
    whole = ref("AXWindow")
    at = {7: ref("AXMenu", ref("AXMenuItem", AXTitle="Copy")), 4: ref("AXPopover", ref("AXButton")),
          9: ref("AXWindow", ref("AXStaticText", AXTitle="MyBank")), 10: whole}
    monkeypatch.setattr(macos_read, "_root_at", lambda app, rect, roles: at[rect.x])
    monkeypatch.setattr(macos_read, "walk", lambda r, clip, **_: (
        Node(r["AXRole"], kids=[Node(k["AXRole"]) for k in r["AXChildren"]]), False))
    front = macos_read.Front(1, {}, whole, 5)
    desktop._front = lambda: front
    taken = []
    monkeypatch.setattr(macos_screen, "capture", lambda area, only=None: taken.append(only))
    desktop.capture()
    desktop.capture(alone=True)
    assert taken == [None, {7, 4, 5}]
    front.window_id = 0
    with pytest.raises(DesktopError):
        desktop.capture(alone=True)


def test_a_long_page_leaves_time_for_what_is_around_it(desktop, monkeypatch):
    monkeypatch.setattr(macos_read.ax, "text", lambda value: value or "", raising=False)
    long = ref("AXWebArea", *(ref("AXStaticText", AXTitle=str(i)) for i in range(100)))
    strip = ref("AXTabGroup", ref("AXGroup", ref("AXRadioButton", AXSubrole="AXTabButton", AXTitle="News")))
    root, cut = macos_read.walk(ref("AXWindow", long, strip), WHOLE, deadline=float("inf"), max_nodes=30)
    assert cut and [k.role for k in root.kids] == ["AXWebArea", "AXTabGroup"]
    assert len(root.kids[0].kids) == 25 and macos.tab_places([root]) == (("News", WHOLE),)


FLAT = {"AXPosition": SimpleNamespace(x=0, y=2000), "AXSize": SimpleNamespace(width=800, height=0)}  # out of view


@pytest.mark.parametrize("inside_a_flat_box", [False, True], ids=["beside", "inside"])
def test_what_is_in_view_is_read_before_what_is_not(desktop, monkeypatch, inside_a_flat_box):
    """Chrome squeezes much of a long page flat. A box like that may still hold something in view."""
    monkeypatch.setattr(macos_read.ax, "text", lambda value: value or "", raising=False)
    deep = ref("AXGroup", ref("AXGroup", ref("AXGroup", ref("AXLink", AXTitle="History"))))
    unseen = [ref("AXGroup", ref("AXStaticText", **FLAT), **FLAT) for _ in range(100)]
    kids = [ref("AXGroup", deep, *unseen, **FLAT)] if inside_a_flat_box else [ref("AXGroup", *unseen, **FLAT), deep]
    root, cut = macos_read.walk(ref("AXWebArea", *kids), WHOLE, deadline=float("inf"), max_nodes=30)
    assert cut and "History" in [n.title for n in root.walk()]
    assert any(n.unread for n in root.walk() if n is not root)  # what was not reached is said


def test_password_children_are_never_read(desktop, monkeypatch):
    monkeypatch.setattr(macos_read.ax, "text", lambda value: value or "", raising=False)
    field = ref("AXTextField", ref("AXStaticText", AXValue="private"), AXSubrole="AXSecureTextField")
    root, _ = macos_read.walk(field, WHOLE, deadline=float("inf"))
    assert root.secure and not root.kids

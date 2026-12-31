"""Non-English Chrome and Safari loading and tab close signals, backed by a real sanitized Finnish fixture."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from jumpseat.desktop import macos_read, plain
from jumpseat.desktop.macos_tree import Node
from jumpseat.types import Rect

FIXTURE = Path(__file__).parent / "fixtures" / "chrome_fi.json"


def _load_node(data: dict, ref_seq: list[int] | None = None) -> Node:
    if ref_seq is None:
        ref_seq = [0]
    ref_seq[0] += 1
    rect = Rect(*data["rect"]) if "rect" in data else None
    node = Node(
        role=data["role"],
        rect=rect,
        visible=rect,
        subrole=data.get("subrole", ""),
        title=data.get("title", ""),
        desc=data.get("desc", ""),
        help=data.get("help", ""),
        identifier=data.get("identifier", ""),
        dom_id=data.get("dom_id", ""),
        dom_classes=tuple(data.get("dom_classes", ())),
        enabled=data.get("enabled", True),
        selected=data.get("selected", False),
        value=data.get("value"),
        web=data.get("web", False),
        ref=f"node-{ref_seq[0]}",
    )
    node.kids = [_load_node(kid, ref_seq) for kid in data.get("kids", ())]
    return node


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _with_page(root: Node, page: Node) -> Node:
    """Replace the placeholder AXWebArea inside a fixture window with `page`."""
    def replace(node: Node) -> None:
        for i, kid in enumerate(node.kids):
            if kid.role == "AXWebArea":
                node.kids[i] = page
            else:
                replace(kid)

    replace(root)
    return root


def _node(role: str, x: float = 0, y: float = 0, w: float = 40, h: float = 24, *kids: Node, **kw) -> Node:
    rect = Rect(x, y, w, h)
    return Node(role=role, rect=rect, visible=rect, kids=list(kids), **kw)


@pytest.mark.parametrize("ax_loaded, expected", [(True, False), (False, True), (None, None)])
def test_finnish_rest_and_done_follow_ax_loaded(monkeypatch, ax_loaded, expected):
    data = _fixture()
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: ax_loaded if name == "AXLoaded" else None)
    assert macos_read.loading([_load_node(data["rest"])]) is expected
    assert macos_read.loading([_load_node(data["done"])]) is expected


def test_finnish_pending_pre_response_is_loading_even_when_old_page_reports_loaded(monkeypatch):
    data = _fixture()
    # Pre-response gap: AXLoaded still reflects the old page (True).
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: True if name == "AXLoaded" else None)
    assert macos_read.loading([_load_node(data["pending_pre_response"])]) is True


def test_finnish_tabs_recognize_tab_close_button_by_class_without_translation_list():
    data = _fixture()
    root = _load_node(data["rest"])
    read = plain.read([root], browser=True)
    by_id = {e.id: e for e in read.elements}
    closers = [(e.name, by_id[e.closes].name, e.unshown) for e in read.elements if e.closes]
    assert closers == [("Sulje", "Start", False), ("Sulje", "Spoof", False)]


def test_finnish_fixture_with_spoof_web_area_ignores_fake_tab_and_fake_reload(monkeypatch):
    data = _fixture()
    root = _with_page(_load_node(data["rest"]), _load_node(data["spoof_web_area"]))
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: True if name == "AXLoaded" else None)

    assert macos_read.loading([root]) is False

    read = plain.read([root], browser=True)
    assert all(not e.page for e in read.elements if e.closes)
    assert any(e.role == "tab" and e.page and e.name == "Fake Tab X" for e in read.elements)


def test_tab_close_precedence_subrole_then_class_then_name_then_shortcut():
    subrole_btn = _node("AXButton", 80, 0, 16, 16, subrole="AXCloseButton", title="Subrole", ref="sub")
    class_btn = _node("AXButton", 60, 0, 16, 16, title="Sulje", dom_classes=("TabCloseButton",), ref="cls")
    name_btn = _node("AXButton", 40, 0, 16, 16, title="Close popup", ref="nam")
    mute_btn = _node("AXButton", 20, 0, 16, 16, title="Mykistä välilehti", ref="mut")

    tab_all = _node("AXRadioButton", 0, 0, 120, 30, mute_btn, name_btn, class_btn, subrole_btn,
                    subrole="AXTabButton", title="All", value=1)
    tab_cls = _node("AXRadioButton", 120, 0, 120, 30, mute_btn, name_btn, class_btn,
                    subrole="AXTabButton", title="Class", value=0)
    tab_name = _node("AXRadioButton", 240, 0, 120, 30, mute_btn, name_btn,
                     subrole="AXTabButton", title="Name", value=0)
    tab_narrow = _node("AXRadioButton", 360, 0, 50, 30, subrole="AXTabButton", title="Narrow", value=0)
    win = _node("AXWindow", 0, 0, 800, 600, _node("AXTabGroup", 0, 0, 800, 40, tab_all, tab_cls, tab_name, tab_narrow))

    read = plain.read([win], browser=True)
    closers = [(e.context, e.handle.ref, e.name, e.unshown) for e in read.elements if e.closes]
    assert closers == [
        ("All", "sub", "Subrole", False),
        ("Class", "cls", "Sulje", False),
        ("Name", "nam", "Close popup", False),
        ("Narrow", None, "Close", True),
    ]


def test_web_spoof_tab_close_button_class_is_never_a_browser_closer():
    fake_close = _node("AXButton", 60, 120, 16, 16, title="X", dom_classes=("TabCloseButton",), web=True, ref="fake")
    fake_tab = _node("AXRadioButton", 10, 110, 80, 30, fake_close, subrole="AXTabButton", title="Fake", web=True, value=1)
    page = _node("AXWebArea", 0, 100, 800, 500, fake_tab, web=True)
    win = _node("AXWindow", 0, 0, 800, 600, page)

    read = plain.read([win], browser=True)
    assert [e for e in read.elements if e.closes] == []


def test_loading_ignores_web_spoofs_classic_reload_button_and_unscoped_groups(monkeypatch):
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: True if name == "AXLoaded" else None)

    spoof_page = _node(
        "AXWebArea", 0, 100, 800, 500,
        _node("AXGroup", 0, 100, 200, 40,
              _node("AXGroup", 0, 100, 40, 40,
                    _node("AXButton", 0, 100, 34, 34, title="Fake", help="Stop loading this page",
                          dom_classes=("ReloadButton",)),
                    dom_id="reload"),
              dom_classes=("WebUIToolbarWebView",)),
        web=True, ref="page",
    )
    assert macos_read.loading([_node("AXWindow", 0, 0, 800, 600, spoof_page)]) is False

    # Even if a child inside AXWebArea lacks web=True, loading() must not descend into AXWebArea.
    unmarked_child_page = _node(
        "AXWebArea", 0, 100, 800, 500,
        _node("AXGroup", 0, 100, 200, 40,
              _node("AXGroup", 0, 100, 40, 40,
                    _node("AXButton", 0, 100, 34, 34, title="Fake"),
                    dom_id="reload"),
              dom_classes=("WebUIToolbarWebView",)),
        ref="page2",
    )
    assert macos_read.loading([_node("AXWindow", 0, 0, 800, 600, unmarked_child_page)]) is False

    # Classic Views Chrome keeps ReloadButton as AXButton at rest; it must not trigger loading.
    classic_toolbar = _node(
        "AXToolbar", 0, 40, 800, 46,
        _node("AXButton", 70, 46, 34, 34, title="Reload", dom_classes=("ReloadButton",)),
    )
    page = _node("AXWebArea", 0, 100, 800, 500, web=True, ref="page3")
    assert macos_read.loading([_node("AXWindow", 0, 0, 800, 600, classic_toolbar, page)]) is False

    # An AXGroup with dom_id="reload" outside WebUIToolbarWebView must not trigger loading.
    unscoped = _node("AXGroup", 0, 40, 40, 40, _node("AXButton", 0, 40, 34, 34, title="Other"), dom_id="reload")
    assert macos_read.loading([_node("AXWindow", 0, 0, 800, 600, unscoped, page)]) is False

    # A disabled AXButton inside WebUIToolbarWebView/reload must not trigger loading.
    disabled = _node(
        "AXGroup", 0, 40, 200, 46,
        _node("AXGroup", 70, 46, 34, 34,
              _node("AXButton", 70, 46, 34, 34, title="Reload", enabled=False),
              dom_id="reload"),
        dom_classes=("WebUIToolbarWebView",),
    )
    assert macos_read.loading([_node("AXWindow", 0, 0, 800, 600, disabled, page)]) is False


def test_safari_reports_loading_for_the_main_page_only(monkeypatch):
    """AXLoaded still says the old page is loaded when Safari is waiting for the server."""
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: True if name == "AXLoaded" else None)

    def view(loaded: str, x: int, width: int, *in_page: Node) -> Node:
        page = _node("AXWebArea", x, 100, width, 500, *in_page, web=True)
        return _node("AXGroup", x, 100, width, 500, page,
                     identifier=f"BrowserView?IsPageLoaded={loaded}&WebViewProcessID=4711")

    def loading(*views: Node) -> bool | None:
        return macos_read.loading([_node("AXWindow", 0, 0, 800, 600, *views)])

    pending = view("false", 0, 500)
    fake = _node("AXGroup", 0, 100, 40, 24, identifier=pending.identifier, web=True)
    idle = view("true", 0, 500, fake)

    assert loading(pending) is True
    assert loading(idle) is False
    assert loading(idle, view("false", 500, 300)) is False

    pending.kids.clear()
    assert loading(pending) is True  # The tree can show the view before the web area has been read.


def test_loading_preserves_english_stop_tooltip_fallback(monkeypatch):
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: True if name == "AXLoaded" else None)
    toolbar = _node(
        "AXToolbar", 0, 40, 800, 46,
        _node("AXButton", 70, 46, 34, 34, title="Reload", help="Stop loading this page",
              dom_classes=("ReloadButton",)),
    )
    page = _node("AXWebArea", 0, 100, 800, 500, web=True, ref="page")
    assert macos_read.loading([_node("AXWindow", 0, 0, 800, 600, toolbar, page)]) is True


def test_walk_fetches_dom_attrs_only_for_native_tabs_and_webui_toolbar(monkeypatch):
    class FakeRef:
        def __init__(self, name: str, attrs: dict, kids: list | None = None):
            self.name = name
            self.attrs = attrs
            self.kids = kids or []

    fake_close = FakeRef("native_close", {"AXRole": "AXButton", "AXTitle": "Sulje", "AXDOMClassList": ["TabCloseButton"]})
    fake_tab = FakeRef("native_tab", {"AXRole": "AXRadioButton", "AXSubrole": "AXTabButton", "AXTitle": "Start"}, [fake_close])
    reload_btn = FakeRef("reload_btn", {"AXRole": "AXButton", "AXTitle": "Lataa uudelleen"})
    reload_grp = FakeRef("reload_grp", {"AXRole": "AXGroup", "AXDOMIdentifier": "reload"}, [reload_btn])
    inner_tb = FakeRef("inner_tb", {"AXRole": "AXToolbar"}, [reload_grp])
    webui_wrap = FakeRef("webui_wrap", {"AXRole": "AXGroup", "AXDOMClassList": ["WebUIToolbarWebView"]}, [inner_tb])
    outer_tb = FakeRef("outer_tb", {"AXRole": "AXToolbar"}, [webui_wrap])
    web_btn = FakeRef("web_btn", {"AXRole": "AXButton", "AXTitle": "Fake", "AXDOMClassList": ["TabCloseButton"]})
    web_grp = FakeRef("web_grp", {"AXRole": "AXGroup", "AXDOMIdentifier": "reload"}, [web_btn])
    web_tb = FakeRef("web_tb", {"AXRole": "AXToolbar"}, [web_grp])
    web_area = FakeRef("web_area", {"AXRole": "AXWebArea"}, [web_tb])
    win = FakeRef("win", {"AXRole": "AXWindow"}, [outer_tb, fake_tab, web_area])

    queried: list[tuple[str, str]] = []

    def fake_get_many(ref, names):
        out = {}
        for n in names:
            if n == "AXChildren":
                out[n] = ref.kids
            elif n == "AXPosition":
                out[n] = type("P", (), {"x": 0, "y": 0})()
            elif n == "AXSize":
                out[n] = type("S", (), {"width": 100, "height": 40})()
            elif n in ref.attrs:
                out[n] = ref.attrs[n]
        return 0, out

    def fake_get(ref, name):
        queried.append((ref.name, name))
        return ref.attrs.get(name)

    monkeypatch.setattr(macos_read.ax, "get_many", fake_get_many)
    monkeypatch.setattr(macos_read.ax, "get", fake_get)
    monkeypatch.setattr(macos_read.ax, "actions", lambda ref: [])
    monkeypatch.setattr(macos_read.ax, "attribute_names", lambda ref: [])

    root, cut = macos_read.walk(win, None, deadline=time.monotonic() + 2.0)
    assert not cut and root is not None

    # Native chrome DOM attributes were read; web content DOM attributes were never requested.
    assert ("native_close", "AXDOMClassList") in queried
    assert ("webui_wrap", "AXDOMClassList") in queried
    assert ("reload_grp", "AXDOMIdentifier") in queried
    assert not any(ref_name.startswith("web_") and attr.startswith("AXDOM") for ref_name, attr in queried)

    # Resulting tree yields both the Finnish tab closer and the loading signal.
    assert macos_read.loading([root]) is True
    read = plain.read([root], browser=True)
    assert [(e.name, e.context, e.unshown) for e in read.elements if e.closes] == [("Sulje", "Start", False)]


def test_dom_classes_handles_non_list_values():
    assert macos_read._dom_classes(None) == ()
    assert macos_read._dom_classes("TabCloseButton") == ()
    assert macos_read._dom_classes(b"TabCloseButton") == ()
    assert macos_read._dom_classes(123) == ()
    assert macos_read._dom_classes(("TabCloseButton", "", 7, " View ")) == ("TabCloseButton", "View")

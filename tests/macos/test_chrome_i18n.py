"""Non-English Chrome and Safari loading and tab close signals, backed by a real sanitized Finnish fixture."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fake_mac import DictRef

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


def test_finnish_reload_reports_loading_before_the_server_answers(monkeypatch):
    data = _fixture()
    # AXLoaded still describes the old page while the server hasn't answered.
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: True if name == "AXLoaded" else None)
    pending = _load_node(data["pending_pre_response"])
    assert macos_read.loading([_load_node(data["rest"])]) is False
    assert macos_read.loading([pending]) is True
    assert macos_read.loading([_load_node(data["done"])]) is False

    reload_button = next(n for n in pending.walk() if n.role == "AXButton" and n.title == "Lataa uudelleen")
    reload_button.enabled = False
    assert macos_read.loading([pending]) is False


def test_finnish_tabs_recognize_tab_close_button_by_class_without_translation_list():
    data = _fixture()
    root = _load_node(data["rest"])
    read = plain.read([root], browser=True)
    by_id = {e.id: e for e in read.elements}
    closers = [(e.name, by_id[e.closes].name, e.unshown) for e in read.elements if e.closes]
    assert closers == [("Sulje", "Start", False), ("Sulje", "Spoof", False)]


def test_finnish_fixture_with_spoof_web_area_ignores_fake_tab_and_fake_reload(monkeypatch):
    data = _fixture()
    page = _load_node(data["spoof_web_area"])
    page.href = "https://tab-search.example/"
    root = _with_page(_load_node(data["rest"]), page)
    macos_read.mark_tab_lists([root], lambda ref: "")
    monkeypatch.setattr(macos_read.ax, "get", lambda ref, name: True if name == "AXLoaded" else None)

    assert macos_read.loading([root]) is False

    read = plain.read([root], browser=True)
    fake_tab = next(e for e in read.elements if e.role == "tab" and e.name == "Fake Tab X")
    assert fake_tab.page
    assert all(e.closes != fake_tab.id for e in read.elements)


def test_tab_close_prefers_subrole_then_class_over_name():
    def tab(title: str, x: int, *extra: Node) -> Node:
        name_button = _node("AXButton", x + 40, 0, 16, 16, title="Close popup", ref=f"{title}-name")
        class_button = _node("AXButton", x + 60, 0, 16, 16, title="Sulje",
                             dom_classes=("TabCloseButton",), ref=f"{title}-class")
        return _node("AXRadioButton", x, 0, 120, 30, name_button, class_button, *extra,
                     subrole="AXTabButton", title=title)

    subrole_button = _node("AXButton", 80, 0, 16, 16, subrole="AXCloseButton", title="Sulje", ref="subrole")
    strip = _node("AXTabGroup", 0, 0, 800, 40, tab("One", 0, subrole_button), tab("Two", 120))
    read = plain.read([_node("AXWindow", 0, 0, 800, 600, strip)], browser=True)
    names = {e.id: e.name for e in read.elements}
    assert [(names[e.closes], e.handle.ref) for e in read.elements if e.closes] == [
        ("One", "subrole"), ("Two", "Two-class"),
    ]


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


def test_walk_reads_dom_attributes_only_in_native_browser_controls(monkeypatch):
    position = SimpleNamespace(x=0, y=0)
    size = SimpleNamespace(width=100, height=40)

    def ref(role, *kids, web=False, **attrs):
        return DictRef({"AXRole": role, "AXChildren": kids, "AXPosition": position, "AXSize": size, "web": web, **attrs})

    close = ref("AXButton", AXTitle="Sulje", AXDOMClassList=["TabCloseButton"])
    mute = ref("AXButton", AXTitle="Mykistä välilehti")
    tab = ref("AXRadioButton", mute, close, AXSubrole="AXTabButton", AXTitle="Start")
    reload_group = ref("AXGroup", ref("AXButton", AXTitle="Lataa uudelleen"), AXDOMIdentifier="reload")
    toolbar_view = ref("AXGroup", ref("AXToolbar", reload_group), AXDOMClassList=["WebUIToolbarWebView"])
    toolbar = ref("AXToolbar", toolbar_view)

    fake_close = ref("AXButton", web=True, AXDOMClassList=["TabCloseButton"])
    fake_tab = ref("AXRadioButton", fake_close, web=True, AXSubrole="AXTabButton")
    fake_view = ref("AXGroup", web=True, AXDOMClassList=["WebUIToolbarWebView"])
    page = ref("AXWebArea", ref("AXToolbar", fake_view, web=True), fake_tab, web=True, AXLoaded=True)

    def get(node, name):
        assert not (node["web"] and name.startswith("AXDOM"))
        return node.get(name)

    monkeypatch.setattr(macos_read.ax, "get_many", lambda node, names: (0, {n: node[n] for n in names if n in node}))
    monkeypatch.setattr(macos_read.ax, "get", get)
    monkeypatch.setattr(macos_read.ax, "actions", lambda ref: [])
    monkeypatch.setattr(macos_read.ax, "attribute_names", lambda ref: [])

    root, cut = macos_read.walk(ref("AXWindow", toolbar, tab, page), None, deadline=float("inf"))
    assert not cut and root is not None
    assert macos_read.loading([root]) is True
    read = plain.read([root], browser=True)
    assert [(e.name, e.context, e.unshown) for e in read.elements if e.closes] == [("Sulje", "Start", False)]

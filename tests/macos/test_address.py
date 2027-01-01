"""What is known about the address of a page, from a pretend accessibility tree."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from fake_mac import DictRef

from jumpseat.agent.approval import blocked_place
from jumpseat.desktop import macos, macos_apps, macos_read, macos_screen, plain
from jumpseat.desktop.macos_tree import Node
from jumpseat.never import Never
from jumpseat.types import Address, DesktopError, Rect

BOX = SimpleNamespace(x=0, y=0), SimpleNamespace(width=800, height=600)
WHOLE, HALF = Rect(0, 0, 800, 600), Rect(0, 0, 300, 600)


def ref(role, *kids, **attrs):
    made = DictRef({"AXRole": role, "AXChildren": list(kids), "AXPosition": BOX[0], "AXSize": BOX[1], **attrs})
    for kid in kids:
        kid["AXParent"] = made
    return made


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
        frame=lambda r: macos_read.ax.rect_from(r), text=macos_read.ax.text,
        actions=lambda r: [], settable=lambda *_: False, get_param=lambda *_: None)
    monkeypatch.setattr(macos_read, "ax", fake)
    monkeypatch.setattr(macos, "ax", fake)
    monkeypatch.setattr(macos_apps, "shows_websites", lambda bundle: bundle.stem == "Browser")
    return macos.MacDesktop.__new__(macos.MacDesktop)


def state(desktop, roots, app="Browser", of=None, window_id=1):
    front = macos_read.Front(1, {}, of, window_id)
    return desktop._address(front, roots, Path(f"/{app}.app"))


@pytest.mark.parametrize("address, app, url, expected", [
    ("https://a.example/", "Browser", "https://a.example/", Address.WEBSITE),
    (SimpleNamespace(absoluteString=lambda: "https://a.example/"), "Browser", "https://a.example/", Address.WEBSITE),
    ("chrome://newtab/", "Browser", "", Address.OTHER),
    (None, "Browser", "", Address.UNREADABLE),
    (None, "Mail", "", Address.NONE),
])
def test_a_page(desktop, address, app, url, expected):
    assert state(desktop, [window(page(address))], app)[:2] == (url, expected)


def test_link_address_is_carried_into_the_element(desktop):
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


def test_pages_side_by_side_all_count_but_not_frames_inside_one(desktop):
    small = page("https://b.example/", HALF)
    seen = state(desktop, [window(page("https://a.example/"), small)])
    assert seen == ("https://a.example/", Address.WEBSITE, ("https://a.example/", "https://b.example/"))
    text = Node("AXStaticText", HALF, HALF)
    seen = state(desktop, [window(page("https://a.example/"), page(None, HALF, [text]))])
    assert seen[:2] == ("https://a.example/", Address.UNREADABLE)
    assert state(desktop, [window(page("https://a.example/"), page(None, HALF))])[1] is Address.WEBSITE
    outer = page("https://a.example/", kids=[page(None, HALF, [text])])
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
    front = ref("AXWindow", ref("AXToolbar", field)) if typed is not None else ref("AXWindow")
    assert state(desktop, [window()], of=front)[1] is expected


ASKS = "a.example wants to: Know your location"


def alert(title, web=False):
    return Node("AXGroup", HALF, HALF, subrole="AXApplicationAlertDialog", title=title, web=web)


@pytest.mark.parametrize("title, expected", [
    (ASKS, ("https://a.example/", Address.WEBSITE)),
    ("Save password?", ("", Address.UNREADABLE)),  # the main window may show another website
])
def test_only_behind_a_permission_question_is_the_main_window_asked(desktop, title, expected):
    main = ref("AXWindow", ref("AXWebArea", AXURL="https://a.example/"))
    front = macos_read.Front(1, {"AXMainWindow": main}, ref("AXWindow"), 2)
    asking = Node("AXWindow", HALF, HALF, title=title, kids=[alert(title)], ref=front.window)
    assert desktop._address(front, [asking], Path("/Browser.app"))[:2] == expected


@pytest.mark.parametrize("focused", [True, False])
def test_a_question_in_another_window_still_blocks_but_does_not_supply_the_address(desktop, monkeypatch, focused):
    main = ref("AXWindow", ref("AXWebArea", AXURL="https://a.example/"))
    asking = Node("AXWindow", HALF, HALF, title=ASKS, kids=[alert(ASKS)], ref=ref("AXWindow", AXTitle=ASKS))
    other = Node("AXWindow", WHOLE, WHOLE, ref=ref("AXWindow"))
    front = macos_read.Front(1, {"AXMainWindow": main}, asking.ref if focused else other.ref, 2)
    roots = [asking] if focused else [asking, other]
    app = SimpleNamespace(bundleURL=lambda: SimpleNamespace(path=lambda: "/Browser.app"),
                          localizedName=lambda: "Browser", bundleIdentifier=lambda: "browser")
    monkeypatch.setattr(macos, "NSRunningApplication", SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: app))
    monkeypatch.setattr(macos_apps, "names", lambda bundle: ())
    monkeypatch.setattr(macos_read, "surfaces", list)
    monkeypatch.setattr(macos_screen, "usable", lambda window: WHOLE)
    desktop._web = SimpleNamespace(enable=lambda pid, app: False)
    desktop._front = lambda: front
    desktop._read = lambda front, deadline: (roots, False)
    desktop._window_rect = lambda front: WHOLE
    monkeypatch.setattr(macos.ax, "secure_input", lambda: False, raising=False)

    seen = desktop.observe()
    assert seen.dialog == ASKS and seen.asks_permission
    assert seen.address is (Address.WEBSITE if focused else Address.UNREADABLE)
    assert seen.addresses == (("https://a.example/",) if focused else ())
    for never in (Never(), Never(sites=("blocked.example",))):
        assert "permission" in blocked_place(seen, never)


@pytest.mark.parametrize("kid, asks", [
    (alert(ASKS), True),
    (Node("AXGroup", HALF, HALF, kids=[alert(ASKS)]), True),  # the copy in the window with the page
    (alert(f"{'a' * 200}.example wants to: Know your location"), True),
    (alert("Save password?"), False),
    (alert("Choose what your team wants to: review or share", web=True), False),
])
def test_a_permission_question_is_the_browsers_own(kid, asks):
    assert bool(macos.permission_question(window(kid))) is asks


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


def test_a_long_page_leaves_time_for_what_is_around_it(desktop):
    long = ref("AXWebArea", *(ref("AXStaticText", AXTitle=str(i)) for i in range(100)))
    strip = ref("AXTabGroup", ref("AXGroup", ref("AXRadioButton", AXSubrole="AXTabButton", AXTitle="News")))
    root, cut = macos_read.walk(ref("AXWindow", long, strip), WHOLE, deadline=float("inf"), max_nodes=30)
    assert cut and [k.role for k in root.kids] == ["AXWebArea", "AXTabGroup"]
    assert macos.tab_places([root]) == (("News", WHOLE),)


FLAT = {"AXPosition": SimpleNamespace(x=0, y=2000), "AXSize": SimpleNamespace(width=800, height=0)}  # out of view


SLIVER = {"AXPosition": SimpleNamespace(x=0, y=0), "AXSize": SimpleNamespace(width=800, height=1)}  # above the view


def unseen(count, **frame):
    frame = frame or FLAT
    return [ref("AXGroup", ref("AXStaticText", **frame), **frame) for _ in range(count)]


def titles(root):
    return {n.title for n in root.walk() if n.title}


@pytest.mark.parametrize("kids", [
    lambda link: [ref("AXGroup", *unseen(100), **FLAT), link],
    lambda link: [ref("AXGroup", link, *unseen(100), **FLAT)],
    lambda link: [*unseen(20, **SLIVER), link],
    lambda link: [ref("AXGroup", link, **FLAT), ref("AXRow", *unseen(100), **SLIVER)],
], ids=["beside a flat box", "inside one", "below the top edge", "inside one, with a row at the top edge"])
def test_what_is_in_view_is_read_before_what_is_not(desktop, kids):
    """Chrome squeezes much of a long page flat, and what is above the view to a line at its top edge. A box like that may
    still hold something in view."""
    deep = ref("AXGroup", ref("AXGroup", ref("AXLink", AXTitle="History")))
    root, cut = macos_read.walk(ref("AXWebArea", *kids(deep)), WHOLE, deadline=float("inf"), max_nodes=25)
    assert cut and "History" in titles(root)
    assert any(n.unread for n in root.walk() if n is not root)  # what was not reached is said


def test_of_what_is_out_of_view_only_the_way_to_something_in_view_is_read(desktop, monkeypatch):
    link = ref("AXLink", AXTitle="History")
    rest = [ref("AXGroup", *(ref("AXStaticText", **FLAT) for _ in range(10)), **FLAT) for _ in range(99)]
    flat = ref("AXGroup", *rest, ref("AXGroup", link, **FLAT), **FLAT)
    texts = [kid for group in rest for kid in group["AXChildren"]]
    monkeypatch.setattr(macos_read.ax, "get_param", lambda ref, name, what: (
        [link, flat] if what["AXVisibleOnly"] else texts[:what["AXResultsLimit"]]))
    root, cut = macos_read.walk(ref("AXWebArea", flat), WHOLE, deadline=float("inf"))
    assert not cut and "History" in titles(root)
    assert sum(1 for _ in root.walk()) < 150  # of 1,092
    assert macos_read.texts([root], float("inf")) == 100


def test_a_very_wide_box_in_one_page_does_not_hide_things_in_the_page_beside_it(desktop, monkeypatch):
    """The wide page asks before the other page is known. Both pages need their own answer to fit the budget."""
    here, there = ref("AXLink", AXTitle="Here"), ref("AXLink", AXTitle="There")
    texts = [ref("AXStaticText", **FLAT) for _ in range(5000)]
    wide = ref("AXWebArea", *texts[:4000], here, *texts[4000:])
    other = ref("AXWebArea", ref("AXGroup", *unseen(100), ref("AXGroup", there, **FLAT), **FLAT))
    monkeypatch.setattr(macos_read.ax, "get_param", lambda page, name, what: [here if page is wide else there])
    root, cut = macos_read.walk(ref("AXWindow", wide, other), WHOLE, deadline=float("inf"), max_nodes=150)
    assert not cut and titles(root) == {"Here", "There"}


@pytest.mark.parametrize("answer", ["unsupported", "empty", "frame unknown", "parent unknown"])
def test_an_answer_that_cannot_be_trusted_hides_nothing(desktop, monkeypatch, answer):
    link = ref("AXLink", AXTitle="History")
    page = ref("AXWebArea", ref("AXGroup", *unseen(100), ref("AXGroup", link, **FLAT), **FLAT))
    if answer == "parent unknown":
        del link["AXParent"]
    if answer == "frame unknown":
        get_many = macos_read.ax.get_many
        monkeypatch.setattr(macos_read.ax, "get_many", lambda r, names: (
            (0, {}) if "AXParent" in names else get_many(r, names)))
    found = {"unsupported": None, "empty": []}.get(answer, [link])
    monkeypatch.setattr(macos_read.ax, "get_param", lambda *_: found)
    root, cut = macos_read.walk(page, WHOLE, deadline=float("inf"))
    assert not cut and "History" in titles(root)


@pytest.mark.parametrize("count", [201, 3100])
def test_a_wide_row_is_known_again_by_the_cells_that_were_read(desktop, monkeypatch, count):
    def place(i):  # 90 to 94 are in view, beyond the shortened row name
        return {"AXPosition": SimpleNamespace(x=(i - 90) * 160, y=0), "AXSize": SimpleNamespace(width=160, height=30)}

    cells = [ref("AXCell", ref("AXStaticText", AXValue="Same" if i < 10 else f"Item{i}", **place(i)), **place(i))
             for i in range(count)]
    monkeypatch.setattr(macos_read.ax, "get_param", lambda *_: cells[90:95])
    root, _ = macos_read.walk(ref("AXWebArea", ref("AXRow", *cells)), WHOLE, deadline=float("inf"))
    assert "Item90" in {n.value for n in root.walk()}
    handle = next(e.handle for e in plain.read([root], WHOLE, browser=True).elements if e.role == "row")
    assert desktop._same_row(handle.ref, handle, handle.name)
    cells[90]["AXChildren"][0]["AXValue"] = "Other"
    assert not desktop._same_row(handle.ref, handle, handle.name)


@pytest.mark.parametrize("count, short", [(20, "observed"), (5, "checked")])
def test_a_web_row_that_was_not_read_completely_is_refused(desktop, monkeypatch, count, short):
    """Its name is cut off before the cells that are missing, so it can't tell."""
    row = ref("AXRow", *(ref("AXCell", ref("AXStaticText", AXValue=f"{i} " + "long " * 20)) for i in range(count)))
    nodes = count + 4  # the row, its cells and three of their texts
    root, _ = macos_read.walk(ref("AXWebArea", row), WHOLE, deadline=float("inf"),
                              max_nodes=nodes + 1 if short == "observed" else 3000)
    handle = next(e.handle for e in plain.read([root], WHOLE, browser=True).elements if e.handle.row_ref is row)
    if short == "checked":
        walk = macos_read.walk
        monkeypatch.setattr(macos_read, "walk", lambda *args, **how: walk(*args, **how, max_nodes=nodes))
    assert not desktop._same_row(row, handle, handle.row_name)


def test_a_wide_web_row_found_by_sight_can_be_clicked(desktop, monkeypatch):
    row = ref("AXRow", *(ref("AXCell", ref("AXStaticText", AXValue="0")) for _ in range(50)))
    ref("AXWebArea", row)
    monkeypatch.setattr(macos, "_hit", lambda *_: row)
    monkeypatch.setattr(macos_read.ax, "SYSTEM", None, raising=False)
    monkeypatch.setattr(macos_read.ax, "pid_of", lambda _: 1, raising=False)
    desktop._front = lambda: macos_read.Front(1, {}, ref("AXWindow"), 5)
    found = desktop.element_at(400, 300)
    assert found.role == "row" and desktop._same_row(row, found.handle, found.handle.name)


@pytest.mark.parametrize("flat", [False, True], ids=["rows queued together", "rows inside a flat table"])
def test_every_row_of_a_wide_table_shows_its_cells_in_view(desktop, monkeypatch, flat):
    def place(i):  # 50 to 54 are in view
        return {"AXPosition": SimpleNamespace(x=(i - 50) * 160, y=0), "AXSize": SimpleNamespace(width=160, height=30)}

    rows = [[ref("AXCell", ref("AXStaticText", AXTitle=f"{r}/{i}", **place(i)), **place(i)) for i in range(100)]
            for r in range(40)]
    seen = [cell for row in rows for cell in row[50:55]]
    monkeypatch.setattr(macos_read.ax, "get_param", lambda *_: seen)
    lines = [ref("AXRow", *row) for row in rows]
    if flat:  # Hidden spacers between rows must not hold up the next visible row.
        lines = [kid for line in lines for kid in (line, ref("AXGroup", **FLAT))]
    table = ref("AXGroup", *lines, **(FLAT if flat else {}))
    root, cut = macos_read.walk(ref("AXWebArea", table), WHOLE, deadline=float("inf"), max_nodes=1000 if flat else 3000)
    assert {f"{r}/{i}" for r in range(40) for i in range(50, 55)} <= titles(root)
    if not flat:
        assert not cut
        first = root.kids[0].kids[0]
        assert [c.ref for c in first.kids] == [c for c in rows[0] if c in first.places]


def test_a_frame_that_was_not_asked_about_does_not_hold_up_rows_in_view(desktop, monkeypatch):
    def place(i):  # 50 to 54 are in view
        return {"AXPosition": SimpleNamespace(x=(i - 50) * 160, y=0), "AXSize": SimpleNamespace(width=160, height=30)}

    rows = [ref("AXRow", *(ref("AXCell", AXTitle=f"{r}/{i}", **place(i)) for i in range(100))) for r in range(40)]
    seen = [cell for row in rows for cell in row["AXChildren"][50:55]]
    # Half of the rows are deeper, so what is in the frame gets its turn between the two halves.
    tables = ref("AXGroup", *rows[:20], **FLAT), ref("AXGroup", ref("AXGroup", *rows[20:], **FLAT), **FLAT)
    frame = ref("AXWebArea", *(ref("AXGroup", *unseen(1), **FLAT) for _ in range(12)))
    monkeypatch.setattr(macos_read.ax, "get_param", lambda *_: seen)
    root, _ = macos_read.walk(ref("AXWebArea", *tables, frame), WHOLE, deadline=float("inf"), max_nodes=700)
    assert {cell["AXTitle"] for cell in seen} <= titles(root)


def test_neighbours_out_of_view_wait_for_visible_rows_and_are_chosen_after_them(desktop, monkeypatch):
    def place(i):  # 50 to 54 are in view
        return {"AXPosition": SimpleNamespace(x=(i - 50) * 160, y=0), "AXSize": SimpleNamespace(width=160, height=30)}

    def card(title, **frame):
        return ref("AXGroup", *(ref("AXStaticText", AXTitle=f"{title} {i}", **frame) for i in range(50)), **frame)

    row = ref("AXRow", *(ref("AXCell", ref("AXStaticText", AXTitle=f"cell {i}", **place(i)), **place(i)) for i in range(100)))
    shown = card("shown")
    # The list with the visible card is in a flat box, and is found after other things out of view.
    cards = ref("AXGroup", shown, card("near", **FLAT))
    page = ref("AXWebArea", ref("AXGroup"), ref("AXGroup", *unseen(100), **FLAT), row, ref("AXGroup", cards, **FLAT))
    monkeypatch.setattr(macos_read.ax, "get_param", lambda *_: [*row["AXChildren"][50:55], shown, *shown["AXChildren"]])
    whole, cut = macos_read.walk(page, WHOLE, deadline=float("inf"))
    assert not cut and {"near 0", "near 49"} <= titles(whole)
    order = [n.ref for n in whole.walk()]
    spare = sum(1 for n in whole.walk() if n.title.startswith("near"))
    tight, cut = macos_read.walk(page, WHOLE, deadline=float("inf"), max_nodes=len(order) - 2 * spare)
    found = next(n for n in tight.walk() if n.ref is row)
    assert cut and len(found.kids) == len(found.places) and not any(n.unread for n in found.walk())


def test_what_is_in_view_inside_flat_boxes_does_not_delay_asking(desktop, monkeypatch):
    asked = []
    monkeypatch.setattr(macos_read.ax, "get_param", lambda *_: asked.append(1))
    flat = [ref("AXGroup", ref("AXGroup"), **FLAT) for _ in range(40)]  # fewer than make it ask by themselves
    box = ref("AXGroup", *(ref("AXStaticText", **FLAT) for _ in range(macos_read.MUCH_UNSURE)))
    deep = ref("AXGroup", ref("AXGroup", ref("AXGroup", box, **FLAT), **FLAT), **FLAT)
    page = ref("AXWebArea", *flat, deep)
    counts = []
    found = macos_read._Page.found
    monkeypatch.setattr(macos_read._Page, "found", lambda self, *args: (found(self, *args), counts.append(self._unsure)))
    macos_read.walk(page, WHOLE, deadline=float("inf"))
    assert min(counts) >= 0 and asked


def test_looking_up_parents_stops_in_time(desktop, monkeypatch):
    clock = [0.0]

    def get(ref, name):
        clock[0] += 0.1
        return ref.get(name)

    link = top = ref("AXLink", AXTitle="History")
    for _ in range(40):
        top = ref("AXGroup", top, **FLAT)
    monkeypatch.setattr(macos_read, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(macos_read.ax, "get", get)
    monkeypatch.setattr(macos_read.ax, "get_param", lambda *_: [link])
    root, _ = macos_read.walk(ref("AXWebArea", ref("AXGroup", *unseen(100), top, **FLAT)), WHOLE, deadline=0.6)
    assert clock[0] < 0.6 and "History" in titles(root)  # there was time left to read without the answer


def test_password_children_are_never_read(desktop):
    field = ref("AXTextField", ref("AXStaticText", AXValue="private"), AXSubrole="AXSecureTextField")
    root, _ = macos_read.walk(field, WHOLE, deadline=float("inf"))
    assert root.secure and not root.kids

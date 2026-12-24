"""Choosing and naming elements, on hand-made trees. Runs anywhere."""
from __future__ import annotations

from openskydive.desktop.macos_tree import (
    MAX_ELEMENTS,
    MAX_TEXTS,
    Node,
    build,
    close_buttons,
    dialog_text,
    list_infos,
    read_tree,
)
from openskydive.types import ListInfo, Rect


def node(role, x=0, y=0, w=100, h=20, *kids, **attrs):
    rect = Rect(x, y, w, h)
    return Node(role, rect, attrs.pop("visible", rect), kids=list(kids), **attrs)


def text(value, x=0, y=0, w=60, h=16, **attrs):
    return node("AXStaticText", x, y, w, h, value=value, **attrs)


def window(*kids, **attrs):
    return node("AXWindow", 0, 0, 800, 600, *kids, **attrs)


def listed(*roots):
    return [(e.role, e.name) for e in build(list(roots))[0]]


def test_name_prefers_title_then_description_then_label_then_contents():
    assert listed(window(
        node("AXButton", y=0, title="Save", desc="Saves"),
        node("AXButton", y=30, desc="Compose"),
        node("AXTextField", y=60, label="Subject", placeholder="Type here"),
        node("AXTextField", y=90, placeholder="Find"),
        node("AXButton", 0, 120, 100, 20, text("Send", y=120)),
        node("AXButton", y=150, identifier="shareLinkButton"),
        node("AXButton", y=180),
    )) == [
        ("button", "Save"), ("button", "Compose"), ("textfield", "Subject"),
        ("textfield", "Find"), ("button", "Send"), ("button", "share link"),
    ]


def test_field_takes_its_name_from_the_text_beside_or_above_it():
    assert listed(window(
        text("Email:", 0, 10), node("AXTextField", 80, 8, 200, 24),
        text("Message", 0, 50), node("AXTextArea", 0, 70, 300, 100),
        text("Unrelated", 600, 300),
    )) == [("textfield", "Email"), ("textarea", "Message"), ("text", "Unrelated")]


def test_row_is_named_by_its_text_and_lends_it_to_its_buttons():
    row = node(
        "AXRow", 0, 0, 400, 30,
        node("AXCell", 0, 0, 300, 30, text("Tom"), text("Invoice", 80)),
        node("AXCell", 300, 0, 100, 30, node("AXButton", 310, 5, title="Archive")),
    )
    first, second = build([window(node("AXTable", 0, 0, 400, 300, row))])[0]
    assert (first.role, first.name) == ("row", "Tom, Invoice")
    assert (second.name, second.context) == ("Archive", "Tom, Invoice")
    assert first.handle.point == (30, 8)  # on the text, not on a button in the middle
    assert second.handle.row_name == "Tom, Invoice"


def test_repeated_buttons_get_the_text_of_their_own_card():
    def card(y, title):
        return node(
            "AXGroup", 0, y, 300, 50, text(title, 0, y), node("AXButton", 200, y, title="Delete"),
            web=True,
        )

    elements = build([window(card(0, "Invoice Tom"), card(60, "Invoice Anna"))])[0]
    assert [e.context for e in elements if e.role == "button"] == ["Invoice Tom", "Invoice Anna"]


def test_secure_fields_never_carry_a_value():
    field = node("AXTextField", subrole="AXSecureTextField", title="Password", value="hunter2")
    (element,) = build([window(field)])[0]
    assert element.secure and element.value is None and not element.editable
    assert "hunter2" not in repr(element)
    row = node("AXRow", 0, 0, 400, 30, text("Login"), field)
    assert "hunter2" not in repr(build([window(row)])[0])


def test_toggles():
    elements = build([window(
        node("AXCheckBox", y=0, title="Dark", value=1),
        node("AXRadioButton", y=30, title="Small", value=0),
        node("AXTabGroup", 0, 60, 300, 100, node("AXRadioButton", 0, 60, title="Tab", value=1)),
    )])[0]
    assert [(e.role, e.checked, e.selected) for e in elements] == [
        ("checkbox", True, False), ("radio", False, False), ("tab", None, True),
    ]


def test_a_mixed_or_unknown_checkbox_is_neither_on_nor_off():
    values = [0, False, "0", 1, True, 2, None]
    elements = build([window(*(
        node("AXCheckBox", y=i * 30, title=f"C{i}", value=v) for i, v in enumerate(values)
    ))])[0]
    assert [e.checked for e in elements] == [False, False, False, True, True, None, None]
    assert {e.role for e in elements} == {"checkbox"}


def test_noise_is_left_out():
    assert listed(window(
        node("AXButton", subrole="AXCloseButton", desc="close"),
        node("AXScrollBar"),
        node("AXButton", y=40, title="Hidden", visible=None),
        node("AXButton", y=60, title="Sliver", visible=Rect(0, 60, 100, 2)),
        text("Doc", title=""),
        title="Doc",
    )) == []


def test_reading_order_finishes_a_sidebar_before_the_content():
    sidebar = node(
        "AXScrollArea", 0, 50, 200, 500,
        node("AXButton", 0, 300, title="C"), node("AXButton", 0, 60, title="B"),
    )
    content = node(
        "AXScrollArea", 200, 50, 600, 500,
        node("AXButton", 500, 62, title="E"), node("AXButton", 210, 60, title="D"),
    )
    toolbar = node("AXToolbar", 0, 0, 800, 50, node("AXButton", 0, 10, title="A"))
    assert [n for _, n in listed(window(content, sidebar, toolbar))] == list("ABCDE")


def test_web_paragraph_is_one_text_and_clickable_groups_are_buttons():
    page = node(
        "AXWebArea", 0, 0, 800, 600,
        node("AXGroup", 0, 0, 300, 20, text("Hello", web=True), text("world", 60, web=True),
             web=True),
        node("AXGroup", 0, 40, 100, 20, text("Open menu", 0, 40, web=True),
             web=True, pressable=True),
        web=True,
    )
    assert listed(window(page)) == [("text", "Hello world"), ("button", "Open menu")]


def test_containers_repeating_the_window_title_are_not_context():
    toolbar = node("AXToolbar", 0, 0, 800, 50, node("AXButton", 0, 10, title="Back"))
    group = node("AXGroup", 0, 0, 800, 600, toolbar, node("AXButton", 0, 80, title="Pay"),
                 title="Shop")
    elements = build([window(group, title="Shop - Browser")])[0]
    assert [(e.name, e.context) for e in elements] == [("Back", "toolbar"), ("Pay", "")]
    group.title, group.subrole = "Shop - Browser", "AXDialog"  # as Chromium does
    page = window(group, title="Shop - Browser")
    assert build([page])[0][1].context == "" and dialog_text(page) == ""


def test_container_named_in_the_window_title_is_context_unless_it_fills_the_window():
    inbox = node("AXTable", 200, 0, 300, 600, node("AXButton", 200, 80, title="Sort"),
                 title="Inbox")
    assert build([window(inbox, title="Inbox - Mail")])[0][0].context == "Inbox"


def test_dialog_text_uses_the_question_not_the_word_alert():
    sheet = node("AXSheet", 0, 0, 300, 200, text("Delete it?"), text("No undo.", 0, 30),
                 desc="alert")
    assert dialog_text(sheet) == "Delete it? No undo."
    assert dialog_text(window()) == ""
    alert = window(node("AXButton", title="OK"), subrole="AXDialog", title="Low battery")
    assert dialog_text(alert) == "Low battery"
    assert build([alert])[0][0].context == "Low battery"


def test_long_lists_are_capped_but_keep_the_focused_field():
    buttons = [node("AXButton", 0, i * 30, title=f"B{i}") for i in range(MAX_ELEMENTS + 100)]
    field = node("AXTextField", 0, len(buttons) * 30, title="Here", focused=True)
    elements, cut = build([window(*buttons, field)])
    assert cut and len(elements) == MAX_ELEMENTS
    assert elements[-1].name == "Here" and elements[-1].id == MAX_ELEMENTS


def test_text_may_use_the_room_that_controls_leave():
    def seen(texts, buttons):
        elements, cut = build([window(
            *(text(f"Line {i}", 0, i * 30) for i in range(texts)),
            *(node("AXButton", 400, i * 30, title=f"B{i}") for i in range(buttons)),
        )])
        return sum(e.role == "text" for e in elements), len(elements), cut

    assert seen(150, 10) == (150, 160, False)
    assert seen(MAX_ELEMENTS + 50, 10) == (MAX_ELEMENTS - 10, MAX_ELEMENTS, True)
    assert seen(MAX_ELEMENTS, MAX_ELEMENTS) == (MAX_TEXTS, MAX_ELEMENTS, True)


def table(names, x=0, visible=3, **attrs):
    """Rows of which the first `visible` are in view."""
    rows = [
        node("AXRow", x, i * 30, 200, 28, text(n, x, i * 30), selected=n.startswith("*"),
             visible=Rect(x, i * 30, 200, 28) if i < visible else None)
        for i, n in enumerate(names)
    ]
    attrs = {"selected_count": sum(n.startswith("*") for n in names), "row_count": len(names)} | attrs
    return node("AXTable", x, 0, 200, 90, *rows, **attrs)


def test_a_list_reports_what_is_out_of_view():
    root = window(table(["*Tom", "Anna", "Omar", "Lea", "*Noa"]))
    elements = build([root])[0]
    assert [e.name for e in elements] == ["*Tom", "Anna", "Omar"]
    assert list_infos([root]) == {elements[0].list: ListInfo(selected=2, unseen=2)}


def test_two_lists_without_names_stay_apart():
    root = window(table(["*Work", "Recipes"]), table(["*Shopping", "Budget"], 210))
    root.kids[1].focused = True
    elements, infos = build([root])[0], list_infos([root])
    side, notes = (next(e.list for e in elements if e.name == n) for n in ("*Work", "*Shopping"))
    assert side != notes and infos[notes].focused and not infos[side].focused


def test_nothing_is_said_about_a_list_that_was_not_read_completely():
    half, whole = table(["Tom", "Anna"]), table(["Omar"], 210)
    half.kids[1].unread = True
    root = window(half, whole)
    elements = build([root])[0]
    assert list(list_infos([root])) == [next(e.list for e in elements if e.name == "Omar")]


def test_a_collection_with_sections_has_an_unknown_length():
    cells = [node("AXCell", 0, i * 30, 80, 28, text(f"Item {i}", 0, i * 30)) for i in range(4)]
    sections = [node("AXList", 0, 0, 200, 90, *cells[:2]), node("AXList", 0, 60, 200, 90, *cells[2:])]
    outer = node("AXList", 0, 0, 200, 200, *sections, selected_count=1, row_count=2)
    elements = build([window(outer)])[0]
    infos = list_infos([window(outer)])
    assert {e.list for e in elements} == {next(k for k, i in infos.items() if i.selected == 1)}
    assert infos[elements[0].list].unseen is None


def test_rows_fields_and_the_selection_survive_a_long_window():
    many = MAX_ELEMENTS + 50
    rows = table([f"Row {i}" for i in range(many)], visible=many)
    buttons = [node("AXButton", 300, i * 30, title=f"B{i}") for i in range(100)]
    field = node("AXTextArea", 500, 0, 100, 900, editable=True, desc="Body")
    elements, shortened = build([window(*buttons, rows, field)])
    assert shortened and sum(e.role == "row" for e in elements) == many
    assert any(e.name == "Body" for e in elements)


def test_a_date_is_not_the_name_of_the_text_below_it():
    (_, body) = build([window(
        text("December 22, 2026 at 3:40 PM", 0, 0, 200), node("AXTextArea", 0, 20, 300, 200),
    )])[0]
    assert (body.role, body.name) == ("textarea", "")


def test_a_long_text_of_a_page_is_also_kept_in_full():
    long = "The bakery opens early and bakes bread. " * 20 + "Night shifts are paid double."

    def page(*kids):
        return build([window(node("AXWebArea", 0, 0, 800, 600, *kids, web=True))])[0]

    (one,) = page(text(long, y=20, w=700, web=True))
    assert one.name.endswith("…") and len(one.name) == 200 and one.full == long
    (joined,) = page(node("AXGroup", 0, 20, 700, 200, text(long, y=20, web=True), web=True))  # as one paragraph
    assert joined.name == one.name and joined.full == long
    (cut,) = page(text("word " * 2000, y=20, w=700, web=True))
    assert len(cut.full) <= 4000 and cut.full.endswith("…")
    assert page(text("Short.", y=20, web=True))[0].full == ""
    assert build([window(text(long, y=20))])[0][0].full == ""  # not a page
    link = node("AXLink", 0, 20, 700, 40, title=long, web=True)
    assert page(link)[0].full == "" and len(page(link)[0].name) == 120
    secret = node("AXTextField", 0, 20, 100, 20, subrole="AXSecureTextField", value="hunter2", web=True)
    around = node("AXGroup", 0, 20, 700, 200, text(long, y=60, web=True), secret, web=True)
    assert "hunter2" not in repr([(e.name, e.full, e.value) for e in page(around)])


def tab(name, x, *kids, **attrs):
    return node("AXRadioButton", x, 0, 150, 40, *kids, desc=name, subrole="AXTabButton", **attrs)


def test_close_buttons_of_tabs():
    strip = node(
        "AXTabGroup", 0, 0, 800, 40,
        tab("One", 0, node("AXButton", 120, 7, 26, 26, desc="Mute tab"), node("AXButton", 90, 7, 26, 26, desc="Close")),
        tab("Two", 200), tab("Three", 400, node("AXButton", 520, 7, 26, 26, desc="Mute tab")),
    )
    elements, _, where = read_tree([window(strip)])
    ids = [e.id for e in elements]
    closers = close_buttons(elements, where, browser=True)
    assert [e.id for e in elements] == ids  # nothing else is numbered differently
    assert [(e.id, e.name, e.context, e.closes, e.unshown) for e in closers] == [
        (4, "Close", "One", 1, False), (5, "Close", "Two", 2, True), (6, "Close", "Three", 3, True)]
    assert closers[0].handle.point == (103, 20) and closers[1].handle.point == elements[1].handle.point
    # Outside a browser nothing is made up: its shortcut may do something else there.
    assert [e.context for e in close_buttons(elements, where, browser=False)] == ["One"]


def test_tabs_of_a_web_page_get_none():
    page = node("AXWebArea", 0, 0, 800, 600, node(
        "AXTabGroup", 0, 0, 800, 40, tab("Docs", 0, node("AXButton", 90, 7, 26, 26, desc="Close"), web=True),
        web=True), web=True)
    elements, _, where = read_tree([window(page)])
    assert close_buttons(elements, where, browser=True) == []

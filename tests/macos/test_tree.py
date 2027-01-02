"""Choosing and naming elements, on hand-made trees. Runs anywhere."""
from __future__ import annotations

from jumpseat.desktop import plain
from jumpseat.desktop.macos_tree import Node, dialog_text, find_dialog
from jumpseat.types import Rect


def node(role, x=0, y=0, w=100, h=20, *kids, **attrs):
    rect = Rect(x, y, w, h)
    return Node(role, rect, attrs.pop("visible", rect), kids=list(kids), **attrs)


def text(value, x=0, y=0, w=60, h=16, **attrs):
    return node("AXStaticText", x, y, w, h, value=value, **attrs)


def window(*kids, **attrs):
    return node("AXWindow", 0, 0, 800, 600, *kids, **attrs)


def read(*roots):
    return plain.read(list(roots), browser=False).elements


def listed(*roots):
    return [(e.role, e.name) for e in read(*roots)]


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
        ("textfield", "Find"), ("button", "Send"), ("button", "share link"), ("button", ""),
    ]


def test_web_composer_exposes_editor_and_individual_action_buttons():
    editor = node("AXTextArea", placeholder="Message", editable=True, focused=True, web=True, ref=42)
    group = node("AXGroup", 0, 0, 300, 50, editor, web=True)
    send = node("AXButton", 250, 50, 40, 20, title="Send", web=True, ref=43)
    actions = node("AXGroup", 0, 50, 300, 30, node("AXButton", title="Attach file"), send)
    button = node("AXButton", 0, 0, 300, 80, group, text("Message"), actions,
                  web=True, title="Message Attach file Send")
    root = window(button)
    seen = plain.read([root], browser=False)
    elements, where = seen.elements, seen.where
    assert [(e.role, e.name) for e in elements] == [
        ("button", "Message Attach file Send"), ("textarea", "Message"),
        ("button", "Attach file"), ("button", "Send"),
    ]
    field = elements[1]
    assert field.focused and field.editable and field.handle.ref == 42
    assert where[field.id] == ((root, button, group), editor)
    target = elements[-1]
    assert target.handle.ref == 43 and target.handle.point == (270, 60)
    assert where[target.id] == ((root, button, actions), send)


def test_web_composer_keeps_overlapping_same_name_editor_and_handles():
    editor = node("AXTextArea", 0, 0, 300, 76, placeholder="Message", value="Draft",
                  editable=True, focused=True, web=True, ref=42)
    send = node("AXButton", 250, 50, 40, 20, title="Send", web=True, ref=43)
    composer = node("AXButton", 0, 0, 300, 80, editor, send, web=True, title="Message", ref=41)
    page = node("AXWebArea", 0, 0, 800, 600, composer, web=True)
    root = window(page)
    seen = plain.read([root], browser=False)
    elements, where = seen.elements, seen.where
    assert [(e.role, e.name) for e in elements] == [
        ("button", "Message"), ("textarea", "Message"), ("button", "Send"),
    ]
    outer, field, target = elements
    assert outer.page and outer.handle.web and outer.handle.press and outer.handle.ref == 41
    assert field.page and field.editable and field.focused and field.value == "Draft"
    assert field.handle.web and not field.handle.press and field.handle.ref == 42
    assert field.handle.rect == Rect(0, 0, 300, 76) and field.handle.point == (150, 38)
    assert where[field.id] == ((root, page, composer), editor)
    assert target.page and target.handle.web and target.handle.press and target.handle.ref == 43
    assert target.handle.point == (270, 60)
    assert where[target.id] == ((root, page, composer), send)


def test_web_composer_keeps_overlapping_editable_combobox():
    combo = node("AXComboBox", 0, 0, 300, 76, title="Search", editable=True, web=True, ref=12)
    composer = node("AXButton", 0, 0, 300, 80, combo, web=True, title="Search", ref=11)
    page = node("AXWebArea", 0, 0, 800, 600, composer, web=True)
    root = window(page)
    seen = plain.read([root], browser=False)
    elements, where = seen.elements, seen.where
    assert [(e.role, e.name) for e in elements] == [("button", "Search"), ("combobox", "Search")]
    assert elements[1].editable and elements[1].handle.ref == 12
    assert where[elements[1].id] == ((root, page, composer), combo)


def test_field_takes_its_name_from_the_text_beside_or_above_it():
    assert listed(window(
        text("Email:", 0, 10), node("AXTextField", 80, 8, 200, 24),
        text("Message", 0, 50), node("AXTextArea", 0, 70, 300, 100),
        text("Unrelated", 600, 300),
    )) == [("text", "Email:"), ("textfield", "Email"), ("text", "Message"), ("textarea", "Message"), ("text", "Unrelated")]


def test_row_is_named_by_its_text_and_lends_it_to_its_buttons():
    row = node(
        "AXRow", 0, 0, 400, 30,
        node("AXCell", 0, 0, 300, 30, text("Tom"), text("Invoice", 80)),
        node("AXCell", 300, 0, 100, 30, node("AXButton", 310, 5, title="Archive")),
    )
    first, second = read(window(node("AXTable", 0, 0, 400, 300, row)))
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

    elements = read(window(card(0, "Invoice Tom"), card(60, "Invoice Anna")))
    assert [e.context for e in elements if e.role == "button"] == ["Invoice Tom", "Invoice Anna"]


def test_secure_fields_never_carry_a_value():
    field = node("AXTextField", subrole="AXSecureTextField", title="Password", value="hunter2")
    (element,) = read(window(field))
    assert element.secure and element.value is None and not element.editable
    assert "hunter2" not in repr(element)
    row = node("AXRow", 0, 0, 400, 30, text("Login"), field)
    assert "hunter2" not in repr(read(window(row)))


def test_a_mixed_or_unknown_checkbox_is_neither_on_nor_off():
    values = [0, False, "0", 1, True, 2, None]
    elements = read(window(*(
        node("AXCheckBox", y=i * 30, title=f"C{i}", value=v) for i, v in enumerate(values)
    )))
    assert [e.checked for e in elements] == [False, False, False, True, True, None, None]
    assert {e.role for e in elements} == {"checkbox"}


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


def test_container_named_in_the_window_title_is_context_unless_it_fills_the_window():
    inbox = node("AXTable", 200, 0, 300, 600, node("AXButton", 200, 80, title="Sort"),
                 title="Inbox")
    assert read(window(inbox, title="Inbox - Mail"))[0].context == "Inbox"


def test_dialog_text_uses_the_question_not_the_word_alert():
    sheet = node("AXSheet", 0, 0, 300, 200, text("Delete it?"), text("No undo.", 0, 30),
                 desc="alert")
    assert dialog_text(sheet) == "Delete it? No undo."
    assert dialog_text(window()) == ""
    alert = window(node("AXButton", title="OK"), subrole="AXDialog", title="Low battery")
    assert dialog_text(alert) == "Low battery"


def test_find_dialog_distinguishes_window_blocking_and_in_page_dialogs():
    sheet = node("AXSheet", 0, 0, 300, 200, text("Save changes?"))
    root_dialog = window(node("AXButton", title="OK"), subrole="AXDialog", title="Low battery")
    in_page_modal = node(
        "AXWebArea", 0, 0, 800, 600,
        node("AXGroup", 100, 100, 400, 300, text("Photo"), subrole="AXApplicationDialog",
             title="Media Viewer", web=True),
        web=True,
    )
    tab_search = node(
        "AXWebArea", 0, 0, 320, 600,
        node("AXGroup", 0, 0, 320, 600, subrole="AXApplicationDialog", title="Organizer",
             web=True, tab_list=True),
        web=True, tab_list=True,
    )
    info_bar = node("AXGroup", 0, 0, 800, 40, text("Translated"), subrole="AXDialog")

    assert find_dialog([window()]) == ("", False)
    assert find_dialog([window(info_bar)]) == ("", False)
    assert find_dialog([window(sheet)]) == ("Save changes?", False)
    assert find_dialog([root_dialog]) == ("Low battery", False)
    assert find_dialog([window(in_page_modal)]) == ("Media Viewer Photo", True)
    assert find_dialog([window(tab_search)]) == ("Organizer", False)
    # Window-blocking dialogs beat in-page web dialogs regardless of tree or root order.
    assert find_dialog([window(in_page_modal, sheet)]) == ("Save changes?", False)
    assert find_dialog([window(in_page_modal), root_dialog]) == ("Low battery", False)
    assert find_dialog([window(in_page_modal, tab_search)]) == ("Organizer", False)


def test_a_long_text_of_a_page_is_also_kept_in_full():
    long = "The bakery opens early and bakes bread. " * 20 + "Night shifts are paid double."

    def page(*kids):
        return read(window(node("AXWebArea", 0, 0, 800, 600, *kids, web=True)))

    (one,) = page(text(long, y=20, w=700, web=True))
    assert one.name.endswith("…") and len(one.name) == 200 and one.full == long
    (joined,) = page(node("AXGroup", 0, 20, 700, 200, text(long, y=20, web=True), web=True))  # as one paragraph
    assert joined.name == one.name and joined.full == long
    (cut,) = page(text("word " * 2000, y=20, w=700, web=True))
    assert len(cut.full) <= 4000 and cut.full.endswith("…")
    assert page(text("Short.", y=20, web=True))[0].full == ""
    assert read(window(text(long, y=20)))[0].full == ""  # not a page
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
    seen = plain.read([window(strip)], browser=True).elements
    closers = [e for e in seen if e.closes]
    assert [(e.id, e.name, e.context, e.closes, e.unshown) for e in closers] == [
        (6, "Close", "One", 1, False), (7, "Close", "Two", 3, True), (8, "Close", "Three", 4, True)]
    assert closers[0].handle.point == (103, 20) and closers[1].handle.point == seen[2].handle.point
    # Outside a browser nothing is made up: its shortcut may do something else there.
    assert [e.context for e in read(window(strip)) if e.closes] == ["One"]


def test_tabs_of_a_web_page_get_none():
    page = node("AXWebArea", 0, 0, 800, 600, node(
        "AXTabGroup", 0, 0, 800, 40, tab("Docs", 0, node("AXButton", 90, 7, 26, 26, desc="Close"), web=True),
        web=True), web=True)
    assert not any(e.closes for e in plain.read([window(page)], browser=True).elements)


def test_only_a_native_control_with_its_middle_out_of_view_is_cut():
    """On a page the frame can be the headline only, and the middle of a wrapped link says nothing."""
    top = Rect(0, 500, 100, 20)
    elements = read(window(
        node("AXButton", 0, 500, 100, 80, title="Card", visible=top),
        node("AXButton", 200, 500, 100, 30, title="Most of it", visible=Rect(200, 500, 100, 20)),
        node("AXLink", 400, 500, 100, 80, title="Post", visible=Rect(400, 500, 100, 20), web=True),
    ))
    assert {e.name: e.cut for e in elements} == {"Card": True, "Most of it": False, "Post": False}

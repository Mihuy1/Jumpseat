"""Choosing and naming elements, on hand-made trees. Runs anywhere."""
from __future__ import annotations

from jumpseat.desktop.macos_tree import (
    MAX_ELEMENTS,
    MAX_TEXTS,
    Node,
    build,
    close_buttons,
    dialog_text,
    read_tree,
)
from jumpseat.types import Rect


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


def test_web_composer_exposes_editor_and_individual_action_buttons():
    editor = node("AXTextArea", placeholder="Message", editable=True, focused=True, web=True, ref=42)
    group = node("AXGroup", 0, 0, 300, 50, editor, web=True)
    send = node("AXButton", 250, 50, 40, 20, title="Send", web=True, ref=43)
    actions = node("AXGroup", 0, 50, 300, 30, node("AXButton", title="Attach file"), send)
    button = node("AXButton", 0, 0, 300, 80, group, text("Message"), actions,
                  web=True, title="Message Attach file Send")
    root = window(button)
    elements, _, where = read_tree([root])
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


def test_web_button_without_an_editor_still_hides_nested_buttons():
    button = node("AXButton", 0, 0, 300, 80, node("AXButton", title="Icon"),
                  web=True, title="Expand")
    assert listed(window(button)) == [("button", "Expand")]


def test_web_button_skips_read_only_and_secure_fields():
    assert listed(window(node(
        "AXButton", 0, 0, 300, 80,
        node("AXTextField", title="Read only"),
        node("AXTextField", title="Password", subrole="AXSecureTextField", editable=True),
        node("AXTextField", title="Reply", editable=True),
        web=True, title="Compose",
    ))) == [("button", "Compose"), ("textfield", "Reply")]


def test_web_composer_keeps_overlapping_same_name_editor_and_handles():
    editor = node("AXTextArea", 0, 0, 300, 76, placeholder="Message", value="Draft",
                  editable=True, focused=True, web=True, ref=42)
    send = node("AXButton", 250, 50, 40, 20, title="Send", web=True, ref=43)
    composer = node("AXButton", 0, 0, 300, 80, editor, send, web=True, title="Message", ref=41)
    page = node("AXWebArea", 0, 0, 800, 600, composer, web=True)
    root = window(page)
    elements, _, where = read_tree([root])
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
    elements, _, where = read_tree([root])
    assert [(e.role, e.name) for e in elements] == [("button", "Search"), ("combobox", "Search")]
    assert elements[1].editable and elements[1].handle.ref == 12
    assert where[elements[1].id] == ((root, page, composer), combo)


def test_extra_unnamed_controls_keep_distinct_destinations_and_leave_local_ids_alone():
    root = window(node("AXLink", href="https://example.test/a"), node("AXLink", href="https://example.test/b"),
                  node("AXButton"), node("AXButton", y=30, enabled=False), node("AXButton", y=60, title="Next"),
                  node("AXLink", y=90, title="Post", href="https://example.test/c"), node("AXLink", y=120, href="https://example.test/c"))
    cloud, _, _ = read_tree([root])
    assert [(e.role, e.name) for e in cloud] == [("link", ""), ("link", ""), ("button", ""), ("button", "Next"),
                                                 ("link", "Post")]
    local, _, _ = read_tree([root], unnamed=False)
    assert [(e.id, e.name) for e in local] == [(1, "Next"), (2, "Post")]


def test_overlapping_dedup_stays_unchanged_outside_composer_editors():
    dup_a = node("AXButton", 0, 0, 100, 20, title="Send", web=True, ref=1)
    dup_b = node("AXButton", 0, 0, 100, 20, title="Send", web=True, ref=2)
    assert listed(window(node("AXWebArea", 0, 0, 800, 600, dup_a, dup_b, web=True))) == [
        ("button", "Send"),
    ]

    # Duplicate editable fields inside a composer still collapse to the first one.
    ed_a = node("AXTextField", 0, 0, 300, 76, title="Message", editable=True, web=True, ref=10)
    ed_b = node("AXTextField", 0, 0, 300, 76, title="Message", editable=True, web=True, ref=11)
    comp = node("AXButton", 0, 0, 300, 80, ed_a, ed_b, web=True, title="Message", ref=9)
    elements, _, _ = read_tree([window(node("AXWebArea", 0, 0, 800, 600, comp, web=True))])
    assert [(e.role, e.name) for e in elements] == [("button", "Message"), ("textfield", "Message")]
    assert elements[1].handle.ref == 10

    # Sibling (non-descendant) button still dedups against overlapping editable field.
    sibling_btn = node("AXButton", 0, 0, 300, 80, title="Message", web=True, ref=20)
    sibling_ed = node("AXTextField", 0, 0, 300, 76, title="Message", editable=True, web=True, ref=21)
    assert listed(window(node("AXWebArea", 0, 0, 800, 600, sibling_btn, sibling_ed, web=True))) == [
        ("button", "Message"),
    ]

    # Non-editable field overlapping outer composer button is not exempt.
    ro = node("AXTextField", 0, 0, 300, 76, title="Message", editable=False, web=True, ref=30)
    real = node("AXTextArea", 0, 90, 300, 30, title="Body", editable=True, web=True, ref=31)
    comp_ro = node("AXButton", 0, 0, 300, 120, ro, real, web=True, title="Message", ref=29)
    assert listed(window(node("AXWebArea", 0, 0, 800, 600, comp_ro, web=True))) == [
        ("button", "Message"), ("textarea", "Body"),
    ]


def test_composer_action_buttons_stay_opaque_unless_they_wrap_an_editor():
    editor = node("AXTextArea", 0, 0, 300, 40, placeholder="Message", editable=True, web=True, ref=1)
    icon = node("AXButton", 0, 50, 20, 20, title="Paperclip icon", web=True, ref=2)
    attach = node("AXButton", 0, 50, 40, 20, icon, title="Attach", web=True, ref=3)
    press_icon = node("AXButton", 50, 50, 20, 20, title="Emoji icon", web=True, ref=4)
    press_group = node("AXGroup", 50, 50, 40, 20, press_icon, pressable=True, web=True)
    composer = node("AXButton", 0, 0, 300, 80, editor, attach, press_group,
                    web=True, title="Compose")
    assert listed(window(node("AXWebArea", 0, 0, 800, 600, composer, web=True))) == [
        ("button", "Compose"), ("textarea", "Message"), ("button", "Attach"),
    ]


def test_composer_recurses_into_nested_button_that_wraps_an_editor():
    editor = node("AXTextArea", 0, 0, 300, 88, placeholder="Message", editable=True, web=True, ref=3)
    post = node("AXButton", 250, 60, 40, 20, title="Post", web=True, ref=4)
    inner = node("AXButton", 0, 0, 300, 90, editor, post, web=True, title="Message", ref=2)
    icon = node("AXButton", 0, 90, 20, 10, title="Hidden icon", web=True, ref=5)
    attach = node("AXButton", 0, 90, 40, 10, icon, title="Attach", web=True, ref=6)
    outer = node("AXButton", 0, 0, 300, 100, inner, attach, web=True, title="Message", ref=1)
    page = node("AXWebArea", 0, 0, 800, 600, outer, web=True)
    root = window(page)
    elements, _, where = read_tree([root])
    # Inner wrapper button collapses with outer (>80% overlap), while editor remains intact.
    assert [(e.role, e.name) for e in elements] == [
        ("button", "Message"), ("textarea", "Message"), ("button", "Post"), ("button", "Attach"),
    ]
    assert where[elements[1].id] == ((root, page, outer, inner), editor)
    assert elements[1].handle.ref == 3 and not elements[1].handle.press
    assert where[elements[2].id] == ((root, page, outer, inner), post)
    assert elements[2].handle.ref == 4 and elements[2].handle.point == (270, 70)


def test_composer_pressable_group_wrapping_editor_exposes_controls():
    editor = node("AXTextArea", 0, 0, 280, 40, placeholder="Reply", editable=True, web=True, ref=2)
    send = node("AXButton", 250, 45, 40, 20, title="Send", web=True, ref=3)
    card = node("AXGroup", 0, 0, 300, 70, editor, send, pressable=True, web=True)
    outer = node("AXButton", 0, 0, 300, 80, card, web=True, title="Reply box")
    page = node("AXWebArea", 0, 0, 800, 600, outer, web=True)
    root = window(page)
    elements, _, where = read_tree([root])
    assert [(e.role, e.name) for e in elements] == [
        ("button", "Reply box"), ("textarea", "Reply"), ("button", "Send"),
    ]
    assert where[elements[1].id] == ((root, page, outer, card), editor)


def test_composer_entry_skips_date_time_tiny_hidden_ignored_and_secure_branches():
    cases = [
        node("AXDateTimeArea", 0, 0, 120, 20,
             node("AXTextField", 0, 0, 40, 20, title="Day", editable=True, web=True),
             title="Date", editable=True, web=True),
        node("AXTextField", 0, 0, 3, 20, title="Tiny width", editable=True, web=True),
        node("AXTextField", 0, 0, 20, 3, title="Tiny height", editable=True, web=True),
        node("AXTextField", 0, 0, 100, 20, title="Offscreen", editable=True, visible=None, web=True),
        node("AXGroup", 0, 0, 100, 20,
             node("AXTextField", 0, 0, 100, 20, title="Hidden branch", editable=True, web=True),
             visible=None, web=True),
        node("AXGroup", 0, 0, 2, 2,
             node("AXTextField", 0, 0, 100, 20, title="Tiny branch", editable=True, web=True),
             web=True),
        node("AXScrollBar", 0, 0, 20, 80,
             node("AXTextField", 0, 0, 100, 20, title="Ignored role", editable=True, web=True),
             web=True),
        node("AXTextArea", 0, 0, 100, 20, title="Ignored editor subrole",
             subrole="AXToolbarButton", editable=True, web=True),
        node("AXGroup", 0, 0, 100, 20,
             node("AXTextField", 0, 0, 100, 20, title="Ignored subrole", editable=True, web=True),
             subrole="AXToolbarButton", web=True),
        node("AXTextField", 0, 0, 100, 20,
             node("AXTextField", 0, 0, 100, 20, title="Inside secure", editable=True, web=True),
             title="Password", subrole="AXSecureTextField", editable=True, web=True),
        node("AXMenu", 0, 0, 100, 60,
             node("AXTextField", 0, 0, 100, 20, title="In menu", editable=True, web=True),
             web=True),
    ]
    for candidate in cases:
        send = node("AXButton", 250, 50, 40, 20, title="Send", web=True)
        composer = node("AXButton", 0, 0, 300, 80, candidate, send, web=True, title="Compose")
        page = node("AXWebArea", 0, 0, 800, 600, composer, web=True)
        assert listed(window(page)) == [("button", "Compose")]

    # A hidden outer composer button does not expose child actions either.
    hidden_composer = node(
        "AXButton", 0, 0, 300, 80,
        node("AXTextArea", 0, 0, 300, 50, placeholder="Message", editable=True, web=True),
        node("AXButton", 250, 50, 40, 20, title="Send", web=True),
        visible=None, web=True, title="Compose",
    )
    assert listed(window(node("AXWebArea", 0, 0, 800, 600, hidden_composer, web=True))) == []

    # Exactly 4x4 editable field is visible enough to qualify.
    boundary = node("AXTextField", 0, 0, 4, 4, title="Min", editable=True, web=True)
    send = node("AXButton", 250, 50, 40, 20, title="Send", web=True)
    composer = node("AXButton", 0, 0, 300, 80, boundary, send, web=True, title="Compose")
    assert listed(window(node("AXWebArea", 0, 0, 800, 600, composer, web=True))) == [
        ("button", "Compose"), ("textfield", "Min"), ("button", "Send"),
    ]


def test_composer_keeps_popup_and_menu_buttons_opaque():
    editor = node("AXTextArea", 0, 0, 300, 40, placeholder="Message", editable=True, web=True)
    popup = node("AXPopUpButton", 0, 50, 60, 20,
                 node("AXButton", 0, 50, 20, 20, title="Arrow icon", web=True),
                 title="Format", web=True)
    menu_btn = node("AXMenuButton", 70, 50, 60, 20,
                    node("AXButton", 70, 50, 20, 20, title="Chevron", web=True),
                    node("AXMenu", 70, 70, 100, 40,
                         node("AXMenuItem", 70, 70, 100, 20, title="Bold", web=True), web=True),
                    title="More", web=True)
    composer = node("AXButton", 0, 0, 300, 80, editor, popup, menu_btn,
                    web=True, title="Compose")
    assert listed(window(node("AXWebArea", 0, 0, 800, 600, composer, web=True))) == [
        ("button", "Compose"), ("textarea", "Message"),
    ]


def test_non_web_button_wrapping_editor_stays_opaque():
    native = node(
        "AXButton", 0, 0, 300, 80,
        node("AXTextArea", 0, 0, 300, 50, placeholder="Message", editable=True),
        node("AXButton", 250, 50, 40, 20, title="Send"),
        title="Compose",
    )
    assert listed(window(native)) == [("button", "Compose")]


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


def test_a_mixed_or_unknown_checkbox_is_neither_on_nor_off():
    values = [0, False, "0", 1, True, 2, None]
    elements = build([window(*(
        node("AXCheckBox", y=i * 30, title=f"C{i}", value=v) for i, v in enumerate(values)
    ))])[0]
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


def test_rows_fields_and_the_selection_survive_a_long_window():
    many = MAX_ELEMENTS + 50
    rows = table([f"Row {i}" for i in range(many)], visible=many)
    buttons = [node("AXButton", 300, i * 30, title=f"B{i}") for i in range(100)]
    field = node("AXTextArea", 500, 0, 100, 900, editable=True, desc="Body")
    elements, shortened = build([window(*buttons, rows, field)])
    assert shortened and sum(e.role == "row" for e in elements) == many
    assert any(e.name == "Body" for e in elements)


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


def test_only_a_native_control_with_its_middle_out_of_view_is_cut():
    """On a page the frame can be the headline only, and the middle of a wrapped link says nothing."""
    top = Rect(0, 500, 100, 20)
    elements, _, _ = read_tree([window(
        node("AXButton", 0, 500, 100, 80, title="Card", visible=top),
        node("AXButton", 200, 500, 100, 30, title="Most of it", visible=Rect(200, 500, 100, 20)),
        node("AXLink", 400, 500, 100, 80, title="Post", visible=Rect(400, 500, 100, 20), web=True),
    )])
    assert {e.name: e.cut for e in elements} == {"Card": True, "Most of it": False, "Post": False}

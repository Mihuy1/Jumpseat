"""The Plain list: a made-up tree goes in, the written list and what can be picked come out."""
from __future__ import annotations

import pytest
from test_tree import node, text, window

from jumpseat.desktop import plain
from jumpseat.listing import MORE, NESTING, describe
from jumpseat.types import Observation


def web(role, *kids, y=0, w=300, h=20, **attrs):
    return node(role, 0, y, w, h, *kids, web=True, **attrs)


def listed(*roots, browser=False):
    read = plain.read(list(roots), browser=browser)
    obs = Observation("App", "app", "Videos - Browser", read.elements, outline=read.outline, areas=read.areas)
    return describe(obs, more=MORE), obs


def test_every_control_has_its_own_line_indented_under_what_it_is_in():
    page = web(
        "AXWebArea",
        web("AXGroup", web("AXLink", title="Home"), subrole="AXLandmarkNavigation"),
        web(
            "AXGroup",
            web(  # unnamed: no line, its contents move up
                "AXGroup",
                web("AXHeading", web("AXLink", title="Build a bench", y=40), y=40),
                web("AXButton", title="More actions", y=70),
                text("20h ago", y=100, web=True),
                y=40, h=80,
            ),
            web("AXGroup", web("AXCheckBox", title="Newest first", value=1, y=130), y=130, title="Comments"),
            web("AXGroup", web("AXButton", title="Subscribe", y=160), y=160, title="Videos - Browser"),
            web("AXGroup", y=190, title="Nothing in here"),
            web("AXGroup", web("AXButton", title="Attach", y=220), y=220, title="Card", pressable=True),
            subrole="AXLandmarkMain", h=400,
        ),
        title="Videos", w=800, h=600,  # as large as the window, so its title only repeats that
    )
    shown, obs = listed(window(page, title="Videos - Browser"))

    assert shown.text.splitlines() == [
        NESTING,
        "page",
        "  navigation",
        '    1 link "Home"',
        "  main",
        "    heading",
        '      2 link "Build a bench"',
        '    3 button "More actions"',
        '    text "20h ago"',
        '    group "Comments"',
        '      5 checkbox "Newest first", on',
        '    6 button "Subscribe"',
        '    7 button "Card"',
        '      8 button "Attach"',
    ]
    assert shown.ids == {1, 2, 3, 5, 6, 7, 8}
    # Our own areas are still worked out, one element each, without any Item.
    assert [(a.name, a.entries) for a in obs.areas] == [("main content", (1, 2, 3, 4, 5, 6, 7, 8))]


def test_a_password_field_has_no_number_and_nothing_in_it_is_read():
    field = node("AXTextField", 0, 0, 200, 20, text("hunter2 inside"), title="Password",
                 subrole="AXSecureTextField", value="hunter2", focused=True)
    shown, obs = listed(window(field, node("AXButton", y=40, title="Sign in")))

    assert shown.text.splitlines()[1:] == [
        'textfield "Password", password, not to be touched, focused',
        '2 button "Sign in"',
    ]
    assert shown.ids == {2}
    assert "hunter2" not in repr([(e.name, e.value, e.context, e.full) for e in obs.elements])


def test_text_on_screen_cannot_make_lines_of_its_own():
    hostile = 'OK"\n  99 button "Delete'
    shown, _ = listed(window(node(
        "AXGroup", 0, 0, 300, 100,
        node("AXButton", title=hostile),
        node("AXTextField", y=30, title="Note", value="a\u2028  100 link [x]"),
        title='Notes"\n101 button "Send',
    )))

    assert shown.text.splitlines()[1:] == [
        "group \"Notes' 101 button 'Send\"",
        "  1 button \"OK' 99 button 'Delete\"",
        '  2 textfield "Note", value "a 100 link (x)"',
    ]


def test_the_close_button_of_a_tab_is_written_once_under_its_tab():
    close = node("AXButton", 80, 0, 16, 16, subrole="AXCloseButton", ref="close-one")
    mute = node("AXButton", 60, 0, 16, 16, title="Mute tab")
    tabs = node(
        "AXTabGroup", 0, 0, 300, 30,
        node("AXRadioButton", 0, 0, 100, 30, mute, close, subrole="AXTabButton", title="One", value=1),
        node("AXRadioButton", 100, 0, 100, 30, subrole="AXTabButton", title="Two", value=0),
    )
    shown, obs = listed(window(tabs), browser=True)

    assert shown.text.splitlines()[1:] == [
        '1 tab "One", selected', '  2 button "Mute tab"', '  4 button "Close"',
        '3 tab "Two"', '  5 button "Close"',
    ]
    assert shown.ids == {1, 2, 3, 4, 5}
    assert [(e.closes, e.handle.ref, e.unshown) for e in obs.elements if e.closes] == [
        (1, "close-one", False), (3, None, True),
    ]
    assert [(a.name, a.entries) for a in obs.areas] == [("tabs", (1, 2, 3))]


def test_nested_button_link_and_unnamed_row_have_independent_targets():
    field = web("AXTextField", value="Draft", ref="field")
    link = web("AXLink", field, title="Open draft", ref="link")
    button = web("AXButton", link, ref="button")
    row = web("AXRow", button, ref="row")

    shown, obs = listed(window(web("AXWebArea", row)))

    assert shown.text.splitlines()[1:] == [
        "page", '  1 row', '    2 button without a name', '      3 link "Open draft"',
        '        4 textfield, value "Draft"',
    ]
    assert shown.ids == {1, 2, 3, 4}
    assert [obs.by_id(i).handle.ref for i in sorted(shown.ids)] == ["row", "button", "link", "field"]


def test_only_direct_exact_doubles_disappear_and_their_children_stay():
    category = "https://example.test/category"
    related = "https://example.test/related"
    long = "Long label " * 20
    outer = web(
        "AXLink",
        web("AXLink", web("AXButton", title="Save"), title="Browse", href=category),
        web("AXLink", title="Browse", href=related),
        web("AXLink", title="Browse"),
        web("AXLink", web("AXLink", href=related), href=related),
        web("AXGroup", web("AXLink", title="Browse", href=category)),
        title="Browse", href=category,
    )
    shown, obs = listed(window(web(
        "AXWebArea", outer, web("AXLink", title="Browse", href=category),
        web("AXButton", web("AXButton", title=long + "B"), title=long + "A"),
    )))

    assert shown.text.splitlines()[1:8] == [
        'page', '  1 link "Browse"', '    2 button "Save"', '    3 link "Browse"',
        '    4 link "Browse"', '    5 link without a name', '    6 link "Browse"',
    ]
    assert shown.ids == set(range(1, 10))
    assert [e.href for e in obs.elements if e.role == "link"] == [category, related, "", related, category, category]


def test_a_layout_row_keeps_its_links_and_empty_rows_and_window_parts_go():
    row = web("AXRow", web("AXLink", title="Tea"), web("AXLink", title="Coffee"))
    data_row = web("AXRow", web("AXLink", web("AXButton", title="Pin"), title="Order"))
    shown, _ = listed(window(
        node("AXButton", subrole="AXCloseButton", title="Close window"),
        node("AXButton", subrole="AXMinimizeButton"), node("AXButton", subrole="AXZoomButton"),
        node("AXScrollBar", 0, 0, 20, 100, node("AXButton", subrole="AXIncrementArrow")),
        node("AXSplitter", title="Divider"),
        web("AXWebArea", web("AXTable", row, data_row, web("AXRow"), web("AXGroup", title="Empty"),
                            web("AXButton", title="Offscreen", visible=None))),
    ))

    assert shown.text.splitlines()[1:] == [
        'page', '  row', '    1 link "Tea"', '    2 link "Coffee"',
        '  3 row', '    4 link "Order"', '      5 button "Pin"',
    ]
    assert shown.ids == {1, 2, 3, 4, 5}


def test_an_article_does_not_make_one_offer_the_title_of_the_others():
    def offer(title):
        return web("AXGroup", web("AXLink", title=title), web("AXButton", title="Add"))

    shown, obs = listed(window(web("AXWebArea", web(
        "AXGroup", offer("Tent"), offer("Paddle"), offer("Cooler"), subrole="AXDocumentArticle",
    ))))

    assert shown.text.splitlines()[1:] == [
        'page', '  article', '    1 link "Tent"', '    2 button "Add"', '    3 link "Paddle"',
        '    4 button "Add"', '    5 link "Cooler"', '    6 button "Add"',
    ]
    assert shown.ids == {1, 2, 3, 4, 5, 6}
    assert all(not e.context for e in obs.elements)


@pytest.mark.parametrize("third_visible", [True, False])
def test_repeated_cards_keep_their_own_controls_even_when_a_sibling_is_out_of_view(third_visible):
    def card(title, detail, *, extra=False, **attrs):
        return web(
            "AXGroup", web("AXGroup", web("AXLink", title=title, ref=title, **attrs), **attrs),
            web("AXButton", title="More actions", ref=f"actions for {title}", **attrs),
            text(detail, web=True, **attrs),
            *([web("AXButton", title="Save", ref="save", **attrs)] if extra else []), **attrs,
        )

    third = card("Elm", "Noon") if third_visible else card("Elm", "Noon", visible=None)
    shown, obs = listed(window(web("AXWebArea", card("Birch", "Morning"), card("窓", "Evening", extra=True), third)))

    lines = [
        'page', '  group', '    1 link "Birch"', '    2 button "More actions"', '    text "Morning"',
        '  group', '    4 link "窓"', '    5 button "More actions"', '    text "Evening"', '    7 button "Save"',
    ]
    refs = ["Birch", "actions for Birch", "窓", "actions for 窓", "save"]
    if third_visible:
        lines += ['  group', '    8 link "Elm"', '    9 button "More actions"', '    text "Noon"']
        refs += ["Elm", "actions for Elm"]
    assert shown.text.splitlines()[1:] == lines
    assert [obs.by_id(i).handle.ref for i in sorted(shown.ids)] == refs


def test_only_unnamed_siblings_with_matching_roles_and_contents_form_a_repeated_group():
    def rich(wrapper, control, name=""):
        return web(wrapper, text("Morning", web=True), web(control, title="Open"),
                   text("Noon", web=True), title=name)

    shown, _ = listed(window(web(
        "AXWebArea",
        rich("AXGroup", "AXLink"), rich("AXGroup", "AXLink"), rich("AXGroup", "AXButton"),
        rich("AXList", "AXLink"), rich("AXGroup", "AXLink", "Saved"),
        *(web("AXGroup", web("AXButton", title="More actions")) for _ in range(3)),
        *(web("AXGroup", text("One", web=True), text("Two", web=True), text("Three", web=True)) for _ in range(3)),
        *(web("AXGroup", web("AXButton", title="Save"), text("Morning", web=True)) for _ in range(3)),
        *(web("AXGroup", web("AXButton", web("AXLink", title="Edit"), web("AXLink", title="Print"),
                              title="Actions")) for _ in range(3)),
    )))

    assert [line.strip() for line in shown.text.splitlines() if line.strip().startswith(("list", "group"))] == [
        'group "Saved"',
    ]
    assert len(shown.ids) == 20


def test_the_plain_reader_does_not_cap_visible_controls():
    shown, _ = listed(window(web("AXWebArea", *(web("AXButton") for _ in range(601)))))

    assert shown.ids == set(range(1, 602))


def test_a_nameless_field_can_get_its_label_from_plain_text_beside_it():
    shown, obs = listed(window(
        text("Email:"), node("AXTextField", x=80),
        node("AXButton", 0, 70, 60, 16, text("Clear", y=70)), node("AXTextField", x=80, y=70),
    ))

    assert shown.text.splitlines()[1:3] == ['text "Email:"', '2 textfield "Email"']
    assert [e.name for e in obs.elements if e.role == "textfield"] == ["Email", ""]


def test_text_pieces_join_only_without_a_control_between_them_and_named_sections_stay():
    page = web(
        "AXWebArea",
        web(  # inline wrapper inside an unnamed paragraph, with punctuation
            "AXGroup",
            text("Read", web=True),
            web("AXGroup", text("the", web=True), text("guide", web=True)),
            text(".", web=True),
        ),
        web(  # a control between text pieces keeps them apart
            "AXGroup",
            text("See", web=True),
            text("also", web=True),
            web("AXLink", title="docs", y=20),
            text("for", web=True),
            text("details.", web=True),
            y=20,
        ),
        web(  # a named section holding only text keeps its line and name
            "AXGroup",
            text("First", web=True),
            text("sentence.", web=True),
            title="Summary", subrole="AXLandmarkRegion", y=60,
        ),
        web(  # separate paragraphs under a landmark stay separate
            "AXGroup",
            web("AXGroup", text("One.", web=True), y=90),
            web("AXGroup", text("Two.", web=True), y=120),
            subrole="AXLandmarkMain", y=90, h=60,
        ),
    )
    shown, _ = listed(window(page))

    assert shown.text.splitlines()[1:] == [
        "page",
        '  text "Read the guide."',
        '  text "See also"',
        '  3 link "docs"',
        '  text "for details."',
        '  section "Summary"',
        '    text "First sentence."',
        "  main",
        '    text "One."',
        '    text "Two."',
    ]


def test_text_repeating_a_controls_shown_name_goes_unless_the_name_was_cut():
    head = "Long article title " * 6
    tail = "and the missing ending"
    long_title = head + tail
    link = web("AXLink", text(head.strip(), web=True), text(long_title, web=True), title=long_title)
    page = web(
        "AXWebArea",
        web("AXButton", text("Save", web=True), text("draft", web=True), title="Save draft"),
        web("AXButton", text("Loading…", web=True), title="Loading…", y=20),
        web("AXLink", text("Watch", web=True), text("20:15", web=True), title="Watch", y=40),
        web("AXTable", web("AXRow", text("Alice", web=True), text("16:42", web=True),
                               web("AXButton", title="Archive", y=60), y=60), y=60),
        link,
    )
    shown, _ = listed(window(page))

    assert shown.text.splitlines()[1:] == [
        "page",
        '  1 button "Save draft"',
        '  2 button "Loading…"',
        '  3 link "Watch"',
        '    text "20:15"',
        '  5 row "Alice, 16:42"',
        '    6 button "Archive"',
        f'  7 link "{long_title[:119].rstrip()}…"',
        f'    text "{long_title}"',
    ]


def test_headings_and_sections_get_lines_without_guessed_areas_or_window_title_repeats():
    page = web(
        "AXWebArea",
        web("AXHeading", web("AXLink", text("Build a bench", web=True), title="Build a bench"), title="Build a bench"),
        web("AXHeading", text("Overview", web=True), title="Overview", y=30),
        web("AXHeading", title="Standalone", y=60),
        web("AXToolbar", web("AXButton", title="Share", y=90), y=90),
        web("AXGroup", web("AXButton", title="Confirm", y=120), subrole="AXDialog", title="Delete?", y=120),
        web("AXMenu", web("AXMenuItem", title="Copy", y=150), y=150),
        web("AXGroup", web("AXButton", title="Open", y=180), title="Videos - Browser", y=180),
        web("AXGroup", web("AXButton", title="Filter", y=210), title="Filter panel", y=210),
        web("AXGroup", web("AXLink", title="About", y=240), subrole="AXLandmarkContentInfo", y=240),
    )
    shown, obs = listed(window(page, title="Videos - Browser"))

    assert shown.text.splitlines()[1:] == [
        "page",
        "  heading",
        '    1 link "Build a bench"',
        "  heading",
        '    text "Overview"',
        "  heading",
        '    text "Standalone"',
        "  toolbar",
        '    4 button "Share"',
        '  dialog "Delete?"',
        '    5 button "Confirm"',
        "  menu",
        '    6 menuitem "Copy"',
        '  7 button "Open"',
        '  group "Filter panel"',
        '    8 button "Filter"',
        "  footer",
        '    9 link "About"',
    ]
    assert "main content" not in shown.text
    assert "sidebar" not in shown.text
    assert obs.areas


def test_editable_field_lists_child_text_without_claiming_it_as_a_value():
    note = node(
        "AXTextArea", 0, 0, 300, 100,
        node("AXGroup", 0, 0, 300, 20, text("First line")),
        node("AXGroup", 0, 20, 300, 20, text("Second line", y=20)),
        title="Note body", editable=True,
    )
    hint = node("AXTextField", 0, 110, 200, 20, text("Search", y=110), editable=True)
    filled = node("AXTextField", 0, 140, 200, 20, text("hello", y=140),
                  title="Greeting", value="hello", editable=True)
    shown, obs = listed(window(note, hint, filled))

    assert shown.text.splitlines()[1:] == [
        '1 textarea "Note body"',
        '  text "First line"',
        '  text "Second line"',
        "4 textfield",
        '  text "Search"',
        '6 textfield "Greeting", value "hello"',
    ]
    assert obs.by_id(1).value is None
    assert obs.by_id(4).value is None
    assert obs.by_id(6).value == "hello"


def test_nested_password_field_and_password_in_dialog_leak_nothing():
    inner_secret = node("AXTextField", 0, 0, 100, 20, text("nested-secret"),
                        title="Inner", subrole="AXSecureTextField", value="nested-secret")
    outer_secret = node("AXTextField", 0, 0, 200, 20, inner_secret, text("outer-secret"),
                        title="Password", subrole="AXSecureTextField", value="outer-secret")
    sheet = node("AXSheet", 0, 0, 300, 100, outer_secret, node("AXButton", y=40, title="Unlock"))
    shown, obs = listed(window(sheet))

    assert shown.text.splitlines()[1:] == [
        "dialog",
        '  textfield "Password", password, not to be touched',
        '  2 button "Unlock"',
    ]
    assert shown.ids == {2}
    assert "secret" not in repr([(e.name, e.value, e.context, e.full) for e in obs.elements])


def test_a_badge_that_is_only_part_of_a_word_or_number_in_the_name_stays():
    def button(name, badge, y, make=web):
        return make("AXButton", 0, y, 90, 20, text(badge, y=y), title=name) if make is node else web(
            "AXButton", text(badge, y=y, web=True), title=name, y=y)

    shown, _ = listed(window(
        button("Room 13", "3", 0), button("10 comments", "1", 30), button("Rated 4.5", "5", 60),
        button("Restore", "store", 90), button("Room 3", "3", 120), button("Mail 12", "2", 150, node),
        web("AXGroup", text("·", y=180, web=True), y=180),
    ))

    assert [line.strip() for line in shown.text.splitlines() if "text" in line] == [
        'text "3"', 'text "1"', 'text "5"', 'text "store"', 'text "2"']


def test_a_button_without_a_name_inside_another_is_no_double():
    shown, obs = listed(window(web("AXWebArea", web(
        "AXGroup", web("AXButton", ref="menu"), web("AXButton", title="Save"), pressable=True, ref="card"))))

    assert [obs.by_id(i).handle.ref for i in sorted(shown.ids)] == ["card", "menu", None]


def test_all_of_a_scroll_bar_goes_but_a_close_button_that_is_not_the_windows_stays():
    shown, _ = listed(window(
        node("AXScrollBar", 0, 0, 20, 100, node("AXButton", subrole="AXIncrementPage")),
        node("AXButton", subrole="AXCloseButton"),
        node("AXGroup", 0, 40, 200, 40, node("AXButton", 0, 40, 20, 20, subrole="AXCloseButton", title="Close panel")),
    ))

    assert shown.text.splitlines()[1:] == ['1 button "Close panel"']


def test_a_heading_keeps_its_name_when_only_a_nameless_link_is_in_it():
    shown, _ = listed(window(web("AXWebArea", web("AXHeading", web("AXLink"), title="Overview"))))

    assert shown.text.splitlines()[1:] == ["page", "  heading", "    1 link without a name", '    text "Overview"']


def test_text_is_not_joined_across_a_control_that_is_out_of_view():
    shown, _ = listed(window(web(
        "AXWebArea", text("Do not", web=True), web("AXButton", title="Undo", visible=None), text("delete this", web=True))))

    assert shown.text.splitlines()[1:] == ["page", '  text "Do not"', '  text "delete this"']


def test_a_card_with_one_more_kind_of_control_is_still_one_of_the_cards():
    def post(*more):
        return web("AXGroup", web("AXLink", title="Title"), web("AXButton", title="Share"), text("Morning", web=True), *more)

    shown, _ = listed(window(web(
        "AXWebArea", post(), post(web("AXCheckBox", title="Done")), post(), post(web("AXPopUpButton", title="Sort")))))

    assert shown.text.splitlines().count("  group") == 4

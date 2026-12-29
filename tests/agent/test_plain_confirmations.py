"""Confirmations, Serious actions, name checks and revalidation for the Plain list."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from unittest.mock import Mock

import pytest
from fake import FakeDesktop, el, screen
from test_approval import asks

from jumpseat.agent import approval, drawing, loop, several, words
from jumpseat.agent.loop import Agent
from jumpseat.agent.tabs import hide
from jumpseat.agent.trace import Trace
from jumpseat.desktop import grouping, plain
from jumpseat.desktop.macos_tree import Node, read_tree, tab_places
from jumpseat.listing import describe
from jumpseat.never import Never
from jumpseat.types import Action, Address, Area, Element, Item, Kind, Line, Observation, Rect


def node(role, x, y, *kids, w=120, h=24, **attrs):
    rect = Rect(x, y, w, h)
    return Node(role, rect, rect, kids=list(kids), **attrs)


def plain_obs(*roots, browser=False, **more):
    read = plain.read(list(roots), browser=browser)
    return Observation(
        more.pop("app", "Safari"),
        more.pop("app_id", "com.apple.Safari"),
        more.pop("window", roots[0].title if roots else "Inbox"),
        read.elements,
        window_key=more.pop("window_key", "1:1"),
        outline=read.outline,
        areas=read.areas,
        tabs=tab_places(list(roots)),
        **more,
    )


def card_page(cards, *beside, title="Invoices"):
    """A page with repeated cards (so plain.read emits `group` lines) and optional blocks beside them."""
    return node(
        "AXWindow", 0, 0,
        node(
            "AXWebArea", 0, 0,
            node("AXGroup", 0, 0, *cards, *beside, w=800, h=600, web=True),
            title=title, w=800, h=600, web=True,
        ),
        title=title, w=800, h=600,
    )


def invoice_card(y, heading, button="Delete", note="Due tomorrow", button_y=None):
    return node(
        "AXGroup", 0, y,
        node("AXHeading", 0, y, node("AXLink", 0, y, title=heading, web=True), web=True),
        node("AXButton", 200, button_y if button_y is not None else y, title=button, web=True),
        node("AXStaticText", 0, y + 24, value=note, web=True),
        w=600, h=60, web=True,
    )


def find_el(obs, role, name):
    return next(e for e in obs.elements if e.role == role and e.name == name)


def find_els(obs, role, name):
    return [e for e in obs.elements if e.role == role and e.name == name]


# --- Confirmations name the card or row ----------------------------------------------------------


def test_confirmation_names_card_heading_or_first_words_or_row():
    root = node(
        "AXWindow", 0, 0,
        node(
            "AXWebArea", 0, 0,
            invoice_card(0, "Invoice from Anna"),
            invoice_card(80, "Invoice from Tom"),
            node(  # third similar card without a heading: falls back to its first words
                "AXGroup", 0, 160,
                node("AXLink", 0, 160, title="Draft from Maya", web=True),
                node("AXButton", 200, 160, title="Delete", web=True),
                node("AXStaticText", 0, 184, value="Yesterday", web=True),
                w=600, h=60, web=True,
            ),
            node(
                "AXRow", 0, 240,
                node("AXButton", 200, 240, title="Delete", web=True),
                title="Receipt from Lars", w=600, h=40, web=True,
            ),
            node("AXGroup", 0, 300,
                 node("AXHeading", 0, 300, node("AXLink", 0, 300, title="Post from Eve", web=True), web=True),
                 node("AXButton", 200, 300, title="Delete", web=True),
                 subrole="AXDocumentArticle", w=600, h=40, web=True),
            w=800, h=600, web=True,
        ),
        title="Invoices", w=800, h=600,
    )
    obs = plain_obs(root, address=Address.WEBSITE, url="https://mail.example/")
    deletes = find_els(obs, "button", "Delete")
    asks = [approval.question(Action(Kind.CLICK, id=e.id), obs, e) for e in deletes]

    assert asks[0].startswith("Click “Delete” in “Invoice from Anna” (Invoices)?")
    assert asks[1].startswith("Click “Delete” in “Invoice from Tom” (Invoices)?")
    assert asks[2].startswith("Click “Delete” in “Draft from Maya” (Invoices)?")
    assert asks[3].startswith("Click “Delete” in “Receipt from Lars” (Invoices)?")
    assert asks[4].startswith("Click “Delete” in “Post from Eve” (Invoices)?")


def test_nameless_control_says_what_it_is_and_what_it_belongs_to():
    cards = [
        node(
            "AXGroup", 0, 80 * i,
            node("AXHeading", 0, 80 * i, node("AXLink", 0, 80 * i, title=title, web=True), web=True),
            node("AXButton", 200, 80 * i, web=True),
            node("AXStaticText", 0, 80 * i + 24, value="Yesterday", web=True),
            w=600, h=60, web=True,
        )
        for i, title in enumerate(("Invoice from Anna", "Invoice from Tom", "Invoice from Maya"))
    ]
    lone = node("AXButton", 0, 320, web=True)
    obs = plain_obs(card_page(cards, lone), address=Address.WEBSITE, url="https://mail.example/")
    in_card = next(e for e in obs.elements if e.role == "button" and e.rect.y == 0)
    outside = next(e for e in obs.elements if e.role == "button" and e.rect.y == 320)

    assert words.name_of(in_card, obs) == "a button without a name in “Invoice from Anna”"
    assert words.name_of(outside, obs) == "a button without a name"
    q = approval.question(Action(Kind.CLICK, id=in_card.id, text="Delete"), obs, in_card)
    assert q.startswith("Click a button without a name in “Invoice from Anna” (Invoices)?")
    assert "delete something" in q


def test_without_row_article_or_group_uses_only_the_controls_own_name():
    root = node(
        "AXWindow", 0, 0,
        node(
            "AXWebArea", 0, 0,
            node("AXGroup", 0, 0,
                 node("AXButton", 0, 0, title="Delete", web=True),
                 subrole="AXLandmarkRegion", title="Settings", w=600, h=40, web=True),
            node("AXToolbar", 0, 60,
                 node("AXButton", 0, 60, title="Delete", web=True),
                 title="Actions", w=600, h=40, web=True),
            node("AXGroup", 0, 120,
                 node("AXButton", 0, 120, title="Delete", web=True),
                 subrole="AXLandmarkMain", w=600, h=40, web=True),
            w=800, h=600, web=True,
        ),
        title="App", w=800, h=600,
    )
    obs = plain_obs(root, address=Address.WEBSITE, url="https://app.example/")
    for btn in find_els(obs, "button", "Delete"):
        assert words.name_of(btn, obs) == "“Delete”"
        assert approval.question(Action(Kind.CLICK, id=btn.id), obs, btn).startswith("Click “Delete” (App)?")


def test_block_beside_cards_inside_outer_group_uses_only_its_own_name():
    cards = [invoice_card(80 * i, title) for i, title in enumerate(
        ("Invoice from Anna", "Invoice from Tom", "Invoice from Maya")
    )]
    stray = node("AXButton", 0, 300, title="Delete", web=True)
    root = node(
        "AXWindow", 0, 0,
        node(
            "AXWebArea", 0, 0,
            node("AXGroup", 0, 0, *cards, stray, title="Feed", w=800, h=600, web=True),
            title="Invoices", w=800, h=600, web=True,
        ),
        title="Invoices", w=800, h=600,
    )
    obs = plain_obs(root, address=Address.WEBSITE, url="https://mail.example/")
    stray_el = next(e for e in obs.elements if e.role == "button" and e.rect.y == 300)

    assert words.name_of(stray_el, obs) == "“Delete”"
    q = approval.question(Action(Kind.CLICK, id=stray_el.id), obs, stray_el)
    assert q.startswith("Click “Delete” (Invoices)?")
    assert "Invoice from Anna" not in q


def test_serious_check_does_not_leak_from_sibling_card_to_stray_ok_button():
    cards = [
        invoice_card(0, "Delete old drafts"),
        invoice_card(80, "Keep photos"),
        invoice_card(160, "Archive receipts"),
    ]
    stray_ok = node("AXButton", 0, 300, title="OK", web=True)
    root = node(
        "AXWindow", 0, 0,
        node(
            "AXWebArea", 0, 0,
            node("AXGroup", 0, 0, *cards, stray_ok, title="Feed", w=800, h=600, web=True),
            title="Invoices", w=800, h=600, web=True,
        ),
        title="Invoices", w=800, h=600,
    )
    obs = plain_obs(root, address=Address.WEBSITE, url="https://mail.example/")
    ok_el = find_el(obs, "button", "OK")

    assert words.name_of(ok_el, obs) == "“OK”"
    assert approval.question(Action(Kind.CLICK, id=ok_el.id), obs, ok_el) == ""


def block(y, *kids, **attrs):
    return node("AXGroup", 0, y, *kids, w=600, h=30, web=True, **attrs)


def said(y, text):
    return node("AXStaticText", 0, y, value=text, web=True)


def press(y, name, x=200):
    return node("AXButton", x, y, title=name, web=True)


def test_twins_in_one_group_never_get_the_first_things_name():
    lists = [block(200 * i, *(block(200 * i + 40 * j, said(200 * i + 40 * j, name), press(200 * i + 40 * j, "Delete"))
                              for j, name in enumerate(names)))
             for i, names in enumerate((("Anna", "Tom"), ("Maya", "Lars"), ("Eve", "Otto")))]
    obs = plain_obs(card_page(lists), address=Address.WEBSITE, url="https://mail.example/")
    assert sum(line.kind == "group" for line in drawing._lines(obs.outline)) == 3
    assert [words.name_of(e, obs) for e in find_els(obs, "button", "Delete")] == [
        f"“Delete” in “{name}”" for name in ("Anna", "Tom", "Maya", "Lars", "Eve", "Otto")]


def test_a_comment_is_not_taken_for_the_article_it_is_under():
    article = block(0, node("AXHeading", 0, 0, said(0, "My post"), web=True), press(30, "Delete"),
                    block(60, said(60, "Bob: I disagree"), press(60, "Delete")), subrole="AXDocumentArticle")
    obs = plain_obs(card_page([article]), address=Address.WEBSITE, url="https://mail.example/")
    assert [words.name_of(e, obs) for e in find_els(obs, "button", "Delete")] == [
        "“Delete” in “My post”", "“Delete” in “Bob: I disagree”"]


def test_a_dialog_in_a_card_does_not_belong_to_the_card():
    dialog = block(60, said(60, "Remove your reply?"), press(60, "Delete"), subrole="AXApplicationDialog")
    article = block(0, node("AXHeading", 0, 0, said(0, "My post"), web=True), dialog, subrole="AXDocumentArticle")
    obs = plain_obs(card_page([article]), address=Address.WEBSITE, url="https://mail.example/")
    assert words.name_of(find_el(obs, "button", "Delete"), obs) == "“Delete”"


def test_the_controls_own_name_is_not_what_it_belongs_to():
    link, note = el(1, "link", "Delete"), el(2, "text", "Invoice from Anna")
    obs = screen(link, note, outline=(Line(None, "group", "", True, (Line(1), Line(2))),))
    assert words.name_of(link, obs) == "“Delete” in “Invoice from Anna”"


def test_agreeing_is_serious_by_the_text_of_its_own_block_as_in_the_grouped_list():
    roots = [card_page([block(80 * i, said(80 * i, text), press(80 * i, "Cancel"), press(80 * i, "OK", 400))
                        for i, text in enumerate(("Delete the draft?", "Keep a copy?"))])]
    obs = plain_obs(*roots, address=Address.WEBSITE, url="https://mail.example/")
    elements, _, where = read_tree(roots)
    grouped = replace(obs, elements=elements, areas=grouping.group(roots, elements, where), outline=())
    for seen in (grouped, obs):
        assert [bool(approval.question(Action(Kind.CLICK, id=e.id), seen, e)) for e in find_els(seen, "button", "OK")] == [
            True, False]


def test_a_nameless_control_is_told_by_the_text_it_shares_a_container_with():
    folders = block(0, *(block(40 * i, press(40 * i, "", 0), said(40 * i, name))
                         for i, name in enumerate(("Recipes", "Travel", "Garden"))))
    votes = block(200, press(200, "", 0), said(200, "12"), press(200, "", 300))
    obs = plain_obs(card_page([folders, votes]), address=Address.WEBSITE, url="https://notes.example/")
    text = describe(obs).text
    for name in ("Recipes", "Travel", "Garden"):
        assert f'button without a name, beside "{name}"\n' in text
    assert 'beside "12"' not in text  # which of the two it is about can't be told
    second = next(e for e in obs.elements if e.nameless and e.rect.y == 40)
    assert words.name_of(second, obs) == "a button without a name in “Travel”"


def test_a_blocked_tabs_name_beside_a_nameless_control_is_hidden():
    obs = replace(screen(el(1, "button", ""), outline=(Line(1, "", "MyBank"),)), address=Address.WEBSITE)
    assert "MyBank" not in describe(hide(obs, Never(tab_words=("MyBank",)))).text


# --- Serious action check uses the same surrounding text -----------------------------------------


def test_agree_button_uses_card_heading_and_text_in_plain_list():
    cards = [
        invoice_card(0, "Invoice from Anna", button="OK", note="Delete this invoice permanently?"),
        invoice_card(80, "Invoice from Tom", button="OK", note="Saved to archive"),
        invoice_card(160, "Delete draft from Maya", button="OK", note="Draft"),
    ]
    obs = plain_obs(card_page(cards), address=Address.WEBSITE, url="https://mail.example/")
    oks = find_els(obs, "button", "OK")

    q_note = approval.question(Action(Kind.CLICK, id=oks[0].id), obs, oks[0])
    q_safe = approval.question(Action(Kind.CLICK, id=oks[1].id), obs, oks[1])
    q_head = approval.question(Action(Kind.CLICK, id=oks[2].id), obs, oks[2])

    assert "Click “OK” in “Invoice from Anna”" in q_note and "delete" in q_note
    assert q_safe == ""
    assert "Click “OK” in “Delete draft from Maya”" in q_head and "delete" in q_head


def test_agree_button_in_section_still_catches_serious_context():
    root = node(
        "AXWindow", 0, 0,
        node(
            "AXWebArea", 0, 0,
            node("AXGroup", 0, 0,
                 node("AXButton", 0, 0, title="OK", web=True),
                 subrole="AXLandmarkRegion", title="Delete account", w=600, h=40, web=True),
            w=800, h=600, web=True,
        ),
        title="Settings", w=800, h=600,
    )
    obs = plain_obs(root, address=Address.WEBSITE, url="https://app.example/")
    ok_el = find_el(obs, "button", "OK")

    assert words.name_of(ok_el, obs) == "“OK”"
    q = approval.question(Action(Kind.CLICK, id=ok_el.id), obs, ok_el)
    assert "delete something" in q


# --- Parity with existing Serious action cases ---------------------------------------------------


def _plain_for_element(element, **more):
    """Wrap a single control in a minimal Plain list outline matching its window/dialog."""
    lines = (Line(element.id),) if element else ()
    if element and more.get("dialog"):
        lines = (Line(None, "dialog", more["dialog"], False, lines),)
    return screen(*([element] if element else []), outline=lines, **more)


@pytest.mark.parametrize("name", [
    "Send", "Buy now", "Place your order", "Empty Trash", "Send message to Anna and Tom", "Delete permanently"])
def test_serious_buttons_same_or_stricter(name):
    e = el(1, "button", name)
    g = asks(e, grouped=True)
    p = approval.question(Action(Kind.CLICK, id=1), _plain_for_element(e), e)
    assert name in g and name in p


@pytest.mark.parametrize("role, name", [
    ("button", "Save"), ("tab", "Post"), ("row", "Send invoice"),
    ("link", "How to buy a house without losing your mind"), ("button", "Play video: how to delete files")])
def test_ordinary_clicks_same_verdict(role, name):
    e = el(1, role, name)
    assert approval.question(Action(Kind.CLICK, id=1), _plain_for_element(e), e) == asks(e, grouped=True) == ""


def test_opening_item_is_same_or_stricter_and_part_asks_with_owner():
    title, delete = el(1, "button", "Buy milk"), el(2, "button", "Delete")
    grouped = screen(title, delete, areas=(Area("main", (Item("Buy milk", (), 1, (2,)),)),), grouped=True)
    plain_item = screen(
        title, delete,
        outline=(Line(None, "group", "", True, (Line(None, "heading", "", True, (Line(1),)), Line(2))),),
        areas=(Area("main", (1, 2)),),
    )

    g_open = approval.question(Action(Kind.CLICK, id=1), grouped, title)
    p_open = approval.question(Action(Kind.CLICK, id=1), plain_item, title)
    assert g_open == ""
    assert p_open != ""  # stricter without Item opener

    g_part = approval.question(Action(Kind.CLICK, id=2), grouped, delete)
    p_part = approval.question(Action(Kind.CLICK, id=2), plain_item, delete)
    assert p_part == g_part and "Click “Delete” in “Buy milk”" in p_part


def test_dialog_and_reply_and_return_and_shortcuts_match_grouped():
    ok = el(1, "button", "OK")
    cancel = el(1, "button", "Cancel")
    assert bool(approval.question(Action(Kind.CLICK, id=1), _plain_for_element(ok, dialog="Delete this photo?"), ok))
    assert not approval.question(Action(Kind.CLICK, id=1), _plain_for_element(ok, dialog="Update finished"), ok)
    assert not approval.question(Action(Kind.CLICK, id=1), _plain_for_element(cancel, dialog="Delete this photo?"), cancel)

    msg = el(1, "textarea", "Message Anna", value="hi", focused=True)
    empty = el(1, "textarea", "Add a comment", value="")
    reply = el(2, "button", "Reply")
    assert approval.question(Action(Kind.CLICK, id=2), screen(msg, reply, outline=(Line(1), Line(2))), reply)
    assert not approval.question(Action(Kind.CLICK, id=2), screen(empty, reply, outline=(Line(1), Line(2))), reply)

    for field, serious in (
        (msg, True), (el(1, "textarea", "", focused=True), True),
        (el(1, "textfield", "Search", focused=True), False),
        (el(1, "button", "Send", focused=True), True), (el(1, "button", "Play", focused=True), False),
    ):
        obs = _plain_for_element(field)
        assert bool(approval.question(Action(Kind.KEY, text="Return"), obs, field)) == serious
        if field.editable:
            assert bool(approval.question(Action(Kind.TYPE, id=1, text="x", submit=True), obs, field)) == serious
            assert not approval.question(Action(Kind.TYPE, id=1, text="x"), obs, field)


# --- Name checks stay, Item correction does not run ----------------------------------------------


def test_item_correction_does_not_run_for_plain_list():
    title, inner = el(1, "link", "Every Other Laptop is WEAK"), el(2, "button", "More")
    obs = screen(
        title, inner,
        outline=(Line(None, "group", "", True, (Line(1), Line(2))),),
        areas=(Area("main content", (Item(title.name, (), 1, (2,)),)),),  # even if an Item existed
    )
    assert loop.means_item(title.name, inner, obs, frozenset({1, 2})) is None


def test_name_checks_refuse_or_correct_mismatched_clicks_in_plain_list():
    cards = [
        invoice_card(0, "Invoice from Anna"),
        invoice_card(80, "Maya Report"),
        invoice_card(160, "Receipt from Tom"),
    ]
    obs = plain_obs(card_page(cards), address=Address.WEBSITE, url="https://mail.example/")
    save = el(99, "button", "Save")
    note = el(98, "text", "Start Stop Settings Level 1 Level 2 Level 3")
    obs = replace(obs, elements=[*obs.elements, save, note], outline=(*obs.outline, Line(99), Line(98)))
    ids = frozenset(e.id for e in obs.elements)
    anna_link = find_el(obs, "link", "Invoice from Anna")
    maya_link = find_el(obs, "link", "Maya Report")
    anna_delete = find_els(obs, "button", "Delete")[0]

    # Model gives exact name of another control -> corrected.
    assert loop.means_named("Save", anna_link, obs, ids) == save
    assert loop.means_named("Maya Report", anna_link, obs, ids) == maya_link
    assert loop.means_named("Maya Report", anna_delete, obs, ids) == maya_link
    # Model names a text without a number -> refused/sent to look.
    assert loop.means_other("Level 2", save, obs) is True
    # Model describes a control using its own card's metadata -> not treated as another text.
    assert loop.means_other("Due tomorrow", anna_link, obs) is False


def test_same_name_controls_in_different_cards_with_several():
    cards = [
        invoice_card(0, "Invoice from Anna"),
        invoice_card(80, "Invoice from Tom"),
        invoice_card(160, "Invoice from Maya"),
    ]
    obs = plain_obs(card_page(cards), address=Address.WEBSITE, url="https://mail.example/")
    deletes = find_els(obs, "button", "Delete")
    ids = frozenset(e.id for e in obs.elements)

    assert several.misnamed([(deletes[0], "Invoice from Anna"), (deletes[1], "Invoice from Tom")], obs, ids) == ""
    assert "Invoice from Anna" in several.misnamed([(deletes[0], "Invoice from Tom")], obs, ids)
    assert several.said(deletes[0], obs) == "“Delete” in “Invoice from Anna”"


# --- Re-checking a moved button in repeated cards ------------------------------------------------


def test_moved_button_recheck_distinguishes_cards_and_catches_card_swap(tmp_path):
    def make_obs(dy=0.0, swap=False):
        cards = [
            invoice_card(0, "Invoice from Anna" if not swap else "Invoice from Zack", button_y=dy),
            invoice_card(80, "Invoice from Tom"),
            invoice_card(160, "Invoice from Maya"),
        ]
        obs = plain_obs(card_page(cards), address=Address.WEBSITE, url="https://mail.example/")
        btns = [e for e in obs.elements if e.role == "button"]
        by_id = {b.id: replace(b, handle=f"btn-{i}") for i, b in enumerate(btns)}
        return replace(obs, elements=[by_id.get(e.id, e) for e in obs.elements])

    before = make_obs(0.0)
    target = find_els(before, "button", "Delete")[0]
    moved = make_obs(18.0)  # > SAME_SPOT (12), <= RECHECK_DRIFT (36)
    swapped = make_obs(18.0, swap=True)
    action = Action(Kind.CLICK, id=target.id)

    desktop = FakeDesktop(moved)
    agent = Agent(desktop, None, on_event=lambda _: None, confirm=lambda _: False)
    agent._trace = Trace(tmp_path)
    agent._restless = Counter()
    agent._letters = set()
    try:
        question = agent._question(action, before, target)
        assert "Invoice from Anna" in question

        # Same card, moved slightly: recovers on recheck.
        desktop.observe = Mock(side_effect=[moved, moved])
        result = agent._still(action, before, target, None, "", question)
        assert result is not None
        assert result[1].handle == target.handle
        assert result[1].rect.y == 18.0

        # Card changed around the same handle: refused as context/question changed.
        desktop.observe = Mock(side_effect=[swapped, swapped])
        assert agent._still(action, before, target, None, "", question) is None
    finally:
        agent._trace.close()


# --- Blocked sites and password contents never appear in confirmations ---------------------------


def test_blocked_site_tab_name_never_appears_in_confirmation():
    close = node("AXButton", 180, 0, w=16, h=16, subrole="AXCloseButton")
    tabs = (
        node("AXRadioButton", 0, 0, subrole="AXTabButton", title="News", value=1),
        node("AXRadioButton", 100, 0, close, subrole="AXTabButton", title="MyBank – Log in", value=0),
    )
    strip = node("AXTabGroup", 0, 0, *tabs, w=600, h=30, title="MyBank")
    group = node("AXGroup", 0, 30, node("AXButton", 0, 30, title="Delete", web=False), w=600, h=40, title="MyBank")
    root = node("AXWindow", 0, 0, strip, group, w=800, h=600, title="MyBank – Log in")
    obs = plain_obs(root, browser=True, window="MyBank – Log in", address=Address.WEBSITE, url="https://news.example/")
    never = Never(sites=("login.mybank.example",), tab_words=("MyBank",))

    hidden = hide(obs, never)
    delete = find_el(hidden, "button", "Delete")
    q = approval.question(Action(Kind.CLICK, id=delete.id), hidden, delete)
    assert "mybank" not in q.casefold()
    assert "Delete" in q


def test_password_contents_never_appear_in_confirmation():
    cards = [
        node(
            "AXGroup", 0, 80 * i,
            node("AXTextField", 0, 80 * i, title="Password", subrole="AXSecureTextField",
                 value=f"hunter2-{i}", web=True),
            node("AXButton", 200, 80 * i, title="Delete", web=True),
            node("AXStaticText", 0, 80 * i + 24, value=f"Account {i}", web=True),
            w=600, h=60, web=True,
        )
        for i in range(3)
    ]
    obs = plain_obs(card_page(cards), address=Address.WEBSITE, url="https://app.example/")
    delete = find_els(obs, "button", "Delete")[0]
    q = approval.question(Action(Kind.CLICK, id=delete.id), obs, delete)
    assert "hunter2" not in q
    assert "Account 0" in q

    # Even if a synthetic observation carries a name/value on a secure element, surround_of ignores it.
    secret = Element(1, "textfield", "SECRET-NAME", Rect(0, 0, 100, 20), secure=True, value="SECRET-VALUE")
    btn = Element(2, "button", "Delete", Rect(120, 0, 60, 20))
    synthetic = screen(
        secret, btn,
        outline=(Line(None, "group", "", True, (Line(1), Line(2))),),
        areas=(Area("main", (1, 2)),),
    )
    q2 = approval.question(Action(Kind.CLICK, id=2), synthetic, btn)
    assert "SECRET-NAME" not in q2 and "SECRET-VALUE" not in q2


@pytest.mark.parametrize("grouped", [True, False])
def test_nearby_links_keep_the_chosen_handle_or_unique_address(grouped):
    first = el(1, "link", "Read", handle="a", href="https://example.test/a")
    target = replace(first, id=2, handle="b", href="https://example.test/b")

    def links_screen(*links):
        if grouped or len(links) == 1:
            return screen(*links, grouped=grouped)
        return screen(*links, outline=(Line(1, lines=(Line(2),)),))

    before = links_screen(first, target)
    desktop = FakeDesktop(before)
    agent = Agent(desktop, None, on_event=lambda _: None, confirm=lambda _: False)
    agent._restless, agent._letters = Counter(), set()
    action = Action(Kind.CLICK, id=2)

    def matched(*links):
        desktop.now = links_screen(*links)
        result = agent._still(action, before, target, None, "", "")
        return result and result[1].handle

    assert matched(first, target) == "b"
    other = replace(first, href=target.href)
    assert matched(other, target) == "b"
    updated = replace(target, handle="new")
    assert matched(first, updated) == "new"
    assert matched(other, updated) is None
    assert matched(first) is None
    assert matched(replace(target, href="https://example.test/b?count=2")) == "b"
    assert matched(replace(target, href="https://example.test/c")) is None


def test_only_unnamed_parent_asks_about_its_nested_serious_caption():
    for title in ("", "Options"):
        parent = node("AXButton", 0, 0, press(0, "Delete"), title=title, web=True)
        obs = plain_obs(card_page([parent]))
        question = approval.question(Action(Kind.CLICK, id=1), obs, obs.by_id(1))
        assert not question if title else "“Delete”" in question


def test_repeated_delete_uses_the_preceding_heading_once():
    def heading(y, name):
        return node("AXHeading", 0, y, said(y, name), web=True)

    article = block(0, heading(0, "First"), press(30, "Delete"), heading(60, "Second"),
                    press(90, "Delete"), press(120, "Delete"), subrole="AXDocumentArticle")
    obs = plain_obs(card_page([article]))
    assert [words.name_of(e, obs) for e in find_els(obs, "button", "Delete")] == [
        "“Delete” in “First”", "“Delete” in “Second”", "“Delete”"]


def test_means_named_respects_plain_list_card_owner():
    nav = node("AXGroup", 0, 0, node("AXLink", 0, 0, title="Pricing", web=True), subrole="AXLandmarkNavigation", web=True)
    card = block(80, node("AXHeading", 0, 80, said(80, "Pricing"), web=True), press(110, "Select"),
                 subrole="AXDocumentArticle")
    obs = plain_obs(node("AXWindow", 0, 0, node("AXWebArea", 0, 0, nav, card, w=800, h=600, web=True), w=800, h=600))
    select = find_el(obs, "button", "Select")
    ids = frozenset(e.id for e in obs.elements if e.role != "text")
    assert loop.means_named("Pricing", select, obs, ids) is None


def test_agree_button_checks_popover_and_small_form_not_long_form():
    pop = node("AXPopover", 0, 0, node("AXStaticText", 0, 0, value="Delete this project permanently?", web=False),
               node("AXButton", 0, 30, title="Confirm", web=False), w=300, h=100)
    obs_pop = plain_obs(node("AXWindow", 0, 0, pop, w=800, h=600))
    confirm = find_el(obs_pop, "button", "Confirm")
    assert "delete" in approval.question(Action(Kind.CLICK, id=confirm.id), obs_pop, confirm).casefold()

    small_form = block(0, said(0, "Delete your account?"), press(30, "Confirm"), subrole="AXLandmarkForm")
    obs_small = plain_obs(card_page([small_form]))
    confirm_small = find_el(obs_small, "button", "Confirm")
    assert "delete" in approval.question(Action(Kind.CLICK, id=confirm_small.id), obs_small, confirm_small).casefold()

    # A long form (>6 controls) with a Serious word far from an OK button must not trigger false confirmations.
    fields = [node("AXTextField", 0, 40 * i, title=f"Field {i}", editable=True, web=True) for i in range(7)]
    long_form = block(0, said(0, "Note: old entries are deleted after 90 days"), *fields, press(320, "OK"),
                      subrole="AXLandmarkForm")
    obs_long = plain_obs(card_page([long_form]))
    ok_btn = find_el(obs_long, "button", "OK")
    assert approval.question(Action(Kind.CLICK, id=ok_btn.id), obs_long, ok_btn) == ""

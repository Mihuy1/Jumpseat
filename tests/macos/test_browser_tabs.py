"""Tabs in a tree built like the one of Chrome 161, read from a real one on 2026-12-22."""
from __future__ import annotations

import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from openskydive.agent.tabs import hide
from openskydive.desktop.grouping import group
from openskydive.desktop.macos_read import mark_tab_lists
from openskydive.desktop.macos_tree import MAX_ELEMENTS, Node, dialog_text, read_tree, tab_places
from openskydive.listing import describe
from openskydive.never import Never
from openskydive.types import Address, Observation, Rect

NEVER = Never(sites=("mybank.example",))


def node(role, x, y, w, h, *kids, name="", **attrs):
    rect = Rect(x, y, w, h)
    return Node(role, rect, attrs.pop("visible", rect), kids=list(kids), title=name, desc=name, **attrs)


def tab(name, x, front=False):
    return node("AXRadioButton", x, 55, 256, 41, node("AXButton", x + 216, 62, 26, 26, name="Close"),
                name=name, subrole="AXTabButton", value=front, selected=front)


def row(name, y):
    return node("AXGroup", 30, y, 304, 52, node("AXButton", 30, y, 304, 52, name=name, web=True),
                node("AXStaticText", 72, y + 10, 102, 15, value=name, web=True),
                node("AXStaticText", 72, y + 32, 57, 13, value="7 secs ago", web=True),
                node("AXButton", 300, y + 26, 20, 20, name=f"Close {name}", web=True), web=True)


def chrome(*page, over=()):
    strip = node(
        "AXTabGroup", 136, 55, 867, 41,
        node("AXScrollArea", 136, 55, 867, 41,
             tab("News", 747, front=True),
             node("AXTabGroup", 152, 65, 20, 20, name="unnamed group - 2 Tabs, •  MyBank – Login, •  Other"),
             tab("MyBank – Login - Part of unnamed group", 170),
             tab("Other page - Part of unnamed group", 408),
             node("AXTabGroup", 662, 65, 87, 20, name="group MyBank stuff - 1 Tab, •  Welcome - Collapsed")))
    bar = node("AXToolbar", 22, 95, 1100, 46, node("AXButton", 28, 101, 34, 34, name="Reload"),
               node("AXButton", 128, 101, 34, 34, name="MyBank"))  # a bookmark
    web = node("AXWebArea", 22, 255, 1100, 500, node(
        "AXTabGroup", 30, 321, 1084, 22,
        node("AXRadioButton", 30, 321, 134, 22, name="MyBank in the page", subrole="AXTabButton", web=True),
        web=True), *page, web=True, ref="https://news.example/")
    return node("AXWindow", 22, 55, 1100, 700, bar, web, strip, *over, name="News - Google Chrome")


def observe(window):
    mark_tab_lists([window], lambda ref: ref)
    elements, shortened, where = read_tree([window])
    return Observation(
        "Chrome", "com.google.Chrome", window.title, elements, dialog=dialog_text(window),
        shortened=shortened, url="https://news.example/", address=Address.WEBSITE,
        areas=group([window], elements, where), tabs=tab_places([window]))


def test_tabs_and_groups_are_found_with_their_places():
    seen = observe(chrome())
    assert [name.split(" - ")[0] for name, _ in seen.tabs] == [
        "News", "unnamed group", "MyBank – Login", "Other page", "group MyBank stuff"]
    assert {e.name: e.page for e in seen.elements if e.role == "tab"} == {
        "MyBank – Login - Part of unnamed group": False, "Other page - Part of unnamed group": False,
        "News": False, "MyBank in the page": True}


def test_only_tabs_are_hidden():
    seen = hide(observe(chrome()), NEVER)
    text = describe(seen).text
    assert "Login" not in text and 'tab "Other page' in text and 'tab "News"' in text
    assert 'button "MyBank"' in text and 'tab "MyBank in the page"' in text
    assert set(seen.hidden) == {Rect(152, 65, 20, 20), Rect(170, 55, 256, 41), Rect(662, 65, 87, 20)}


def test_the_list_of_tabs_beside_the_page():
    panel = node("AXWebArea", 22, 55, 320, 700, node(
        "AXGroup", 22, 55, 320, 700, node("AXTextField", 72, 106, 203, 23, name="Search Tabs", web=True),
        node("AXList", 30, 185, 304, 156, row("Savings MyBank", 185), row("Other page", 237), web=True),
        name="Organizer", subrole="AXApplicationDialog", web=True),
        web=True, ref="chrome://organizer-panel.top-chrome/")
    seen = observe(chrome(over=[panel]))
    assert any("Savings MyBank" in e.name for e in seen.elements) and seen.dialog == "Organizer"
    seen = hide(seen, NEVER)
    text = describe(seen).text
    assert "Savings" not in text and "Other page" in text and "Search Tabs" in text
    assert not any("Savings" in e.context for e in seen.elements)
    assert Rect(30, 185, 304, 52) in seen.hidden


def test_a_page_that_was_cut_off_says_nothing_about_the_tabs():
    long = node("AXGroup", 30, 400, 900, 300, web=True, unread=True)
    assert tab_places([chrome(long)]) is not None
    for lost in (node("AXGroup", 0, 0, 9, 9, unread=True), Node("AXRadioButton", title="A", subrole="AXTabButton")):
        assert tab_places([chrome(over=[lost])]) is None


def test_tabs_are_never_left_out_to_keep_the_list_short():
    many = [node("AXButton", 30, 400, 20, 20, name=f"Button {i}", web=True) for i in range(MAX_ELEMENTS + 50)]
    for i, button in enumerate(many):
        button.rect = button.visible = Rect(30 + i % 40 * 25, 56 + i // 40 * 25, 20, 20)
    window = chrome(*many)
    window.kids[1].rect = window.kids[1].visible = Rect(22, 50, 1100, 700)  # comes before the tabs
    seen = observe(window)
    assert seen.shortened and sum(e.role == "tab" and not e.page for e in seen.elements) == 3

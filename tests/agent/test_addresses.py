import pytest
from fake import el, screen

from jumpseat.agent.addresses import arrived, open_tab
from jumpseat.types import Address, AppRef, Rect


def test_open_tab_ignores_tabs_inside_the_page():
    page_tab = el(1, "tab", "Gmail", page=True)
    window_tab = el(2, "tab", "(3) Inbox - Gmail")
    assert open_tab("Gmail", screen(page_tab, window_tab)) == window_tab
    assert open_tab("Gmail", screen(page_tab)) is None


def test_open_tab_prefers_the_whole_title_and_leaves_ties_alone():
    first = el(1, "tab", "Inbox - Gmail")
    second = el(2, "tab", "Sent - Gmail")
    named = el(3, "tab", "Gmail")
    assert open_tab("Gmail", screen(first, second)) is None
    assert open_tab("Gmail", screen(first, second, named)) == named
    assert open_tab("Gmail", screen(named, el(4, "tab", "Gmail"))) is None


def test_arrived_requires_the_resolved_app_and_a_window():
    app = AppRef("Mail", "com.apple.mail")
    assert arrived(app, None, screen(app_id=app.app_id, window="Inbox"))
    assert arrived(app, None, screen(app_id=app.app_id, window="", window_rect=Rect(1, 1, 10, 10)))
    assert not arrived(app, None, screen(app_id="other.mail", window="Mail"))
    assert not arrived(app, None, screen(app_id=app.app_id, window=""))


def test_arrived_checks_the_same_selected_window_tab_across_observations():
    before = el(1, "tab", "(3) Gmail")
    in_page = el(2, "tab", "Gmail", selected=True, page=True)
    other = el(1, "tab", "Calendar", selected=True)
    selected = el(7, "tab", "(4) Gmail", selected=True)
    assert not arrived("", before, screen(el(3, "tab", before.name), in_page, other))
    assert arrived("", before, screen(selected, in_page))
    assert not arrived("", before, screen(before, selected))


@pytest.mark.parametrize(("url", "matches"), [
    ("https://www.example.com/inbox/?account=work#unread", True),
    ("https://example.com:443/inbox?account=work#unread", True),
    ("https://example.com/settings?account=work#unread", False),
    ("https://example.com/inbox?account=personal#unread", False),
    ("https://example.com/inbox?account=work#all", False),
    ("https://example.com:8080/inbox?account=work#unread", False),
    ("https://user@example.com/inbox?account=work#unread", False),
    ("https://example.com.evil/inbox?account=work#unread", False),
])
def test_arrived_checks_the_web_destination(url, matches):
    wanted = "http://example.com/inbox?account=work#unread"
    assert arrived(wanted, None, screen(url=url, address=Address.WEBSITE)) is matches


def test_arrived_requires_a_readable_ready_page_and_allows_https_upgrade_only():
    wanted = "https://example.com"
    assert arrived(wanted, None, screen(url="https://www.example.com/"))
    assert not arrived(wanted, None, screen(url="http://example.com"))
    assert not arrived(wanted, None, screen(url=wanted, loading=True))
    assert not arrived(wanted, None, screen(url=wanted, address=Address.UNREADABLE))
    assert not arrived(wanted, None, screen(address=Address.OTHER, addresses=(wanted,)))


def test_arrived_allows_in_page_dialog_only_for_tab_switches():
    before = el(1, "tab", "(3) Gmail")
    selected = el(7, "tab", "(4) Gmail", selected=True)
    app = AppRef("Mail", "com.apple.mail")

    assert arrived("", before, screen(selected, dialog="Media Viewer", dialog_in_page=True))
    assert not arrived("", before, screen(selected, dialog="Save?", dialog_in_page=False))
    assert not arrived("https://example.com", None,
                       screen(url="https://example.com/", dialog="Accept cookies", dialog_in_page=True))
    assert not arrived(app, None, screen(app_id=app.app_id, window="Inbox", dialog="Modal", dialog_in_page=True))

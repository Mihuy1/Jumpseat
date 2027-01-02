"""Instant Actions that open a website, open a tab or close the tab in front."""
from __future__ import annotations

from dataclasses import replace

import pytest
from fake import FakeDesktop, run, screen

from jumpseat.agent import instant
from jumpseat.agent.memory import Memory
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Element, Rect, StaleTarget

CHROME = AppRef("Google Chrome", "com.google.Chrome", browser=True, names=("Chrome",))
SPOTIFY = AppRef("Spotify", "com.spotify.client")
EDITOR = AppRef("Code", "com.microsoft.VSCode")
APPS = (CHROME, ("Chrome", CHROME), SPOTIFY, EDITOR)


def browser(*titles, front=0, page=(), url="https://example.test/", **more):
    """Chrome with a tab and its close button for each title."""
    tabs = [Element(i, "tab", title, Rect(130 * i, 10, 120, 24), selected=i - 1 == front,
                    handle=f"{title} {i}")  # what the app knows it by
            for i, title in enumerate(titles, 1)]
    closers = [Element(20 + t.id, "button", "Close", Rect(t.rect.x + 100, 14, 12, 12), closes=t.id,
                       context=t.name) for t in tabs]
    more.setdefault("address", Address.WEBSITE)
    more.setdefault("tabs", tuple((t.name, t.rect) for t in tabs))
    return screen(*tabs, *closers, *page, app="Google Chrome", app_id=CHROME.app_id,
                  window=titles[front] if titles else "Start", url=url, **more)


FINDER = screen(app="Finder", app_id="com.apple.finder", window="Desktop")


def found(request, obs=FINDER, apps=APPS):
    result = instant.find(request, obs, FakeDesktop(obs, apps=apps))
    return result and result.action


@pytest.mark.parametrize("request_text, host", [
    # English
    ("open YouTube", "youtube.com"), ("go to Gmail", "mail.google.com"),
    ("Okay, can you open up Reddit?", "reddit.com"), ("go to bbc dot com", "bbc.com"),
    ("open the YouTube website", "youtube.com"), ("take me to github", "github.com"),
    ("go to hillcrest.example.org", "hillcrest.example.org"), ("open youtube for me please", "youtube.com"),
    # Finnish
    ("avaa YouTube", "youtube.com"), ("mene Redditiin", "reddit.com"), ("avaa Redditti", "reddit.com"),
    ("mene ylen sivuille", "yle.fi"), ("Okei, voitko avata Wikipedian?", "wikipedia.org"),
    ("mee iltalehteen", "iltalehti.fi"), ("avaa yle piste fi", "yle.fi"), ("avaa youtube-sivu", "youtube.com"),
    ("vie mut youtubeen", "youtube.com"),
    # Swedish
    ("gå till Reddit", "reddit.com"), ("öppna Aftonbladets hemsida", "aftonbladet.se"),
    ("gå in på svt punkt se", "svt.se"), ("okej, öppna upp youtube åt mig", "youtube.com"),
    # mixed
    ("avaa the youtube website", "youtube.com"), ("mene google mapsiin please", "maps.google.com"),
    ("öppna youtube please", "youtube.com"), ("open reddit kiitos", "reddit.com"), ("go to youtubeen", "youtube.com"),
])
def test_websites_in_all_languages(request_text, host):
    assert found(request_text).url == "https://" + host


@pytest.mark.parametrize("request_text", [
    "new tab", "open a new tab", "could you open up a new browser tab for me", "open another tab",
    "avaa uusi välilehti", "avaa uusi tabi", "voitko avata uuden välilehden",
    "öppna en ny flik", "skapa en ny flik", "avaa new tab", "öppna en ny tab",
])
def test_new_tab_in_all_languages(request_text):
    assert found(request_text, browser("Docs")).text == "cmd+t"


@pytest.mark.parametrize("request_text", [
    "close this tab", "close the current tab", "Okay, close tab please",
    "sulje tämä välilehti", "voitko sulkea tämän välilehden", "laita tää välilehti kiinni",
    "stäng den här fliken", "kan du stänga fliken",
    "close tää tabi", "sulje this tab", "stäng den här tabben",
])
def test_close_tab_in_all_languages(request_text):
    assert found(request_text, browser("Docs", "New Tab")).text == "cmd+w"


@pytest.mark.parametrize("request_text", [
    # a page inside a site, a place to open it in, an unknown name, something that is no address
    "open the Apple subreddit", "open the Wikipedia page of Finland", "open youtube in a new tab",
    "open flurbo", "go to flurbo dot banana", "open reddit.com/r/all", "open index.html", "open the youtube app",
    # negated, corrected, compound, conditional, quoted
    "don't open youtube", "älä avaa youtubea", "open youtube, actually gmail", "open youtube not google",
    "open youtube and gmail", "if I say open youtube", 'open "youtube"', "open you. tube", "open bbc. com",
    "don't close this tab", "close this tab and open a new one", "close this tab, no wait", "should I open a new tab",
    "and close this tab",
    # other tabs and windows, or none is named
    "close other tabs", "close all tabs", "close the news tab", "reopen the tab", "close this", "close a tab",
    "close that tab", "close this window", "close the popup", "open a new window", "sulje välilehdet",
    "stäng alla flikar", "stäng den fliken", "search youtube for cats", "open youtube again",
    # a switch verb asks for what is open already
    "switch to youtube", "vaihda redditiin", "byt till reddit",
])
def test_what_must_defer(request_text):
    assert found(request_text, browser("Docs", "Mail")) is None


def test_open_precedence_before_a_website():
    link = Element(9, "link", "Reddit", Rect(20, 200, 80, 20), page=True)
    assert found("mene Redditiin", browser("Docs", page=(link,))) is None  # a control of that name
    assert found("mene Redditiin", browser("Docs", "Home - Reddit")).text == "reddit"  # an open tab
    assert found("open reddit", browser("Docs", "A - Reddit", "B - Reddit")) is None  # which one?
    assert found("go to youtube.com", browser("Docs", "youtube com")) is None
    assert found("open spotify").app == SPOTIFY  # an installed app
    assert found("open the spotify website") is None  # the app or the site?
    assert found("open reddit", replace(FINDER, truncated=True))
    assert found("open reddit", browser("Docs", dialog="Save?")) is None


def test_a_website_opens_in_the_browser_and_is_verified_and_not_repeated_over_its_tab():
    after = browser("Reddit", url="https://www.reddit.com/")
    desktop = FakeDesktop(browser("Docs"), {("open", "https://reddit.com"): after}, apps=APPS)
    memory = Memory()

    r = run(desktop, request="mene Redditiin", memory=memory)
    assert r.outcome.status == "done" and r.outcome.instant and r.model.prompts == []
    assert r.sent == [("open", "https://reddit.com")] and desktop.browser == CHROME
    r = run(desktop, request="again", memory=memory)  # its tab is there now: not the same Action
    assert len(r.model.prompts) == 1 and len(r.sent) == 1


@pytest.mark.parametrize("never", [Never(sites=("reddit.com",)), Never(apps=("Google Chrome",))])
def test_a_blocked_site_or_default_browser_is_refused_without_a_planner(never):
    apps = (*APPS, ("default browser", CHROME))
    r = run(FakeDesktop(FINDER, apps=apps), request="open reddit", never=never)
    assert r.outcome.status == "refused" and r.outcome.instant and not r.sent and r.model.prompts == []


def test_shortcuts_are_for_browsers_with_all_tabs_read():
    editor = replace(browser("main.py", "app.py"), app="Code", app_id=EDITOR.app_id)
    unsure = (editor, browser("Docs", "Mail", truncated=True, tabs=None), browser("Docs", "Mail", tabs=None),
              browser("Docs", "Mail", dialog="Leave?"), browser("Docs", "Mail", secure_input=True),
              browser("Docs", "Mail", address=Address.UNREADABLE), browser("Docs", "Mail", hidden=None),
              replace(browser("Docs"), address=Address.NONE))
    for obs in unsure:
        assert found("new tab", obs) is None and found("close this tab", obs) is None
    group = replace(browser("Docs", "Mail"), tabs=(("Work", Rect(300, 10, 60, 24)),))  # a tab group is no control
    assert found("new tab", group) and found("close this tab", group)
    # Without a tab to point at, or with two selected, nothing is closed.
    two = browser("Docs", "Mail")
    two.elements[1].selected = True
    assert found("close this tab", browser()) is None and found("close this tab", two) is None


@pytest.mark.parametrize("before, after, status", [
    (browser("Docs"), browser("Docs", "New Tab", front=1), "done"),
    (browser("Docs", dialog="Media Viewer", dialog_in_page=True),
     browser("Docs", "New Tab", front=1, dialog="Welcome", dialog_in_page=True), "done"),
    (browser("Docs"), browser("Docs", "New Tab", front=1, dialog="Save?"), "unverified"),
    (browser(), browser("Start", "New Tab", front=1), "done"),  # a browser that hides a single tab
    (browser("Docs"), browser("Other"), "unverified"),  # something changed, but no tab was added
    (browser("Docs"), browser("Docs", "New Tab"), "unverified"),  # not in front
])
def test_a_new_tab_is_seen_to_be_added(before, after, status):
    r = run(FakeDesktop(before, {("key", "cmd+t"): after}, apps=APPS), request="new tab")
    assert r.sent == [("key", "cmd+t")] and r.outcome.status == status and r.model.prompts == []


class Closing(FakeDesktop):
    """The app knows no more of a tab that was closed."""

    def look_at(self, element):
        if not any(e.name == element.name for e in self.now.elements):
            raise StaleTarget("gone")
        return super().look_at(element)


GONE = screen(app="Google Chrome", app_id=CHROME.app_id, window="", window_key="", address=Address.NONE)


@pytest.mark.parametrize("before, after, status", [
    (browser("Docs", "Mail"), browser("Mail"), "done"),
    (browser("Docs", "Mail", dialog="Media Viewer", dialog_in_page=True), browser("Mail"), "done"),
    (browser("Docs", "Mail"), browser(), "done"),  # the last tab is hidden
    (browser("Docs"), GONE, "done"),  # the only tab takes its window
    (browser("Docs", "Mail"), GONE, "unverified"),  # never a window with several
    (browser("Docs", "Mail"), browser("Docs", "Mail"), "unverified"),
    (browser("Docs", "Mail"), browser("Mail", truncated=True), "done"),  # a long page
    (browser("Docs", "Mail"), browser("Mail", truncated=True, tabs=None), "unverified"),
    (browser("Docs", "Mail"), browser("Docs", "Mail", dialog="Leave site?"), "unverified"),
])
def test_a_closed_tab_is_seen_to_be_gone(before, after, status):
    r = run(Closing(before, {("key", "cmd+w"): after}, apps=APPS), request="close this tab")
    assert r.sent == [("key", "cmd+w")] and r.outcome.status == status and r.model.prompts == []
    assert ("Leave site?" in r.outcome.message) == bool(after.dialog)


def test_again_never_closes_another_tab():
    desktop = Closing(browser("Docs", "Mail", "News"), {("key", "cmd+w"): browser("Mail", "News")}, apps=APPS)
    memory = Memory()
    assert run(desktop, request="close this tab", memory=memory).outcome.status == "done"
    r = run(desktop, request="again", memory=memory)
    assert len(r.sent) == 1 and len(r.model.prompts) == 1 and not r.outcome.instant


def test_again_opens_another_tab():
    screens = iter([browser("Docs", "New Tab", front=1), browser("Docs", "New Tab", "New Tab", front=2)])
    desktop = FakeDesktop(browser("Docs"), {("key", "cmd+t"): lambda: next(screens)}, apps=APPS)
    memory = Memory()
    for request in ("new tab", "again"):
        r = run(desktop, request=request, memory=memory)
        assert r.outcome.status == "done" and r.model.prompts == []
    assert desktop.sent == [("key", "cmd+t")] * 2


def test_the_tab_in_front_is_checked_again_before_the_key():
    before, switched = browser("Docs", "Docs"), browser("Docs", "Docs", front=1)
    desktop = FakeDesktop(before, apps=APPS)
    screens = iter([before])
    desktop.observe = lambda: next(screens, switched)  # the user went to the other one, which looks alike
    r = run(desktop, request="close this tab")
    assert not r.sent and len(r.model.prompts) == 1


@pytest.mark.parametrize("request_text, goal, before, after, status", [
    ("open gmail", "https://mail.google.com", browser("Docs"),
     browser("Docs", "Inbox - Gmail", front=1, url="https://mail.google.com/mail/u/0/#inbox"), "done"),
    ("open ikea", "https://ikea.com", browser("Docs"),
     browser("Docs", "IKEA", front=1, url="https://www.ikea.com/fi/fi/"), "done"),
    ("open gmail", "https://mail.google.com", browser("Docs"),
     browser("Docs", "Sign in", front=1, url="https://accounts.google.com/v3/signin"), "unverified"),
    ("open reddit", "https://reddit.com", browser("Thread", url="https://www.reddit.com/r/python"),
     browser("Thread", url="https://www.reddit.com/r/python"), "unverified"),
    ("open reddit", "https://reddit.com", browser("Thread", url="https://www.reddit.com/r/python"),
     browser("Thread", "Home", front=1, url="https://www.reddit.com/r/python"), "done"),
    ("open reddit", "https://reddit.com", browser("Home", url="https://www.reddit.com/"),
     browser("Home", url="https://www.reddit.com/"), "done"),
    ("open reddit", "https://reddit.com", browser("Docs"),
     browser("Docs", "Reddit", front=1, url="http://reddit.com/"), "unverified"),
    ("open reddit", "https://reddit.com", browser("Docs"),
     browser("Docs", "Reddit", front=1, url="https://www.reddit.com/best/", loading=True), "unverified"),
])
def test_instant_website_arrival_allows_same_host_redirects_only(request_text, goal, before, after, status):
    from jumpseat.agent import addresses

    r = run(FakeDesktop(before, {("open", goal): after}, apps=APPS), request=request_text)
    assert r.sent == [("open", goal)] and r.outcome.status == status and r.model.prompts == []
    # The planned path's exact-address check stays unchanged.
    assert not addresses.arrived("https://mail.google.com", None,
                                 browser("Inbox", url="https://mail.google.com/mail/u/0/#inbox"))


def test_planned_website_lookup_keeps_original_list():
    from jumpseat.agent import addresses

    assert addresses.website("BBC", "bbc.com/sport") == "https://bbc.com/sport"
    assert found("open BBC").url == "https://bbc.com"


@pytest.mark.parametrize("before, after, never", [
    (browser("Docs", "Mail"), browser("Mail", tabs=None), Never(sites=("bank.com",))),
    (browser("Docs", "Mail"), browser("Bank", "Mail"), Never(sites=("bank.com",))),
    (browser("Docs", "Mail", "News"), browser("News"), Never()),
])
def test_close_tab_stays_unverified_when_tabs_hidden_or_more_than_one_disappears(before, after, never):
    r = run(FakeDesktop(before, {("key", "cmd+w"): after}, apps=APPS), request="close this tab", never=never)
    assert r.sent == [("key", "cmd+w")] and r.outcome.status == "unverified" and r.model.prompts == []


BANK = Never(sites=("bank.com",))


def test_a_hidden_tab_behind_does_not_stop_the_tab_in_front(tmp_path):
    before = browser("Docs", "Bank", "Mail")
    for request, key, after, status in (
            ("close this tab", "cmd+w", browser("Bank", "Mail", front=1), "done"),
            ("new tab", "cmd+t", browser("Docs", "Bank", "Mail", "New Tab", front=3), "done"),
            ("close this tab", "cmd+w", browser("Mail"), "unverified"),  # the hidden one went too
            ("close this tab", "cmd+w", browser("Bank", "Bank", "Mail", front=2), "unverified")):  # it only went elsewhere
        r = run(Closing(before, {("key", key): after}, apps=APPS), request=request, never=BANK)
        assert r.sent == [("key", key)] and r.outcome.status == status and r.model.prompts == []
    hidden = browser("Docs", "Bank", front=1)  # the one in front is the hidden one
    r = run(Closing(hidden, apps=APPS), request="close this tab", never=BANK)
    assert not r.sent and not r.outcome.instant


@pytest.mark.real_wait
@pytest.mark.parametrize("url, quick", [("https://www.reddit.com/", True), ("https://www.reddit.com/best/", False)])
def test_an_instant_website_ends_once_its_address_is_there(clock, monkeypatch, url, quick):
    monkeypatch.setattr("jumpseat.agent.loop.time", clock)
    after = browser("Docs", "Reddit", front=1, url=url, loading=True)
    r = run(FakeDesktop(browser("Docs"), {("open", "https://reddit.com"): after}, apps=APPS), request="open reddit")
    assert (r.outcome.status == "done") == quick and (clock.now < 0.5) == quick


def test_in_page_dialog_allows_tab_and_site_instant_actions_while_window_dialog_defers():
    in_page = browser("Docs", "Home - Reddit", dialog="Media Viewer", dialog_in_page=True)
    native = browser("Docs", "Home - Reddit", dialog="Save?", dialog_in_page=False)

    assert found("open youtube", in_page).url == "https://youtube.com"
    assert found("open reddit", in_page).text == "reddit"
    assert found("new tab", in_page).text == "cmd+t"
    assert found("close this tab", in_page).text == "cmd+w"

    for phrase in ("open youtube", "open reddit", "new tab", "close this tab"):
        assert found(phrase, native) is None


def test_switching_to_tab_with_in_page_dialog_verifies_while_cookie_wall_on_new_site_does_not():
    before = browser("Docs", "Home - Reddit")
    in_page_tab = browser("Docs", "Home - Reddit", front=1, dialog="Media Viewer", dialog_in_page=True)
    native_tab = browser("Docs", "Home - Reddit", front=1, dialog="Save?", dialog_in_page=False)

    r_ok = run(FakeDesktop(before, {("click", "Home - Reddit"): in_page_tab}, apps=APPS), request="open reddit")
    assert r_ok.outcome.status == "done" and r_ok.outcome.instant and r_ok.model.prompts == []

    r_native = run(FakeDesktop(before, {("click", "Home - Reddit"): native_tab}, apps=APPS), request="open reddit")
    assert r_native.outcome.status == "unverified" and r_native.outcome.instant and r_native.model.prompts == []

    cookie_wall = browser("Docs", "YouTube", front=1, url="https://www.youtube.com/",
                          dialog="Before you continue to YouTube", dialog_in_page=True)
    r_site = run(FakeDesktop(before, {("open", "https://youtube.com"): cookie_wall}, apps=APPS),
                 request="open youtube")
    assert r_site.outcome.status == "unverified" and r_site.outcome.instant and r_site.model.prompts == []

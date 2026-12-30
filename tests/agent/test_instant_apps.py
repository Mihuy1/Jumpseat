"""Simulated whole-Request tests for multilingual app open/switch Instant Actions."""
from __future__ import annotations

import pytest
from fake import FakeDesktop, el, run, screen

from jumpseat.agent.instant import apps
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Area, Element, Item, Rect, SeveralApps

CHROME = AppRef("Google Chrome", "com.google.Chrome", browser=True, names=("Chrome", "Google Chrome"))
SAFARI = AppRef("Safari", "com.apple.Safari", browser=True, names=("Safari",))
SLACK = AppRef("Slack", "com.tinyspeck.slackmacgap", names=("Slack",))
SPOTIFY = AppRef("Spotify", "com.spotify.client", names=("Spotify",))
DOTA = AppRef("Dota", "com.valvesoftware.dota2", names=("Dota",))
ZOOM_US = AppRef("Zoom.us", "us.zoom.xos", names=("Zoom.us", "Zoom"))
DRAW_IO = AppRef("Draw.io", "com.jgraph.drawio.desktop", names=("Draw.io",))
T3_CODE = AppRef("T3 Code", "com.t3tools.t3code", names=("T3 Code",))
VSCODE = AppRef("Visual Studio Code", "com.microsoft.VSCode", names=("Visual Studio Code", "Code"))
CASH_APP = AppRef("Cash App", "com.squareup.cash", names=("Cash App",))
TERMINAL = AppRef("Terminal", "com.apple.Terminal", names=("Terminal",))
ONE_PASSWORD = AppRef("1Password", "com.1password.1password", names=("1Password",))
MAIL = AppRef("Mail", "com.apple.mail", names=("Mail",))

CATALOG = (
    ("App Store", AppRef("App Store", "com.apple.AppStore")),
    ("Chrome", CHROME),
    ("Google Chrome", CHROME),
    ("Chrome.app", CHROME),
    ("Safari", SAFARI),
    ("default browser", SAFARI),
    ("Slack", SLACK),
    ("Spotify", SPOTIFY),
    ("Dota", DOTA),
    ("Zoom.us", ZOOM_US),
    ("Draw.io", DRAW_IO),
    ("T3 Code", T3_CODE),
    ("VS Code", VSCODE),
    ("Visual Studio Code", VSCODE),
    ("Cash App", CASH_APP),
    ("Terminal", TERMINAL),
    ("1Password", ONE_PASSWORD),
    ("Mail", MAIL),
)


@pytest.mark.parametrize(("request_text", "expected_app"), [
    ("Öö, tota, avaa Chrome.", "Google Chrome"),
    ("open chrome", "Google Chrome"),
    ("launch spotify", "Spotify"),
    ("start slack", "Slack"),
    ("switch to chrome", "Google Chrome"),
    ("could you open chrome, please?", "Google Chrome"),
    ("open my browser", "Safari"),
    ("open the browser", "Safari"),
    ("avaa chrome", "Google Chrome"),
    ("käynnistä spotify", "Spotify"),
    ("voitko avata chrome", "Google Chrome"),
    ("avaa chrome kiitos", "Google Chrome"),
    ("vaihda slack", "Slack"),
    ("vaihda sovellukseen slack", "Slack"),
    ("siirry chrome", "Google Chrome"),
    ("avaa selain", "Safari"),
    ("vaihda selaimeen", "Safari"),
    ("öppna chrome", "Google Chrome"),
    ("starta spotify", "Spotify"),
    ("kan du öppna chrome", "Google Chrome"),
    ("byt till slack", "Slack"),
    ("växla till chrome", "Google Chrome"),
    ("öppna webbläsaren", "Safari"),
])
def test_open_and_switch_apps_in_all_languages(request_text, expected_app, tmp_path):
    start = screen(app="Finder", app_id="com.apple.finder", window="Desktop")
    app_id = next(ref.app_id for _, ref in CATALOG if ref.name == expected_app)
    after = screen(app=expected_app, app_id=app_id, window=expected_app)
    desktop = FakeDesktop(start, {("open", expected_app): after}, apps=CATALOG)

    r = run(desktop, request=request_text, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("open", expected_app)]
    assert r.model.prompts == [] and r.asked == []
    assert r.outcome.status == "done"


@pytest.mark.parametrize(("request_text", "expected_app"), [
    ("Open App Store", "App Store"),
    ("avaa dota", "Dota"),
    ("avaa zoom.us.", "Zoom.us"),
    ("open draw.io!", "Draw.io"),
    ("open t3 code", "T3 Code"),
    ("open vs code", "Visual Studio Code"),
    ("open chrome.app", "Google Chrome"),
    ("open spotify app", "Spotify"),
    ("avaa spotify sovellus", "Spotify"),
    ("open cash app", "Cash App"),
])
def test_preserves_target_names_and_dotted_app_names(request_text, expected_app, tmp_path):
    start = screen(app="Finder", app_id="com.apple.finder", window="Desktop")
    app_id = next(ref.app_id for _, ref in CATALOG if ref.name == expected_app)
    after = screen(app=expected_app, app_id=app_id, window=expected_app)
    desktop = FakeDesktop(start, {("open", expected_app): after}, apps=CATALOG)

    r = run(desktop, request=request_text, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("open", expected_app)]
    assert r.model.prompts == [] and r.outcome.status == "done"


def test_without_desktop_resolver_defers_apps_but_keeps_unique_open_tabs():
    tab = el(1, "tab", "Slack", selected=False)
    obs = screen(tab, address=Address.WEBSITE, tabs=((tab.name, tab.rect),))
    assert apps.recognize("open chrome", obs) is None
    assert apps.recognize("open slack", obs) is not None


def test_open_precedence_current_window_control_or_item_defers():
    link = Element(1, "link", "Slack", Rect(20, 200, 80, 20), page=True)
    obs = screen(link, address=Address.WEBSITE, areas=(Area("main content", (1,)),))
    desktop = FakeDesktop(obs, apps=CATALOG)

    # Open verb defers when a matching control exists in the Current window
    assert apps.recognize("open slack", obs, desktop=desktop) is None
    assert apps.recognize("go to slack", obs, desktop=desktop) is None

    # Explicit switch verb bypasses the page link and switches to the app
    action = apps.recognize("switch to slack", obs, desktop=desktop)
    assert action is not None and action.text == "slack"
    assert apps.recognize("vaihda slack", obs, desktop=desktop) is not None
    assert apps.recognize("byt till slack", obs, desktop=desktop) is not None

    # Item title in Current window defers on open verb
    item_opener = Element(2, "link", "Open Slack workspace", Rect(20, 240, 140, 20), page=True)
    obs_item = screen(
        item_opener,
        address=Address.WEBSITE,
        areas=(Area("main content", (Item("Slack", ("Team chat",), 2),)),),
    )
    assert apps.recognize("open slack", obs_item, desktop=desktop) is None

    # A large section title is not a thing to open.
    links = [el(i, "link", f"Article {i}", page=True) for i in range(1, 21)]
    section = Item("Slack", (), 1, tuple(range(2, 21)))
    large = screen(*links, areas=(Area("main content", (section,)),))
    assert apps.recognize("open slack", large, desktop=desktop) is not None

    # Plain passive text does not block opening the app
    text_only = Element(3, "text", "Mail", Rect(20, 200, 80, 20), page=True)
    obs_text = screen(text_only, address=Address.WEBSITE)
    assert apps.recognize("open mail", obs_text, desktop=desktop) is not None


def test_open_precedence_open_tab_beats_installed_app(tmp_path):
    mail_tab = Element(1, "tab", "(2) Mail", Rect(100, 10, 120, 28), selected=False)
    other_tab = Element(2, "tab", "News", Rect(230, 10, 120, 28), selected=True)
    before = screen(mail_tab, other_tab, address=Address.WEBSITE, tabs=((mail_tab.name, mail_tab.rect), (other_tab.name, other_tab.rect)))
    after = screen(
        Element(1, "tab", "(2) Mail", Rect(100, 10, 120, 28), selected=True),
        Element(2, "tab", "News", Rect(230, 10, 120, 28), selected=False),
        address=Address.WEBSITE,
        window="Mail",
    )
    desktop = FakeDesktop(before, {("click", "(2) Mail"): after}, apps=CATALOG)

    r = run(desktop, request="open mail", tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("click", "(2) Mail")]
    assert r.outcome.status == "done" and r.model.prompts == []


def test_ambiguous_tabs_defer_even_when_app_is_installed():
    t1 = Element(1, "tab", "Inbox - Mail", Rect(100, 10, 120, 28), selected=True)
    t2 = Element(2, "tab", "Sent - Mail", Rect(230, 10, 120, 28), selected=False)
    obs = screen(t1, t2, address=Address.WEBSITE)
    desktop = FakeDesktop(obs, apps=CATALOG)
    r = run(desktop, request="Open Mail.")
    assert not r.sent and not r.outcome.instant
    assert len(r.model.prompts) == 1 and "Open Mail." in r.model.prompts[0]


def test_already_open_app_skips_relaunch(tmp_path):
    start = screen(app="Google Chrome", app_id=CHROME.app_id, window="Docs")
    desktop = FakeDesktop(start, apps=CATALOG)

    r = run(desktop, request="open chrome", tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == []
    assert r.outcome.status == "done" and "open already" in r.outcome.message
    assert r.model.prompts == []


def test_ambiguous_or_unknown_app_names_defer():
    obs = screen(app="Finder", app_id="com.apple.finder", window="Desktop")
    desktop = FakeDesktop(obs, apps=CATALOG)
    r = run(desktop, request="Open UnknownApp.")
    assert not r.sent and len(r.model.prompts) == 1 and "Open UnknownApp." in r.model.prompts[0]

    def ambiguous(name: str) -> AppRef:
        raise SeveralApps(f"several apps match {name!r}: Slack, Slack Beta")

    desktop.resolve_app = ambiguous
    r = run(desktop, request="Öö, avaa Slack.")
    assert not r.sent and len(r.model.prompts) == 1 and "Öö, avaa Slack." in r.model.prompts[0]


def test_blocked_apps_are_refused_through_existing_approval_path(tmp_path):
    start = screen(app="Finder", app_id="com.apple.finder", window="Desktop")
    desktop = FakeDesktop(start, apps=CATALOG)

    for req in ("open terminal", "avaa terminal", "open 1password"):
        r = run(desktop, request=req, tmp=tmp_path)
        assert r.outcome.instant and not desktop.captures
        assert r.outcome.status == "refused"
        assert r.sent == [] and r.model.prompts == []

    # User [never] block list also refuses without planner
    never = Never(apps=("Spotify",))
    r = run(desktop, request="open spotify", never=never, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures
    assert r.outcome.status == "refused"
    assert r.sent == [] and r.model.prompts == []


def test_opening_allowed_app_from_blocked_window_still_works(tmp_path):
    start = screen(app="Terminal", app_id=TERMINAL.app_id, window="zsh")
    after = screen(app="Slack", app_id=SLACK.app_id, window="Slack")
    desktop = FakeDesktop(start, {("open", "Slack"): after}, apps=CATALOG)

    r = run(desktop, request="open slack", tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("open", "Slack")]
    assert r.outcome.status == "done" and r.model.prompts == []


def test_unsafe_window_states_for_apps_defer_appropriately():
    desktop = FakeDesktop(screen(app="Finder", app_id="com.apple.finder", window="Desktop"), apps=CATALOG)
    assert apps.recognize("open slack", screen(truncated=True), desktop=desktop)
    assert apps.recognize("open slack", screen(truncated=True, tabs=None), desktop=desktop)
    assert apps.recognize("open slack", screen(hidden=None), desktop=desktop) is None
    # Modal dialog blocks tab clicks, not opening a separate app
    tab = Element(1, "tab", "Slack", Rect(100, 10, 100, 28), selected=False)
    obs_dialog = screen(tab, dialog="Save changes?", address=Address.WEBSITE)
    assert apps.recognize("open slack", obs_dialog, desktop=desktop) is not None
    assert apps.recognize("open slack", obs_dialog) is None


@pytest.mark.parametrize("request_text", [
    "open https://example.com",
    "open /Applications/Safari.app",
    "open ~/Documents/notes.txt",
    "open report.pdf",
    "open file:///etc/passwd",
    "open 2,5",
    "open 1.1.1.1",
    "open the first link",
    "älä avaa chromea",
    "don't open chrome",
    "öppna inte chrome",
    "open chrome, actually wait",
    "open chrome and close safari",
    "avaa chrome ja sulje safari",
    "öppna chrome och stäng safari",
    "scroll down. open chrome.",
    "open chrome, eiku älä",
    "klikkaa tota kuvaa",
    'open "chrome"',
    "open next tab",
    "go to previous tab",
])
def test_addresses_files_negations_corrections_and_compounds_defer(request_text):
    obs = screen(app="Finder", app_id="com.apple.finder", window="Desktop")
    desktop = FakeDesktop(obs, apps=CATALOG)
    r = run(desktop, request=request_text)
    assert not r.outcome.instant and not r.sent
    assert len(r.model.prompts) == 1 and request_text in r.model.prompts[0]


def test_replaced_app_is_not_launched():
    desktop = FakeDesktop(screen())
    refs = iter([SLACK, AppRef("Slack", "other.bundle")])
    desktop.resolve_app = lambda name: next(refs)
    r = run(desktop, request="Open Slack.")
    assert not r.sent and not r.outcome.instant
    assert len(r.model.prompts) == 1 and "Open Slack." in r.model.prompts[0]


def test_mac_catalog_does_not_guess_between_apps_or_ignore_a_domain_dot():
    from jumpseat.desktop.macos_apps import NoMatch, match_app

    with pytest.raises(NoMatch):
        match_app("MyTool", {"My Tool": "one", "MyTool": "two"})
    assert match_app("MyTool", {"My Tool": "one", "MyTool": "one"}) in {"My Tool", "MyTool"}
    desktop = FakeDesktop(screen())
    desktop.resolve_app = lambda name: AppRef(match_app(name, ["ExampleCom"]), "some.bundle")
    r = run(desktop, request="Open example.com.")
    assert not r.sent and len(r.model.prompts) == 1


def test_mac_catalog_does_not_join_split_words():
    from jumpseat.desktop.macos_apps import match_app

    desktop = FakeDesktop(screen())
    desktop.resolve_app = lambda name: AppRef(match_app(name, ["Chrome"]), "chrome")
    r = run(desktop, request="Open Chro me.")
    assert not r.sent and len(r.model.prompts) == 1 and "Open Chro me." in r.model.prompts[0]

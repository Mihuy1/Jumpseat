"""Simulated whole-Request tests for multilingual browser navigation and tab Instant Actions."""
from __future__ import annotations

from dataclasses import replace

import pytest
from fake import FakeDesktop, el, run, screen

from jumpseat.agent.instant import navigation
from jumpseat.agent.tabs import hide
from jumpseat.never import Never
from jumpseat.types import Address, Area, Element, Observation, Rect

_UNSET = object()


def browser(
    *chrome: Element,
    page: tuple[Element, ...] = (),
    url: str = "https://example.com/article",
    window: str = "Article",
    address: Address = Address.WEBSITE,
    tabs: object = _UNSET,
    areas: tuple[Area, ...] | None = None,
    **more,
) -> Observation:
    elements = [*chrome, *page]
    if tabs is _UNSET:
        tabs = tuple((e.name, e.rect) for e in chrome if e.role == "tab")
    if areas is None:
        toolbar_ids = tuple(e.id for e in chrome if e.role != "tab")
        tab_ids = tuple(e.id for e in chrome if e.role == "tab")
        page_ids = tuple(e.id for e in page)
        built: list[Area] = []
        if toolbar_ids:
            built.append(Area("toolbar", toolbar_ids))
        if tab_ids:
            built.append(Area("tabs", tab_ids))
        if page_ids:
            built.append(Area("main content", page_ids))
        areas = tuple(built)
    return screen(
        *elements,
        app="Chrome",
        app_id="com.google.Chrome",
        window=window,
        url=url,
        address=address,
        tabs=tabs,
        areas=areas,
        **more,
    )


def toolbar_buttons(
    back_name: str = "Back",
    forward_name: str = "Forward",
    reload_name: str = "Reload",
    *,
    back_enabled: bool = True,
    forward_enabled: bool = True,
    reload_enabled: bool = True,
) -> tuple[Element, Element, Element]:
    return (
        Element(1, "button", back_name, Rect(10, 40, 28, 28), enabled=back_enabled),
        Element(2, "button", forward_name, Rect(42, 40, 28, 28), enabled=forward_enabled),
        Element(3, "button", reload_name, Rect(74, 40, 28, 28), enabled=reload_enabled),
    )


def tab_strip(
    *names: str,
    selected: int = 0,
    start_id: int = 10,
    vertical: bool = False,
) -> tuple[Element, ...]:
    out: list[Element] = []
    for idx, name in enumerate(names):
        rect = Rect(10, 50 + idx * 32, 160, 28) if vertical else Rect(100 + idx * 140, 10, 130, 28)
        out.append(Element(start_id + idx, "tab", name, rect, selected=idx == selected))
    return tuple(out)


@pytest.mark.parametrize("request_text", [
    "back",
    "go back",
    "could you go back, please?",
    "previous page",
    "takaisin",
    "mee takas",
    "voitko mennä takaisin",
    "edelliselle sivulle",
    "tillbaka",
    "gå tillbaka",
    "kan du gå tillbaka",
    "föregående sida",
    "mee back",
    "gå back",
    "go back kiitos",
])
def test_back_in_all_languages_clicks_toolbar_button_without_planner(request_text, tmp_path):
    before = browser(*toolbar_buttons())
    after = replace(before, url="https://example.com/home", window="Home")
    desktop = FakeDesktop(before, {("click", "Back"): after})

    r = run(desktop, request=request_text, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("click", "Back")]
    assert r.outcome.status == "done"
    assert r.model.prompts == [] and r.asked == []


@pytest.mark.parametrize("request_text", [
    "forward",
    "go forward",
    "next page",
    "eteenpäin",
    "mene eteenpäin",
    "seuraava sivu",
    "framåt",
    "gå framåt",
    "nästa sida",
    "mee forward",
    "gå forward",
])
def test_forward_in_all_languages_clicks_toolbar_button_without_planner(request_text, tmp_path):
    before = browser(*toolbar_buttons())
    after = replace(before, url="https://example.com/next", window="Next")
    desktop = FakeDesktop(before, {("click", "Forward"): after})

    r = run(desktop, request=request_text, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("click", "Forward")]
    assert r.outcome.status == "done"
    assert r.model.prompts == []


@pytest.mark.parametrize("request_text", [
    "refresh",
    "reload the page",
    "refresh this tab",
    "päivitä",
    "päivitä sivu",
    "voitko päivittää sivun",
    "lataa sivu uudelleen",
    "uppdatera",
    "uppdatera sidan",
    "ladda om sidan",
    "kan du ladda om fliken",
    "refreshaa sivu",
    "reloadaa",
    "refresha sidan",
    "päivitä tabi",
])
def test_refresh_in_all_languages_clicks_toolbar_button_without_planner(request_text, tmp_path):
    before = browser(*toolbar_buttons())
    after = browser(*toolbar_buttons(), page=(Element(50, "link", "New post", Rect(20, 200, 80, 20), page=True),))
    desktop = FakeDesktop(before, {("click", "Reload"): after})

    r = run(desktop, request=request_text, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("click", "Reload")]
    assert r.outcome.status == "done"
    assert r.model.prompts == []


@pytest.mark.parametrize(("labels", "request_text", "expected_click"), [
    (("Takaisin", "Eteenpäin", "Lataa uudelleen"), "go back", "Takaisin"),
    (("Takaisin", "Eteenpäin", "Päivitä"), "refresh", "Päivitä"),
    (("Tillbaka", "Framåt", "Ladda om"), "gå framåt", "Framåt"),
    (("Click to go back", "Click to go forward", "Reload this page"), "reload", "Reload this page"),
])
def test_localized_toolbar_button_labels_are_recognized(labels, request_text, expected_click, tmp_path):
    before = browser(*toolbar_buttons(*labels))
    after = replace(before, url="https://example.com/other", window="Other")
    desktop = FakeDesktop(before, {("click", expected_click): after})

    r = run(desktop, request=request_text, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("click", expected_click)]
    assert r.outcome.status == "done" and r.model.prompts == []


@pytest.mark.parametrize("request_text", [
    "next tab",
    "switch to the next tab",
    "seuraava välilehti",
    "vaihda seuraavaan välilehteen",
    "seuraava tabi",
    "nästa flik",
    "byt till nästa flik",
    "vaihda next tab",
    "byt till next tab",
])
def test_next_tab_switches_and_verifies_without_planner(request_text, tmp_path):
    tabs = tab_strip("Docs", "News", "Mail", selected=0)
    before = browser(*tabs)
    after = browser(*tab_strip("Docs", "News", "Mail", selected=1))
    desktop = FakeDesktop(before, {("click", "News"): after})

    r = run(desktop, request=request_text, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("click", "News")]
    assert r.outcome.status == "done" and r.model.prompts == []


@pytest.mark.parametrize("request_text", [
    "previous tab",
    "prev tab",
    "go to the previous tab",
    "edellinen välilehti",
    "vaihda edelliseen välilehteen",
    "edellinen tabi",
    "föregående flik",
    "byt till föregående flik",
    "vaihda previous tab",
    "byt till previous tab",
])
def test_previous_tab_wraps_and_supports_vertical_strips(request_text, tmp_path):
    tabs = tab_strip("Docs", "News", "Mail", selected=0, vertical=True)
    before = browser(*tabs)
    after = browser(*tab_strip("Docs", "News", "Mail", selected=2, vertical=True))
    desktop = FakeDesktop(before, {("click", "Mail"): after})

    r = run(desktop, request=request_text, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("click", "Mail")]
    assert r.outcome.status == "done" and r.model.prompts == []


def test_next_tab_wraps_from_last_to_first_tab(tmp_path):
    tabs = tab_strip("Docs", "News", selected=1)
    before = browser(*tabs)
    after = browser(*tab_strip("Docs", "News", selected=0))
    desktop = FakeDesktop(before, {("click", "Docs"): after})

    r = run(desktop, request="next tab", tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.sent == [("click", "Docs")]
    assert r.outcome.status == "done" and r.model.prompts == []


def test_page_back_button_alone_is_never_browser_navigation():
    page_back = Element(50, "button", "Back", Rect(20, 200, 80, 24), page=True)
    obs = browser(page=(page_back,))
    for seen in [obs, browser(*toolbar_buttons(), areas=()), browser(*toolbar_buttons(back_enabled=False))]:
        r = run(FakeDesktop(seen), request="Go back.")
        assert not r.sent and not r.outcome.instant
        assert len(r.model.prompts) == 1 and "Go back." in r.model.prompts[0]


def test_page_back_button_ignored_in_favor_of_toolbar_back():
    page_back = Element(50, "button", "Back", Rect(20, 200, 80, 24), page=True)
    obs = browser(*toolbar_buttons(), page=(page_back,))
    action = navigation.recognize("go back", obs)
    assert action is not None and action.id == 1


def test_page_back_button_does_not_bypass_disabled_toolbar_back():
    page_back = Element(50, "button", "Back", Rect(20, 200, 80, 24), page=True)
    obs = browser(*toolbar_buttons(back_enabled=False), page=(page_back,))
    assert navigation.recognize("go back", obs) is None


def test_non_browser_window_defers_navigation():
    obs = screen(el(1, "button", "Back"), address=Address.NONE, areas=(Area("toolbar", (1,)),))
    assert navigation.recognize("go back", obs) is None
    assert navigation.recognize("refresh", obs) is None


def test_disabled_ambiguous_stop_loading_and_unsafe_states_defer():
    # Disabled toolbar controls
    assert navigation.recognize("go back", browser(*toolbar_buttons(back_enabled=False))) is None
    assert navigation.recognize("go forward", browser(*toolbar_buttons(forward_enabled=False))) is None
    assert navigation.recognize("refresh", browser(*toolbar_buttons(reload_enabled=False))) is None

    # Stop loading is not Reload
    assert navigation.recognize("refresh", browser(*toolbar_buttons(reload_name="Stop loading"))) is None

    # Ambiguous duplicate toolbar buttons
    dup = (
        Element(1, "button", "Back", Rect(10, 40, 28, 28)),
        Element(2, "button", "Back", Rect(42, 40, 28, 28)),
    )
    assert navigation.recognize("go back", browser(*dup)) is None

    # Dialog, secure input, password focus
    assert navigation.recognize("go back", browser(*toolbar_buttons(), dialog="Leave page?")) is None
    assert navigation.recognize("go back", browser(*toolbar_buttons(), truncated=True))  # only a long page
    assert navigation.recognize("go back", browser(*toolbar_buttons(), truncated=True, tabs=None)) is None
    assert navigation.recognize("go back", browser(*toolbar_buttons(), secure_input=True)) is None
    pw = Element(99, "textfield", "Password", Rect(20, 200, 100, 20), secure=True, focused=True, page=True)
    assert navigation.recognize("go back", browser(*toolbar_buttons(), page=(pw,))) is None


def test_in_page_dialog_allows_tab_switching_but_defers_page_navigation(tmp_path):
    controls = (*toolbar_buttons(), *tab_strip("Docs", "News", selected=0))
    in_page = browser(*controls, dialog="Media Viewer", dialog_in_page=True)
    native = browser(*controls, dialog="Save?", dialog_in_page=False)

    assert navigation.recognize("next tab", in_page) is not None
    assert navigation.recognize("previous tab", in_page) is not None
    for page_req in ("go back", "go forward", "refresh"):
        assert navigation.recognize(page_req, in_page) is None
    for req in ("next tab", "previous tab", "go back", "go forward", "refresh"):
        assert navigation.recognize(req, native) is None

    after_in_page = browser(*toolbar_buttons(), *tab_strip("Docs", "News", selected=1),
                            dialog="Media Viewer", dialog_in_page=True)
    r_ok = run(FakeDesktop(in_page, {("click", "News"): after_in_page}), request="next tab", tmp=tmp_path)
    assert r_ok.sent == [("click", "News")]
    assert r_ok.outcome.status == "done" and r_ok.outcome.instant and r_ok.model.prompts == []

    after_native = browser(*toolbar_buttons(), *tab_strip("Docs", "News", selected=1),
                           dialog="Save?", dialog_in_page=False)
    r_native = run(FakeDesktop(in_page, {("click", "News"): after_native}), request="next tab", tmp=tmp_path)
    assert r_native.sent == [("click", "News")]
    assert r_native.outcome.status == "unverified" and r_native.outcome.instant and r_native.model.prompts == []


def test_tab_context_safety_checks_and_blocked_tabs():
    # Single tab
    assert navigation.recognize("next tab", browser(*tab_strip("Only", selected=0))) is None
    # Ambiguous selection
    two_sel = (
        Element(10, "tab", "A", Rect(100, 10, 100, 28), selected=True),
        Element(11, "tab", "B", Rect(210, 10, 100, 28), selected=True),
    )
    assert navigation.recognize("next tab", browser(*two_sel)) is None
    none_sel = (
        Element(10, "tab", "A", Rect(100, 10, 100, 28)),
        Element(11, "tab", "B", Rect(210, 10, 100, 28)),
    )
    assert navigation.recognize("next tab", browser(*none_sel)) is None
    # Incomplete / shortened / unknown hidden tabs
    tabs = tab_strip("Docs", "News", selected=0)
    assert navigation.recognize("next tab", browser(*tabs, tabs=None)) is None
    assert navigation.recognize("next tab", browser(*tabs, shortened=True)) is None
    assert navigation.recognize("next tab", browser(*tabs, hidden=None)) is None
    # Disabled target tab
    dis = (
        Element(10, "tab", "Docs", Rect(100, 10, 100, 28), selected=True),
        Element(11, "tab", "News", Rect(210, 10, 100, 28), enabled=False),
    )
    assert navigation.recognize("next tab", browser(*dis)) is None
    # In-page tabs alone are not window tabs
    in_page = (
        Element(20, "tab", "Overview", Rect(20, 200, 80, 24), selected=True, page=True),
        Element(21, "tab", "Details", Rect(110, 200, 80, 24), page=True),
    )
    assert navigation.recognize("next tab", browser(page=in_page)) is None

    # tabs.hide with no matching blocked tab still works (tabs=(), hidden=())
    never = Never(sites=("mybank.example",))
    obs_clean = hide(browser(*tab_strip("Docs", "News", selected=0)), never)
    assert obs_clean.tabs == () and obs_clean.hidden == ()
    assert navigation.recognize("next tab", obs_clean) is not None

    # tabs.hide with a hidden blocked tab defers safely (hidden non-empty)
    obs_hidden = hide(browser(*tab_strip("Docs", "MyBank", "News", selected=0)), never)
    assert obs_hidden.hidden
    assert navigation.recognize("next tab", obs_hidden) is None


@pytest.mark.parametrize("changed", [
    browser(*toolbar_buttons()[1:]),
    browser(*toolbar_buttons(back_enabled=False)),
    browser(*toolbar_buttons(), Element(4, "button", "Back", Rect(120, 40, 28, 28))),
    browser(*tab_strip("One", "Two", "Three", selected=2)),
])
def test_stale_navigation_defers_before_input(changed):
    tabs = bool(changed.tabs)
    desktop = FakeDesktop(browser(*tab_strip("One", "Two", "Three")) if tabs else browser(*toolbar_buttons()))
    goal = "Next tab." if tabs else "Öh, go back."

    first = desktop.now

    def observe():
        current, desktop.now = desktop.now, changed
        return current

    desktop.observe = observe
    r = run(desktop, request=goal)
    assert desktop.now != first and not r.sent and not r.outcome.instant
    assert len(r.model.prompts) == 1 and goal in r.model.prompts[0]


@pytest.mark.parametrize("goal, label", [("Back", "Back"), ("Refresh", "Reload")])
def test_no_retry_after_uncertain_navigation(goal, label):
    desktop = FakeDesktop(browser(*toolbar_buttons()))
    r = run(desktop, request=goal)
    assert r.outcome.instant and r.outcome.status == "unverified"
    assert not r.model.prompts and r.sent == [("click", label)]


def test_blocked_site_refuses_navigation_without_planner(tmp_path):
    never = Never(sites=("mybank.example",))
    before = browser(*toolbar_buttons(), url="https://mybank.example/account")
    desktop = FakeDesktop(before)

    r = run(desktop, request="refresh", never=never, tmp=tmp_path)
    assert r.outcome.instant and not desktop.captures

    assert r.outcome.status == "refused"
    assert r.sent == [] and r.model.prompts == []


@pytest.mark.parametrize("request_text", [
    "don't go back",
    "älä mene takaisin",
    "gå inte tillbaka",
    "how do I go back?",
    "miten päivitän sivun?",
    "hur byter jag flik?",
    "go back, actually wait",
    "refresh, no wait",
    "seuraava välilehti, eiku edellinen",
    "go back and refresh",
    "next tab and close it",
    "go back. open chrome.",
    "back to top",
    "back to comments",
    "forward this email",
    "refresh my memory",
    "last tab",
    "close previous tab",
])
def test_negations_questions_corrections_and_compounds_defer(request_text):
    obs = browser(*toolbar_buttons(), *tab_strip("Docs", "News", selected=0))
    desktop = FakeDesktop(obs)
    r = run(desktop, request=request_text)
    assert not r.outcome.instant and not r.sent
    assert len(r.model.prompts) == 1 and request_text in r.model.prompts[0]


def test_approval_is_checked_before_instant_input(monkeypatch):
    from jumpseat.agent import approval

    monkeypatch.setattr(approval, "question", lambda *args: "Allow going back?")
    desktop = FakeDesktop(browser(*toolbar_buttons()))
    r = run(desktop, request="Back", allow=False)
    assert r.asked == ["Allow going back?"] and r.outcome.status == "stopped"
    assert not r.sent and not r.model.prompts
    r = run(desktop, request="Back", mode=approval.NOTHING)
    assert not r.asked and r.sent == [("click", "Back")] and not r.model.prompts


def test_a_toolbar_change_alone_does_not_verify_refresh_or_back():
    before = browser(*toolbar_buttons())
    for goal, label in [("Refresh", "Reload"), ("Back", "Back")]:
        after = browser(*toolbar_buttons(), el(4, "button", "New notification"))
        desktop = FakeDesktop(before, {("click", label): after})
        r = run(desktop, request=goal)
        assert r.outcome.status == "unverified" and not r.model.prompts
        assert r.sent == [("click", label)]


def test_a_tab_listed_without_a_control_is_not_skipped():
    one, two, three = tab_strip("One", "Two", "Three")
    obs = browser(one, three, tabs=tuple((t.name, t.rect) for t in (one, two, three)))
    r = run(FakeDesktop(obs), request="Next tab.")
    assert not r.sent and len(r.model.prompts) == 1 and "Next tab." in r.model.prompts[0]

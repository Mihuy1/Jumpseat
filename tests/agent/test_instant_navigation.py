"""Simulated whole-Request tests for multilingual browser navigation and tab Instant Actions."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace

import pytest
from fake import FakeDesktop, FakeModel, el, screen

from jumpseat.agent import approval
from jumpseat.agent.instant import navigation
from jumpseat.agent.loop import Agent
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


def execute_instant(desktop: FakeDesktop, request: str, *, never: Never = approval.NO_LIST, tmp_path=None):
    """Run recognized navigation Action through the real Agent._perform path."""
    obs = hide(desktop.observe(), never)
    action = navigation.recognize(request, obs)
    model = FakeModel()
    asked: list[str] = []
    events = []
    agent = Agent(
        desktop,
        model,
        on_event=events.append,
        confirm=lambda q: (asked.append(q), True)[1],
        runs=tmp_path,
        never=never,
    )
    agent._request = request
    agent._turns = []
    agent._did = []
    agent._idle = 0
    agent._tried = []
    agent._revealed = set()
    agent._restless = Counter()
    agent._answer = ""
    agent._letters = set()
    agent._hint = ""
    agent._sure = True
    agent._doubt = ""
    agent._last = None
    agent._refused = None
    agent._screen = None
    agent._closing = None
    agent._silent = ""
    agent._asked = ""
    agent._denied = ""
    agent._marked = ""
    agent._unfold = False
    agent._pending_image = ""
    agent._pending_place = None
    agent._pictured = False
    agent._before = None
    agent._start = 0.0
    agent._deadline = float("inf")
    agent._shown = frozenset(e.id for e in obs.elements)
    agent._special_ids = {}
    outcome = agent._perform(action, obs) if action is not None else None
    return action, outcome, desktop.sent, model.prompts, asked, events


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

    action, outcome, sent, prompts, asked, _ = execute_instant(desktop, request_text, tmp_path=tmp_path)

    assert action is not None and action.last is True
    assert sent == [("click", "Back")]
    assert outcome is not None and outcome.status == "done"
    assert prompts == [] and asked == []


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

    action, outcome, sent, prompts, _, _ = execute_instant(desktop, request_text, tmp_path=tmp_path)

    assert action is not None and action.last is True
    assert sent == [("click", "Forward")]
    assert outcome is not None and outcome.status == "done"
    assert prompts == []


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

    action, outcome, sent, prompts, _, _ = execute_instant(desktop, request_text, tmp_path=tmp_path)

    assert action is not None and action.last is True
    assert sent == [("click", "Reload")]
    assert outcome is not None and outcome.status == "done"
    assert prompts == []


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

    action, outcome, sent, prompts, _, _ = execute_instant(desktop, request_text, tmp_path=tmp_path)

    assert action is not None and sent == [("click", expected_click)]
    assert outcome is not None and outcome.status == "done" and prompts == []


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

    action, outcome, sent, prompts, _, _ = execute_instant(desktop, request_text, tmp_path=tmp_path)

    assert action is not None and action.last is True
    assert sent == [("click", "News")]
    assert outcome is not None and outcome.status == "done" and prompts == []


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

    action, outcome, sent, prompts, _, _ = execute_instant(desktop, request_text, tmp_path=tmp_path)

    assert action is not None and action.last is True
    assert sent == [("click", "Mail")]
    assert outcome is not None and outcome.status == "done" and prompts == []


def test_next_tab_wraps_from_last_to_first_tab(tmp_path):
    tabs = tab_strip("Docs", "News", selected=1)
    before = browser(*tabs)
    after = browser(*tab_strip("Docs", "News", selected=0))
    desktop = FakeDesktop(before, {("click", "Docs"): after})

    action, outcome, sent, prompts, _, _ = execute_instant(desktop, "next tab", tmp_path=tmp_path)

    assert action is not None and sent == [("click", "Docs")]
    assert outcome is not None and outcome.status == "done" and prompts == []


def test_page_back_button_alone_is_never_browser_navigation():
    page_back = Element(50, "button", "Back", Rect(20, 200, 80, 24), page=True)
    obs = browser(page=(page_back,))
    assert navigation.recognize("go back", obs) is None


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

    # Dialog, truncated tree, secure input, password focus
    assert navigation.recognize("go back", browser(*toolbar_buttons(), dialog="Leave page?")) is None
    assert navigation.recognize("go back", browser(*toolbar_buttons(), truncated=True)) is None
    assert navigation.recognize("go back", browser(*toolbar_buttons(), secure_input=True)) is None
    pw = Element(99, "textfield", "Password", Rect(20, 200, 100, 20), secure=True, focused=True, page=True)
    assert navigation.recognize("go back", browser(*toolbar_buttons(), page=(pw,))) is None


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


def test_stale_toolbar_button_blocks_click_on_revalidation(tmp_path):
    before = browser(*toolbar_buttons())
    # Button disappeared before input (Agent._still revalidates presence and position).
    after_changed = browser(*toolbar_buttons()[1:])
    desktop = FakeDesktop(before)

    obs = desktop.observe()
    action = navigation.recognize("go back", obs)
    assert action is not None

    desktop.now = after_changed
    model = FakeModel()
    agent = Agent(
        desktop,
        model,
        on_event=lambda _: None,
        confirm=lambda _: True,
        runs=tmp_path,
    )
    agent._request = "go back"
    agent._turns = []
    agent._did = []
    agent._tried = []
    agent._restless = Counter()
    agent._answer = ""
    agent._letters = set()
    agent._hint = ""
    agent._sure = True
    agent._doubt = ""
    agent._last = None
    agent._refused = None
    agent._screen = None
    agent._closing = None
    agent._silent = ""
    agent._before = None
    agent._deadline = float("inf")
    agent._shown = frozenset(e.id for e in obs.elements)
    agent._special_ids = {}
    outcome = agent._perform(action, obs)

    assert outcome is None
    assert desktop.sent == []
    assert model.prompts == []


def test_blocked_site_refuses_navigation_without_planner(tmp_path):
    never = Never(sites=("mybank.example",))
    before = browser(*toolbar_buttons(), url="https://mybank.example/account")
    desktop = FakeDesktop(before)

    action, outcome, sent, prompts, _, _ = execute_instant(desktop, "refresh", never=never, tmp_path=tmp_path)

    assert action is not None
    assert outcome is not None and outcome.status == "refused"
    assert sent == [] and prompts == []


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
    assert navigation.recognize(request_text, obs) is None

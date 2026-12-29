"""Specialized actions with scripted observations and a virtual clock."""
import json
from dataclasses import replace

import pytest
from fake import FakeDesktop, call, changed_screen, click, el, finish, last, run, screen

from jumpseat.agent import loop, prompt
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Area, Item, Uncertain

pytestmark = pytest.mark.real_wait
HOST = "model.test"
GITHUB = "https://github.com/jumpseat/project/issues/42"
LINK = el(1, "link", "Delayed issues", href=GITHUB, page=True)
BOX = el(1, "checkbox", "Start at login", checked=False)
DROPDOWN = el(1, "combobox", "Language", value="English")


@pytest.fixture(autouse=True)
def timing(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)


def web(*elements, url="https://github.com/jumpseat/project", **more):
    return screen(*elements, url=url, address=Address.WEBSITE, **more)


def action(tool, value=None, *, id=1):
    args = {"open_link": {"element": value or LINK.name}, "set_checked": {"checked": value}, "select_option": {"value": value}}
    return last(call(tool, id=id, **args.get(tool, {})))


def tools(r):
    return {entry["properties"]["tool_name"]["const"]: entry["properties"]
            for entry in r.model.schemas[0]["properties"]["tool_call"]["anyOf"]}


def test_only_cloud_sees_tools_for_eligible_listed_controls():
    before = screen(DROPDOWN, replace(BOX, id=2), replace(LINK, id=3), el(4, "checkbox", "Mixed"),
                    el(5, "combobox", "Search", editable=True), el(6, "button", "Other"),
                    el(7, "link", "Disabled", enabled=False))
    cloud = run(FakeDesktop(before), finish(), host=HOST)
    assert tools(cloud)["open_link"]["id"] == {"enum": [3]}
    assert tools(cloud)["set_checked"]["id"] == {"enum": [2]}
    assert tools(cloud)["select_option"]["id"] == {"enum": [1]}
    assert {"click", "click_all", "open", "click_by_sight", "type_in_field"} <= tools(cloud).keys()
    for where, host in [(before, ""), (screen(el(1, "button", "Ok")), HOST),
                        (replace(before, app="Terminal"), HOST)]:
        other = run(FakeDesktop(where), finish(), host=host)
        assert not {"open_link", "set_checked", "select_option"} & tools(other).keys()


@pytest.mark.parametrize(("tool", "fields"), [
    ("open_link", {"id": True, "element": "A"}), ("open_link", {"id": "1", "element": "A"}), ("open_link", {"id": 1}),
    ("set_checked", {"id": 1, "checked": "false"}), ("set_checked", {"id": 1, "checked": 0}),
    ("select_option", {"id": 1, "value": ""}), ("select_option", {"id": 1, "value": 2}),
])
def test_specialized_argument_types_are_checked(tool, fields):
    with pytest.raises(ValueError):
        prompt.parse(json.dumps({"tool_call": call(tool, **fields)}))


@pytest.mark.parametrize("route", ["same page", "new tab", "app switch"])
def test_open_link_waits_for_the_destination_and_clicks_only_once(route, clock, runs):
    before = web(LINK)
    arrived = web(url=GITHUB, window="Delayed issues · GitHub", loading=False)
    if route == "new tab":
        arrived = changed_screen(arrived, elements=[el(2, "tab", "Project"), el(3, "tab", "Delayed issues", selected=True)])
    elif route == "app switch":
        before = screen(LINK, app="Discord", app_id="discord", window="Channel")
    early = changed_screen(before, elements=[LINK, el(4, "button", "Early change")])
    blank = changed_screen(arrived, url="", address=Address.UNREADABLE, loading=True, elements=[])

    class Delayed(FakeDesktop):
        def observe(self):
            if self.sent:
                return early if clock.now < 0.7 else blank if clock.now < 1.4 else arrived
            return super().observe()

    result = run(Delayed(before), action("open_link"), click(1), host=HOST, never=Never(sites=("bank.test",)))
    assert result.outcome.status == "done" and result.sent == [("click", LINK.name)]
    assert len(result.model.prompts) == 1 and 1.4 <= clock.now < 2
    trace = [json.loads(line) for line in next(runs.glob("*.jsonl")).read_text().splitlines()]
    assert [entry["tool"] for entry in trace if entry["kind"] == "action"] == ["open_link"]
    assert next(entry for entry in trace if entry["kind"] == "wait")["verdict"] == "evidence"


@pytest.mark.parametrize("destination", [
    web(LINK, el(3, "button", "Unrelated change")),
    web(url="https://github.com/jumpseat/project/issues/43", window="Delayed issues · GitHub"),
    web(url="https://github.com/jumpseat/project/issues/42?different"),
    web(url=GITHUB, loading=True),
])
def test_open_link_rejects_unrelated_or_unready_changes(destination, clock):
    desktop = FakeDesktop(web(LINK), {("click", LINK.name): destination})
    result = run(desktop, action("open_link"), click(1), host=HOST)
    assert result.outcome.status == "unverified" and result.sent == [("click", LINK.name)]
    assert len(result.model.prompts) == 1 and 5 <= clock.now < 5.2


def test_open_link_accepts_a_fragment_change_and_uncertain_press():
    link = replace(LINK, href=GITHUB + "#discussion")

    def navigate():
        desktop.now = web(url=link.href)
        raise Uncertain("press did not answer")

    desktop = FakeDesktop(web(link, url=GITHUB), {("click", LINK.name): navigate})
    result = run(desktop, action("open_link"), host=HOST)
    assert result.outcome.status == "done" and result.sent == [("click", LINK.name)]


def test_open_link_verifies_a_new_background_tab_only_with_its_own_address():
    tab = el(2, "tab", "Project", selected=True, handle="old-tab")
    before = web(LINK, tab)
    new = el(3, "tab", "Delayed issues", href=GITHUB, handle="new-tab")
    for candidate, status in [(new, "done"), (replace(new, href=""), "unverified")]:
        after = web(LINK, tab, candidate)
        r = run(FakeDesktop(before, {("click", LINK.name): after}), action("open_link"), host=HOST)
        assert r.outcome.status == status and r.sent == [("click", LINK.name)]


def test_open_link_preserves_follow_up_actions_on_the_verified_screen():
    after = web(el(1, "button", "Issues sorting"), url=GITHUB)
    d = FakeDesktop(web(LINK), {("click", LINK.name): after,
                               ("click", "Issues sorting"): web(url=GITHUB, window="Sort options")})
    r = run(d, call("open_link", element=LINK.name, id=1), last(click(1)), host=HOST)
    assert r.outcome.status == "done" and r.sent == [("click", LINK.name), ("click", "Issues sorting")]
    assert "Issues sorting" in r.model.prompts[1]


def test_open_link_without_href_uses_new_matching_title():
    link = replace(LINK, href="", name="Announcements")
    before = screen(link, app="Discord", app_id="discord", window="Channel")
    matching = screen(window="Announcements — Browser", url="https://news.test", address=Address.WEBSITE)
    for after, expected in [(matching, "done"), (replace(matching, window="Home"), "unverified"),
                            (replace(before, window=link.name), "done")]:
        result = run(FakeDesktop(before, {("click", link.name): after}), action("open_link"), host=HOST)
        assert result.outcome.status == expected and result.sent == [("click", link.name)]


def test_open_link_cannot_use_an_old_matching_title_as_evidence():
    link = replace(LINK, href="")
    before = web(link, window=LINK.name)
    after = web(url="https://different.test/", window=before.window)
    result = run(FakeDesktop(before, {("click", link.name): after}), action("open_link"), host=HOST)
    assert result.outcome.status == "unverified"


def test_open_link_refuses_a_known_blocked_destination_and_leaves_a_blocked_redirect_alone():
    never = Never(sites=("blocked.test",))
    blocked = replace(LINK, href="https://blocked.test/")
    known = run(FakeDesktop(web(blocked)), action("open_link"), host=HOST, never=never)
    assert known.outcome.status == "refused" and known.sent == []
    after = web(el(2, "text", "Private content"), url=blocked.href)
    redirect = run(FakeDesktop(web(LINK), {("click", LINK.name): after}), action("open_link"), host=HOST, never=never)
    assert redirect.outcome.status == "unverified" and redirect.sent == [("click", LINK.name)]
    assert len(redirect.model.prompts) == 1 and "Private content" not in redirect.outcome.message


def test_open_link_can_verify_a_literal_url_label_and_respects_the_blocked_default_browser():
    link = replace(LINK, name=GITHUB, href="")
    before = screen(link, app="Discord", app_id="discord")
    follow = {("click", GITHUB): web(url=GITHUB)}
    opened = run(FakeDesktop(before, follow), action("open_link"), host=HOST)
    assert opened.outcome.status == "done" and opened.sent == [("click", GITHUB)]

    safari = AppRef("Safari", "com.apple.Safari", browser=True)
    d = FakeDesktop(before, follow, apps=[("default browser", safari)])
    blocked = run(d, action("open_link"), host=HOST, never=Never(apps=("Safari",)))
    assert blocked.outcome.status == "refused" and not blocked.sent


def test_open_link_checks_the_link_meant_by_the_title():
    # Grouped list: tests means_item redirecting a part id to the Item opener.
    photo = el(2, "link", "Photo - Delayed issues", href="https://images.test/a")
    before = web(LINK, photo, url="https://feed.test", areas=(Area("main content", (Item(LINK.name, (), 1, (2,)),)),),
                 grouped=True)
    for target in (LINK, photo):
        d = FakeDesktop(before, {("click", target.name): web(url=target.href)})
        r = run(d, action("open_link", target.name, id=2), host=HOST)
        assert r.outcome.status == "done" and r.sent == [("click", target.name)]
    blocked = run(FakeDesktop(before), action("open_link", id=2), host=HOST, never=Never(sites=("github.com",)))
    assert not blocked.sent and blocked.outcome.status == "refused"


def test_the_title_with_the_number_of_an_unnamed_arrow_means_the_title():
    # Grouped list: tests means_item.
    arrow = el(2, "link", "", href="https://feed.test/vote")
    obs = web(LINK, arrow, areas=(Area("main content", (Item(LINK.name, (), 1, (2,)),)),), grouped=True)
    ids = frozenset({1, 2})
    assert loop.means_item(LINK.name, arrow, obs, ids) is LINK
    assert loop.means_item(f"upvote {LINK.name}", arrow, obs, ids) is None


def test_unnamed_link_follows_the_ordinary_questions_and_must_be_the_same_control():
    link = replace(LINK, name="", handle=1)
    r = run(FakeDesktop(web(link)), last(call("click", id=1, element="Vote")), host=HOST, allow=False)
    assert not r.asked and r.sent == [("click", "")]
    r = run(FakeDesktop(web(link)), last(call("click", id=1, element="Delete")), host=HOST, allow=False)
    assert "This may delete something" in r.asked[0] and not r.sent
    d = FakeDesktop(web(link))

    def stale():
        d.now = web(replace(link, handle=2))
        return last(click(1))

    r = run(d, stale, finish(), host=HOST)
    assert not r.sent and "screen changed" in r.model.prompts[-1]


def test_open_link_revalidates_the_href_before_sending_input():
    d = FakeDesktop(web(LINK))

    def stale():
        d.now = web(replace(LINK, href=GITHUB + "0"))
        return action("open_link")

    r = run(d, stale, finish(), host=HOST)
    assert not r.sent and r.outcome.status == "unverified"
    assert "screen changed" in r.model.prompts[-1]


def test_set_checked_skips_a_correct_state_with_no_input():
    already = replace(BOX, checked=True)
    r = run(FakeDesktop(screen(already)), action("set_checked", True), host=HOST)
    assert r.outcome.status == "done" and not r.sent and not r.asked
    assert "already on" in r.outcome.message


def test_set_checked_revalidates_before_the_click_and_skips_a_racing_change():
    class Racing(FakeDesktop):
        reads = 0

        def observe(self):
            self.reads += 1
            return screen(replace(BOX, checked=True)) if self.reads >= 2 else super().observe()

    r = run(Racing(screen(BOX)), action("set_checked", True), host=HOST)
    assert r.outcome.status == "done" and not r.sent


@pytest.mark.parametrize("desired", [True, False])
def test_set_checked_verifies_the_same_control_after_renumbering(desired, clock):
    original = replace(BOX, checked=not desired)
    after = screen(replace(original, id=4, checked=desired))

    class Delayed(FakeDesktop):
        def observe(self):
            return after if self.sent and clock.now > 0.45 else super().observe()

    r = run(Delayed(screen(original)), action("set_checked", desired), host=HOST)
    assert r.outcome.status == "done" and r.sent == [("click", BOX.name)] and len(r.model.prompts) == 1
    assert clock.now >= 0.45


def test_set_checked_does_not_infer_success_from_another_checkbox():
    after = screen(BOX, el(2, "checkbox", "Always send reports", checked=True))
    r = run(FakeDesktop(screen(BOX), {("click", BOX.name): after}), action("set_checked", True), click(1), host=HOST)
    assert r.outcome.status == "unverified" and r.sent == [("click", BOX.name)]
    assert len(r.model.prompts) == 1


def test_dry_run_and_stop_never_send_follow_up_input():
    dry = run(FakeDesktop(web(LINK)), action("open_link"), host=HOST, dry_run=True)
    assert dry.outcome.status == "unverified" and not dry.sent

    d = FakeDesktop(web(LINK), {("click", LINK.name): lambda: d.stop.stop("User stopped")})
    stopped = run(d, action("open_link"), click(1), host=HOST)
    assert stopped.outcome.status == "stopped" and stopped.sent == [("click", LINK.name)]


def dropdown(*options, count=None):
    rows = [el(i, "menuitem", option) for i, option in enumerate(options, 2)]
    return screen(*rows, menu_items=len(rows) if count is None else count)


def test_select_option_opens_selects_and_verifies_in_one_decision(clock):
    before, menu = screen(DROPDOWN), dropdown("English", "Svenska", "Deutsch")
    after = screen(replace(DROPDOWN, id=4, value="Svenska"))

    class Delayed(FakeDesktop):
        def observe(self):
            if len(self.sent) == 1:
                return menu if clock.now > 0.4 else before
            if len(self.sent) == 2:
                return after if clock.now > 0.8 else before
            return before

    r = run(Delayed(before), action("select_option", " svenska  "), host=HOST)
    assert r.outcome.status == "done"
    assert r.sent == [("click", "Language"), ("click", "Svenska")]
    assert len(r.model.prompts) == 1 and r.outcome.steps == 1 and clock.now >= 0.8


@pytest.mark.parametrize("menu", [dropdown("German"), dropdown("Deutsch", "deutsch"),
                                  dropdown("Deutsch", count=2),
                                  screen(el(2, "menuitem", "Deutsch")),
                                  replace(dropdown("Deutsch"), truncated=True),
                                  replace(dropdown("Deutsch"), dialog="Are you sure?")])
def test_select_option_stops_when_the_option_cannot_be_chosen_safely(menu):
    r = run(FakeDesktop(screen(DROPDOWN), {("click", "Language"): menu}),
            action("select_option", "Deutsch"), click(2), host=HOST)
    assert r.outcome.status == "unverified" and r.sent == [("click", "Language")]
    assert len(r.model.prompts) == 1


def test_select_option_revalidates_the_complete_list_before_selection():
    class ReplacedMenu(FakeDesktop):
        reads = 0

        def observe(self):
            if not self.sent:
                return self.now
            self.reads += 1
            return dropdown("Deutsch") if self.reads < 2 else dropdown("Deutsch", "deutsch")

    r = run(ReplacedMenu(screen(DROPDOWN)), action("select_option", "Deutsch"), host=HOST)
    assert r.outcome.status == "unverified" and r.sent == [("click", "Language")]


def test_select_option_checks_approval_of_the_option_it_will_click():
    d = FakeDesktop(screen(DROPDOWN), {("click", "Language"): dropdown("Delete")})
    r = run(d, action("select_option", "Delete"), host=HOST, allow=False)
    assert r.outcome.status == "stopped" and r.sent == [("click", "Language")]
    assert len(r.asked) == 1 and "Delete" in r.asked[0]


def test_select_option_does_not_repeat_input_after_a_pause(monkeypatch):
    d = FakeDesktop(screen(DROPDOWN), {("click", "Language"): lambda: d.stop.pause() and dropdown("Deutsch")})
    monkeypatch.setattr(d.stop, "wait_for_quiet", d.stop.cut_pause_short)
    r = run(d, action("select_option", "Deutsch"), action("select_option", "Deutsch"), host=HOST)
    assert r.outcome.status == "unverified" and r.sent == [("click", "Language")]
    assert len(r.model.prompts) == 1 and "interrupted" in r.outcome.message


def test_select_option_already_selected_and_wrong_value_after_click():
    same = run(FakeDesktop(screen(DROPDOWN)), action("select_option", "English"), host=HOST)
    assert same.outcome.status == "done" and not same.sent
    d = FakeDesktop(screen(DROPDOWN), {("click", "Language"): dropdown("Deutsch"),
                                     ("click", "Deutsch"): screen(replace(DROPDOWN, value="Svenska"))})
    wrong = run(d, action("select_option", "Deutsch"), host=HOST)
    assert wrong.outcome.status == "unverified" and wrong.sent == [("click", "Language"), ("click", "Deutsch")]


def test_select_option_checks_that_the_popup_belongs_to_the_dropdown():
    d = replace(DROPDOWN, popup="language-options", expanded=False)
    menu = screen(replace(d, expanded=True, option_count=1), el(2, "row", "Deutsch", popup=d.popup),
                  el(3, "row", "Deutsch", popup="unrelated"))
    after = screen(replace(d, value="Deutsch"))
    r = run(FakeDesktop(screen(d), {("click", "Language"): menu, ("click", "Deutsch"): after}),
            action("select_option", "Deutsch"), host=HOST)
    assert r.outcome.status == "done" and r.sent == [("click", "Language"), ("click", "Deutsch")]


@pytest.mark.parametrize("href", ["javascript:void(0)", "mailto:a@b.test", "https://github.com/jumpseat/project#"])
def test_open_link_is_not_offered_when_no_address_could_prove_it(href):
    r = run(FakeDesktop(web(replace(LINK, href=href))), finish(), host=HOST)
    assert "open_link" not in tools(r) and "click" in tools(r)


@pytest.mark.parametrize("after", [web(url="https://www.github.com/jumpseat/project/issues/42/"),
                                   web(url=GITHUB, dialog="We use cookies")])
def test_open_link_accepts_a_canonical_address_and_a_dialog_of_the_opened_page(after):
    r = run(FakeDesktop(web(LINK), {("click", LINK.name): after}), action("open_link"), host=HOST)
    assert r.outcome.status == "done" and r.sent == [("click", LINK.name)]


def test_open_link_leaves_a_dialog_of_the_old_page_to_the_user():
    after = web(LINK, dialog="Leave this page?")
    r = run(FakeDesktop(web(LINK), {("click", LINK.name): after}), action("open_link"), host=HOST)
    assert r.outcome.status == "unverified" and "Leave this page?" in r.outcome.message


def test_an_unconfirmed_step_does_not_end_a_longer_request():
    after = web(el(1, "button", "Continue"), url="https://redirected.test/")
    d = FakeDesktop(web(LINK), {("click", LINK.name): after, ("click", "Continue"): web(url="https://redirected.test/b")})
    r = run(d, call("open_link", element=LINK.name, id=1), last(click(1)), host=HOST)
    assert r.sent == [("click", LINK.name), ("click", "Continue")]
    assert "could not verify where the link opened" in r.model.prompts[1]


def test_open_link_waits_for_the_content_before_the_next_decision(clock):
    empty = web(url=GITHUB, loading=False, texts=0)
    full = web(*(el(i, "button", f"Issue {i}", page=True) for i in range(1, 40)), url=GITHUB, loading=False, texts=99)

    class Late(FakeDesktop):
        def observe(self):
            return super().observe() if not self.sent else empty if clock.now < 1 else full

    r = run(Late(web(LINK)), call("open_link", element=LINK.name, id=1), finish(), host=HOST)
    assert "Issue 5" in r.model.prompts[1]


def test_select_option_works_in_a_dialog_that_a_native_menu_hides():
    after = screen(replace(DROPDOWN, value="Deutsch"), dialog="Save")
    d = FakeDesktop(screen(DROPDOWN, dialog="Save"), {("click", "Language"): dropdown("Deutsch"),
                                                      ("click", "Deutsch"): after})
    r = run(d, action("select_option", "Deutsch"), host=HOST)
    assert r.outcome.status == "done" and r.sent == [("click", "Language"), ("click", "Deutsch")]


@pytest.mark.parametrize(("elements", "offered"), [
    ([el(1, "button", "Play")], set()),
    ([el(1, "button", "A"), el(2, "link", "B")], {"click_all"}),
    ([el(1, "button", "A"), el(2, "button", "B", enabled=False)], set()),
    ([el(1, "button", "A"), el(2, "button", "")], set()),
    ([el(1, "tab", "News"), el(2, "tab", "Shop")], set()),
    ([el(1, "tab", "News"), el(2, "button", "Close", context="News", closes=1)], {"close_tabs"}),
    ([el(1, "tab", "News"), el(2, "button", "Close", context="News", closes=1, enabled=False)], set()),
    ([el(1, "tab", "Notes", page=True), el(2, "tab", "Files", page=True)], {"click_all"}),
    ([el(1, "textfield", "Search", editable=True)], {"type_in_field"}),
    ([el(1, "textfield", "Search", editable=True, enabled=False)], set()),
    ([el(1, "textfield", "Password", editable=True, secure=True)], set()),
    ([el(1, "textarea", "")], {"type_in_field"}),
    ([el(1, "combobox", "City")], {"type_in_field"}),  # it may take text, and the app doesn't say
    ([el(1, "row", "Cell A1", editable=True)], {"type_in_field"}),
])
@pytest.mark.parametrize("truncated", [False, True])
def test_general_tools_are_offered_only_where_they_have_a_target(elements, offered, truncated):
    r = run(FakeDesktop(screen(*elements, truncated=truncated)), finish(), host=HOST)
    assert tools(r).keys() & {"click_all", "close_tabs", "type_in_field"} == offered


@pytest.mark.parametrize("host", [HOST, ""])
def test_only_cloud_typing_is_limited_to_the_ids_of_fields(host):
    obs = screen(el(1, "button", "Go"), el(2, "textfield", "Search"), replace(DROPDOWN, id=3),
                 el(4, "textarea", ""), el(5, "row", "Cell A1", editable=True), el(6, "textfield", "Search"),
                 el(7, "textfield", "Off", enabled=False), el(8, "textfield", "Password", secure=True), el(9, "link", "Help"))
    offered = tools(run(FakeDesktop(obs), finish(), host=host))
    listed = offered["click"]["id"]["enum"]
    assert {1, 9} <= set(listed)
    assert offered["type_in_field" if host else "type"]["id"] == {"enum": [2, 3, 4, 5, 6] if host else listed}


def test_special_targets_ignores_disabled_and_secure_elements_even_if_in_shown():
    from jumpseat.agent import special
    from jumpseat.types import Kind

    obs = screen(
        el(1, "tab", "News"),
        el(2, "button", "Close", context="News", closes=1, enabled=False),
        el(3, "textfield", "Disabled", editable=True, enabled=False),
        el(4, "textfield", "Password", editable=True, secure=True),
    )
    assert special.targets(obs, frozenset({1, 2, 3, 4})) == {
        Kind.CLOSE_TABS: frozenset(),
        Kind.CLICK_ALL: frozenset(),
        Kind.TYPE: frozenset(),
    }


def test_same_control_preserves_plain_list_surroundings():
    from jumpseat.agent import special
    from jumpseat.types import Line

    before = screen(
        el(1, "text", "Newsletter A"),
        el(2, "checkbox", "Select", checked=False, handle="cb1", page=True),
        outline=(Line(None, "group", "", True, (Line(1, page=True), Line(2, page=True))),),
    )
    swapped = screen(
        el(1, "text", "Different Item B"),
        el(2, "checkbox", "Select", checked=False, handle="cb1", page=True),
        outline=(Line(None, "group", "", True, (Line(1, page=True), Line(2, page=True))),),
    )
    desktop = FakeDesktop(before)
    assert special.same_control(desktop, before.by_id(2), before, swapped) is None
    assert special.same_control(desktop, before.by_id(2), before, before) == before.by_id(2)


def test_special_click_reuses_fresh_look_unless_stale_or_confirmed(clock, monkeypatch):
    from jumpseat.agent import loop as agent_loop

    monkeypatch.setattr(agent_loop, "time", clock)

    def run_counted(box, *, allow=True, stall=0.0, dialog=""):
        after = screen(replace(box, checked=True), dialog=dialog)
        d = FakeDesktop(screen(box, dialog=dialog), {("click", box.name): after})
        reads = [0]
        orig = d.observe

        def observe():
            reads[0] += 1
            return orig()

        d.observe = observe
        if stall:
            orig_check = d.stop.check

            def check():
                if reads[0] == 2:
                    clock.now += stall
                orig_check()

            d.stop.check = check
        res = run(d, action("set_checked", True), host=HOST, allow=allow)
        return res, reads[0]

    # Fresh look (<0.3s) with no confirmation skips the redundant observe: 3 total (initial, pre-click, post-click).
    r_fresh, n_fresh = run_counted(BOX)
    assert r_fresh.outcome.status == "done" and n_fresh == 3

    # Stale look (>=0.3s) re-observes before clicking: 4 total.
    r_stale, n_stale = run_counted(BOX, stall=0.35)
    assert r_stale.outcome.status == "done" and n_stale == 4

    # Confirmed Serious action always re-observes after the user answers: 4 total.
    serious_box = replace(BOX, name="Delete backups")
    r_conf, n_conf = run_counted(serious_box, allow=True, dialog="Confirm deletion")
    assert r_conf.outcome.status == "done" and r_conf.asked and n_conf == 4

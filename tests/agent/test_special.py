"""Specialized actions with scripted observations and a virtual clock."""
import json
from dataclasses import replace

import pytest
from fake import FakeDesktop, FakeModel, call, click, el, finish, last, run, screen

from jumpseat.agent import loop, prompt
from jumpseat.desktop import base
from jumpseat.never import Never
from jumpseat.types import Address, AppRef

pytestmark = pytest.mark.real_wait
HOST = "model.test"
DESTINATION = "https://example.com/issues/42"
LINK = el(1, "link", "Delayed issues", href=DESTINATION, page=True)
BOX = el(1, "checkbox", "Start at login", checked=False)
DROPDOWN = el(1, "combobox", "Language", value="English")


@pytest.fixture(autouse=True)
def timing(clock, monkeypatch):
    monkeypatch.setattr(loop, "time", clock)


def web(*elements, url="https://example.com/issues", **more):
    more.setdefault("app", "Example Browser")
    more.setdefault("app_id", "com.example.browser")
    return screen(*elements, url=url, address=Address.WEBSITE, **more)


def action(tool, value=None, *, id=1):
    args = {"set_checked": {"checked": value}, "select_option": {"value": value}}
    return last(call(tool, id=id, **args.get(tool, {})))


def tools(r):
    return {entry["properties"]["tool_name"]["const"]: entry["properties"]
            for entry in r.model.schemas[0]["properties"]["tool_call"]["anyOf"]}


def test_only_cloud_sees_tools_for_eligible_listed_controls():
    before = screen(DROPDOWN, replace(BOX, id=2), replace(LINK, id=3), el(4, "checkbox", "Mixed"),
                    el(5, "combobox", "Search", editable=True), el(6, "button", "Other"),
                    el(7, "link", "Disabled", enabled=False))
    cloud = run(FakeDesktop(before), finish(), host=HOST)
    assert "open_link" not in tools(cloud)
    assert "open_link" not in cloud.model.all_messages[0][0]["content"]
    assert 3 in tools(cloud)["click"]["id"]["enum"]
    assert tools(cloud)["set_checked"]["id"] == {"enum": [2]}
    assert tools(cloud)["select_option"]["id"] == {"enum": [1]}
    assert {"click", "click_all", "open", "click_by_sight", "type_in_field"} <= tools(cloud).keys()
    for where, host in [(before, ""), (screen(el(1, "button", "Ok")), HOST),
                        (replace(before, app="Terminal"), HOST)]:
        other = run(FakeDesktop(where), finish(), host=host)
        assert not {"open_link", "set_checked", "select_option"} & tools(other).keys()


@pytest.mark.parametrize(("tool", "fields"), [
    ("set_checked", {"id": 1, "checked": "false"}), ("set_checked", {"id": 1, "checked": 0}),
    ("select_option", {"id": 1, "value": ""}), ("select_option", {"id": 1, "value": 2}),
])
def test_specialized_argument_types_are_checked(tool, fields):
    with pytest.raises(ValueError):
        prompt.parse(json.dumps({"tool_call": call(tool, **fields)}))


@pytest.mark.parametrize("after", [
    web(url=DESTINATION, window="Issues", loading=True),
    web(url="https://shop.example.com/offer", window="Offer", dialog="We use cookies"),
    web(el(2, "textfield", "Password", secure=True, focused=True), url="https://example.com/login"),
])
def test_final_link_click_completes_on_the_first_read_of_a_new_address(after, clock):
    desktop = FakeDesktop(web(LINK), {("click", LINK.name): after})
    result = run(desktop, last(click(1)), host=HOST)
    assert result.outcome.status == "done" and result.sent == [("click", LINK.name)]
    assert len(result.model.prompts) == 1 and clock.now < 0.12


@pytest.mark.parametrize("after", [
    web(LINK, el(2, "tab", "Issues", selected=True), url=DESTINATION),
    web(LINK, el(2, "tab", "Issues", href=DESTINATION)),
    screen(app="Example Notes", app_id="com.example.notes", window="Issues"),
])
def test_link_click_can_complete_in_a_new_tab_or_app(after):
    result = run(FakeDesktop(web(LINK), {("click", LINK.name): after}), last(click(1)), host=HOST)
    assert result.outcome.status == "done" and result.sent == [("click", LINK.name)]


def test_a_link_click_with_no_visible_change_stays_unverified(clock):
    result = run(FakeDesktop(web(LINK)), last(click(1)), finish(), host=HOST)
    assert result.outcome.status == "unverified" and result.sent == [("click", LINK.name)]
    assert clock.now < 1.5


def test_link_click_does_not_press_after_the_request_deadline(clock):
    def too_late():
        clock.now += 1
        return last(click(1))

    result = run(FakeDesktop(web(LINK)), too_late, host=HOST, max_seconds=0.5)
    assert result.outcome.status == "unverified" and not result.sent


@pytest.mark.parametrize(("link", "never", "reason"), [
    (replace(LINK, href="https://blocked.example.com/"), Never(sites=("blocked.example.com",)), "own list"),
    (replace(LINK, name="https://blocked.example.com/", href=""), Never(sites=("blocked.example.com",)), "own list"),
    (replace(LINK, href="browser://password-manager"), Never(), "password managers"),
    (replace(LINK, href="example-notes://issues"), Never(apps=("example-notes",)), "own list"),
    (LINK, Never(apps=("Example Browser",)), "own list"),
])
def test_click_refuses_a_blocked_link_destination(link, never, reason):
    browser = AppRef("Example Browser", "com.example.browser", browser=True)
    before = screen(link, app="Example Feed", app_id="com.example.feed")
    desktop = FakeDesktop(before, apps=[("default browser", browser)])
    result = run(desktop, last(click(1)), host=HOST, never=never)
    assert result.outcome.status == "refused" and not result.sent
    assert reason in result.outcome.message


@pytest.mark.parametrize("decision", [
    call("click_by_sight", target=LINK.name),
    call("click_all", targets=[{"title": "Other", "id": 2}, {"title": LINK.name, "id": 1}]),
])
def test_no_other_click_reaches_a_blocked_link_destination(decision):
    other = el(2, "link", "Other", href="https://other.example/a", page=True)
    desktop = FakeDesktop(web(LINK, other, url="https://other.example", hidden=()))
    desktop.under = LINK
    result = run(desktop, last(decision), host=HOST, never=Never(sites=("example.com",)))
    assert result.outcome.status == "refused" and not result.sent


@pytest.mark.parametrize("link", [
    replace(LINK, name="https://blocked.example.com/"),  # its own address wins over what it is called
    replace(LINK, href=""),  # where it leads is unknown, which alone is no reason to refuse
    replace(LINK, name="https://allowed.example.com/", href=""),
])
def test_click_presses_a_link_whose_destination_is_not_blocked(link):
    desktop = FakeDesktop(web(link), {("click", link.name): web(url=DESTINATION)})
    never = Never(sites=("blocked.example.com",))
    result = run(desktop, last(click(1)), host=HOST, never=never)
    assert result.outcome.status == "done" and result.sent == [("click", link.name)]


def test_a_link_redirect_to_a_blocked_page_is_not_done_and_not_read():
    after = web(el(2, "text", "Private content"), url="https://blocked.example.com/")
    desktop = FakeDesktop(web(LINK), {("click", LINK.name): after})
    result = run(desktop, last(click(1)), host=HOST, never=Never(sites=("blocked.example.com",)))
    assert result.outcome.status == "unverified" and result.sent == [("click", LINK.name)]
    assert "off limits" in result.model.prompts[1] and "Private content" not in result.model.prompts[1]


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


@pytest.mark.parametrize(("href", "sent"), [(DESTINATION + "?count=2", True), (DESTINATION + "0", False)])
def test_link_click_uses_ordinary_target_checks_when_the_title_changes(href, sent):
    link = replace(LINK, handle="link", href=DESTINATION + "?count=1")
    desktop = FakeDesktop(web(link), {("click", link.name): web(url=href)})

    def stale():
        desktop.now = web(replace(link, href=href), window="Updated issues")
        return last(click(1))

    result = run(desktop, stale, finish(), host=HOST)
    assert bool(result.sent) == sent
    assert result.outcome.status == ("done" if sent else "unverified")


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


@pytest.mark.parametrize("tool", ["set_checked", "set_checked_many", "click"])
def test_renamed_checkbox_is_confirmed_by_reference(tool, clock):
    first = replace(BOX, handle="first", page=True)
    second = el(2, "checkbox", "Send alerts", handle="second", checked=False, page=True)
    renamed = replace(first, name="Selected, Start at login", checked=True)
    later = replace(second, name="Selected, Send alerts", checked=True)
    desktop = FakeDesktop(web(first, second), {
        ("click", first.name): web(renamed, second),
        ("click", second.name): web(renamed, later),
    })
    reads = []

    def control_state(element):
        reads.append((clock.now, element.name))
        return next((e.checked for e in desktop.now.elements
                     if desktop.same(e, element) and e.name == element.name), None)

    desktop.control_state = control_state
    decision = action(tool, True) if tool != "set_checked_many" else last(call(
        tool, targets=[{"id": e.id, "title": e.name} for e in (first, second)], checked=True,
    ))
    r = run(desktop, decision, host=HOST)
    expected = [first, second] if tool == "set_checked_many" else [first]
    assert r.outcome.status == "done"
    assert r.sent == [("click", e.name) for e in expected]
    assert [name for _, name in reads[:2]] == [first.name, renamed.name]
    assert 0.06 <= reads[0][0] < 0.08


@pytest.mark.parametrize("has_peer", [True, False])
def test_renamed_checkbox_needs_a_stable_peer(has_peer, clock):
    box = replace(BOX, name="Task three", handle="reused", page=True)
    peer = el(2, "checkbox", "Task four", handle="neighbor", checked=True, page=True)
    before = web(box, peer) if has_peer else web(box)
    reused = replace(box, name="Task four", checked=True)
    after = web(reused, replace(peer, name="Task five")) if has_peer else web(reused)
    desktop = FakeDesktop(before, {("click", box.name): after})
    desktop.control_state = lambda element: True if element.name == reused.name else None
    r = run(desktop, action("set_checked", True), host=HOST)
    assert r.outcome.status == "unverified" and r.sent == [("click", box.name)]
    assert 1.2 <= clock.now < 1.3


def test_checkbox_replaced_by_a_new_reference_is_found_by_name():
    box = replace(BOX, handle="old", page=True, native_id="start")
    replacement = replace(box, handle="new", checked=True)
    desktop = FakeDesktop(web(box), {("click", box.name): web(replacement)})
    r = run(desktop, action("set_checked", True), host=HOST)
    assert r.outcome.status == "done" and r.sent == [("click", box.name)]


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


def test_a_request_goes_on_in_a_dialog_that_a_link_opened():
    link = replace(LINK, name="Filters", href="https://example.com/issues#")
    desktop = FakeDesktop(web(link), {("click", "Filters"): web(el(2, "button", "Open issues"), dialog="Filters"),
                                      ("click", "Open issues"): web(link, el(3, "button", "Clear"))})
    result = run(desktop, click(1), last(click(2)), host=HOST)
    assert result.outcome.status == "done" and result.sent == [("click", "Filters"), ("click", "Open issues")]


def test_a_link_redirect_waits_for_content_before_the_next_decision(clock):
    url = "https://shop.example.com/offer"
    empty = web(url=url, loading=False, texts=0)
    full = web(*(el(i, "button", f"Offer {i}", page=True) for i in range(1, 40)), url=url, loading=False, texts=120)

    class Late(FakeDesktop):
        def observe(self):
            return super().observe() if not self.sent else empty if clock.now < 0.9 else full

    result = run(Late(web(LINK)), click(1), finish(), host=HOST)
    assert result.sent == [("click", LINK.name)] and result.outcome.status == "done"
    assert "Offer 5" in result.model.prompts[1]
    assert "could not verify" not in result.model.prompts[1]
    assert clock.now < 1.6


@pytest.mark.parametrize(("focused", "more"), [
    (True, {}), (False, {"secure_input": True}), (False, {"address": Address.UNREADABLE}),
])
def test_checkboxes_and_dropdowns_work_wherever_a_click_is_allowed(focused, more, clock, monkeypatch):
    monkeypatch.setattr(base, "time", clock)
    password = el(8, "textfield", "Password", secure=True, focused=focused)
    second = el(2, "checkbox", "Send alerts", checked=False)
    dropdown = replace(DROPDOWN, id=3, popup="languages", expanded=False)

    def page(box=BOX, other=second, language=dropdown, *options):
        return screen(box, other, language, *options, password, **more)

    on, other_on = replace(BOX, checked=True), replace(second, checked=True)
    opened = replace(dropdown, expanded=True, option_count=1)
    d = FakeDesktop(page(), {
        ("click", BOX.name): page(on),
        ("click", second.name): page(on, other_on),
        ("click", "Language"): page(on, other_on, opened, el(4, "row", "Deutsch", popup="languages")),
        ("click", "Deutsch"): page(on, other_on, replace(dropdown, value="Deutsch")),
    })
    both = [{"id": 1, "title": BOX.name}, {"id": 2, "title": second.name}]
    r = run(d, call("set_checked", id=1, checked=True), call("set_checked_many", targets=both, checked=True),
            action("select_option", "Deutsch", id=3), host=HOST)
    assert r.outcome.status == "done"
    assert r.sent == [("click", name) for name in (BOX.name, second.name, "Language", "Deutsch")]

    if "address" in more:  # with Blocked sites, a page that can't be read by the time of the press is off limits
        class NoLongerReadable(FakeDesktop):
            def observe(self):
                seen, self.now = self.now, page()
                return seen

        for tool in (call("set_checked", id=1, checked=True), call("set_checked_many", targets=both, checked=True),
                     action("select_option", "Deutsch", id=3)):
            r = run(NoLongerReadable(replace(page(), address=Address.NONE)), tool, host=HOST,
                    never=Never(sites=("bank.test",)))
            assert r.outcome.status == "refused" and not r.sent


@pytest.mark.parametrize(("before", "after", "status"), [
    (Address.UNREADABLE, Address.UNREADABLE, "unverified"), (Address.UNREADABLE, Address.OTHER, "unverified"),
    (Address.WEBSITE, Address.WEBSITE, "done"),
])
def test_select_option_needs_the_same_title_when_the_address_was_unreadable(before, after, status, clock, monkeypatch):
    monkeypatch.setattr(base, "time", clock)
    menu = replace(dropdown("Deutsch"), address=before)
    d = FakeDesktop(screen(DROPDOWN, address=before), {
        ("click", "Language"): menu,
        ("click", "Deutsch"): screen(replace(DROPDOWN, value="Deutsch"), window="Another page", address=after),
    })
    r = run(d, action("select_option", "Deutsch"), finish(), host=HOST)
    assert r.outcome.status == status and r.sent == [("click", "Language"), ("click", "Deutsch")]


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


def test_same_control_preserves_surroundings():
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


def test_a_special_click_is_highlighted_after_its_question():
    """The panel makes room at the highlight, and a question afterwards could cover the target again."""
    box = replace(BOX, name="Delete backups")
    desktop = FakeDesktop(screen(box, dialog="Confirm deletion"),
                          {("click", box.name): screen(replace(box, checked=True), dialog="Confirm deletion")})
    order = []
    model = FakeModel(action("set_checked", True))
    model.host = HOST
    loop.Agent(desktop, model, on_event=lambda event: order.append(event.kind),
               confirm=lambda question: not order.append("question")).run("do it")
    assert [kind for kind in order if kind in ("question", "highlight")] == ["question", "highlight"]

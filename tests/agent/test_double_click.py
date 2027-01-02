from dataclasses import replace

import pytest
from fake import FakeDesktop, call, changed_screen, click, el, finish, last, run, screen

from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Rect, Uncertain

CLOUD = "cloud"
FINDER = {"app": "Finder", "app_id": "com.apple.finder", "window": "Searching Applications"}
PODCASTS = el(1, "row", "Podcasts.app", handle="podcasts")
RESULT = replace(el(0, "text", "Podcasts", handle="podcasts-label"), rect=Rect(40, 50, 20, 20))
OPENED = screen(app="Podcasts", app_id="com.apple.podcasts", window="Library")


def double(id=1, name="Podcasts"):
    return call("double_click", element=name, id=id)


@pytest.mark.parametrize("open_state", [None, False])
def test_numbered_double_click_sends_one_native_action(open_state):
    """Also of a row that folds something away, such as one of a tree."""
    before = screen(replace(PODCASTS, open_state=open_state), **FINDER)
    desktop = FakeDesktop(before, {("click", "Podcasts.app", 2): OPENED})
    r = run(desktop, last(double()), host=CLOUD)
    assert r.sent == [("click", "Podcasts.app", 2)]
    assert r.outcome.status == "done" and r.outcome.steps == 1
    assert r.outcome.message == "Double-clicked “Podcasts.app”."
    assert len([e for e in r.events if e.kind == "highlight"]) == 1
    assert desktop.captures == 0


def test_a_serious_word_in_the_title_of_a_row_does_not_stop_a_double_click():
    desktop = FakeDesktop(screen(el(1, "row", "Send list.pdf"), **FINDER))
    assert run(desktop, double(name="Send list.pdf"), finish(), host=CLOUD).sent == [("click", "Send list.pdf", 2)]


def test_sight_double_click_targets_the_finder_label_in_the_checked_window(monkeypatch):
    desktop = FakeDesktop(screen(**FINDER), {("click_at", 50, 60, 2): OPENED})
    desktop.under = RESULT
    send_at = desktop.click_at

    def click_at(x, y, count, window_key, *, target):
        assert target is RESULT
        assert window_key == "Finder:1"
        send_at(x, y, count, window_key)

    monkeypatch.setattr(desktop, "click_at", click_at)
    r = run(desktop, last(double(0, "Podcasts app icon")), host=CLOUD)
    assert r.sent == [("click_at", 50, 60, 2)] and desktop.captures == 1
    assert r.outcome.status == "done" and r.outcome.steps == 1
    assert r.outcome.message == "Double-clicked “Podcasts”."


@pytest.mark.parametrize("visual", [False, True])
def test_finder_selection_cannot_confirm_opening_or_retry_the_double_click(visual):
    search = el(2, "textfield", "Search", value="Podcasts", focused=True)
    before = screen(PODCASTS, search, **FINDER)
    selected = screen(replace(PODCASTS, selected=True), replace(search, focused=False),
                      el(3, "button", "Share"), **FINDER)
    sent = ("click_at", 50, 60, 2) if visual else ("click", "Podcasts.app", 2)
    desktop = FakeDesktop(before, {sent: selected})
    desktop.under = RESULT
    r = run(desktop, last(double(0 if visual else 1)), double(1 if visual else 0), finish(), host=CLOUD)
    assert r.sent == [sent] and r.outcome.steps == 1
    assert r.outcome.status == "unverified"
    assert "couldn’t confirm the result" in r.outcome.message
    assert "couldn’t confirm the result of the double-click" in r.model.prompts[-1]


def test_double_click_checks_matching_navigation_then_continues_the_request():
    url = "https://example.test/episodes"
    link = el(1, "link", "Episodes", page=True, href=url)
    play = el(2, "button", "Play", page=True)
    pause = replace(play, name="Pause")
    before = screen(link, address=Address.WEBSITE, url="https://example.test")
    found = screen(play, address=Address.WEBSITE, url=url)
    playing = replace(found, elements=[pause])
    desktop = FakeDesktop(before, {("click", "Episodes", 2): found, ("click", "Play"): playing})
    r = run(desktop, double(name="Episodes"), last(click(2)), host=CLOUD)
    assert r.sent == [("click", "Episodes", 2), ("click", "Play")]
    assert r.outcome.status == "done" and r.outcome.steps == 2
    assert "couldn’t confirm" not in r.outcome.message


@pytest.mark.parametrize("name", ["Episodes", "https://example.test/episodes"])
def test_the_name_of_a_link_without_an_address_cannot_confirm_a_double_click(name):
    link = el(1, "link", name, page=True)
    before = screen(link, address=Address.WEBSITE, url="https://example.test")
    after = screen(el(2, "button", "Play", page=True), window=name, address=Address.WEBSITE,
                   url="https://example.test/episodes")
    r = run(FakeDesktop(before, {("click", name, 2): after}), last(double(name=name)), finish(), host=CLOUD)
    assert r.sent == [("click", name, 2)] and r.outcome.status == "unverified"


def test_double_click_does_not_confirm_an_unrelated_window():
    notes = screen(app="Notes", app_id="com.apple.Notes", window="Notes")
    r = run(FakeDesktop(screen(PODCASTS, **FINDER), {("click", "Podcasts.app", 2): notes}),
            last(double()), finish(), host=CLOUD)
    assert r.sent == [("click", "Podcasts.app", 2)] and r.outcome.status == "unverified"


@pytest.mark.parametrize("request_text", ["Avaa Podcastit", "Open the Podcasts app over there, thanks"])
def test_double_click_ends_a_request_the_model_calls_complete(request_text):
    desktop = FakeDesktop(screen(PODCASTS, **FINDER), {("click", "Podcasts.app", 2): OPENED})
    r = run(desktop, last(double()), host=CLOUD, request=request_text)
    assert len(r.model.prompts) == 1 and r.outcome.status == "done"


def test_opening_a_finder_result_leaves_room_for_the_rest_of_the_request():
    play = el(1, "button", "Play")
    library = changed_screen(OPENED, elements=[play])
    playing = changed_screen(OPENED, elements=[replace(play, name="Pause")])
    desktop = FakeDesktop(screen(PODCASTS, **FINDER), {("click", "Podcasts.app", 2): library,
                                                      ("click", "Play"): playing})
    r = run(desktop, double(), last(click(1)), host=CLOUD, request="Open Podcasts and play an episode")
    assert r.sent == [("click", "Podcasts.app", 2), ("click", "Play")]
    assert len(r.model.prompts) == 2 and r.outcome.status == "done" and r.outcome.steps == 2


def test_exact_repetition_after_selection_still_discloses_the_unverified_result():
    selected = screen(replace(PODCASTS, selected=True), **FINDER)
    desktop = FakeDesktop(screen(PODCASTS, **FINDER), {("click", "Podcasts.app", 2): selected})
    r = run(desktop, last(double()), double(), double(), host=CLOUD)
    assert r.sent == [("click", "Podcasts.app", 2)]
    assert r.outcome.status == "unverified" and "couldn’t confirm the result" in r.outcome.message


def test_repeated_single_click_remains_single_and_double_click_is_distinct():
    selected = screen(replace(PODCASTS, selected=True), **FINDER)
    desktop = FakeDesktop(screen(PODCASTS, **FINDER), {("click", "Podcasts.app"): selected,
                                                      ("click", "Podcasts.app", 2): OPENED})
    r = run(desktop, click(1), last(double()), host=CLOUD)
    assert r.sent == [("click", "Podcasts.app"), ("click", "Podcasts.app", 2)]
    assert r.outcome.status == "done" and r.outcome.steps == 2


@pytest.mark.parametrize("mode", ["some", "nothing"])
@pytest.mark.parametrize("role,label,properties", [
    ("button", "Send", {}), ("button", "Delete Contact", {}), ("button", "Close", {}),
    ("button", "", {}), ("button", "Toggle", {"checked": False}), ("tab", "Podcasts", {}),
    ("text", "Delete", {}), ("button", "Poista", {}), ("button", "Vastaa", {}),
    ("checkbox", "Remember me", {}), ("textfield", "Search", {}), ("row", "Podcasts", {"enabled": False}),
])
def test_double_click_declines_controls_that_cannot_take_two_safe_presses(mode, role, label, properties):
    target = el(1, role, label, **properties)
    r = run(FakeDesktop(screen(target)), double(name=label or "menu"), host=CLOUD, mode=mode)
    assert r.outcome.status in {"refused", "failed"} and r.sent == [] and r.asked == []


def test_serious_single_click_still_asks():
    send = el(1, "button", "Send")
    r = run(FakeDesktop(screen(send)), click(1), allow=False, host=CLOUD)
    assert r.outcome.status == "stopped" and r.sent == [] and len(r.asked) == 1


@pytest.mark.parametrize("name,href", [
    ("Settings", "https://private.example/path"), ("Settings", "about:logins"),
    ("Settings", "javascript:void(0)"), ("https://private.example/path", ""),
])
def test_double_click_checks_named_link_destinations(name, href):
    target = el(1, "link", name, href=href, page=True)
    r = run(FakeDesktop(screen(target)), double(name=name), host=CLOUD, never=Never(sites=("private.example",)))
    assert r.outcome.status == "refused" and r.sent == []


@pytest.mark.parametrize("app", [AppRef("Wallet", "com.example.wallet"), AppRef("Terminal", "com.apple.Terminal")])
def test_finder_double_click_checks_app_destinations(app):
    target = el(1, "row", f"{app.name}.app")
    desktop = FakeDesktop(screen(target, **FINDER), apps=[app])
    r = run(desktop, double(name=app.name), host=CLOUD, never=Never(apps=("com.example.wallet",)))
    assert r.outcome.status == "refused" and r.sent == []


@pytest.mark.parametrize("before,never", [
    (screen(PODCASTS, **FINDER), Never(apps=("Finder",))),
    (screen(PODCASTS, secure_input=True, **FINDER), Never()),
    (screen(PODCASTS, el(2, "textfield", "Search", focused=True),
            el(3, "textfield", "Password", secure=True, focused=True), **FINDER), Never()),
    (screen(PODCASTS, address=Address.WEBSITE, url="https://private.example"), Never(sites=("private.example",))),
])
def test_sight_double_click_wont_capture_a_blocked_window(before, never):
    desktop = FakeDesktop(before)
    r = run(desktop, double(0), host=CLOUD, never=never)
    assert r.outcome.status == "refused" and r.sent == [] and desktop.captures == 0


@pytest.mark.parametrize("id", [0, 1])
def test_double_click_dry_run_sends_and_captures_nothing(id):
    desktop = FakeDesktop(screen(PODCASTS, **FINDER))
    r = run(desktop, double(id), host=CLOUD, dry_run=True)
    assert r.sent == [] and desktop.captures == 0
    assert "Dry run" in r.outcome.message and "Double-click" in r.outcome.message


@pytest.mark.parametrize("id", [0, 1])
@pytest.mark.parametrize("change", ["window", "focus", "target"])
def test_double_click_rechecks_window_focus_and_target_after_highlight(id, change, monkeypatch):
    search = el(2, "textfield", "Search", focused=True)
    before = screen(PODCASTS, search, **FINDER)
    desktop = FakeDesktop(before)
    desktop.under = RESULT
    if change == "window":
        after = replace(before, window="Downloads")
    elif change == "focus":
        after = replace(before, elements=[PODCASTS, replace(search, focused=False)])
    else:
        after = replace(before, elements=[replace(PODCASTS, handle="another-podcasts"), search])

    def event(agent, kind, *args, **kwargs):
        if kind == "highlight":
            desktop.now = after
            if change == "target":
                desktop.under = replace(RESULT, handle="another-label")

    monkeypatch.setattr("jumpseat.agent.loop.Agent._event", event)
    r = run(desktop, double(id), finish(), host=CLOUD)
    assert r.sent == [] and r.outcome.status == "unverified"
    assert "The screen changed before it could be done" in r.model.prompts[-1]


@pytest.mark.parametrize("hit", [None, replace(RESULT, name="Music"), replace(RESULT, role="button", name="Delete")])
def test_sight_double_click_requires_an_identified_matching_target(hit):
    desktop = FakeDesktop(screen(**FINDER))
    desktop.under = hit
    r = run(desktop, double(0), finish(), host=CLOUD)
    assert r.sent == [] and r.outcome.status in {"unverified", "refused"}


def test_double_click_uses_a_current_number():
    r = run(FakeDesktop(screen(PODCASTS, **FINDER)), double(33), host=CLOUD)
    assert r.outcome.status == "failed" and r.sent == []
    assert "not on the list" in r.outcome.message


def test_double_click_rejects_nonfinite_target_geometry():
    target = replace(PODCASTS, rect=Rect(float("nan"), 0, 100, 20))
    r = run(FakeDesktop(screen(target, **FINDER)), double(), finish(), host=CLOUD)
    assert r.sent == [] and r.outcome.status == "unverified"


def test_unlisted_double_click_output_from_a_local_model_is_ignored():
    desktop = FakeDesktop(screen(PODCASTS, **FINDER))
    r = run(desktop, double(), finish())
    assert r.sent == [] and desktop.captures == 0
    assert "this planning model has no double-click Action" in r.model.prompts[-1]


def test_uncertain_double_click_is_never_replayed_using_the_other_route():
    def uncertain():
        raise Uncertain("the app did not confirm both presses")

    desktop = FakeDesktop(screen(PODCASTS, **FINDER), {("click", "Podcasts.app", 2): uncertain})
    desktop.under = RESULT
    r = run(desktop, double(), double(0), finish(), host=CLOUD)
    assert r.sent == [("click", "Podcasts.app", 2)]
    assert r.outcome.status == "unverified" and "Tried to double-click" in r.outcome.message


def test_unrelated_success_does_not_confirm_double_click():
    selected = screen(replace(PODCASTS, selected=True), el(2, "button", "Share"), **FINDER)
    desktop = FakeDesktop(screen(PODCASTS, **FINDER), {
        ("click", "Podcasts.app", 2): selected,
        ("click", "Share"): screen(el(3, "button", "Close"), **FINDER),
    })
    r = run(desktop, double(), last(click(2)), finish(), host=CLOUD)
    assert r.sent == [("click", "Podcasts.app", 2), ("click", "Share")]
    assert r.outcome.status == "unverified"

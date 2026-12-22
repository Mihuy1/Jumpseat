import pytest
from fake import FakeDesktop, call, click, el, finish, go_to, run, screen

from openskydive.agent import approval
from openskydive.types import Action, AppRef, Area, Item, Kind

MESSAGE = el(1, "textarea", "Message Anna", value="hi", focused=True)


def asks(element=None, action=None, **more):
    obs = screen(*([element] if element else []), **more)
    return approval.question(action or Action(Kind.CLICK, id=1), obs, element)


@pytest.mark.parametrize("name", [
    "Send", "Post", "Buy now", "Place your order", "Delete", "Empty Trash", "Don’t Save", "Restart…",
    "Shut Down", "Send message to Anna and Tom", "Pay $20", "Delete permanently"])
def test_serious_buttons_ask(name):
    assert name in asks(el(1, "button", name))


@pytest.mark.parametrize("role, name", [
    ("button", "Save"), ("button", "Posts"), ("button", "Close"), ("button", "Reply"),
    ("button", "Subscribe"), ("button", "Order history"), ("button", "Sent"),
    ("link", "How to buy a house without losing your mind"), ("tab", "Post"), ("row", "Send invoice"),
    ("button", "Play video: how to delete files")])
def test_ordinary_clicks_do_not(role, name):
    assert asks(el(1, role, name)) == ""


def test_opening_an_item_never_asks_but_its_parts_can():
    title, delete = el(1, "button", "Buy milk"), el(2, "button", "Delete")
    obs = screen(title, delete, areas=(Area("main", (Item("Buy milk", (), 1, (2,)),)),))
    assert approval.question(Action(Kind.CLICK, id=1), obs, title) == ""
    assert "Click “Delete” in “Buy milk”" in approval.question(Action(Kind.CLICK, id=2), obs, delete)


def test_yes_means_what_the_dialog_says():
    assert asks(el(1, "button", "OK"), dialog="Delete this photo?")
    assert not asks(el(1, "button", "OK"), dialog="Update finished")
    assert not asks(el(1, "button", "Cancel"), dialog="Delete this photo?")


def test_reply_sends_only_what_is_written():
    reply, empty = el(2, "button", "Reply"), el(1, "textarea", "Add a comment", value="")
    act = Action(Kind.CLICK, id=2)
    assert approval.question(act, screen(MESSAGE, reply), reply)
    assert not approval.question(act, screen(empty, reply), reply)


@pytest.mark.parametrize("field, serious", [
    (MESSAGE, True), (el(1, "textarea", "", focused=True), True),
    (el(1, "textfield", "Search", focused=True), False),
    (el(1, "textarea", "Search", focused=True), False),
    (el(1, "button", "Send", focused=True), True), (el(1, "button", "Play", focused=True), False)])
def test_return_by_both_routes(field, serious):
    assert bool(asks(field, Action(Kind.KEY, text="Return"))) == serious
    if field.editable:
        assert bool(asks(field, Action(Kind.TYPE, id=1, text="x", submit=True))) == serious
        assert not asks(field, Action(Kind.TYPE, id=1, text="x"))


@pytest.mark.parametrize("keys, window, serious", [
    ("cmd+q", "Report", False), ("Command + W", "Report — Edited", True), ("cmd+q", "• draft.txt", True),
    ("cmd+w", "The Edited Volume", False), ("shift+cmd+backspace", "Finder", True),
    ("cmd+c", "Report — Edited", False)])
def test_shortcuts(keys, window, serious):
    assert bool(asks(None, Action(Kind.KEY, text=keys), window=window)) == serious


# In the loop

SEND = screen(MESSAGE, el(2, "button", "Send"))
SENT = screen(el(1, "text", "Delivered"))


def test_no_means_nothing_is_sent():
    r = run(FakeDesktop(SEND), click(2), allow=False)
    assert r.sent == [] and r.outcome.status == "stopped" and "Send" in r.asked[0]


def test_yes_sends_it_and_mode_nothing_never_asks():
    for options in ({}, {"mode": "nothing"}):
        r = run(FakeDesktop(SEND, {("click", "Send"): SENT}), click(2), finish(), **options)
        assert r.sent == [("click", "Send")] and len(r.asked) == (not options)


@pytest.mark.parametrize("change", [
    screen(MESSAGE), SENT, screen(MESSAGE, el(2, "button", "Send"), window_key="other"),
    screen(el(1, "textarea", "Message Anna", value="other words", focused=True), el(2, "button", "Send")),
])
def test_a_screen_that_changed_during_the_question_starts_over(change):
    desktop = FakeDesktop(SEND)

    def allow():
        desktop.now = change
        return True

    r = run(desktop, click(2), finish(), allow=allow)
    assert r.sent == [] and "screen changed" in r.model.prompts[1]


def test_what_was_found_by_sight_is_asked_about_too():
    desktop = FakeDesktop(screen())
    for under in (el(0, "button", "Send"), el(0, "button", ""), None):
        desktop.under = under
        r = run(desktop, call("look", target="Send button"), allow=False)
        assert r.asked and desktop.sent == []


# Blocked, in the mode that asks nothing

FIELD, BUTTON = el(1, "textfield", "Name"), el(2, "button", "Go")
PLACES = [
    {"app": "Terminal", "app_id": "com.apple.Terminal"},
    {"app": "1Password", "app_id": "com.1password.1password"},
    {"app": "SecurityAgent", "app_id": "com.apple.SecurityAgent"},
    {"app": "System Settings", "app_id": "com.apple.systempreferences", "window": "Privacy & Security"},
    {"app": "OpenSkydive", "app_id": "x.openskydive"},
    {"dialog": "“Zoom” would like to access the microphone."},
    {"url": "https://vault.bitwarden.com/#/vault"},
]
ROUTES = [click(2), call("type", id=1, text="x", submit=True), call("press_keys", keys="return"),
          call("scroll", direction="down"), call("look", target="Go")]


@pytest.mark.parametrize("place", PLACES, ids=lambda p: next(iter(p.values())))
@pytest.mark.parametrize("route", ROUTES, ids=lambda r: r["tool_name"])
def test_blocked_places_by_every_route(place, route):
    """Also when the model answers something the schema didn't offer."""
    desktop = FakeDesktop(screen(FIELD, BUTTON, **place))
    r = run(desktop, route, mode="nothing")
    assert r.sent == [] and desktop.captures == 0 and r.outcome.status in ("refused", "failed")
    assert "Name" not in r.model.prompts[0]  # not even shown to the model
    names = [c["properties"]["tool_name"]["const"]
             for c in r.model.schemas[0]["properties"]["tool_call"]["anyOf"]]
    assert names == ["open", "ask", "answer", "answer"]  # with an answer to a question, and without


@pytest.mark.parametrize("place", PLACES[:6])
def test_policy_itself_refuses_there(place):
    obs = screen(FIELD, BUTTON, **place)
    for kind in (Kind.CLICK, Kind.TYPE, Kind.KEY, Kind.SCROLL, Kind.LOOK):
        assert approval.blocked(Action(kind, id=2), obs, BUTTON)


def test_something_else_can_be_opened_from_a_blocked_place():
    notes = AppRef("Notes", "com.apple.Notes")
    r = run(FakeDesktop(screen(**PLACES[0]), {("open", "Notes"): SENT}, [notes]), go_to("Notes"))
    assert r.sent == [("open", "Notes")] and r.outcome.status == "done"


@pytest.mark.parametrize("name, url, app", [
    ("Terminal", "", AppRef("Terminal", "com.apple.Terminal")),
    ("Passwords", "", AppRef("Passwords", "com.apple.Passwords")),
    ("my vault", "https://vault.bitwarden.com", None)])
def test_blocked_things_are_not_opened(name, url, app):
    r = run(FakeDesktop(screen(), apps=[app] if app else []), go_to(name, url), mode="nothing")
    assert r.sent == [] and r.outcome.status == "refused"


def test_password_fields_by_every_route():
    secret = el(1, "textfield", "Password", secure=True, focused=True)
    desktop = FakeDesktop(screen(secret, BUTTON))
    desktop.under = secret
    for route in (click(1), call("type", id=1, text="x", submit=False),
                  call("press_keys", keys="a"), call("look", target="password")):
        r = run(desktop, route, mode="nothing")
        assert r.sent == [] and r.outcome.status == "refused"


def test_no_keys_while_a_password_is_typed_somewhere():
    r = run(FakeDesktop(screen(FIELD, secure_input=True)), call("press_keys", keys="a"))
    assert r.sent == [] and r.outcome.status == "refused"


@pytest.mark.parametrize("text, refused", [
    ("file:///etc/passwd", True), ("javascript:alert(1)", True), ("/etc", True),
    ("https://example.com", False), ("localhost:3000", False), ("cats", False)])
def test_other_addresses_in_the_address_field(text, refused):
    bar = el(1, "textfield", "Address and search bar")
    r = run(FakeDesktop(screen(bar)), call("type", id=1, text=text, submit=True), mode="nothing")
    assert (r.sent == []) == refused

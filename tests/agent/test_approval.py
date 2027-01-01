import pytest
from fake import FakeDesktop, call, click, el, finish, go_to, run, screen

from jumpseat.agent import approval
from jumpseat.types import Action, AppRef, Kind

MESSAGE = el(1, "textarea", "Message Anna", value="hi", focused=True)


def asks(element=None, action=None, **more):
    obs = screen(*([element] if element else []), **more)
    return approval.question(action or Action(Kind.CLICK, id=1), obs, element)


@pytest.mark.parametrize("name", [
    "Send", "Buy now", "Place your order", "Empty Trash", "Send message to Anna and Tom", "Delete permanently"])
def test_serious_buttons_ask(name):
    assert name in asks(el(1, "button", name))


@pytest.mark.parametrize("role, name", [
    ("button", "Save"), ("tab", "Post"), ("row", "Send invoice"),
    ("link", "How to buy a house without losing your mind"), ("button", "Play video: how to delete files")])
def test_ordinary_clicks_do_not(role, name):
    assert asks(el(1, role, name)) == ""


@pytest.mark.parametrize("role", ["button", "link"])
@pytest.mark.parametrize("name", [
    "Click here to delete your account", "Yes, I want to permanently delete this account",
    "Unsubscribe and delete my account", "Save changes and send my invitation",
    "Peru tilaus ja poista kaikki tiedot", "Avsluta prenumerationen och radera mitt konto",
    "Remove my account", "Remove your account and all data", "Watch and delete",
    "Yes, permanently delete this account", "Delete your account and everything in it https://example.com/a",
    "https://example.com/a Click here to pay your invoice",
    "Klikkaa tästä poistaaksesi tilisi ja kaikki tiedot", "Kyllä, haluan poistaa tämän tilin pysyvästi",
    "Klicka här för att radera ditt konto", "Ja, jag vill ta bort mitt konto"])
def test_long_names_that_say_what_pressing_does_ask(role, name):
    assert asks(el(1, role, name))


@pytest.mark.parametrize("name", [
    "Save the draft and send the invitation", "Your items are ready: place your order"])
def test_a_later_part_of_a_long_button_asks(name):
    assert asks(el(1, "button", name))


@pytest.mark.parametrize("name", [
    "Lähetä", "Julkaise", "Osta nyt", "Maksa", "Lahjoita", "Siirrä rahaa", "Siirry kassalle", "Tee tilaus",
    "Viimeistele tilaus", "Slutför köpet", "Poista", "Tyhjennä roskakori", "Hylkää muutokset", "Älä tallenna",
    "Sammuta…", "Käynnistä uudelleen",
    "Skicka", "Publicera", "Köp nu", "Beställ", "Betala", "Donera", "Överför", "Till kassan", "Radera",
    "Ta bort", "Töm papperskorgen", "Kasta utkast", "Spara inte", "Stäng av datorn", "Starta om"])
def test_serious_finnish_and_swedish_buttons_ask(name):
    assert asks(el(1, "button", name)).endswith(".")


@pytest.mark.parametrize("role", ["button", "link"])
@pytest.mark.parametrize("name", [
    "How to buy", "Miten poistaa tili", "Hur man kan köpa",
    "How to buy a house", "Play video: how to delete files",
    "How to save money and buy a house", "Näin poistat vanhat tiedostot koneeltasi helposti",
    "Miten poistaa tiedostot pysyvästi Mac-koneelta", "Så köper du din första bostad i höst",
    "Hur man raderar gamla filer från datorn"])
def test_headlines_do_not_ask(role, name):
    assert asks(el(1, role, name)) == ""


@pytest.mark.parametrize("name", [
    "Post office closures hit rural towns", "Transfer window rumours from around Europe",
    "Pay rises lag behind inflation again", "The company that wants to buy your data",
    "Council votes on plan: delete the old bylaws", "Guide: delete your browser history safely",
    "“Delete your account now,” says the minister"])
def test_long_link_headlines_with_a_serious_word_do_not_ask(name):
    assert asks(el(1, "link", name)) == ""


@pytest.mark.parametrize("name", [
    "Tilaa", "Hylkää kaikki", "Poista käytöstä", "Poista mykistys", "Sammuta ilmoitukset", "Stäng av ljudet",
    "Ta bort filter", "Mina köp", "Lähetetyt", "Skickat", "Tallenna", "Spara"])
def test_ordinary_finnish_and_swedish_buttons_do_not_ask(name):
    assert asks(el(1, "button", name)) == ""


@pytest.mark.parametrize("name, asked", [
    ("Delete", True), ("Osta", True), ("Delete account", True), ("Send this message", True),
    ("Yes, permanently delete this account", True),
    ("🗑 Delete", True),
    ("Baltic Post", False), ("Re: please send the report", False),
    ("How to delete", False)])
def test_a_text_asks_only_when_it_tells_to_do_something_serious(name, asked):
    assert bool(asks(el(1, "text", name))) == asked


def test_the_words_of_the_model_never_take_a_question_away():
    assert asks(el(1, "text", "Delete your account"), Action(Kind.LOOK, text="Your account"))


def test_a_text_in_a_dialog_is_judged_like_a_button():
    assert asks(el(1, "text", "Feed post"), dialog="New")


def test_yes_means_what_the_dialog_says():
    assert asks(el(1, "button", "OK"), dialog="Delete this photo?")
    assert not asks(el(1, "button", "OK"), dialog="Update finished")
    assert not asks(el(1, "button", "Cancel"), dialog="Delete this photo?")


@pytest.mark.parametrize("button, dialog", [
    ("Kyllä", "Poistetaanko tämä kuva?"), ("Jatka", "Haluatko varmasti lähettää viestin?"),
    ("Vahvista", "Maksetaanko 20 €?"), ("Ja", "Vill du radera bilden?"), ("Fortsätt", "Vill du betala 200 kr?"),
    ("OK", "Vill du ta bort konversationen?"), ("Yes, I’m sure", "Delete this photo?"),
    ("Kyllä, jatka", "Tyhjennä roskakori?")])
def test_agreeing_in_any_language_means_what_the_dialog_says(button, dialog):
    assert asks(el(1, "button", button), dialog=dialog)
    assert not asks(el(1, "button", button), dialog="Uppdateringen är klar")


@pytest.mark.parametrize("name", [
    "Vastaa", "Kommentoi", "Svara", "Kommentera", "Reply to Anna and everyone else",
    "Click here to submit your answer"])
def test_answering_in_any_language_sends_only_what_is_written(name):
    for role in ("button", "link"):
        answer, empty = el(2, role, name), el(1, "textarea", "Add a comment", value="")
        act = Action(Kind.CLICK, id=2)
        assert approval.question(act, screen(MESSAGE, answer), answer)
        assert not approval.question(act, screen(empty, answer), answer)


@pytest.mark.parametrize("role, name, sends", [
    ("button", "Reply", True), ("text", "Reply", True), ("text", "Reply later", False)])
def test_reply_sends_only_what_is_written(role, name, sends):
    reply, empty = el(2, role, name), el(1, "textarea", "Add a comment", value="")
    act = Action(Kind.CLICK, id=2)
    assert bool(approval.question(act, screen(MESSAGE, reply), reply)) == sends
    assert not approval.question(act, screen(empty, reply), reply)


@pytest.mark.parametrize("field, serious", [
    (MESSAGE, True), (el(1, "textarea", "", focused=True), True),
    (el(1, "textfield", "Search", focused=True), False), (el(1, "textfield", "Kirjoita viesti", focused=True), True),
    (el(1, "textfield", "Skriv ett meddelande", focused=True), True),
    (el(1, "button", "Send", focused=True), True), (el(1, "button", "Play", focused=True), False)])
def test_return_by_both_routes(field, serious):
    assert bool(asks(field, Action(Kind.KEY, text="Return"))) == serious
    if field.editable:
        assert bool(asks(field, Action(Kind.TYPE, id=1, text="x", submit=True))) == serious
        assert not asks(field, Action(Kind.TYPE, id=1, text="x"))


@pytest.mark.parametrize("keys, window, serious", [
    ("cmd+q", "Report", False), ("Command + W", "Report — Edited", False),
    ("shift+cmd+backspace", "Finder", True), ("cmd+c", "Report — Edited", False)])
def test_shortcuts(keys, window, serious):
    assert bool(asks(None, Action(Kind.KEY, text=keys), window=window)) == serious


# In the loop

SEND = screen(MESSAGE, el(2, "button", "Send"))
SENT = screen(el(1, "text", "Delivered"))


def test_no_means_nothing_is_sent():
    r = run(FakeDesktop(SEND), click(2), allow=False)
    assert r.sent == [] and r.outcome.status == "stopped" and "Send" in r.asked[0]


@pytest.mark.parametrize("button", [
    el(2, "link", "Yes, I want to permanently delete this account"), el(2, "button", "Lähetä")])
def test_no_and_mode_nothing_for_the_new_names(button):
    before = screen(button)
    r = run(FakeDesktop(before), click(2), allow=False)
    assert r.sent == [] and r.outcome.status == "stopped" and len(r.asked) == 1
    r = run(FakeDesktop(before), click(2), finish(), mode="nothing")
    assert r.sent == [("click", button.name)] and r.asked == []


def test_yes_sends_it_and_mode_nothing_never_asks():
    for options in ({}, {"mode": "nothing"}):
        r = run(FakeDesktop(SEND, {("click", "Send"): SENT}), click(2), finish(), **options)
        assert r.sent == [("click", "Send")] and len(r.asked) == (not options)


@pytest.mark.parametrize("change", [
    screen(MESSAGE), screen(MESSAGE, el(2, "button", "Send"), window_key="other"),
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
    for under in (el(0, "button", "Send"), el(0, "button", ""), el(0, "text", "Send"), None):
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
    {"app": "Jumpseat", "app_id": "x.jumpseat"},
    {"dialog": "“Zoom” would like to access the microphone."},
    {"asks_permission": True},
    {"url": "https://vault.bitwarden.com/#/vault"},
]
ROUTES = [click(2), call("type", id=1, text="x", submit=True), call("press_keys", keys="return"),
          call("scroll", direction="down"), call("look", target="Go")]


@pytest.mark.parametrize("place", [PLACES[i] for i in (0, 2, 3, 5, 6, 7)], ids=lambda p: next(iter(p.values())))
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


def test_something_else_can_be_opened_from_a_blocked_place():
    notes = AppRef("Notes", "com.apple.Notes")
    opened = screen(app=notes.name, app_id=notes.app_id, window="Notes")
    r = run(FakeDesktop(screen(**PLACES[0]), {("open", "Notes"): opened}, [notes]), go_to("Notes"))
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
    ("file:///etc/passwd", True), ("/etc", True),
    ("https://example.com", False), ("localhost:3000", False)])
def test_other_addresses_in_the_address_field(text, refused):
    bar = el(1, "textfield", "Address and search bar")
    r = run(FakeDesktop(screen(bar)), call("type", id=1, text=text, submit=True), mode="nothing")
    assert (r.sent == []) == refused

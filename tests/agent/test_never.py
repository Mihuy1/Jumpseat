"""The user's own blocked apps and sites: nothing of them may reach the model or the log."""
import pytest
from fake import FakeDesktop, Watched, call, click, el, finish, go_to, last, run, screen

from openskydive.agent import approval
from openskydive.desktop import base
from openskydive.never import Never
from openskydive.types import Action, Address, AppRef, Capture, Kind

NEVER = Never(("Discord",), ("mybank.example",), "~/config.toml")
HIDDEN = [el(1, "button", "HIDDEN balance 1,234"), el(2, "textfield", "HIDDEN field", focused=True)]
BANK = {"window": "HIDDEN Bank", "url": "https://login.mybank.example/HIDDEN",
        "address": Address.WEBSITE, "dialog": "HIDDEN dialog"}
DISCORD = {"app": "Discord", "app_id": "com.hnc.Discord", "window": "HIDDEN chat"}
UNREADABLE = {"window": "HIDDEN maybe", "address": Address.UNREADABLE}
PLACES = {"site": BANK, "app": DISCORD, "unreadable": UNREADABLE}
PAGE = screen(el(1, "link", "Log in"), el(2, "textfield", "Address and search bar", focused=True),
              window="News", url="https://news.example/", address=Address.WEBSITE)


@pytest.fixture(autouse=True)
def impatient(monkeypatch):
    monkeypatch.setattr(base, "PAGE_PATIENCE", 0.05)


@pytest.fixture
def ask(runs):
    """Runs a request and checks that nothing hidden got out."""

    def ask(desktop, *answers, never=NEVER, **options):
        r = run(desktop, model=Watched(*answers), never=never, **options)
        logs = "".join(f.read_text() for f in runs.glob("*.jsonl"))
        for told in (r.model.given, logs):
            assert "HIDDEN" not in told
        assert "mybank" not in r.model.given
        return r

    return ask


def hidden(place):
    return screen(*HIDDEN, **PLACES[place])


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("answer", [
    click(1), call("type", id=2, text="x", submit=True), call("press_keys", keys="cmd+c"),
    call("scroll", direction="down"), call("look", target="balance"), finish()],
    ids=lambda a: a["tool_name"])
def test_already_in_front(ask, place, answer):
    desktop = FakeDesktop(hidden(place))
    r = ask(desktop, answer)
    assert r.sent == [] and desktop.captures == 0 and r.outcome.status in ("refused", "failed")
    assert "off limits" in r.model.given
    if answer == finish():
        assert "[never] in ~/config.toml" in r.outcome.message


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("answer, sent", [
    (click(1), ("click", "Log in")),
    (call("type", id=2, text="my b", submit=True), ("key", "return")),
    (call("press_keys", keys="cmd+2"), ("key", "cmd+2")),
    (call("scroll", direction="down"), ("scroll", "down")),
    (call("look", target="Log in"), ("click_at", 50, 60)),
    (go_to("other.example"), ("open", "https://other.example")),
], ids=lambda a: a["tool_name"] if isinstance(a, dict) else "")
def test_an_action_that_ends_up_there(ask, place, answer, sent):
    desktop = FakeDesktop(PAGE, {sent: hidden(place)})
    desktop.under = el(0, "link", "Log in")
    r = ask(desktop, last(answer), finish())
    assert r.sent[-1] == sent and len(r.model.prompts) == 2
    assert "a window that the user has blocked is in front now" in r.model.prompts[1]
    assert r.outcome.status == "unverified" and "[never] in ~/config.toml" in r.outcome.message


@pytest.mark.parametrize("answer, apps", [
    (go_to("Discord"), [AppRef("Discord", "com.hnc.Discord")]),
    (go_to("chat"), [("chat", AppRef("Chat", "x.chat", names=("Chat", "Discord")))]),
    (go_to("my bank", "https://www.mybank.example/login"), []),
    (go_to("mybank.example"), []),
    (call("type", id=2, text="mybank.example/login", submit=True), []),
])
def test_not_opened_on_request(answer, apps):
    r = run(FakeDesktop(PAGE, apps=apps), answer, never=NEVER)
    assert r.sent == [] and r.outcome.status == "refused"
    assert "on your own list" in r.outcome.message and "~/config.toml" in r.outcome.message


def test_return_in_an_address_field_that_holds_the_site():
    field = el(1, "textfield", "Address and search bar", focused=True, value="mybank.example")
    r = run(FakeDesktop(screen(field)), call("press_keys", keys="return"), never=NEVER)
    assert r.sent == [] and "on your own list" in r.outcome.message


@pytest.mark.parametrize("when", ["before", "during", "pointing"])
@pytest.mark.parametrize("place", PLACES)
def test_a_picture_is_not_sent_when_the_window_changed(runs, place, when):
    desktop = FakeDesktop(PAGE)
    desktop.under = el(0, "button", "Send HIDDEN money")

    def change():
        desktop.now = hidden(place)

    def capture(alone=False):
        assert alone  # no other window in it
        desktop.captures += 1
        if when == "during":
            change()
        return Capture(None, (0, 0), 1)

    def look():
        if when == "before":
            change()
        return call("look", target="Log in")

    desktop.capture = capture
    model_point = Watched.point

    class Slow(Watched):
        def point(self, *args, **options):
            change()
            return model_point(self, *args, **options)

    model = (Slow if when == "pointing" else Watched)(look, finish())
    r = run(desktop, model=model, never=NEVER)
    assert r.sent == r.asked == [] and "HIDDEN" not in model.given
    assert desktop.captures == (when != "before") and len(model.pictures) == (when == "pointing")
    assert "HIDDEN" not in "".join(f.read_text() for f in runs.glob("*.jsonl"))


def test_a_page_beside_another_one_counts(ask):
    both = screen(*HIDDEN, window="HIDDEN", url="https://news.example/", address=Address.WEBSITE,
                  addresses=("https://news.example/", "https://mybank.example/"))
    assert ask(FakeDesktop(both), finish()).outcome.status == "refused"


SAFARI = AppRef("Safari", "com.apple.Safari", browser=True)
CHROME = AppRef("Google Chrome", "com.google.Chrome", browser=True)


@pytest.mark.parametrize("default, opened", [(SAFARI, False), (CHROME, True)])
def test_websites_do_not_open_in_a_blocked_browser(default, opened):
    desktop = FakeDesktop(screen(app="Notes", app_id="com.apple.Notes"),
                          apps=[SAFARI, ("default browser", default)])
    r = run(desktop, go_to("a.example"), never=Never(("safari",)))
    assert (r.sent == [("open", "https://a.example")]) == opened
    assert opened or "“safari” is on your own list" in r.outcome.message


# What counts as a match


@pytest.mark.parametrize("entry, name, app_id, others, blocked", [
    ("discord", "Discord", "x", (), True), ("Discord.app", "Discord", "x", (), True),
    ("COM.HNC.discord", "Discord", "com.hnc.Discord", (), True),
    ("WhatsApp", "\u200eWhatsApp", "x", (), True),
    ("Visual Studio Code", "Code", "com.microsoft.VSCode", ("Visual Studio Code",), True),
    ("OP", "Photoshop", "com.adobe.Photoshop", (), False), ("OP", "OP Bank", "x", (), False),
    ("com.adobe", "Photoshop", "com.adobe.Photoshop", (), False),
])
def test_apps_match_whole(entry, name, app_id, others, blocked):
    obs = screen(app=name, app_id=app_id, app_names=others)
    assert bool(approval.blocked_place(obs, Never((entry,)))) == blocked


@pytest.mark.parametrize("entry, address, blocked", [
    ("mybank.example", "http://WWW.MyBank.Example.:8443/a?b#c", True),
    ("mybank.example", "https://a.login.mybank.example/", True),
    ("www.mybank.example", "https://login.mybank.example/", True),
    ("https://www.mybank.example/login", "https://mybank.example/", True),
    ("login.mybank.example", "https://mybank.example/", False),
    ("mybank.example", "https://notmybank.example/", False),
    ("mybank.example", "https://mybank.example.evil.com/", False),
    ("mybank.example", "https://mybank.example@evil.com/", False),
    ("mybank.example", "https://search.example/?q=https://mybank.example", False),
    ("mybank.example", "view-source:https://mybank.example/", True),
    ("mybank.example", "blob:https://login.mybank.example/1-2", True),
    ("mybank.example", "about:reader?url=https%3A%2F%2Fmybank.example%2F", True),
    ("mybank.example", "chrome://newtab/", False),
    ("xn--mller-kva.example", "https://MÜLLER.example/", True),
    ("mu\u0308ller.example", "https://www.xn--mller-kva.example/", True),
    ("müller.example", "https://muller.example/", False),
    ("192.168.1.1", "http://192.168.1.1/", True), ("localhost", "http://localhost:3000/", True),
])
def test_sites_match_the_host_and_what_is_under_it(entry, address, blocked):
    assert bool(Never(sites=(entry,)).site(address)) == blocked


# Addresses that can't be read


def test_a_page_that_is_only_slow_is_not_refused(monkeypatch):
    monkeypatch.setattr(base, "PAGE_PATIENCE", 1)
    looks = iter([hidden("unreadable")] * 2)
    desktop = FakeDesktop(PAGE)
    desktop.observe = lambda: next(looks, desktop.now)
    r = run(desktop, click(1), never=NEVER)
    assert r.sent == [("click", "Log in")] and "HIDDEN" not in "".join(r.model.prompts)


# The list for everyone


@pytest.mark.parametrize("never", [Never(), Never(("Terminal",), ("bitwarden.com",))])
def test_the_built_in_list_still_holds(never):
    for place in ({"app": "Terminal"}, {"app_id": "com.1password.1password"},
                  {"url": "https://vault.bitwarden.com/"}, {"addresses": ("https://bitwarden.com",)}):
        why = approval.blocked_place(screen(**place), never)
        assert why and "own list" not in why
        assert approval.blocked(Action(Kind.CLICK, id=1), screen(**place), HIDDEN[0], never=never)
    assert approval.blocked(Action(Kind.OPEN), screen(), None, AppRef("iTerm", "x"), never)


@pytest.mark.parametrize("address", [
    "chrome://password-manager/passwords", "about:logins"])
def test_the_browsers_own_passwords_are_blocked_without_a_list(ask, address):
    page = screen(*HIDDEN, window="HIDDEN", address=Address.OTHER, addresses=(address,))
    desktop = FakeDesktop(page)
    r = ask(desktop, call("look", target="balance"), never=Never())
    assert r.outcome.message == "I don’t touch password managers." and desktop.captures == 0


@pytest.mark.parametrize("address", ["chrome://settings/", "https://a.example/settings/passwords"])
def test_other_pages_are_not(address):
    page = screen(address=Address.OTHER, addresses=(address,))
    assert approval.blocked_place(page) == ""


def test_a_refusal_later_on_says_what_was_done(ask):
    desktop = FakeDesktop(PAGE, apps=[AppRef("Notes", "x.notes"), AppRef("Discord", "x.discord")])
    r = ask(desktop, go_to("Notes"), go_to("Discord"))
    assert r.outcome.status == "refused"
    assert r.outcome.message.startswith("Opened Notes. “Discord” is on your own list")

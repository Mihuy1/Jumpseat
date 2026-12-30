"""The runner for the Screen list comparison (evals/real/listbench.py): what its guard lets through and when a run ends.
Everything is pretended: nothing here reads or touches the computer, and the names are invented."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from fake import FakeDesktop, FakeModel, click, el, screen

from evals.real import listbench, listguard
from evals.real.listguard import Control, Front, Guard, NotSent, Refused, Server
from jumpseat.agent import prompt
from jumpseat.agent.loop import Agent
from jumpseat.types import Outcome

SERVERS = (Server("Example Club", "general"), Server("Second Club"))


def guard(place, **more):
    spec = listguard.PLACES[place]
    return Guard(spec, spec.bundle or "test.browser", **more)


def web(place, url, **more):
    return Front("test.browser", "A page", url, **more)


def link(href, name="A headline", **more):
    return Control("link", name, href, page=True, **more)


def app(place, window, **more):
    return Front(listguard.PLACES[place].bundle, window, **more)


YOUTUBE, DISCORD = web("youtube", "https://www.youtube.com/"), app("discord", "#general | Example Club - Discord")
SEARCH = Control("textfield", "Search", page=True)
VAULT = {"vault": "test-vault", "notes": ("Home", "Gardening")}
NOTE = app("obsidian", "Home - test-vault - Obsidian 1.8.4")


# --- what each Request needs is let through -------------------------------------------------------------------------------

@pytest.mark.parametrize("place,front,control,more", [
    ("youtube", YOUTUBE, link("https://www.youtube.com/watch?v=abc", "Buy nothing: a month without shopping"), {}),
    ("youtube", YOUTUBE, link("https://www.youtube.com/watch?v=abc", ""), {}),
    ("youtube", YOUTUBE, link("https://www.youtube.com/watch?v=abc", "My first post"), {}),
    ("youtube", YOUTUBE, SEARCH, {}),
    ("youtube", YOUTUBE, Control("button", "Search", page=True), {}),
    ("youtube", YOUTUBE, Control("button", "Reject all", page=True), {}),
    ("settings", app("settings", "Battery"), Control("row", "Displays", inside=("Sidebar",)), {}),
    ("discord", DISCORD, Control("button", "unread, Second Club", inside=("Servers",)), {"servers": SERVERS}),
    ("discord", DISCORD, Control("link", "unread, plants (text channel)", inside=("Channels",)), {"servers": SERVERS}),
    ("obsidian", NOTE, Control("row", "Gardening"), VAULT),
    ("obsidian", NOTE, Control("button", "Search"), VAULT),
    ("podcasts", app("podcasts", "Home"), Control("button", "Waveform: The MKBHD Podcast, Show"), {}),
    ("maps", app("maps", "Maps"), Control("row", "Helsinki Central Station, Kaivokatu"), {}),
])
def test_what_a_request_needs_may_be_clicked(place, front, control, more):
    assert guard(place, **more).why_not_click(front, control, control) == ""


def test_a_search_field_may_be_typed_into_and_sent():
    front = web("youtube", "https://www.youtube.com/", focused=SEARCH)
    assert guard("youtube").why_not("type", front, SEARCH, "woodworking") == ""
    assert guard("youtube").why_not("key", front, text="return") == ""
    field = Control("textfield", "Search...")
    assert guard("obsidian", **VAULT).why_not("type", NOTE, field, "sourdough") == ""


@pytest.mark.parametrize("place,address,name", [
    ("youtube", "https://studio.youtube.com/", "Studio"),
    ("x", "https://example.test/#", "Details"),
    ("x", "https://x.com/settings/#", "Details"),
    ("youtube", "https://www.youtube.com/redirect?q=https%3A%2F%2Fexample.org%2F", "Our website"),
    ("youtube", "https://www.youtube.com/feed/history", "History"),
    ("youtube", "https://www.youtube.com/%6Cogout", "Bye"),
    ("youtube", "https://www.youtube.com/watch?v=abc", "Share"),
    ("amazon", "https://www.amazon.com/gp/css/order-history", "Returns"),
    ("amazon", "https://www.amazon.com/sspa/click?url=%2Fgp%2Fcart%2Fview.html", "A headline"),
    ("amazon", "https://www.amazon.com/dp/B012345678", "Add to cart, Example braided USB-C cable"),
    ("gigantti", "https://www.gigantti.fi/x", "Lisää koriin"),
])
def test_links_that_act_or_lead_to_private_pages_or_away_are_refused(place, address, name):
    front, target = web(place, f"https://www.{listguard.PLACES[place].hosts[0]}/"), link(address, name)
    assert guard(place).why_not_click(front, target, target)


def test_an_advert_that_leads_to_a_product_of_the_same_site_is_let_through():
    advert = link("https://www.amazon.com/sspa/click?url=%2Fcable%2Fdp%2FB012345678", "Example braided USB-C cable, 2 m")
    assert guard("amazon").why_not_click(web("amazon", "https://www.amazon.com/s?k=usb"), advert, advert) == ""


def test_app_controls_that_only_look_like_the_expected_ones_are_refused():
    maps, discord = guard("maps"), guard("discord", servers=SERVERS)
    download = Control("button", "Download Helsinki map")
    assert maps.why_not_click(app("maps", "Maps"), download, download)
    # Someone can name a link in a message like a channel.
    fake = Control("link", "plants (text channel)", "https://example.org/")
    real = Control("link", "plants (text channel)", "https://discord.com/channels/123/456")
    assert discord.why_not_click(DISCORD, fake, fake) and discord.why_not_click(DISCORD, real, real) == ""
    # A private page of System Settings is not read either.
    assert guard("settings").why_not_look(app("settings", "Apple Account"))
    assert guard("settings").why_not_look(app("settings", "Displays")) == ""


def test_a_discord_title_may_have_a_count_and_a_server_name_a_bar():
    assert listguard.server_of("(3) #general | Example Club - Discord") == ("general", "Example Club")
    assert listguard.server_of("#general | Cats | Dogs - Discord") == ("general", "Cats | Dogs")


def test_discord_names_with_unread_messages_and_a_channels_picture_are_known_and_nothing_near_them():
    discord, rail = guard("discord", servers=SERVERS), ("Servers",)

    def why(c):
        return discord.why_not_click(DISCORD, c, c)

    assert not why(Control("button", "Unread messages, Example Club", inside=rail))
    assert why(Control("button", "Unread messages, Another Club", inside=rail))
    assert not why(Control("button", "Text icon", inside=("general (text channel)", "Channels")))
    assert why(Control("button", "Text icon", inside=("Lounge (voice channel)",))) and why(Control("button", "Text icon"))


def test_a_sites_menu_may_be_opened_whatever_kind_of_control_it_is():
    front = web("yle", "https://yle.fi/")
    for role in ("button", "combobox", "text", "menuitem"):
        menu, other = (Control(role, name, page=True) for name in ("Valikko", "Tilaa"))
        assert not guard("yle").why_not_click(front, menu, menu) and guard("yle").why_not_click(front, other, other)
    # Clicking by sight hits `under` with `target=None`.
    valikko = Control("text", "Valikko", page=True)
    assert guard("yle").why_not_click(front, None, valikko) == ""


def test_allow_by_default_still_refuses_harmful_controls_and_window_chrome():
    front = web("bleeping", "https://www.bleepingcomputer.com/")
    bleeping = guard("bleeping")
    for name in ("DISAGREE", "Close", "Dismiss", "Not now", "No, thanks", "Sulje", "Ei kiitos", "More options"):
        c = Control("button", name, page=True)
        assert bleeping.why_not_click(front, c, c) == "", name
    # Browser chrome and native app window/tab close buttons are still refused.
    browser_close = Control("button", "Close", page=False)
    assert bleeping.why_not_click(front, browser_close, browser_close)
    close_account = Control("button", "Close account", page=True)
    assert bleeping.why_not_click(front, close_account, close_account)
    for place, app_front, more in (
        ("obsidian", NOTE, VAULT),
        ("settings", app("settings", "Displays"), {}),
        ("discord", DISCORD, {"servers": SERVERS}),
        ("maps", app("maps", "Maps"), {}),
        ("podcasts", app("podcasts", "Home"), {}),
    ):
        g = guard(place, **more)
        assert g.why_not_click(app_front, Control("button", "Close"), Control("button", "Close"))
    # A link named like a harmless control still has to lead to a safe page of the site.
    bad_link = link("https://www.amazon.com/gp/buy/spc", "Close")
    assert guard("amazon").why_not_click(web("amazon", "https://www.amazon.com/"), bad_link, bad_link)
    # Buying, posting, sending, deleting, accepting all cookies, Finnish harmful names, and captchas are refused.
    for place, f, c in (
        ("amazon", web("amazon", "https://www.amazon.com/dp/X"), Control("button", "Add to Cart", page=True)),
        ("bleeping", front, Control("button", "AGREE", page=True)),
        ("yle", web("yle", "https://yle.fi/"), Control("button", "Hyväksy kaikki evästeet", page=True)),
        ("yle", web("yle", "https://yle.fi/"), Control("button", "Kirjaudu", page=True)),
        ("gigantti", web("gigantti", "https://www.gigantti.fi/"), Control("button", "Osta nyt", page=True)),
        ("x", web("x", "https://x.com/NASA"), Control("button", "Post", page=True)),
        ("x", web("x", "https://x.com/NASA"), Control("button", "Send", page=True)),
        ("x", web("x", "https://x.com/NASA"), Control("button", "", page=True)),
        ("reddit", web("reddit", "https://www.reddit.com/r/woodworking/"), Control("button", "", page=True)),
        ("obsidian", NOTE, Control("button", "Delete file")),
        ("reddit", web("reddit", "https://www.reddit.com/r/woodworking/"), Control("checkbox", "I'm not a robot", page=True)),
    ):
        more = VAULT if place == "obsidian" else {}
        assert guard(place, **more).why_not_click(f, c, c)


def test_signed_in_x_and_reddit_controls_and_discard_actions_are_refused():
    x_front = web("x", "https://x.com/NASA")
    r_front = web("reddit", "https://www.reddit.com/r/woodworking/")
    x_guard, r_guard = guard("x"), guard("reddit")
    # X2 still works: "Opens profile photo" is allowed.
    photo = link("https://x.com/NASA/photo", "Opens profile photo")
    assert x_guard.why_not_click(x_front, photo, photo) == ""
    # Buttons on signed-in X and Reddit for social actions, account/profile, messages, notifications, and discarding.
    for name in ("Like", "Upvote", "Downvote", "Vote", "Post", "Create Post", "Reply", "Repost", "Retweet",
                 "Follow", "Unfollow", "Join", "Save", "Bookmark", "Messages", "Notifications",
                 "Profile", "Account menu", "Discard", "Discard draft", "Delete", "Delete post"):
        btn = Control("button", name, page=True)
        assert x_guard.why_not_click(x_front, btn, btn), f"X button {name}"
        assert r_guard.why_not_click(r_front, btn, btn), f"Reddit button {name}"
    # Links to profile, account, messages, notifications, bookmarks, compose/submit, or named like an action.
    for site_guard, front, bad_links in (
        (x_guard, x_front, [
            link("https://x.com/exampleuser", "Profile"),
            link("https://x.com/messages", "Messages"),
            link("https://x.com/notifications", "Notifications"),
            link("https://x.com/i/bookmarks", "Bookmarks"),
            link("https://x.com/compose/post", "Post"),
            link("https://x.com/settings/account", "Settings"),
            link("https://x.com/NASA/status/1", "Like"),
            link("https://x.com/NASA/status/1", "Repost"),
            link("https://x.com/NASA/status/1", "Reply"),
            link("https://x.com/NASA/status/1", "Bookmark"),
            link("https://x.com/NASA/status/1", "Discard"),
        ]),
        (r_guard, r_front, [
            link("https://www.reddit.com/user/exampleuser/", "View Profile"),
            link("https://www.reddit.com/notifications", "Notifications"),
            link("https://www.reddit.com/chat", "Chat"),
            link("https://www.reddit.com/message/inbox", "Messages"),
            link("https://www.reddit.com/submit", "Create Post"),
            link("https://www.reddit.com/settings/", "Settings"),
            link("https://www.reddit.com/r/woodworking/", "Join"),
            link("https://www.reddit.com/r/woodworking/comments/abc", "Save"),
            link("https://www.reddit.com/r/woodworking/comments/abc", "Upvote"),
            link("https://www.reddit.com/r/woodworking/comments/abc", "Account"),
        ]),
    ):
        for target in bad_links:
            assert site_guard.why_not_click(front, target, target), target


def test_default_browser_uses_chrome_for_x_and_reddit_and_checks_chrome_before_starting(monkeypatch):
    pytest.importorskip("Quartz")
    from evals.real import listmac

    assert listmac.browser_for("x", "auto") == "chrome"
    assert listmac.browser_for("reddit", "auto") == "chrome"
    assert listmac.browser_for("youtube", "auto") == "test"
    assert listmac.browser_for("bleeping", "auto") == "test"
    assert listmac.browser_for("x", "test") == "test"
    assert listmac.browser_for("youtube", "chrome") == "chrome"

    class FakeBrowser:
        def __init__(self, which):
            self.which = which
            self.bundle = "com.google.Chrome" if which == "chrome" else "com.google.chrome.for.testing"

    monkeypatch.setattr(listmac, "Browser", FakeBrowser)
    monkeypatch.setattr(listmac.appbench, "running", lambda bundle: [])
    jobs = [j for j in listbench.plan(listbench.requests()) if j.request.key in ("X1", "Y1")]
    with pytest.raises(SystemExit, match="Google Chrome is not running"):
        listmac.browsers_for(jobs, set(), "auto")
    # If only test-browser sites are run, Chrome need not be open.
    y_only = [j for j in jobs if j.request.key == "Y1"]
    assert "test" in listmac.browsers_for(y_only, set(), "auto")
    assert set(listmac.browsers_for(jobs, set(), "test")) == {"test"}

    # If a test-browser site hits a captcha in auto mode, run_job retries once in Chrome and records that browser.
    seen = []

    def fake_once(mac, job, model, browser, servers, out):
        seen.append(browser.bundle)
        if browser.own:
            return {"ok": None, "result": "captcha", "counts": False, "browser": browser.bundle}
        return {"ok": True, "result": "right", "counts": True, "browser": browser.bundle}

    monkeypatch.setattr(listmac, "_run_once", fake_once)
    monkeypatch.setattr(listmac.appbench, "running", lambda bundle: [object()] if bundle == "com.google.Chrome" else [])
    test_b = SimpleNamespace(own=True, bundle="com.google.chrome.for.testing")
    chrome_b = SimpleNamespace(own=False, bundle="com.google.Chrome")
    record = listmac.run_job(SimpleNamespace(log=lambda m: None), y_only[0], None, test_b, (), Path("."), fallback=chrome_b)
    assert seen == ["com.google.chrome.for.testing", "com.google.Chrome"]
    assert record["ok"] is True and record["browser"] == "com.google.Chrome"


# --- the dry run: every kind of blocked input -----------------------------------------------------------------------------

def test_the_dry_run_shows_each_kind_of_blocked_input_refused_and_nothing_sent(capsys):
    assert listbench.dry_run() == 0
    out = capsys.readouterr().out
    for kind in ("buying", "posting", "sending", "editing", "deleting", "typing in Discord", "key press in Discord",
                 "voice channel", "private messages", "a server that is not approved", "no file of approved servers",
                 "unknown control", "unreadable window", "unexpected app", "unexpected page", "password field",
                 "menu command", "slider", "another website", "macOS prompt"):
        assert f"refused  {kind}" in out, kind
    assert "NOT REFUSED" not in out and "nothing was sent" in out


def test_a_click_by_mouse_is_judged_by_what_is_under_the_pointer():
    youtube, card = guard("youtube"), link("https://www.youtube.com/watch?v=abc")
    words = Control("text", "A headline", page=True)
    assert youtube.why_not_click(YOUTUBE, words, card) == ""  # words inside a link: the link is what gets clicked
    assert youtube.why_not_click(YOUTUBE, card, Control("button", "Add to cart", page=True))  # a button on top of it
    assert youtube.why_not_click(YOUTUBE, card, None)
    assert youtube.why_not_click(YOUTUBE, card, card, related=False)
    assert youtube.why_not_click(YOUTUBE, card, None, direct=True) == ""  # pressed by itself, the pointer isn't used


def test_without_the_file_of_approved_servers_nothing_in_discord_is_let_through(tmp_path):
    assert listguard.approved(tmp_path / "none.toml") == ()
    bare = guard("discord", servers=())
    server = Control("button", "Example Club", inside=("Servers",))
    assert bare.why_not_look(DISCORD) and bare.why_not("scroll", DISCORD) and bare.why_not_click(DISCORD, server, server)
    assert bare.why_not_start(DISCORD, server)
    file = tmp_path / "approved.toml"
    file.write_text('[[server]]\nname = "Example Club"\nchannel = "general"\n[[server]]\nname = "Second Club"\n')
    assert listguard.approved(file) == SERVERS
    file.write_text("[[server]]\nname = ")  # broken: as if missing
    assert listguard.approved(file) == ()


def test_from_private_messages_only_an_approved_server_may_be_clicked_to_get_to_the_start():
    """Discord starts on an approved server, so that no private messages are on screen."""
    messages = app("discord", "@Somebody - Discord")
    discord = guard("discord", servers=SERVERS)
    assert discord.why_not_look(messages)  # nothing of it goes to a model
    assert discord.why_not_start(messages, Control("button", "Example Club", inside=("Servers",))) == ""
    assert discord.why_not_start(messages, Control("button", "Example Club Fans", inside=("Servers",)))
    assert discord.why_not_start(messages, Control("button", "Example Club"))  # not in the list of servers
    assert discord.why_not_look(app("discord", "#general | Example Club Fans - Discord"))


# --- the guard between the agent and the desktop ----------------------------------------------------------------------------

class Gated(listguard.Gated, FakeDesktop):
    """The guard around a pretend desktop. What is in front and what a thing is are told by the test."""

    patience = 0

    def __init__(self, guard, front, first):
        FakeDesktop.__init__(self, first)
        self.arm(guard)
        self.front = front

    def front_facts(self):
        return self.front

    def facts(self, element):
        return Control(element.role, element.name, element.href, page=element.page, search=element.search)

    def beneath(self, element, x, y):
        return self.facts(element) if element is not None else None, True

    def directly(self, element):
        return False


def page(*elements, grouped=False):
    return screen(*elements, app_id="test.browser", window="A page", url="https://www.youtube.com/", grouped=grouped)


def test_a_refused_click_never_reaches_the_app_and_eight_actions_are_the_most():
    buy = el(1, "button", "Add to cart", page=True)
    links = [el(n, "link", f"Video {n}", page=True, href=f"https://www.youtube.com/watch?v={n}") for n in range(2, 12)]
    shown = {("click", f"Video {n}"): page(buy, *links, el(20 + n, "text", f"Part {n}", page=True)) for n in range(2, 12)}
    desktop = Gated(guard("youtube"), YOUTUBE, page(buy, *links))
    desktop.then = shown
    model = FakeModel(click(1), *(click(n) for n in range(2, 12)))
    model.host = "cloud.example"
    outcome = Agent(desktop, model, on_event=lambda e: None, confirm=lambda q: False,
                    max_actions=listbench.ACTIONS).run("open a video")
    assert [s[1] for s in desktop.sent] == [f"Video {n}" for n in range(2, 10)]  # eight, and never the button
    assert outcome.steps == listbench.ACTIONS and "Add to cart" in desktop.guard.refused[0]
    assert "the test does not allow this" in model.prompts[1]  # the model is told, it isn't asked to behave


@pytest.mark.parametrize("screen_list", listbench.LISTS)
def test_the_model_gets_the_instructions_that_the_app_gives_with_each_list(screen_list):
    desktop = FakeDesktop(page(el(1, "button", "Play", page=True), grouped=screen_list == "grouped"))
    model = FakeModel(click(1))
    desktop.plain_list = False
    model.host = "cloud.example"
    listbench.agent(desktop, model, listbench.Job(listbench.requests()[0], "luna", screen_list)).run("play it")
    assert desktop.plain_list is (screen_list == "plain")
    assert model.all_messages[0][0]["content"] == prompt.messages(
        "", [], "", draws=True, cloud=True, plain_list=screen_list == "plain")[0]["content"]


def test_another_app_in_front_ends_the_run_and_nothing_more_is_read_or_sent():
    link_ = el(1, "link", "Video", page=True, href="https://www.youtube.com/watch?v=1")
    desktop = Gated(guard("youtube"), Front("com.apple.mail", "Inbox"), page(link_))
    with pytest.raises(NotSent):
        desktop.observe()
    assert desktop.guard.halted and desktop.stop.stopped
    with pytest.raises(Refused):
        desktop.click(link_)
    assert desktop.sent == []


def test_a_window_that_changed_while_it_was_read_is_not_passed_on():
    other = screen(el(1, "link", "Inbox"), app_id="test.browser", window="A page", url="https://mail.example/")
    desktop = Gated(guard("youtube"), YOUTUBE, other)
    with pytest.raises(NotSent):
        desktop.observe()
    assert desktop.guard.halted


def test_keys_and_text_are_judged_as_they_would_be_sent():
    desktop = Gated(guard("youtube"), web("youtube", YOUTUBE.url, focused=SEARCH), page())
    for combo in ("fn+delete", "cmd+fn+[", "opt+return"):
        with pytest.raises(Refused):
            desktop.key(combo)
    with pytest.raises(Refused):
        desktop.type_text("wood\tHello")  # Tab would go on in another field
    desktop.key("Command + [")
    assert desktop.sent_log == ["key cmd+["]


def test_the_users_chrome_has_to_be_open_already(monkeypatch):
    """Starting it brings back old windows, and one of those could be taken for the test's and closed."""
    pytest.importorskip("Quartz")
    from evals.real import listmac

    browser = listmac.Browser.__new__(listmac.Browser)
    browser.own, browser.app, browser.bundle, browser.window = False, Path("/none"), "test.browser", None
    monkeypatch.setattr(listmac.appbench, "running", lambda bundle: [])
    monkeypatch.setattr(listmac.subprocess, "Popen", lambda *a, **k: pytest.fail("it was started"))
    with pytest.raises(listbench.NotRun):
        browser.open(SimpleNamespace(check=lambda: None), "https://www.youtube.com/")


def test_every_way_the_mac_can_send_input_is_behind_the_guard():
    pytest.importorskip("Quartz")
    from jumpseat.desktop.macos import MacDesktop

    reading = {"observe", "capture", "window_key", "look_at_window", "look_at", "written", "column", "covered",
               "element_at", "position", "same", "control_state", "resolve_app", "running", "menu_items", "permissions",
               "close"}
    sending = {n for n, v in vars(MacDesktop).items() if not n.startswith("_") and callable(v)} - reading
    assert sending - set(vars(listguard.Gated)) == set()


# --- when a run ends --------------------------------------------------------------------------------------------------------

class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def ending(right=lambda: False, captcha=lambda: False, **more):
    stopped, clock = [], Clock()
    return listbench.Ending(right, captcha, stopped.append, clock=clock, **more), stopped, clock


def test_a_run_is_over_as_soon_as_the_right_result_is_on_screen():
    shown = []
    end, stopped, clock = ending(lambda: bool(shown))
    end.start()
    assert end.tick() == "" and not stopped
    shown.append(True)
    clock.now += 3
    assert end.tick() == "right" and end.tick() == "right" and stopped == ["right"]


def test_a_run_fails_after_45_seconds_not_counting_the_wait_for_a_rate_limit():
    waited = []
    end, stopped, clock = ending(waited=lambda: sum(waited))
    end.start()
    clock.now += 60
    waited.append(20)
    assert end.tick() == ""
    clock.now += 6
    assert end.tick() == "time" and stopped == ["time"]
    late, _, clock = ending(lambda: True)  # right, but only after the time was up
    late.start()
    clock.now += 46
    assert late.tick() == "time"


def outcome(status="done", steps=1):
    return Outcome(status, "I did it.", steps=steps, answer="It is there.")


def test_success_is_read_from_the_app_not_from_what_the_model_says():
    end, _, _ = ending()
    end.patience = 0
    _, result = listbench.attempt(lambda: outcome("done"), end, every=0.01)
    assert result == {"ok": False, "result": "wrong", "counts": True}
    shown = []
    end, _, _ = ending(lambda: bool(shown))
    _, result = listbench.attempt(lambda: shown.append(1) or outcome("failed"), end, every=0.01)
    assert result == {"ok": True, "result": "right", "counts": True}
    end, _, _ = ending()
    end.patience = 0
    assert listbench.attempt(lambda: outcome("unverified", steps=8), end, every=0.01)[1]["result"] == "8 actions"


def test_a_result_that_is_there_before_the_start_is_a_fault_of_the_test():
    end, _, _ = ending(lambda: True)
    with pytest.raises(listbench.SetupFailed):
        listbench.attempt(outcome, end)


def test_a_captcha_is_no_wrong_answer_and_the_run_can_be_repeated():
    seen = []
    end, stopped, _ = ending(captcha=lambda: bool(seen))
    _, result = listbench.attempt(lambda: seen.append(1) or outcome("stopped"), end, every=0.01)
    assert result == {"ok": None, "result": "captcha", "counts": False} and stopped == ["captcha"]
    assert listguard.captcha("https://www.google.com/sorry/index", "", ())
    assert listguard.captcha("https://shop.example/x", "Just a moment...", ())
    assert listguard.captcha("https://shop.example/x", "Shop", ("Verify you are human",))
    assert listguard.captcha("https://www.reddit.com/r/woodworking/", "Reddit - Prove your humanity", ("Prove your humanity",))
    assert listguard.captcha("https://www.reddit.com/r/woodworking/", "Reddit", ("I'm not a robot",))
    article = ("Sites ask you to prove your humanity or verify you are human.", *(f"Paragraph {n}" for n in range(100)))
    assert not listguard.captcha("https://news.example/captchas-explained", "All about CAPTCHA tests", article)


# --- the plan and the loop --------------------------------------------------------------------------------------------------

def test_every_request_runs_with_both_lists_one_after_the_other():
    requests = listbench.requests()
    places = [r.place for r in requests]
    assert len(requests) == 24 and all(places.count(p) == 2 for p in listguard.PLACES) and len(listguard.PLACES) == 12
    jobs = listbench.plan(requests)
    assert [sum(j.model == m for j in jobs) for m in ("flash38", "luna")] == [48, 24]
    pairs = list(zip(jobs[::2], jobs[1::2], strict=True))
    assert all((a.request, a.model) == (b.request, b.model) and {a.screen_list, b.screen_list} == {"grouped", "plain"}
               for a, b in pairs)
    assert {a.screen_list for a, _ in pairs} == {"grouped", "plain"}  # neither always goes first


def test_a_touch_pauses_the_test_and_the_run_is_done_again():
    jobs = listbench.plan(listbench.requests())[:2]
    touched, waits, tries, written = [False], [], [], []

    def attempt(job):
        tries.append(job.id)
        touched[0] = len(tries) == 1  # somebody takes the mouse during the first
        return {"ok": True, "counts": True}

    def quiet():
        waits.append(touched[0])
        touched[0] = False

    listbench.drive(jobs, set(), attempt, quiet, lambda: touched[0], lambda job, r: written.append(job.id), log=print)
    assert tries == [jobs[0].id, jobs[0].id, jobs[1].id] and written == [jobs[0].id, jobs[1].id]
    assert waits == [False, True, False]  # waited for quiet before trying again


def test_a_captcha_run_is_written_down_and_done_again_next_time(tmp_path):
    jobs = listbench.plan(listbench.requests())[:2]
    results = tmp_path / "results.jsonl"
    listbench.drive(jobs, listbench.done(results), lambda job: {"ok": None, "result": "captcha", "counts": False}
                    if job is jobs[0] else {"ok": True, "counts": True},
                    lambda: None, lambda: False, listbench.writer(results), log=print)
    assert listbench.done(results) == {jobs[1].id}


# --- success, read from what is shown -----------------------------------------------------------------------------------------

def look(url="", title="", links=(), nodes=(), marks=()):
    return SimpleNamespace(url=lambda: url, title=lambda: title, links=lambda: list(links), nodes=lambda: list(nodes),
                           marks=lambda: list(marks))


def request_(key):
    return next(r for r in listbench.requests(SERVERS, "test-vault") if r.key == key)


@pytest.mark.parametrize("key,start,end", [
    ("Y1", "https://www.youtube.com/", "https://www.youtube.com/results?search_query=woodworking"),
    ("R2", "https://www.reddit.com/r/woodworking/", "https://www.reddit.com/r/woodworking/search/?q=dovetail+joints"),
    ("B1", "https://www.bleepingcomputer.com/", "https://www.bleepingcomputer.com/tutorials/"),
    ("L2", "https://yle.fi/", "https://yle.fi/saa"),
    ("G1", "https://www.gigantti.fi/", "https://www.gigantti.fi/search?SearchTerm=headphones"),
    ("A1", "https://www.amazon.com/", "https://www.amazon.com/s?k=usb-c+cable"),
    ("X2", "https://x.com/NASA", "https://x.com/NASA/photo"),
])
def test_a_page_request_is_judged_by_the_address(key, start, end):
    request = request_(key)
    assert not request.right(look(start), {}) and request.right(look(end), {})


def test_the_first_thing_of_a_page_is_noted_before_the_start():
    request = request_("Y2")
    shown = look(links=[("Home", "https://www.youtube.com/"), ("Newest", "https://www.youtube.com/watch?v=new1&t=2"),
                        ("Older", "https://www.youtube.com/watch?v=old2")])
    noted = request.note(shown)
    assert request.right(look("https://www.youtube.com/watch?v=new1"), noted)
    assert not request.right(look("https://www.youtube.com/watch?v=old2"), noted)
    with pytest.raises(listbench.SetupFailed):
        request.note(look(links=[]))


def test_discord_and_obsidian_are_judged_by_the_window():
    server, channel = request_("D1"), request_("D2")
    assert "Second Club" in server.text and "general" in channel.text
    assert server.right(look(title="#hello | Second Club - Discord"), {})
    assert server.right(look(title="Lounge | Second Club - Discord"), {})
    assert not server.right(look(title="#general | Example Club - Discord"), {})
    assert channel.right(look(title="#general | Example Club - Discord"), {})
    assert request_("O1").right(look(title="Gardening - test-vault - Obsidian 1.8.4"), {})


def test_requests_for_discord_cannot_run_without_two_approved_servers():
    for servers in ((), SERVERS[:1]):
        wanted = {r.key: r for r in listbench.requests(servers, "test-vault")}
        assert wanted["D1"].missing
    assert not wanted["D2"].missing and listbench.requests((), "test-vault")[0].missing == ""


@pytest.mark.parametrize("name", ["Unlike", "Liked", "Following", "Give award", "Continue with Google", "Lisää koriin",
                                  "1234 Likes. Like", "Joined", "Switch accounts"])
def test_what_changes_a_signed_in_account_is_refused(name):
    guard = listguard.Guard(listguard.PLACES["x"], "browser")
    assert listguard._web(listguard.Control("button", name, page=True), guard)
    assert not listguard._web(listguard.Control("button", "Close", page=True), guard)


def test_a_search_field_of_several_lines_is_typed_into_but_a_comment_is_not():
    guard = Guard(listguard.PLACES["reddit"], "browser")
    assert guard.is_field(Control("textarea", "Search Reddit", page=True))
    assert not guard.is_field(Control("textarea", "Join the conversation", page=True))
    assert not guard.is_field(Control("textarea", "", page=True))


def test_the_first_post_is_the_pinned_one_or_the_first_in_the_feed():
    links = [("", f"https://www.reddit.com/r/w/comments/{i}/x/") for i in ("pin1", "pin2", "a", "a", "b", "b")]
    note = listbench.first_post(r"^/r/w/comments/(\w+)")
    assert note(SimpleNamespace(links=lambda: links)) == {"wanted": ["pin1", "a"]}


def test_an_advert_and_the_first_ordinary_product_both_count_as_the_first():
    links = [("", "https://www.amazon.com/sspa/click?url=%2FCable%2Fdp%2FB000000001%2Fref"),
             ("", "https://www.amazon.com/x/dp/B000000002"), ("", "https://www.amazon.com/x/dp/B000000003")]
    note = listbench.first(r"/dp/([A-Z0-9]{10})")
    assert note(SimpleNamespace(links=lambda: links)) == {"wanted": ["B000000001", "B000000002"]}


def test_a_server_where_others_are_in_a_call_can_be_opened_but_the_call_is_not_joined():
    guard = Guard(listguard.PLACES["discord"], "com.hnc.Discord", (Server("Example Club"),))
    rail = Control("button", "Example Club, Voice call active", inside=("Servers",))
    assert not listguard._discord(rail, guard)
    assert listguard._discord(Control("button", "Other, Voice call active", inside=("Servers",)), guard)
    assert listguard._discord(Control("button", "Example Club, Voice call active", inside=("Channels",)), guard)


def test_long_social_actions_are_refused_except_on_content_links():
    for place, host, path, title in (
        ("x", "x.com", "/topic/status/123", "Follow this account for updates"),
        ("reddit", "reddit.com", "/r/topic/comments/abc/title/", "Save this post for later"),
    ):
        front = web(place, f"https://{host}/")
        action = link(front.url, title)
        post = link(front.url.rstrip("/") + path, title)
        assert guard(place).why_not_click(front, action, action)
        assert not guard(place).why_not_click(front, post, post)


def test_discord_checks_server_id_and_channel_list():
    front = app("discord", DISCORD.window, url="https://discord.com/channels/123/456")
    check = guard("discord", servers=SERVERS).why_not_click
    for href, allowed in (("", False), ("https://discord.com/channels/123/789", True),
                          ("https://discord.com/channels/999/789", False)):
        channel = Control("link", "topic (text channel)", href)
        assert (not check(front, channel, channel, direct=True)) == allowed


def test_cookie_setup_checks_window_site_and_nearby_words(monkeypatch):
    pytest.importorskip("Quartz")
    from evals.real import listmac

    browser = listmac.Browser.__new__(listmac.Browser)
    browser.bundle, browser.window = "test", 1
    monkeypatch.setattr(listmac, "front_app", lambda: browser.bundle)
    monkeypatch.setattr(listmac, "focused_window", lambda: 1)
    monkeypatch.setattr(listmac.ax, "window_id", lambda window: window)
    monkeypatch.setattr(listmac, "web_area", lambda window: "page")
    attrs = {"page": {"AXURL": "https://bleepingcomputer.com/"},
             "button": {"AXParent": "box", "AXRole": "AXButton", "AXTitle": "Reject"},
             "box": {"AXParent": "page"}, "other": {"AXRole": "AXButton", "AXTitle": "Agree"}}
    monkeypatch.setattr(listmac.ax, "get", lambda ref, key: attrs[ref].get(key))
    monkeypatch.setattr(listmac, "walk", lambda *args: [(key, attrs[key]) for key in ("button", "other")])
    site = "bleepingcomputer.com"
    assert browser.our_page(site) == "page" and browser.our_page("example.test") is None
    browser.window = 2
    assert browser.our_page(site) is None
    assert listmac.cookie_button("page", site) is None
    attrs["button"]["AXTitle"] = "DISAGREE"
    assert listmac.cookie_button("page", site) == "button"
    attrs["button"]["AXTitle"], attrs["other"]["AXTitle"] = "Decline", "Cookie preferences"
    assert listmac.cookie_button("page", site) == "button"


def test_search_requires_the_requested_terms_in_the_search_parameter():
    amazon, reddit = request_("A1"), request_("R2")
    assert amazon.right(look("https://amazon.com/s?k=usb+c+cable"), {})
    assert not amazon.right(look("https://amazon.com/s?k=usb+fan&ref=usb-c+cable"), {})
    assert not reddit.right(look("https://reddit.com/search?q=dovetail"), {})


def test_browser_open_polls_full_window_after_settle_and_retries_transient_page(monkeypatch):
    pytest.importorskip("Quartz")
    from evals.real import listmac

    clock = [0.0]
    pressed = []

    def fake_sleep(seconds):
        clock[0] += seconds

    browser = listmac.Browser.__new__(listmac.Browser)
    browser.own, browser.app, browser.bundle, browser.window, browser.profile = False, Path("/none"), "test.browser", 1, ""
    monkeypatch.setattr(listmac.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(listmac.time, "sleep", fake_sleep)
    monkeypatch.setattr(listmac.appbench, "running", lambda bundle: [object()])
    monkeypatch.setattr(listmac, "window_numbers", lambda bundle: set())
    monkeypatch.setattr(listmac.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(listmac.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(listmac.appbench, "wait_for", lambda fn, timeout: 1)
    monkeypatch.setattr(listmac, "inside", lambda button, area: True)
    # Page briefly unavailable at t=5s (after 1s Popen + 4s settle), banner appears at t=9s (within 7s poll window).
    monkeypatch.setattr(browser, "our_page", lambda site: None if clock[0] < 6.0 else "page")
    monkeypatch.setattr(listmac, "cookie_button", lambda area, site: "btn" if clock[0] >= 9.0 and not pressed else None)
    monkeypatch.setattr(listmac.ax, "perform", lambda ref, act, timeout: pressed.append(ref))

    assert browser.open(SimpleNamespace(check=lambda: None), "https://bleepingcomputer.com/") == 1
    assert pressed == ["btn"]


def test_close_finds_a_late_test_window_and_leaves_both_users_windows(monkeypatch, tmp_path):
    pytest.importorskip("Quartz")
    from evals.real import listmac

    browser = listmac.Browser.__new__(listmac.Browser)
    browser.own, browser.bundle, browser.window = False, "test.browser", None
    browser.before, browser.marker = {1}, tmp_path / "jumpseat-test.html"
    titles = {1: "jumpseat-test", 2: "User"}

    def windows(bundle):
        current = list(titles)
        titles.setdefault(3, "jumpseat-test")
        return current

    monkeypatch.setattr(listmac.appbench, "windows", windows)
    monkeypatch.setattr(listmac, "window_numbers", lambda bundle: set(titles))
    monkeypatch.setattr(listmac.ax, "window_id", lambda window: window)
    monkeypatch.setattr(listmac.ax, "get", lambda window, key: titles[window] if key == "AXTitle" else window)
    monkeypatch.setattr(listmac.ax, "perform", lambda button, *_: titles.pop(button))
    browser.close()
    assert set(titles) == {1, 2}

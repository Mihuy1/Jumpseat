import json
import threading
import time

import pytest
from fake import FakeDesktop, FakeModel, Watched, call, click, el, finish, go_to, last, run, screen

from openskydive.agent import loop
from openskydive.agent.loop import Agent
from openskydive.agent.prompt import SYSTEM, SYSTEM_CLOUD, SYSTEM_DRAWS, schema
from openskydive.desktop import base
from openskydive.types import (
    Address,
    AppRef,
    Area,
    Column,
    DesktopError,
    Passage,
    Paused,
    Rect,
    Stopped,
    StopToken,
    Uncertain,
)

LIST = screen(el(1, "link", "First video"), el(2, "button", "Like"))
VIDEO = screen(el(1, "button", "Pause"), window="First video")


def test_one_action_then_finish_says_what_was_done():
    r = run(FakeDesktop(LIST, {("click", "First video"): VIDEO}), click(1), finish(),
            request="click on the furst video")
    assert r.sent == [("click", "First video")]
    assert (r.outcome.status, r.outcome.message) == ("done", "Clicked “First video”.")
    assert "furst video" in r.model.prompts[0]  # the user's own words
    assert "Clicked “First video”. Result: the window shows “First video” now" in r.model.prompts[1]
    assert [e.kind for e in r.events] == ["status", "action", "highlight", "status"]


def test_only_ids_on_the_list_can_be_answered():
    r = run(FakeDesktop(LIST), click(7))
    choices = r.model.schemas[0]["properties"]["tool_call"]["anyOf"]
    assert choices[0]["properties"]["id"] == {"enum": [1, 2]}
    assert r.outcome.status == "failed" and r.sent == []


def test_the_same_action_is_not_repeated_on_an_unchanged_screen():
    r = run(FakeDesktop(LIST), click(2), click(2), click(2))
    assert r.sent == [("click", "Like")]
    assert r.outcome.status == "unverified" and "Nothing changed" in r.outcome.message


def test_finishing_without_a_visible_change_is_not_called_done():
    r = run(FakeDesktop(LIST), click(2), finish())
    assert r.outcome.status == "unverified" and "could not see" in r.outcome.message


def test_time_limit():
    r = run(FakeDesktop(LIST), click(1), max_seconds=-1)
    assert r.sent == [] and "too long" in r.outcome.message


def test_a_failed_action_is_told_and_another_way_is_tried():
    desktop = FakeDesktop(LIST, {("click", "First video"): VIDEO})
    original = desktop.click

    def click_once(element):
        desktop.click = original
        raise DesktopError("it moved")

    desktop.click = click_once
    r = run(desktop, click(1), click(1), finish())
    assert "nothing was done: it moved" in r.model.prompts[1]
    assert r.outcome.message == "Clicked “First video”."


def test_an_unclear_result_is_told():
    def unclear():
        raise Uncertain("no answer from the app")

    r = run(FakeDesktop(LIST, {("click", "Like"): unclear}), click(2), finish())
    assert "unclear: no answer" in r.model.prompts[1] and r.outcome.status == "unverified"


def test_dry_run_sends_nothing():
    r = run(FakeDesktop(LIST), click(1), dry_run=True)
    assert r.sent == [] and "Click “First video”" in r.outcome.message


def test_a_question_ends_the_request():
    r = run(FakeDesktop(LIST), call("ask", question="Which one?"))
    assert (r.outcome.status, r.outcome.message) == ("needs_user", "Which one?")


# Ending with the action

def test_the_last_action_ends_the_request_without_another_look():
    r = run(FakeDesktop(LIST, {("click", "First video"): VIDEO}), last(click(1)))
    assert (r.outcome.status, r.outcome.message) == ("done", "Clicked “First video”.")
    assert len(r.model.prompts) == 1


def test_a_cookie_banner_first_and_two_steps():
    banner = screen(el(1, "button", "Accept"), el(2, "link", "First video"))
    r = run(FakeDesktop(banner, {("click", "Accept"): LIST, ("click", "First video"): VIDEO}),
            click(1), last(click(1)))
    assert r.sent == [("click", "Accept"), ("click", "First video")] and len(r.model.prompts) == 2
    assert r.outcome.message == "Clicked “Accept”, then clicked “First video”."


FIELD = screen(el(1, "textfield", "Search"), el(2, "button", "Like"))
FOCUSED = screen(el(1, "textfield", "Search", focused=True), el(2, "button", "Like"), el(3, "row", "Recent"))
TYPED = screen(el(1, "textfield", "Search", value="cats", focused=True), el(2, "button", "Like"))
SUGGESTED = screen(*TYPED.elements, el(3, "row", "cats and dogs"))
LIKED = screen(el(1, "textfield", "Search"), el(2, "button", "Like", focused=True))
UNLOCK = screen(el(1, "button", "Allow"), app="SecurityAgent", app_id="com.apple.SecurityAgent")


@pytest.mark.parametrize("action, sent, after", [
    (click(2), ("click", "Like"), None),  # nothing changed
    (click(2), ("click", "Like"), LIKED),  # only the keyboard is somewhere else
    (click(2), ("click", "Like"), screen(el(1, "button", "OK"), dialog="Sign in to like this")),
    (click(2), ("click", "Like"), UNLOCK),
    (click(1), ("click", "Search"), FOCUSED),
    (call("type", id=1, text="cats", submit=False), ("set_text", "Search", "cats"), SUGGESTED),
    (call("type", id=1, text="cats", submit=True), ("set_text", "Search", "cats"), TYPED),  # Return did nothing
    (call("look", target="play"), ("click_at", 50, 60), VIDEO),
])
def test_looks_again_when_the_last_action_may_not_have_been_enough(action, sent, after):
    r = run(FakeDesktop(FIELD, {sent: after}), last(action), finish())
    assert r.sent[0] == sent and len(r.model.prompts) == 2


@pytest.mark.parametrize("request_text, looks", [
    ("Can you open up Reddit, please?", 1), ("open the first post on Reddit", 2), ("go to Reddit and log in", 2),
])
def test_opening_a_site_completes_only_a_request_for_that(request_text, looks):
    reddit = screen(el(1, "link", "First post"), window="Reddit")
    r = run(FakeDesktop(LIST, {("open", "https://reddit.com"): reddit}), last(go_to("Reddit")), finish(),
            request=request_text)
    assert len(r.model.prompts) == looks and r.outcome.status == "done"
    assert '"request_complete": true' not in r.model.prompts[-1]  # it would believe itself


def test_looks_again_when_it_is_unclear_whether_the_last_action_worked():
    def unclear():
        desktop.now = VIDEO
        raise Uncertain("no answer from the app")

    desktop = FakeDesktop(LIST, {("click", "First video"): unclear})
    assert len(run(desktop, last(click(1)), finish()).model.prompts) == 2


def test_looks_again_when_the_last_action_was_interrupted():
    def interrupted():
        desktop.now = VIDEO
        desktop.stop.pause(0.03)
        desktop.stop.check()

    desktop = FakeDesktop(LIST, {("click", "First video"): interrupted})
    assert len(run(desktop, last(click(1)), finish()).model.prompts) == 2


def test_a_search_that_shows_results_ends():
    results = screen(el(1, "link", "Cats, a history"), window="cats - Search")
    r = run(FakeDesktop(FIELD, {("key", "return"): results}), last(call("type", id=1, text="cats", submit=True)))
    assert r.outcome.status == "done" and len(r.model.prompts) == 1


# Typing

def test_typing_with_return():
    r = run(FakeDesktop(screen(el(1, "textfield", "Search"))),
            call("type", id=1, text="cats", submit=True))
    assert r.sent == [("set_text", "Search", "cats"), ("key", "return")] and r.asked == []


def test_a_longer_text_is_added_to_not_replaced():
    r = run(FakeDesktop(screen(el(1, "textarea", "Body", value="Dear Anna"))),
            call("type", id=1, text="hello", submit=False))
    assert r.sent == [("click", "Body"), ("type_text", "hello")]


def typed(field, existing=None, text="dogs", submit=True, **options):
    said = call("type", id=1, text=text, submit=submit) | ({"existing": existing} if existing else {})
    return run(FakeDesktop(screen(field)), said, **options)


SEARCH = [el(1, "textarea", "Etsi", value="old cats", search=True), el(1, "textarea", "Search", value="old cats")]


@pytest.mark.parametrize("field", SEARCH)
@pytest.mark.parametrize("existing", [None, "replace", "nonsense"])
def test_a_new_search_replaces_the_old_one_also_in_a_larger_box(field, existing):
    r = typed(field, existing)
    assert r.sent == [("set_text", field.name, "dogs"), ("key", "return")] and r.asked == []


def test_the_model_may_add_to_a_field_but_not_to_an_address():
    r = typed(el(1, "textfield", "Title", value="Cats"), "add", " and dogs", submit=False)
    assert r.sent == [("click", "Title"), ("type_text", " and dogs")]
    desktop = FakeDesktop(screen(el(1, "textarea", "Body", value="Dear Anna")))
    run(desktop, call("type", id=1, existing="add", text=" hello", submit=False))
    assert desktop.caret == "Body"  # the click before it lands in the middle of the text
    r = typed(el(1, "textfield", "Address and search bar", value="cats.test"), "add")
    assert r.sent[0][0] == "set_text"


def test_what_somebody_wrote_is_only_replaced_after_a_yes():
    body = el(1, "textarea", "Body", value="Dear Anna")
    r = typed(body, "replace", submit=False)
    assert r.sent == [("set_text", "Body", "dogs")] and "replaces what is already written" in r.asked[0]
    assert typed(body, "replace", allow=False).sent == []
    assert typed(body, "add", submit=False).asked == [] == typed(body, "replace", "Dear Anna, hello", submit=False).asked


def test_a_mix_of_old_and_new_text_is_never_sent():
    desktop = FakeDesktop(screen(el(1, "textfield", "Search", value="cats")))

    def mixed():
        raise Uncertain("the old text is in it")

    desktop.then = {("set_text", "Search", "dogs"): mixed}
    r = run(desktop, call("type", id=1, text="dogs", submit=True))
    assert r.sent == [("set_text", "Search", "dogs")] and "did not press Return" in r.model.prompts[1]


def test_only_a_cloud_model_is_asked_what_happens_to_the_old_text():
    assert "existing" in json.dumps(schema(cloud=True)) and "existing" not in json.dumps(schema())
    assert "existing" in SYSTEM_CLOUD and "existing" in SYSTEM_DRAWS and '"existing"' not in SYSTEM


# Sight

def test_sight_that_finds_something_else_than_what_is_further_down_is_not_followed():
    def seen(found, *, where="below"):
        obs = screen(el(1, "text", "Bread in the news", page=True), areas=(Area("main content", (1,)),))
        far = el(0, "text", "Harbour Loaf · r/baking · today", page=True)  # not just what was looked for
        desktop = FakeDesktop(obs)
        desktop.under = found
        desktop.column = lambda e, seconds=0.25: Column(Rect(0, 0, 500, 500), [Passage(far.name, far, far.rect, where)])
        model = FakeModel(call("look", target="Harbour Loaf · r/baking"))
        model.host = "made.up"
        return run(desktop, model=model)

    r = seen(el(0, "link", "Forums"))
    assert r.sent == [] and "further down" in r.model.prompts[1]
    assert "further up" in seen(el(0, "link", "Forums"), where="above").model.prompts[1]
    for found in (None, el(0, "button", ""), el(0, "link", "Harbour Loaf")):  # it may well be what was meant
        assert seen(found).sent == [("click_at", 50, 60)]


def test_no_return_in_another_window():
    other = screen(app="Notes", app_id="com.apple.Notes")
    r = run(FakeDesktop(screen(el(1, "textfield", "Search")), {("set_text", "Search", "x"): other}),
            call("type", id=1, text="x", submit=True))
    assert r.sent == [("set_text", "Search", "x")]


# Where "open" goes

MAIL = AppRef("Mail", "com.apple.mail")
SAFARI = AppRef("Safari", "com.apple.Safari", browser=True)
CHROME = AppRef("Google Chrome", "com.google.Chrome", browser=True)
OTHER = "default browser", AppRef("Ardia", "com.ardia.browser", browser=True)
DEFAULT = "default browser", SAFARI
GMAIL_TAB = el(3, "tab", "Inbox (3) - me@example.com - Gmail")


@pytest.mark.parametrize("name, url, tabs, apps, expected", [
    ("Gmail", "", [GMAIL_TAB], [AppRef("Gmail", "x")], ("click", GMAIL_TAB.name)),
    ("Mail", "https://mail.com", [GMAIL_TAB], [MAIL], ("open", "Mail")),
    ("Gmail", "https://gmail.example", [], [MAIL], ("open", "https://mail.google.com")),
    ("Snow Report", "https://snow.example/today", [], [MAIL], ("open", "https://snow.example/today")),
    ("t3 dot gg", "https://t3.example", [], [], ("open", "https://t3.gg")),
    ("my browser", "", [], [AppRef("Default browser", "org.browser")], ("open", "Default browser")),
    ("default browser", "https://a.example", [], [AppRef("Default browser", "org.browser", browser=True)],
     ("open", "https://a.example")),
    ("Safari", "https://a.example", [], [SAFARI, DEFAULT], ("open", "https://a.example")),
    ("Safari", "https://apple.com/safari", [], [SAFARI, DEFAULT], ("open", "Safari")),
    ("Safari", "", [], [SAFARI, DEFAULT], ("open", "Safari")),
    ("Safari", "https://www.a.example", [], [SAFARI, OTHER], ("open", "https://www.a.example")),
    ("Safari", "https://www.apple.com/safari", [], [SAFARI, OTHER], ("open", "Safari")),
    ("Chrome", "https://www.a.example", [], [("Chrome", CHROME), OTHER], ("open", "https://www.a.example")),
    ("Chrome", "chrome://chrome", [], [("Chrome", CHROME), OTHER], ("open", "Google Chrome")),
    ("Google Chrome", "https://www.google.com/chrome", [], [CHROME, OTHER], ("open", "Google Chrome")),
    ("Google Chrome", "https://mail.google.com", [], [CHROME, OTHER], ("open", "https://mail.google.com")),
    ("Mail", "https://a.example", [], [MAIL, OTHER], ("open", "Mail")),
])
def test_order_of_places(name, url, tabs, apps, expected):
    r = run(FakeDesktop(screen(*tabs), apps=apps), go_to(name, url), finish())
    assert r.sent == [expected]


@pytest.mark.parametrize("name, front, expected", [
    ("Chrome", "Safari", CHROME),  # named
    ("Snow Report", "Safari", SAFARI),  # in front
    ("Snow Report", "Mail", None),  # the default one
    ("Snow Report", "iTerm", None),
])
def test_which_browser_a_website_opens_in(name, front, expected):
    iterm = AppRef("iTerm", "com.googlecode.iterm2", browser=True)
    desktop = FakeDesktop(screen(app=front), apps=[SAFARI, ("Chrome", CHROME), OTHER, MAIL, iterm])
    r = run(desktop, go_to(name, "https://a.example"), finish())
    assert r.sent == [("open", "https://a.example")] and desktop.browser == expected


def test_a_terminal_that_shows_websites_stays_blocked():
    iterm = AppRef("iTerm", "com.googlecode.iterm2", browser=True)
    r = run(FakeDesktop(LIST, apps=[iterm]), go_to("iTerm", "https://a.example"))
    assert r.outcome.status == "refused" and r.sent == []


@pytest.mark.parametrize("url", ["", "file:///etc/passwd", "javascript:alert(1)", "ssh://host"])
def test_only_web_addresses(url):
    r = run(FakeDesktop(LIST), go_to("Snow Report", url), finish())
    assert r.sent == [] and "no app, tab or website" in r.model.prompts[1]


def test_a_tab_that_is_open_already():
    tab = el(1, "tab", "Gmail", selected=True)
    r = run(FakeDesktop(screen(tab)), go_to("Gmail"), finish())
    assert r.sent == [] and r.outcome.message == "“Gmail” was open already."


# By sight

def test_look_clicks_what_is_at_the_point():
    desktop = FakeDesktop(screen(), {("click_at", 50, 60): VIDEO})
    desktop.under = el(0, "button", "Play")
    r = run(desktop, call("look", target="play button"), finish())
    assert r.sent == [("click_at", 50, 60)] and r.outcome.message == "Clicked “Play”."


# Pausing and stopping

def test_token():
    token = StopToken()
    assert token.pause(0.05) and not token.pause(0.05)
    with pytest.raises(Paused):
        token.wait(1)
    began = time.monotonic()
    token.wait_for_quiet()
    assert time.monotonic() - began > 0.02 and not token.paused
    token.pause(60)
    token.cut_pause_short()
    token.wait_for_quiet()
    token.pause(60)
    threading.Timer(0.02, token.stop, ["esc"]).start()
    with pytest.raises(Stopped, match="esc") as stopped:
        token.wait_for_quiet()
    assert not isinstance(stopped.value, Paused)


def test_input_while_the_model_thinks_makes_it_decide_again():
    desktop = FakeDesktop(LIST, {("click", "Pause"): LIST})

    def user_goes_elsewhere():
        desktop.stop.pause(0.03)
        desktop.now = VIDEO
        return click(1)

    r = run(desktop, user_goes_elsewhere, click(1), finish())
    assert r.sent == [("click", "Pause")]  # what id 1 is on the new screen
    assert "paused" in [e.kind for e in r.events] and r.outcome.status == "done"


def test_input_during_the_highlight_means_nothing_is_sent():
    desktop = FakeDesktop(LIST, {("click", "First video"): VIDEO})
    paused = []

    def on_event(event):
        if event.kind == "highlight" and not paused:
            paused.append(len(desktop.sent))
            desktop.stop.pause(0.03)

    outcome = Agent(desktop, FakeModel(click(1), click(1)), on_event=on_event, confirm=None).run("play it")
    assert paused == [0] and desktop.sent == [("click", "First video")]
    assert outcome.message == "Clicked “First video”."


def test_input_halfway_through_typing_is_told_as_unclear():
    def halfway():
        desktop.stop.pause(0.03)
        desktop.stop.check()

    desktop = FakeDesktop(screen(el(1, "textfield", "Search")), {("set_text", "Search", "cats"): halfway})
    r = run(desktop, call("type", id=1, text="cats", submit=True), finish())
    assert r.sent == [("set_text", "Search", "cats")]  # no Return
    assert "may be half done" in r.model.prompts[1] and "(interrupted)" in r.outcome.message
    assert r.outcome.status == "unverified"


def test_stop_while_the_model_thinks():
    desktop = FakeDesktop(LIST)

    def esc():
        desktop.stop.stop("esc")
        return click(1)

    r = run(desktop, esc)
    assert r.sent == [] and r.outcome.status == "stopped"


# The log

def test_trace_has_the_words_the_list_the_answer_and_the_time(runs):
    run(FakeDesktop(LIST, {("click", "First video"): VIDEO}), click(1), finish(), request="play it")
    lines = [json.loads(x) for x in next(runs.glob("*.jsonl")).read_text().splitlines()]
    assert lines[0]["request"] == "play it"
    decision = next(x for x in lines if x["kind"] == "decision")
    assert "First video" in decision["screen"] and '"id": 1' in decision["answer"]
    assert decision["model_seconds"] >= 0


@pytest.mark.parametrize("request_text", ["type hunter2 as my password", "put hunter2 there"])
def test_trace_never_has_a_password(runs, request_text):
    desktop = FakeDesktop(screen(el(1, "textfield", "Secret", secure=True)))
    r = run(desktop, call("type", id=1, text="hunter2", submit=True), request=request_text)
    assert r.outcome.status == "refused" and r.sent == []
    assert "hunter2" not in next(runs.glob("*.jsonl")).read_text()


# Waiting for the screen

def loading(*screens):
    """Shows the next one at each look after the click, then stays at the last."""
    desktop, rest = FakeDesktop(LIST), list(screens)
    desktop.observe = lambda: rest.pop(0) if desktop.sent and len(rest) > 1 else (
        rest[0] if desktop.sent else LIST)
    return desktop


@pytest.mark.real_wait
def test_waits_through_a_late_change_until_the_screen_is_calm():
    half = screen(*[el(i, "link", f"Half {i}") for i in range(1, 9)], window="First video")
    r = run(loading(LIST, LIST, half, VIDEO), click(1), finish())
    assert "Pause" in r.model.prompts[1] and r.outcome.status == "done"


@pytest.mark.real_wait
def test_gives_up_waiting_when_nothing_changes():
    began = time.monotonic()
    r = run(FakeDesktop(LIST), click(1), finish())
    assert 1 < time.monotonic() - began < 3 and r.outcome.status == "unverified"


def test_a_page_that_is_not_there_yet_is_waited_for(monkeypatch):
    """The model isn't asked about a browser window without its page."""
    page = screen(el(1, "link", "Latest mail"), window="Mail", address=Address.WEBSITE)
    desktop = FakeDesktop(screen(el(1, "button", "Extensions"), window="Mail", address=Address.UNREADABLE))
    looks, observe = [], desktop.observe
    monkeypatch.setattr(desktop, "observe", lambda: looks.append(1) or (page if len(looks) > 2 else observe()))
    model = Watched(finish())
    run(desktop, model=model)
    assert "Latest mail" in model.given and "Extensions" not in model.given


def test_a_page_that_never_comes_is_waited_for_once(monkeypatch):
    monkeypatch.setattr(base, "PAGE_PATIENCE", 0.3)
    waited, wait = [], base.observe_page
    monkeypatch.setattr(loop, "observe_page", lambda *a: waited.append(1) or wait(*a))
    desktop = FakeDesktop(screen(el(1, "button", "A"), el(2, "button", "B"), window_key="1", address=Address.UNREADABLE))
    run(desktop, click(1), click(2), finish())
    assert len(waited) == 1


def test_what_cannot_be_done_is_tried_twice_and_not_eight_times(monkeypatch):
    desktop, tries = FakeDesktop(LIST), []

    def refuse(element, count=1):
        tries.append(1)
        raise DesktopError("the row shows something else now")

    monkeypatch.setattr(desktop, "click", refuse)
    r = run(desktop, *[click(1)] * 8)
    assert len(tries) == 2 and len(r.model.prompts) == 4 and r.outcome.status == "unverified"

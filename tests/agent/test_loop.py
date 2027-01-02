import time
from contextlib import contextmanager

import pytest
from fake import FakeDesktop, FakeModel, Watched, call, click, el, finish, go_to, last, run, screen

from jumpseat.agent.loop import Agent
from jumpseat.types import (
    Address,
    AppRef,
    Area,
    Column,
    DesktopError,
    Line,
    Passage,
    Rect,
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


def test_one_connection_scope_covers_all_decisions_and_closes_after_failure():
    events = []

    @contextmanager
    def scope():
        events.append("enter")
        try:
            yield
        finally:
            events.append("exit")

    def decide():
        events.append("decide")
        return click(1 if events.count("decide") == 1 else 99)

    model = FakeModel(decide, decide)
    model.connection_scope = scope
    result = run(FakeDesktop(LIST, {("click", "First video"): VIDEO}), model=model, host="cloud")
    assert result.outcome.status == "failed"
    assert events == ["enter", "decide", "decide", "exit"]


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


# Ending with the action

FIELD = screen(el(1, "textfield", "Search"), el(2, "button", "Like"))
TYPED = screen(el(1, "textfield", "Search", value="cats", focused=True), el(2, "button", "Like"))
UNLOCK = screen(el(1, "button", "Allow"), app="SecurityAgent", app_id="com.apple.SecurityAgent")


@pytest.mark.parametrize("action, sent, after", [
    (click(2), ("click", "Like"), None),  # nothing changed
    (click(2), ("click", "Like"), screen(el(1, "button", "OK"), dialog="Sign in to like this")),
    (click(2), ("click", "Like"), UNLOCK),
    (call("type", id=1, text="cats", submit=True), ("set_text", "Search", "cats"), TYPED),  # Return did nothing
    (call("look", target="play"), ("click_at", 50, 60), VIDEO),
])
def test_looks_again_when_the_last_action_may_not_have_been_enough(action, sent, after):
    r = run(FakeDesktop(FIELD, {sent: after}), last(action), finish())
    assert r.sent[0] == sent and len(r.model.prompts) == 2
    assert '"request_complete": true' not in r.model.prompts[-1]  # it would believe itself


REDDIT = screen(el(1, "link", "First post"), window="Reddit", url="https://www.reddit.com/", address=Address.WEBSITE)


@pytest.mark.parametrize("request_text, host", [
    ("Haluaisin nähdä Redditin", ""),
    ("I'd like to see Reddit, thanks", "cloud"),
])
def test_opening_a_site_ends_a_request_the_model_calls_complete(request_text, host):
    r = run(FakeDesktop(LIST, {("open", "https://reddit.com"): REDDIT}), last(go_to("Reddit")),
            request=request_text, host=host)
    assert len(r.model.prompts) == 1 and r.outcome.status == "done"


def test_opening_an_app_that_is_already_in_front_respects_request_complete():
    bread = screen(el(1, "button", "Slice"), app="Bread", app_id="test.bread")
    done = run(FakeDesktop(bread, apps=[AppRef("Bread", "test.bread")]),
               last(go_to("Bread")), request="Haluaisin nähdä Breadin")
    assert done.sent == [] and len(done.model.prompts) == 1 and done.outcome.status == "done"
    mail = screen(el(1, "tab", "Gmail", selected=True), el(2, "button", "Compose"), window="Gmail")
    draft = screen(el(1, "tab", "Gmail", selected=True), el(2, "button", "Send"), window="Gmail")
    cont = run(FakeDesktop(mail, {("click", "Compose"): draft}),
               go_to("Gmail"), last(click(2)), request="Open Gmail and compose a message")
    assert cont.sent == [("click", "Compose")] and len(cont.model.prompts) == 2 and cont.outcome.status == "done"


def test_opening_a_site_goes_on_when_the_model_calls_the_request_incomplete():
    r = run(FakeDesktop(LIST, {("open", "https://reddit.com"): REDDIT, ("click", "First post"): VIDEO}),
            go_to("Reddit"), last(click(1)), request="Avaa Redditin ensimmäinen julkaisu")
    assert r.sent == [("open", "https://reddit.com"), ("click", "First post")]
    assert len(r.model.prompts) == 2 and r.outcome.status == "done"


def test_looks_again_when_the_last_action_was_interrupted():
    def interrupted():
        desktop.now = VIDEO
        desktop.stop.pause(0.03)
        desktop.stop.check()

    desktop = FakeDesktop(LIST, {("click", "First video"): interrupted})
    assert len(run(desktop, last(click(1)), finish()).model.prompts) == 2


# Typing

def test_typing_with_return():
    r = run(FakeDesktop(screen(el(1, "textfield", "Search"))),
            call("type", id=1, text="cats", submit=True))
    assert r.sent == [("set_text", "Search", "cats"), ("key", "return")] and r.asked == []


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
    assert r.outcome.status == "unverified"


@pytest.mark.parametrize("submit", [True, False])
def test_unverified_replacement_stays_unverified_even_when_screen_changes(submit):
    changed = screen(el(1, "textfield", "Search", value="catsdogs", focused=True))
    desktop = FakeDesktop(screen(el(1, "textfield", "Search", value="cats")))

    def unverified():
        desktop.now = changed
        raise Uncertain("could not read back its value")

    desktop.then = {("set_text", "Search", "dogs"): unverified}
    r = run(desktop, call("type", id=1, text="dogs", submit=submit), finish())
    assert r.sent == [("set_text", "Search", "dogs")]
    assert r.outcome.status == "unverified"
    assert "Tried to type" in r.outcome.message
    if submit:
        assert "did not press Return" in r.model.prompts[1]


def test_unverified_replacement_blocks_duplicate_typing_and_return_on_later_decisions():
    changed = screen(el(1, "textfield", "Search", value="catsdogs", focused=True))
    desktop = FakeDesktop(screen(el(1, "textfield", "Search", value="cats")))

    def unverified():
        desktop.now = changed
        raise Uncertain("could not read back its value")

    desktop.then = {("set_text", "Search", "dogs"): unverified}
    r = run(
        desktop,
        call("type", id=1, text="dogs", submit=True),
        call("type", id=1, text="dogs", submit=True),
        call("type", id=1, text="dogs", submit=False),
        finish(),
    )
    assert r.sent == [("set_text", "Search", "dogs")]
    assert r.outcome.status == "unverified"


def test_unverified_replacement_blocks_explicit_return_on_focused_field():
    changed = screen(el(1, "textfield", "Search", value="catsdogs", focused=True))
    desktop = FakeDesktop(screen(el(1, "textfield", "Search", value="cats")))

    def unverified():
        desktop.now = changed
        raise Uncertain("could not read back its value")

    desktop.then = {("set_text", "Search", "dogs"): unverified}
    r = run(
        desktop,
        call("type", id=1, text="dogs", submit=False),
        call("press_keys", keys="return"),
        finish(),
    )
    assert r.sent == [("set_text", "Search", "dogs")]
    assert r.outcome.status == "unverified"


def test_unverified_replacement_does_not_block_other_field_and_stays_unverified():
    search_field = el(1, "textfield", "Search", value="cats")
    note_field = el(2, "textfield", "Note", value="")
    changed = screen(el(1, "textfield", "Search", value="catsdogs", focused=True), note_field)
    after_note = screen(el(1, "textfield", "Search", value="catsdogs"), el(2, "textfield", "Note", value="hi", focused=True))
    desktop = FakeDesktop(screen(search_field, note_field))

    def unverified():
        desktop.now = changed
        raise Uncertain("could not read back its value")

    desktop.then = {
        ("set_text", "Search", "dogs"): unverified,
        ("set_text", "Note", "hi"): after_note,
    }
    r = run(
        desktop,
        call("type", id=1, text="dogs", submit=True),
        call("type", id=2, text="hi", submit=False),
        finish(),
    )
    assert r.sent == [("set_text", "Search", "dogs"), ("set_text", "Note", "hi")]
    assert r.outcome.status == "unverified"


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
    assert r.outcome.status == "unverified"
    assert "Typed “x” into “Search”, but did not press Return" in r.outcome.message


@pytest.mark.parametrize("mode, dialog", [("some", "Delete everything?"), ("nothing", "Delete everything?"), ("some", "")])
def test_no_return_on_a_button_that_took_the_keyboard_while_typing(mode, dialog):
    opened = screen(el(1, "textfield", "Name"), el(2, "button", "Delete", focused=True), dialog=dialog)
    r = run(FakeDesktop(screen(el(1, "textfield", "Name", focused=True)), {("set_text", "Name", "x"): opened}),
            call("type", id=1, text="x", submit=True), finish(), mode=mode)
    assert r.sent == [("set_text", "Name", "x")] and r.asked == []
    assert "did not press Return" in r.model.prompts[1] and r.outcome.status != "done"


def test_a_yes_is_needed_for_return_when_the_approval_mode_changes_while_typing():
    desktop = FakeDesktop(screen(el(1, "textfield", "Message", focused=True)))
    agent = Agent(desktop, FakeModel(call("type", id=1, text="x", submit=True), finish()),
                  on_event=lambda event: None, confirm=None, mode="nothing")
    desktop.then = {("set_text", "Message", "x"): lambda: setattr(agent, "mode", "some")}
    outcome = agent.run("say x")
    assert desktop.sent == [("set_text", "Message", "x")]
    assert "did not press Return" in outcome.message and outcome.status != "done"


def test_a_field_that_was_clicked_but_may_not_be_typed_into_is_told():
    field = el(1, "textfield", "Title", value="Cats")
    desktop = FakeDesktop(screen(field), {("click", "Title"): screen(field, secure_input=True)})
    r = run(desktop, call("type", id=1, existing="add", text=" and dogs", submit=False), finish())
    assert r.sent == [("click", "Title")] and r.outcome.status != "done"
    assert "Clicked “Title”, but did not type into it" in r.model.prompts[1]


IN_DIALOG = Area("dialog", (1, 2))


@pytest.mark.parametrize("now", [
    screen(el(1, "textarea", "Message", focused=True), dialog="New message"),
    screen(el(1, "textfield", "Search", value="cats"), el(2, "text", "0 results"), el(3, "button", "Delete", focused=True),
           dialog="Search 0 results",
           outline=(Line(kind="dialog", lines=(Line(1), Line(2), Line(kind="dialog", lines=(Line(3),)))),)),
], ids=["another field in the same place", "a dialog on top of the old one"])
def test_no_return_in_what_came_up_while_typing_in_a_dialog(now):
    start = screen(el(1, "textfield", "Search", focused=True), el(2, "text", "0 results"), dialog="Search 0 results",
                   areas=(IN_DIALOG,))
    r = run(FakeDesktop(start, {("set_text", "Search", "cats"): now}), call("type", id=1, text="cats", submit=True), finish(),
            mode="nothing")
    assert r.sent == [("set_text", "Search", "cats")] and r.outcome.status != "done"


@pytest.mark.parametrize("focused", [True, False])
def test_return_when_only_the_text_of_the_dialog_changed_while_typing(focused):
    start = screen(el(1, "textfield", "Search", focused=True), el(2, "text", "0 results"), dialog="Search 0 results",
                   areas=(IN_DIALOG,))
    now = screen(el(1, "textfield", "Search", value="cats"), el(2, "listitem", "cats and dogs", focused=focused),
                 dialog="Search 5 results", areas=(IN_DIALOG,))
    r = run(FakeDesktop(start, {("set_text", "Search", "cats"): now}), call("type", id=1, text="cats", submit=True), finish())
    assert r.sent == [("set_text", "Search", "cats"), ("key", "return")]


@pytest.mark.parametrize("now", [
    screen(el(1, "textfield", "Search"), el(2, "listitem", "cats and dogs", focused=True)),
    screen(el(1, "textfield", "Search", focused=True), el(2, "button", "Delete"), dialog="Delete everything?"),
    screen(el(1, "textfield", "Clear search", value="cats", focused=True)),
], ids=["suggestions", "still in the field", "a field with a new name"])
def test_return_while_suggestions_or_the_field_in_a_new_dialog_have_the_keyboard(now):
    r = run(FakeDesktop(screen(el(1, "textfield", "Search", focused=True)), {("set_text", "Search", "cats"): now}),
            call("type", id=1, text="cats", submit=True), finish())
    assert r.sent == [("set_text", "Search", "cats"), ("key", "return")]


# Where "open" goes

MAIL = AppRef("Mail", "com.apple.mail")
SAFARI = AppRef("Safari", "com.apple.Safari", browser=True)
DEFAULT = "default browser", SAFARI
GMAIL_TAB = el(3, "tab", "Inbox (3) - me@example.com - Gmail")


@pytest.mark.parametrize("name, url, tabs, apps, expected", [
    ("Gmail", "", [GMAIL_TAB], [AppRef("Gmail", "x")], ("click", GMAIL_TAB.name)),
    ("Mail", "https://mail.com", [GMAIL_TAB], [MAIL], ("open", "Mail")),
    ("Snow Report", "https://snow.example/today", [], [MAIL], ("open", "https://snow.example/today")),
    ("Safari", "https://apple.com/safari", [], [SAFARI, DEFAULT], ("open", "Safari")),
    ("Safari", "https://wikipedia.org", [], [SAFARI, DEFAULT], ("open", "https://wikipedia.org")),
])
def test_order_of_places(name, url, tabs, apps, expected):
    r = run(FakeDesktop(screen(*tabs), apps=apps), go_to(name, url), finish())
    assert r.sent == [expected]


def test_a_terminal_that_shows_websites_stays_blocked():
    iterm = AppRef("iTerm", "com.googlecode.iterm2", browser=True)
    r = run(FakeDesktop(LIST, apps=[iterm]), go_to("iTerm", "https://a.example"))
    assert r.outcome.status == "refused" and r.sent == []


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)"])
def test_only_web_addresses(url):
    r = run(FakeDesktop(LIST), go_to("Snow Report", url), finish())
    assert r.sent == [] and "no app, tab or website" in r.model.prompts[1]


# By sight

def test_look_clicks_what_is_at_the_point():
    desktop = FakeDesktop(screen(), {("click_at", 50, 60): VIDEO})
    desktop.under = el(0, "button", "Play")
    r = run(desktop, call("look", target="play button"), finish())
    assert r.sent == [("click_at", 50, 60)] and r.outcome.message == "Clicked “Play”."


# Pausing and stopping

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


def test_main_page_scroll_emits_highlight_with_direction():
    from jumpseat.types import Position, Rect

    page = screen(el(1, "text", "Article body", page=True), window_rect=Rect(0, 0, 800, 600))
    page.position = Position(above=600, below=400, view=Rect(0, 0, 800, 600))
    scrolled = screen(el(1, "text", "Top of article", page=True), window_rect=Rect(0, 0, 800, 600))
    desktop = FakeDesktop(page, {("scroll", "down", "Article body"): scrolled})
    r = run(desktop, call("scroll", direction="down"), finish())
    highlights = [e for e in r.events if e.kind == "highlight"]
    assert highlights and highlights[0].data["action"] == "scroll"
    assert highlights[0].data["direction"] == "down"

    # scroll_to upward (percent=0 from share=0.6) reports direction="up".
    from jumpseat.agent.loop import _highlight_meta
    from jumpseat.types import Action, Kind

    assert _highlight_meta(Action(Kind.SCROLL, percent=0), page) == {"action": "scroll", "direction": "up"}
    assert _highlight_meta(Action(Kind.SCROLL, percent=90), page) == {"action": "scroll", "direction": "down"}


# The log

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


def test_what_cannot_be_done_is_tried_twice_and_not_eight_times(monkeypatch):
    desktop, tries = FakeDesktop(LIST), []

    def refuse(element, count=1):
        tries.append(1)
        raise DesktopError("the row shows something else now")

    monkeypatch.setattr(desktop, "click", refuse)
    r = run(desktop, *[click(1)] * 8)
    assert len(tries) == 2 and len(r.model.prompts) == 4 and r.outcome.status == "unverified"


def test_a_click_that_only_opens_a_control_has_worked():
    """What it held may be out of view, so nothing else on screen changes."""
    closed = screen(el(1, "button", "Toggle History", open_state=False))
    opened = screen(el(1, "button", "Toggle History", open_state=True))
    r = run(FakeDesktop(closed, {("click", "Toggle History"): opened}), last(click(1)))
    assert r.outcome.status == "done" and r.sent == [("click", "Toggle History")]

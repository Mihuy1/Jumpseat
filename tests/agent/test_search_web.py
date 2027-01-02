"""Offline tests for the cloud-only `search_web` Action."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fake import FakeDesktop, call, el, finish, last, run, screen

from jumpseat.agent import approval, loop, prompt, search
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Kind, Paused, Uncertain

SAFARI = AppRef("Safari", "com.apple.Safari", browser=True)
CHROME = AppRef("Google Chrome", "com.google.Chrome", browser=True)
NOTES = AppRef("Notes", "com.apple.Notes", browser=False)
APPS = (SAFARI, CHROME, ("default browser", SAFARI), NOTES)

BAR_IDLE = el(1, "textfield", "Smart Search Field", value="https://example.com", page=False)
BAR_FOCUSED = el(1, "textfield", "Smart Search Field", value="https://example.com", focused=True, page=False)
CHROME_BAR_FOCUSED = el(1, "textfield", "Address and search bar", value="https://example.com", focused=True, page=False)


def web_search(query: str, engine: str = "default", *, complete: bool = False):
    act = call("search_web", query=query, engine=engine)
    return last(act) if complete else act


def bar_typed(query: str, *, app="Safari", app_id="com.apple.Safari", bar_name="Smart Search Field"):
    return screen(
        el(1, "textfield", bar_name, value=query, focused=True, page=False),
        app=app, app_id=app_id, window="Start", address=Address.OTHER,
    )


def results_screen(url: str, *, app="Safari", app_id="com.apple.Safari", loading=False, dialog=""):
    return screen(
        el(1, "textfield", "Smart Search Field", value=url, page=False),
        el(2, "link", "Result 1", page=True),
        app=app, app_id=app_id, window="Results", url=url, address=Address.WEBSITE,
        loading=loading, dialog=dialog,
    )


def _tools(shape: dict) -> dict[str, dict]:
    return {t["properties"]["tool_name"]["const"]: t for t in shape["properties"]["tool_call"]["anyOf"]}


# --- Schema, parser, and Holo preservation ------------------------------------------------------


def test_search_web_schema_is_cloud_only_and_excluded_when_blocked():
    assert "search_web" not in _tools(prompt.schema(frozenset({1}), cloud=False))
    assert "search_web" not in _tools(prompt.schema(frozenset({1}), cloud=True, blocked=True))
    assert "search_web" not in _tools(prompt.schema(frozenset({1}), cloud=True, search_web=False))
    tool = _tools(prompt.schema(frozenset({1}), cloud=True))["search_web"]
    assert tool["properties"]["engine"] == {"enum": ["default", "google"]}
    assert tool["properties"]["query"] == prompt.NAME
    assert "search_web" in tool["properties"]["tool_name"]["const"]
    assert "search_web" not in prompt.SYSTEM
    assert "search_web" not in prompt.SYSTEM_LOCAL_DRAWS
    assert "search_web" in prompt.SYSTEM_CLOUD
    assert "search_web" in prompt.SYSTEM_DRAWS


def test_parse_search_web_accepts_valid_and_rejects_invalid():
    parsed = prompt.parse(json.dumps({
        "thought": "Search for it.",
        "tool_call": {"tool_name": "search_web", "query": "  macbook   air price  ", "engine": "google"},
        "request_complete": False,
    }))
    assert parsed.kind == Kind.SEARCH_WEB
    assert parsed.text == "macbook air price"
    assert parsed.engine == "google"
    assert parsed.last is False

    for bad_call in (
        {"tool_name": "search_web", "query": "", "engine": "default"},
        {"tool_name": "search_web", "query": "   ", "engine": "default"},
        {"tool_name": "search_web", "query": "cats\ndogs", "engine": "default"},
        {"tool_name": "search_web", "query": "cats\x00", "engine": "default"},
        {"tool_name": "search_web", "query": "x" * 201, "engine": "default"},
        {"tool_name": "search_web", "query": "cats", "engine": "bing"},
        {"tool_name": "search_web", "query": "cats"},
        {"tool_name": "search_web", "query": 42, "engine": "default"},
    ):
        with pytest.raises(ValueError):
            prompt.parse(json.dumps({"tool_call": bad_call, "request_complete": False}))


def test_local_model_cannot_run_search_web():
    desktop = FakeDesktop(screen(BAR_IDLE, address=Address.OTHER), apps=APPS)
    r = run(desktop, web_search("cats"), request="search cats", host="")
    assert r.sent == []
    assert r.outcome.status in ("failed", "unverified")


# --- Query safety and Blocked rules -------------------------------------------------------------


@pytest.mark.parametrize("query", [
    "https://example.com",
    "http://example.com/path",
    "http://example.com trailing",
    "example.com",
    "www.example.com",
    "sub.example.co.uk/login",
    "example.com:8080",
    "example.com.",
    "example。com",
    "localhost",
    "localhost:3000/admin",
    "127.0.0.1",
    "192.168.1.1:8080",
    "[::1]:8080",
    "user@example.com",
    "file:///etc/passwd",
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "chrome://settings",
    "about:config",
    "/etc/passwd",
    "~/Documents/secret.txt",
    "//evil.example/payload",
    "foo:bar",
])
def test_address_like_queries_are_detected(query):
    assert search.looks_like_address(query)


@pytest.mark.parametrize("query", [
    "sourdough bread recipe",
    "python 3.12 release notes",
    "node.js tutorial",
    "site:github.com jumpseat",
    "c++ vector example",
    "AT&T customer support",
    "weather",
    "12:30",
    "2026",
])
def test_ordinary_queries_are_allowed(query):
    assert not search.looks_like_address(query)


def test_default_engine_refuses_to_type_address_like_input():
    for query in ("https://example.com", "example.com", "localhost:3000", "127.0.0.1"):
        desktop = FakeDesktop(screen(BAR_IDLE, address=Address.OTHER), apps=APPS)
        r = run(desktop, web_search(query), finish(), request=f"search {query}", host="api.example")
        assert r.sent == []
        assert "Use open for a website" in r.model.prompts[1]


@pytest.mark.parametrize("query", [
    "file:///etc/passwd",
    "javascript:alert(1)",
    "data:text/html,hi",
    "/etc/passwd",
    "~/secret",
    "chrome://settings",
])
def test_dangerous_schemes_and_paths_are_refused(query):
    desktop = FakeDesktop(screen(BAR_IDLE, address=Address.OTHER), apps=APPS)
    r = run(desktop, web_search(query), mode="nothing", request="search", host="api.example")
    assert r.sent == []
    assert r.outcome.status == "refused"


def test_blocked_window_and_password_and_spotlight_refused():
    for obs in (
        screen(app="Terminal", app_id="com.apple.Terminal"),
        screen(el(1, "textfield", "Password", secure=True, focused=True), address=Address.OTHER),
        screen(BAR_IDLE, secure_input=True, address=Address.OTHER),
        screen(el(1, "textfield", "Spotlight Search", focused=True, search=True),
               app="Spotlight", app_id="com.apple.Spotlight"),
    ):
        desktop = FakeDesktop(obs, apps=APPS)
        r = run(desktop, web_search("cats"), mode="nothing", request="search cats", host="api.example")
        assert r.sent == []
        assert r.outcome.status == "refused"


def test_never_list_blocks_google_and_blocked_browser_and_blocked_site_query():
    # Blocking google.com refuses explicit Google searches.
    desktop = FakeDesktop(screen(BAR_IDLE, address=Address.OTHER), apps=APPS)
    r = run(desktop, web_search("cats", engine="google"), never=Never(sites=("google.com",)),
            mode="nothing", request="google cats", host="api.example")
    assert r.sent == [] and r.outcome.status == "refused"

    # Blocking mail.google.com must NOT block Google searches.
    url = search.google_url("cats")
    desktop = FakeDesktop(screen(BAR_IDLE, address=Address.OTHER), {("open", url): results_screen(url)}, apps=APPS)
    r = run(desktop, web_search("cats", engine="google", complete=True),
            never=Never(sites=("mail.google.com",)), mode="nothing", request="google cats", host="api.example")
    assert r.outcome.status == "done" and r.sent == [("open", url)]

    # Blocking default browser refuses activation from Notes.
    notes = screen(el(1, "text", "Note", page=False), app="Notes", app_id="com.apple.Notes")
    desktop = FakeDesktop(notes, apps=APPS)
    r = run(desktop, web_search("cats"), never=Never(apps=("Safari",)),
            mode="nothing", request="search cats", host="api.example")
    assert r.sent == [] and r.outcome.status == "refused"

    # Being in an allowed browser (Chrome) works even when Safari is blocked.
    chrome = screen(replace(CHROME_BAR_FOCUSED, focused=False), app="Google Chrome",
                    app_id="com.google.Chrome", address=Address.OTHER)
    desktop = FakeDesktop(chrome, {
        ("key", "cmd+l"): screen(CHROME_BAR_FOCUSED, app="Google Chrome",
                                app_id="com.google.Chrome", address=Address.OTHER),
        ("type_text", "cats"): bar_typed("cats", app="Google Chrome",
                                         app_id="com.google.Chrome", bar_name="Address and search bar"),
        ("key", "return"): results_screen("https://duckduckgo.com/?q=cats",
                                          app="Google Chrome", app_id="com.google.Chrome"),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), never=Never(apps=("Safari",)),
            mode="nothing", request="search cats", host="api.example")
    assert r.outcome.status == "done"
    assert r.sent == [("key", "cmd+l"), ("type_text", "cats"), ("key", "return")]

    # Blocked site as address-like query is refused with the [never] reason.
    desktop = FakeDesktop(screen(BAR_IDLE, address=Address.OTHER), apps=APPS)
    r = run(desktop, web_search("mybank.example"), never=Never(sites=("mybank.example",)),
            mode="nothing", request="search", host="api.example")
    assert r.sent == [] and r.outcome.status == "refused" and "mybank.example" in r.outcome.message


# --- Address bar flow (engine="default") --------------------------------------------------------


def test_default_search_uses_cmd_l_verified_focus_type_return_and_verifies_results():
    start = screen(BAR_IDLE, address=Address.OTHER, url="")
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "sourdough recipes"): bar_typed("sourdough recipes"),
        ("key", "return"): results_screen("https://duckduckgo.com/?q=sourdough+recipes"),
    }, apps=APPS)
    r = run(desktop, web_search("sourdough recipes", complete=True),
            request="search for sourdough recipes", host="api.example")
    assert r.outcome.status == "done"
    assert r.sent == [("key", "cmd+l"), ("type_text", "sourdough recipes"), ("key", "return")]
    assert "Searched the web for" in r.outcome.message


def test_default_search_activates_default_browser_when_needed():
    notes = screen(el(1, "text", "Shopping List", page=False), app="Notes", app_id="com.apple.Notes")
    safari = screen(BAR_IDLE, address=Address.OTHER, url="")
    desktop = FakeDesktop(notes, {
        ("open", "Safari"): safari,
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "macbook air"): bar_typed("macbook air"),
        ("key", "return"): results_screen("https://www.google.com/search?q=macbook+air"),
    }, apps=APPS)
    r = run(desktop, web_search("macbook air", complete=True),
            request="search for macbook air", host="api.example")
    assert r.outcome.status == "done"
    assert r.sent == [("open", "Safari"), ("key", "cmd+l"), ("type_text", "macbook air"), ("key", "return")]


def test_default_search_does_not_type_if_address_bar_focus_unverified():
    start = screen(BAR_IDLE, address=Address.OTHER)
    page_field = el(2, "textfield", "Address", focused=True, page=True)
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): screen(BAR_IDLE, page_field, address=Address.OTHER),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.sent == [("key", "cmd+l")]
    assert r.outcome.status == "unverified"
    assert "did not type" in r.model.prompts[1]


def test_default_search_does_not_press_return_if_value_mismatches_or_focus_lost():
    start = screen(BAR_IDLE, address=Address.OTHER)
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER),
        ("type_text", "cats"): bar_typed("https://old.example/cats"),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.sent == [("key", "cmd+l"), ("type_text", "cats")]
    assert r.outcome.status == "unverified"
    assert "did not press Return" in r.model.prompts[1]

    # Focus lost to another field after typing.
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER),
        ("type_text", "cats"): screen(
            BAR_IDLE, el(2, "textfield", "Comment", value="cats", focused=True, page=True),
            address=Address.OTHER,
        ),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.sent == [("key", "cmd+l"), ("type_text", "cats")]
    assert r.outcome.status == "unverified"


def test_default_search_honestly_marks_unrelated_or_unchanged_page_unverified():
    start = screen(BAR_IDLE, address=Address.OTHER, url="")
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "cats"): bar_typed("cats"),
        ("key", "return"): results_screen("https://example.com/"),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.outcome.status == "unverified"
    assert "could not confirm" in r.model.prompts[1]


def test_default_search_detects_blocked_page_loaded_after_return():
    start = screen(BAR_IDLE, address=Address.OTHER, url="")
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "cats"): bar_typed("cats"),
        ("key", "return"): results_screen("https://blocked.example/search?q=cats"),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), never=Never(sites=("blocked.example",)),
            request="search cats", host="api.example")
    assert r.outcome.status == "refused"
    assert "blocked.example" in r.outcome.message


# --- Explicit Google flow (engine="google") -----------------------------------------------------


def test_google_search_uses_existing_google_search_field_when_on_google():
    google_home = screen(
        el(1, "combobox", "Search", search=True, page=True, editable=True),
        app="Safari", app_id="com.apple.Safari", window="Google",
        url="https://www.google.com/", address=Address.WEBSITE,
    )
    google_results = results_screen("https://www.google.com/search?q=macbook+air+price")
    desktop = FakeDesktop(google_home, {
        ("set_text", "Search", "macbook air price"): screen(
            el(1, "combobox", "Search", value="macbook air price", focused=True, search=True, page=True, editable=True),
            app="Safari", app_id="com.apple.Safari", window="Google",
            url="https://www.google.com/", address=Address.WEBSITE,
        ),
        ("key", "return"): google_results,
    }, apps=APPS)
    r = run(desktop, web_search("macbook air price", engine="google"), finish(),
            request="google macbook air price", host="api.example")
    assert r.outcome.status == "done"
    assert r.sent == [("set_text", "Search", "macbook air price"), ("key", "return")]


def test_google_search_uses_explicit_google_url_when_not_on_google_and_verifies_engine():
    notes = screen(el(1, "text", "Note", page=False), app="Notes", app_id="com.apple.Notes")
    url = search.google_url("macbook air price")
    assert url == "https://www.google.com/search?q=macbook+air+price"

    desktop = FakeDesktop(notes, {("open", url): results_screen(url)}, apps=APPS)
    r = run(desktop, web_search("macbook air price", engine="google", complete=False),
            call("answer", asked_to_know=True, content="Starts at $999."),
            request="Google the latest MacBook Air prices and tell me what they start at.",
            host="api.example")
    assert r.outcome.status == "done"
    assert r.sent == [("open", url)]
    assert desktop.browser == SAFARI

    # Wrong search engine (Bing) must stay unverified!
    desktop = FakeDesktop(notes, {
        ("open", url): results_screen("https://www.bing.com/search?q=macbook+air+price"),
    }, apps=APPS)
    r = run(desktop, web_search("macbook air price", engine="google", complete=True), finish(),
            request="google macbook air price", host="api.example")
    assert r.outcome.status == "unverified"
    assert "could not confirm" in r.model.prompts[1]

    # Google consent dialog must stay unverified!
    desktop = FakeDesktop(notes, {
        ("open", url): results_screen(url, dialog="Before you continue to Google"),
    }, apps=APPS)
    r = run(desktop, web_search("macbook air price", engine="google", complete=True),
            request="google macbook air price", host="api.example")
    assert r.outcome.status == "unverified"
    assert "dialog" in r.outcome.message.lower()


def test_google_search_falls_back_to_url_if_field_errors_before_sending():
    google_home = screen(
        el(1, "combobox", "Search", search=True, page=True, editable=True),
        app="Safari", app_id="com.apple.Safari", window="Google",
        url="https://www.google.com/", address=Address.WEBSITE,
    )
    url = search.google_url("cats")
    desktop = FakeDesktop(google_home, {("open", url): results_screen(url)}, apps=APPS)

    def fail_set_text(element, text):
        from jumpseat.types import DesktopError
        raise DesktopError("field vanished")

    desktop.set_text = fail_set_text
    r = run(desktop, web_search("cats", engine="google", complete=True),
            request="google cats", host="api.example")
    assert r.outcome.status == "done"
    assert r.sent == [("open", url)]


def test_google_search_does_not_fallback_on_uncertain_typing():
    google_home = screen(
        el(1, "combobox", "Search", search=True, page=True, editable=True),
        app="Safari", app_id="com.apple.Safari", window="Google",
        url="https://www.google.com/", address=Address.WEBSITE,
    )
    desktop = FakeDesktop(google_home, apps=APPS)

    def uncertain_set_text(element, text):
        desktop.sent.append(("set_text", element.name, text))
        raise Uncertain("partially typed")

    desktop.set_text = uncertain_set_text
    r = run(desktop, web_search("cats", engine="google", complete=True),
            web_search("cats", engine="google", complete=True), finish(),
            request="google cats", host="api.example")
    assert r.sent == [("set_text", "Search", "cats")]
    assert r.outcome.status == "unverified"
    assert "uncertain" in r.model.prompts[1]


def test_google_search_says_that_it_typed_when_a_dialog_holds_return_back():
    google = {"app": "Safari", "app_id": "com.apple.Safari", "window": "Google",
              "url": "https://www.google.com/", "address": Address.WEBSITE}
    field = el(1, "combobox", "Search", search=True, page=True, editable=True)
    opened = screen(field, el(2, "button", "Delete", focused=True), dialog="Delete everything?", **google)
    r = run(FakeDesktop(screen(field, **google), {("set_text", "Search", "cats"): opened}, apps=APPS),
            web_search("cats", engine="google"), finish(), request="google cats", host="api.example")
    assert r.sent == [("set_text", "Search", "cats")] and r.outcome.status == "unverified"
    for told in (r.outcome.message, r.model.prompts[1]):
        assert "Typed “cats” into the Google search field, but did not press Return" in told and "uncertain" not in told


# --- Dry run, confirmation, approval mode, pause, stop ------------------------------------------


def test_dry_run_sends_nothing_for_default_and_google():
    notes = screen(el(1, "text", "Note", page=False), app="Notes", app_id="com.apple.Notes")
    for engine in ("default", "google"):
        desktop = FakeDesktop(notes, apps=APPS)
        r = run(desktop, web_search("cats", engine=engine, complete=True),
                dry_run=True, request="search cats", host="api.example")
        assert r.sent == []
        assert r.outcome.status == "unverified"
        assert r.outcome.message.startswith("Dry run, nothing was done.")


def test_confirmation_respected_in_some_mode_and_skipped_in_nothing(monkeypatch):
    monkeypatch.setattr(approval, "question", lambda action, obs, element=None, letters=False:
                        "Search now?" if action.kind == Kind.SEARCH_WEB else "")
    start = screen(BAR_IDLE, address=Address.OTHER, url="")
    desktop = FakeDesktop(start, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), allow=False, mode="some",
            request="search cats", host="api.example")
    assert r.sent == [] and r.outcome.status == "stopped" and r.asked == ["Search now?"]

    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "cats"): bar_typed("cats"),
        ("key", "return"): results_screen("https://duckduckgo.com/?q=cats"),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), allow=False, mode="nothing",
            request="search cats", host="api.example")
    assert r.asked == [] and r.outcome.status == "done"


def test_stop_and_pause_abort_safely():
    start = screen(BAR_IDLE, address=Address.OTHER, url="")
    desktop = FakeDesktop(start, apps=APPS)
    desktop.stop.stop("stopped")
    r = run(desktop, web_search("cats", complete=True), request="search cats", host="api.example")
    assert r.sent == [] and r.outcome.status == "stopped"

    # Pause after Cmd+L prevents typing and records interruption honestly.
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): lambda: (_ for _ in ()).throw(Paused("paused")),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.sent == [("key", "cmd+l")]
    assert r.outcome.status == "unverified"


def _searches_macbook() -> FakeDesktop:
    return FakeDesktop(screen(BAR_IDLE, address=Address.OTHER, url=""), {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "macbook air price"): bar_typed("macbook air price"),
        ("key", "return"): results_screen("https://duckduckgo.com/?q=macbook+air+price"),
    }, apps=APPS)


@pytest.mark.parametrize("request_text", [
    "Etsi netistä MacBook Airin hinta", "Could you look up what a MacBook Air costs, thanks",
])
def test_web_search_ends_a_request_the_model_calls_complete(request_text):
    r = run(_searches_macbook(), web_search("macbook air price", complete=True),
            request=request_text, host="api.example")
    assert len(r.model.prompts) == 1 and r.outcome.status == "done"


def test_web_search_goes_on_when_the_model_calls_the_request_incomplete():
    r = run(_searches_macbook(), web_search("macbook air price"),
            call("answer", asked_to_know=True, content="Starts at $999."),
            request="search for macbook air price and tell me the cheapest model",
            host="api.example")
    assert len(r.model.prompts) == 2
    assert r.outcome.answer == "Starts at $999."
    assert r.outcome.status == "done"


def test_open_resolution_remains_intact():
    desktop = FakeDesktop(screen(BAR_IDLE, address=Address.OTHER), {
        ("open", "https://google.com"): results_screen("https://google.com/"),
    }, apps=APPS)
    r = run(desktop, last(call("open", name="Google", url="https://google.com")),
            request="open Google", host="api.example")
    assert r.sent == [("open", "https://google.com")]
    assert r.outcome.status == "done"
    assert loop.DONE[Kind.SEARCH_WEB] == "searched the web"


def test_address_bar_failures_record_unverified_without_crashing():
    from jumpseat.types import DesktopError

    # 1. Uncertain browser activation stays unverified instead of failing the Request.
    notes = screen(el(1, "text", "Note", page=False), app="Notes", app_id="com.apple.Notes")
    desktop = FakeDesktop(notes, apps=APPS)
    desktop.open = lambda target, browser=None: (_ for _ in ()).throw(Uncertain("Safari timed out"))
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.outcome.status == "unverified"
    assert "Opening Safari was uncertain" in r.model.prompts[1]

    # 2. Uncertain Cmd+L does not crash or type.
    start = screen(BAR_IDLE, address=Address.OTHER, url="")
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): lambda: (_ for _ in ()).throw(Uncertain("key press uncertain")),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.sent == [("key", "cmd+l")]
    assert r.outcome.status == "unverified"
    assert "did not type" in r.model.prompts[1]

    # 3. DesktopError during type_text does not claim "nothing was done" and never presses Return.
    desktop = FakeDesktop(start, {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "cats"): lambda: (_ for _ in ()).throw(DesktopError("focus moved")),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.sent == [("key", "cmd+l"), ("type_text", "cats")]
    assert r.outcome.status == "unverified"
    assert "did not press Return" in r.model.prompts[1]
    assert "nothing was done" not in r.model.prompts[1]

    # 4. DesktopError during post-Return verification stays unverified without claiming "nothing was done".
    class FailOnceAfterReturn(FakeDesktop):
        fail_next = False

        def key(self, combo):
            super().key(combo)
            if combo == "return":
                self.fail_next = True

        def observe(self):
            if self.fail_next:
                self.fail_next = False
                raise DesktopError("window unreadable")
            return super().observe()

    desktop = FailOnceAfterReturn(start, {
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "cats"): bar_typed("cats"),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), finish(),
            request="search cats", host="api.example")
    assert r.sent == [("key", "cmd+l"), ("type_text", "cats"), ("key", "return")]
    assert r.outcome.status == "unverified"
    assert "Could not read the browser while verifying" in r.model.prompts[1]
    assert "nothing was done" not in r.model.prompts[1]


def test_disabled_address_bar_and_mismatched_app_id_are_not_trusted():
    disabled_bar = replace(BAR_FOCUSED, enabled=False)
    assert not search.is_address_bar(disabled_bar)

    # Front app shares Safari's name but has a different bundle ID: must activate the real browser.
    imposter = screen(el(1, "text", "Fake", page=False), app="Safari", app_id="com.example.NotSafari")
    safari = screen(BAR_IDLE, address=Address.OTHER, url="")
    desktop = FakeDesktop(imposter, {
        ("open", "Safari"): safari,
        ("key", "cmd+l"): screen(BAR_FOCUSED, address=Address.OTHER, url=""),
        ("type_text", "cats"): bar_typed("cats"),
        ("key", "return"): results_screen("https://duckduckgo.com/?q=cats"),
    }, apps=APPS)
    r = run(desktop, web_search("cats", complete=True), request="search cats", host="api.example")
    assert r.outcome.status == "done"
    assert r.sent[0] == ("open", "Safari")

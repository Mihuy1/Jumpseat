"""Spotlight is a search field. Results are for the user to open."""
import pytest
from fake import FakeDesktop, call, el, last, run, screen

from jumpseat.never import Never
from jumpseat.types import Paused


def spotlight(value="", focused=True):
    field = el(1, "textfield", "Spotlight Search", search=True, focused=focused, value=value)
    return screen(field, app="Spotlight", app_id="com.apple.Spotlight", window="Spotlight")


def test_search_from_finder_types_once_and_leaves_results_open():
    shortcut = ("key", "cmd+space")
    typed = ("set_text", "Spotlight Search", "Microsoft Edge")
    desktop = FakeDesktop(screen(app="Finder", app_id="com.apple.finder"),
                          {shortcut: spotlight(), typed: spotlight("Microsoft Edge")})
    r = run(desktop, call("press_keys", keys="cmd+space"),
            last(call("type", id=1, text="Microsoft Edge", submit=False)),
            request="Search Spotlight for Microsoft Edge", host="model.test")
    assert r.sent == [shortcut, typed]
    assert "submit false" in r.model.prompts[1]
    assert r.outcome.status == "done"


@pytest.mark.parametrize("action", [
    call("type", id=1, text="Microsoft Edge", submit=True),
    call("press_keys", keys="return"),
    call("press_keys", keys="enter"),
    call("press_keys", keys="cmd+o"),
])
def test_spotlight_cannot_open_an_unverified_result(action):
    r = run(FakeDesktop(spotlight()), last(action), mode="nothing")
    assert not r.sent and r.outcome.status == "refused"


def test_spotlight_search_requires_focus():
    r = run(FakeDesktop(spotlight(focused=False)), last(call("type", id=1, text="Mail", submit=False)))
    assert not r.sent and r.outcome.status == "refused"


def test_failed_shortcut_cannot_route_search_to_finder():
    finder = screen(el(1, "textfield", "Search", search=True, focused=True),
                    app="Finder", app_id="com.apple.finder")
    r = run(FakeDesktop(finder), call("press_keys", keys="cmd+space"),
            last(call("type", id=1, text="Microsoft Edge", submit=False)), host="model.test")
    assert r.sent == [("key", "cmd+space")]
    assert r.outcome.status == "unverified"


def test_blocked_spotlight_never_receives_shortcut():
    r = run(FakeDesktop(screen(app="Finder", app_id="com.apple.finder")),
            last(call("press_keys", keys="cmd+space")), never=Never(apps=("com.apple.Spotlight",)))
    assert not r.sent and r.outcome.status == "refused"


@pytest.mark.parametrize("after", [spotlight("wrong"), spotlight(None),
                                   screen(app="Finder", app_id="com.apple.finder")])
def test_search_requires_readback_in_spotlight(after):
    typed = ("set_text", "Spotlight Search", "Microsoft Edge")
    r = run(FakeDesktop(spotlight(), {typed: after}),
            last(call("type", id=1, text="Microsoft Edge", submit=False)), host="model.test")
    assert r.sent == [typed] and r.outcome.status == "unverified"


@pytest.mark.parametrize("during_input", [True, False])
def test_interrupted_search_is_not_replayed_or_confirmed(during_input):
    desktop = FakeDesktop(spotlight())

    def interrupt():
        raise Paused()

    def type_once(element, text):
        desktop.sent.append(("set_text", element.name, text))
        if during_input:
            interrupt()
        desktop.observe = interrupt

    desktop.set_text = type_once
    r = run(desktop, last(call("type", id=1, text="Mail", submit=False)), host="model.test")
    assert r.sent == [("set_text", "Spotlight Search", "Mail")]
    assert r.outcome.status == "unverified"

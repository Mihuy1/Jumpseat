"""“Close Slack”: the Instant Action that quits an app. Nothing real is closed."""
from __future__ import annotations

import pytest
from fake import FakeDesktop, finish, run, screen

from jumpseat.agent import instant, loop
from jumpseat.agent.memory import Memory
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, DesktopError, Element, Rect, SeveralApps

SLACK = AppRef("Slack", "com.tinyspeck.slackmacgap")
SPOTIFY = AppRef("Spotify", "com.spotify.client")
SAFARI = AppRef("Safari", "com.apple.Safari", browser=True)
CHROME = AppRef("Google Chrome", "com.google.Chrome", browser=True, names=("Chrome",))
TERMINAL = AppRef("Terminal", "com.apple.Terminal")
FINDER_APP = AppRef("Finder", "com.apple.finder")
REDDIT = AppRef("Reddit", "com.google.Chrome.app.reddit")
IDLE = AppRef("Notes", "com.apple.Notes")  # installed, not running
SETTINGS = AppRef("System Settings", "com.apple.systempreferences", names=("Settings",))
APPS = (SLACK, SPOTIFY, SAFARI, CHROME, ("Chrome", CHROME), TERMINAL, FINDER_APP, REDDIT, IDLE, SETTINGS,
        ("settings", SETTINGS), ("Jumpseat", AppRef("Jumpseat", "app.jumpseat")))
NOT_RUNNING = {IDLE.app_id}


def front(app, *tabs, **more):
    elements = [Element(i, "tab", title, Rect(130 * i, 10, 120, 24), selected=i == 1) for i, title in enumerate(tabs, 1)]
    return screen(*elements, app=app.name, app_id=app.app_id, **more)


def desktop(obs=None, then=None, apps=APPS):
    made = FakeDesktop(obs or front(FINDER_APP), then, apps=apps)
    made.open_apps = {a.app_id: 1 for a in made.apps.values() if a.app_id not in NOT_RUNNING}
    return made


def found(request, obs=None, made=None):
    made = made or desktop(obs)
    result = instant.find(request, made.now, made)
    return result and result.action


def closes(made):
    """Asked to quit, Slack is gone."""
    made.then[("quit", "Slack")] = lambda: made.open_apps.pop(SLACK.app_id) and None
    return made


@pytest.mark.parametrize("request_text, app", [
    ("close Slack", SLACK), ("quit Spotify", SPOTIFY), ("exit Slack", SLACK), ("shut down Slack", SLACK),
    ("Okay, can you close the Slack app, please", SLACK), ("close Chrome", CHROME),
    ("sulje Slack", SLACK), ("laita Slack kiinni", SLACK), ("sammuta Spotify", SPOTIFY), ("lopeta Spotify", SPOTIFY),
    ("voitko sulkea Slackin kiitos", SLACK), ("sulje Chromen", CHROME), ("sulje Safarin", SAFARI),
    ("stäng Slack", SLACK), ("avsluta Spotify", SPOTIFY), ("kan du stänga ner appen Slack", SLACK),
    ("sulje Slack please", SLACK), ("close Slack tack", SLACK),
])
def test_an_app_is_named_in_all_languages(request_text, app):
    assert found(request_text).app == app


@pytest.mark.parametrize("request_text", [
    "close this app", "quit the app", "close this browser", "close the browser",
    "sulje tämä sovellus", "laita selain kiinni", "stäng den här appen", "avsluta webbläsaren",
])
def test_the_app_in_front(request_text):
    assert found(request_text, front(SAFARI)).app == SAFARI


def test_an_app_may_show_its_own_name():
    button = Element(1, "button", "Slack", Rect(10, 20, 50, 20))
    assert found("close Slack", screen(button, app="Slack", app_id=SLACK.app_id)).app == SLACK
    assert found("close Slack", screen(button, app="Finder", app_id=FINDER_APP.app_id)) is None


@pytest.mark.parametrize("request_text, obs", [
    ("quit", None), ("close", None), ("close this", front(SLACK)), ("close the browser", front(SLACK)),
    ("close this app", front(FINDER_APP)), ("close Finder", None), ("close Notes", None), ("close Gimp", None),
    ("close all apps", None), ("close everything except Slack", None), ("close Slack and Spotify", None),
    ("close Slack, Spotify", None), ("close Slack and open Spotify", None), ("don't close Slack", None),
    ("close Slack in 5 minutes", None), ("close the window", None), ("close Google. Chrome", None),
    ("close settings", None), ("close Slackin", None),  # a genitive is Finnish
    # A tab of that name may be what is meant, also one of the same website, or behind a dialog.
    ("close Reddit", front(SAFARI, "Reddit")), ("sulje Redditin", front(SAFARI, "Reddit")),
    ("close Slack", front(SAFARI, "general - Slack", "Slack")),
    ("close the Slack app", front(SAFARI, "Slack", dialog="Save?")),
    ("close Slack", front(SAFARI, tabs=None, truncated=True)),
    ("stäng Slack", front(SAFARI, tabs=(("general - Slack", Rect(1, 2, 80, 20)),))),
    ("sulje Slackin", screen(Element(1, "tab", "Slack", Rect(10, 20, 50, 20), page=True))),
])
def test_anything_else_is_left_to_the_planning_model(request_text, obs):
    assert found(request_text, obs) is None


def test_an_app_that_runs_twice_or_shares_its_name_is_not_guessed():
    made = desktop()
    made.open_apps[SLACK.app_id] = 2
    assert found("close Slack", made=made) is None

    def several(name):
        raise SeveralApps("two")

    made.resolve_app = several
    assert found("close Slack", made=made) is None


@pytest.mark.parametrize("obs", [front(SAFARI), front(TERMINAL), front(SLACK)])
def test_it_is_closed_and_told_without_the_planning_model_or_a_question(obs):
    r = run(closes(desktop(obs)), request="close Slack")
    assert r.sent == [("quit", "Slack")] and r.asked == [] and r.model.prompts == []
    assert r.outcome.status == "done" and r.outcome.message == "Closed Slack." and r.outcome.instant
    assert not [e for e in r.events if e.kind == "highlight"]


@pytest.mark.parametrize("request_text, obs, never", [
    ("close Terminal", None, Never()), ("close Jumpseat", None, Never()),
    ("close Slack", None, Never(apps=("slack",))),
    # A blocked website in the browser that would be closed.
    ("close Safari", front(SAFARI, address=Address.WEBSITE, url="https://bank.com/", tabs=()),
     Never(sites=("bank.com",))),
])
def test_blocked_apps_are_not_closed(request_text, obs, never):
    r = run(desktop(obs), request=request_text, never=never, mode="nothing")
    assert r.sent == [] and r.outcome.status == "refused" and r.model.prompts == []


@pytest.mark.parametrize("dialog, said", [
    ("Do you want to save the changes?", "Do you want to save the changes?"),
    ("", "Slack is still open. It may be asking you something."),
])
def test_an_app_that_stays_open_is_left_to_the_user(dialog, said, monkeypatch):
    monkeypatch.setattr(loop, "QUITTING", 0.05)
    made = desktop(then={("quit", "Slack"): front(SLACK, dialog=dialog)})
    r = run(made, finish(), request="close Slack")
    assert r.sent == [("quit", "Slack")] and r.model.prompts == []
    assert r.outcome.status == "unverified" and said.rstrip("?.") in r.outcome.reason
    assert r.outcome.message.startswith("Tried to close Slack.")


def test_dry_run_and_an_app_that_cannot_be_asked():
    r = run(desktop(), request="close Slack", dry_run=True)
    assert r.sent == [] and "Close Slack" in r.outcome.message
    made = desktop()

    def refuse(app):
        raise DesktopError("no")

    made.quit = refuse  # nothing was sent, so the planning model looks
    assert len(run(made, request="close Slack").model.prompts) == 1


def test_again_never_quits_it_again():
    made, memory = closes(desktop()), Memory()
    assert run(made, request="close Slack", memory=memory).outcome.status == "done"
    made.open_apps[SLACK.app_id] = 1
    r = run(made, request="again", memory=memory)
    assert len(made.sent) == 1 and len(r.model.prompts) == 1 and not r.outcome.instant

@pytest.mark.parametrize("interrupt, status", [("pause", "unverified"), ("stop", "stopped")])
def test_interrupted_wait_remembers_only_the_attempt(interrupt, status):
    made, memory = desktop(), Memory()
    made.then[("quit", "Slack")] = lambda: getattr(made.stop, interrupt)() and None
    r = run(made, request="close Slack", memory=memory)
    assert r.outcome.status == status and not r.model.prompts
    assert memory.take("", Never()).did == "Tried to close Slack."

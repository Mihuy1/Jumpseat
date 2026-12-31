"""The planning model's `open` and the Instant Action for "open X" on the same screens."""
from __future__ import annotations

import pytest
from fake import FakeDesktop, go_to, last, run
from test_instant_sites_tabs import CHROME, browser

from jumpseat.agent import addresses
from jumpseat.never import Never
from jumpseat.types import AppRef

REDDIT = AppRef("Reddit", "com.example.reddit")
MAIL = ("open", "https://mail.google.com")
SITE = ("open", "https://reddit.com")
APP = ("open", "Reddit")
DOCS = browser("Docs")
ONE = browser("Docs", "Home - Reddit")
TWO = browser("Docs", "A - Reddit", "B - Reddit")
DIALOG = browser("Docs", "Home - Reddit", dialog="Save?")


@pytest.mark.parametrize("name, obs, app, planned, instant", [
    ("gmail", DOCS, False, MAIL, MAIL),
    ("gmail", browser("Docs", "(3) Inbox - Gmail"), False,
     ("click", "(3) Inbox - Gmail"), ("click", "(3) Inbox - Gmail")),
    # Only Instant Actions know these names for a site.
    ("google mail", DOCS, False, None, MAIL),
    ("redditiin", DOCS, False, None, SITE),
    # A tab comes before an app of the same name, and an app before the website.
    ("reddit", ONE, True, ("click", "Home - Reddit"), ("click", "Home - Reddit")),
    ("reddit", DOCS, True, APP, APP),
    # Which tab? The planning model's `open` goes on to the app or the site, an Instant Action doesn't.
    ("reddit", TWO, True, APP, None),
    ("reddit", TWO, False, SITE, None),
    # Behind a dialog the tab can't be clicked: an Instant Action doesn't count it.
    ("reddit", DIALOG, False, ("click", "Home - Reddit"), None),
    ("reddit", DIALOG, True, ("click", "Home - Reddit"), APP),
    # Not all tabs could be read.
    ("reddit", browser("Docs", "Home - Reddit", hidden=None), True, ("click", "Home - Reddit"), None),
    # A tab's title is matched without punctuation, which is too loose for a domain.
    ("reddit.com", browser("Docs", "reddit com"), False, ("click", "reddit com"), None),
])
def test_both_open_paths_on_the_same_screen(name, obs, app, planned, instant):
    apps = (CHROME, REDDIT) if app else (CHROME,)

    def first_sent(*answers, request="do it"):
        sent = run(FakeDesktop(obs, apps=apps), *answers, request=request).sent
        return sent[0] if sent else None

    assert first_sent(last(go_to(name))) == planned
    assert first_sent(request=f"open {name}") == instant


def test_neither_path_clicks_a_tab_while_a_blocked_site_is_in_front():
    obs = browser("Bank", "Home - Reddit", url="https://bank.com/")
    never = Never(sites=("bank.com",))
    planned = run(FakeDesktop(obs, apps=(CHROME,)), last(go_to("reddit")), never=never)
    assert planned.sent == [SITE]
    # Recognition only knows the built-in blocked places, so it picks the tab. The run has the user's
    # list, finds no tab to use and leaves the Request to the planning model.
    instant = run(FakeDesktop(obs, apps=(CHROME,)), request="open reddit", never=never)
    assert instant.sent == [] and len(instant.model.prompts) == 1


def test_the_planning_model_knows_only_these_names():
    assert addresses.SITES == {
        "youtube": "youtube.com", "gmail": "mail.google.com", "google": "google.com",
        "wikipedia": "wikipedia.org", "github": "github.com", "reddit": "reddit.com",
        "amazon": "amazon.com", "google maps": "maps.google.com", "twitter": "x.com",
        "facebook": "facebook.com", "instagram": "instagram.com", "linkedin": "linkedin.com",
        "hacker news": "news.ycombinator.com", "netflix": "netflix.com",
        "google docs": "docs.google.com", "google drive": "drive.google.com",
        "google calendar": "calendar.google.com", "duckduckgo": "duckduckgo.com",
    }

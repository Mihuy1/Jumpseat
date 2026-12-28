"""Whole scrolling Requests without the planning model: where the page went and what the model was asked."""
import json
from pathlib import Path

import pytest
from fake import FakeDesktop, FakeModel, call, el, finish, run, screen
from test_reveal import VIEW, Page

from jumpseat.agent import approval
from jumpseat.agent.loop import Agent
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, DesktopError, Paused, Uncertain

pytestmark = pytest.mark.usefixtures("clock")  # waits in pretended time

ROOM = 2390  # points the made-up page can scroll
START = 900.0
SEEDS = json.loads((Path(__file__).parents[2] / "evals/instant/scroll.json").read_text(encoding="utf-8"))
EXAMPLES = [(group["action"], request) for group in SEEDS for said in group["requests"].values() for request in said]


def page(**more):
    made = Page(**more)
    made.top = START
    return made


def lands(action):
    if "percent" in action:
        return ROOM * action["percent"] / 100
    way = 1 if action["direction"] == "down" else -1
    return min(max(START + way * action["screens"] * VIEW.h, 0), ROOM)


def instantly(request, desktop=None, **options):
    return run(desktop or page(), finish(), request=request, **options)


@pytest.mark.parametrize("action, request_text", [(a, r) for a, r in EXAMPLES if a], ids=lambda v: v if isinstance(v, str) else "")
def test_the_seed_requests_scroll_without_the_planning_model(action, request_text):
    desktop = page()
    r = instantly(request_text, desktop)
    assert abs(desktop.top - lands(action)) <= 60 and r.model.prompts == []
    assert (r.outcome.status, r.outcome.instant) == ("done", True)


@pytest.mark.parametrize("request_text", [r for a, r in EXAMPLES if a is None] + [
    "Scroll down. Open Chrome.", "Open Chrome. Scroll down.", "No, scroll down", "Scroll down 200 screens",
    "Scroll a little bit more", "Scroll down a little more until I see the comment",
    'Type "scroll down"', "Klikkaa tota kuvaa", "Well, scroll down, or maybe not", "Scroll to 1.5"])
def test_what_is_in_doubt_reaches_the_planning_model_untouched(request_text):
    desktop = page()
    desktop.apps = {"chrome": AppRef("Chrome", "test.chrome")}
    r = instantly(request_text, desktop)
    assert desktop.sent == [] and len(r.model.prompts) == 1 and r.model.prompts[0].startswith(request_text)
    assert not r.outcome.instant


@pytest.mark.parametrize("request_text, screens", [
    ("Öö, tota, skrollaa alas.", 0.7), ("  Um,   scroll  DOWN, please… ", 0.7), ("Alltså, rulla ner lite!", 0.25),
    ("Scroll, uh, down.", 0.7), ("Tota noin, voisitko vierittää vähän alas, kiitos?", 0.25),
    ("Scroll down 1,5 screens.", 1.5), ("Skrollaa kaksi ruutua alas", 2), ("Scrolla ner två sidor, tack", 2),
    ("Scroll down a little more", 0.25), ("Scroll down a little bit more", 0.25),
    ("Scroll down more", 0.7), ("Scroll Alas", 0.7), ("Scrolla alas", 0.7), ("öö, skrolla alas vähän", 0.25),
    ("Move down half a screen", 0.5), ("Scroll down a page", 1.0)])
def test_fillers_punctuation_and_amounts(request_text, screens):
    desktop = page()
    r = instantly(request_text, desktop)
    assert r.model.prompts == [] and abs(desktop.top - lands({"direction": "down", "screens": screens})) <= 60


@pytest.mark.parametrize("wording", ["Scroll up a little bit more", "Scrolllaa vähän ylös"])
def test_small_upward_scroll(wording):
    desktop = page()
    r = instantly(wording, desktop)
    assert r.model.prompts == [] and abs(desktop.top - lands({"direction": "up", "screens": 0.25})) <= 60


def test_without_a_planning_model():
    desktop = page()
    agent = Agent(desktop, None, on_event=lambda _: None, confirm=lambda _: True)
    assert agent.run("Skrolla upp").status == "done" and desktop.top < START
    desktop.sent.clear()
    outcome = agent.run("Scroll to the comments")
    assert outcome.status == "needs_planner" and desktop.sent == []


def test_a_blocked_window_stays_blocked_and_nobody_else_is_asked():
    desktop = page()
    r = instantly("scroll down", desktop, never=Never(sites=("bread.test",)))
    assert (r.outcome.status, r.outcome.instant) == ("refused", True) and desktop.sent == [] and r.model.prompts == []
    assert approval.blocked_place(desktop.observe(), Never(sites=("bread.test",)))


class Away(Page):
    """Another window comes to the front between deciding and sending."""

    def observe(self):
        seen = super().observe()
        self.looks = getattr(self, "looks", 0) + 1
        if self.looks > 1:
            seen.window_key = "Other:1"
        return seen

    def window_key(self):
        return "Other:1"


def test_a_target_that_changed_is_left_to_the_planning_model():
    desktop = Away()
    r = instantly("scroll down", desktop)
    assert desktop.sent == [] and len(r.model.prompts) == 1 and not r.outcome.instant


def failing(error):
    desktop = FakeDesktop(screen(el(1, "text", "Hello", page=True), url="https://bread.test/", address=Address.WEBSITE))

    def scroll(direction, element=None, by=None):
        desktop.sent.append(("scroll", direction))
        raise error

    desktop.scroll = scroll
    return desktop


@pytest.mark.parametrize("error", [Uncertain("it may have moved"), Paused("paused")])
def test_after_input_there_is_no_second_try(error):
    desktop = failing(error)
    r = instantly("scroll down", desktop)
    assert desktop.sent == [("scroll", "down")] and r.model.prompts == []
    assert (r.outcome.status, r.outcome.instant) == ("unverified", True)


def test_nothing_sent_and_not_possible_goes_to_the_planning_model():
    desktop = failing(DesktopError("no wheel here"))
    r = run(desktop, call("ask", question="Which part?"), request="scroll down")
    assert r.outcome.status == "needs_user" and len(r.model.prompts) == 1 and not r.outcome.instant


def test_not_moving_is_told_and_the_planning_model_is_not_asked():
    r = instantly("scroll down", page(reveals=False, wheel=False))
    assert (r.outcome.status, r.outcome.message) == ("unverified", "Tried to scroll down 0.7 screens in the main part, but it did not move.")
    assert r.model.prompts == []


def test_a_name_is_not_joined_across_a_period_and_dry_run_sends_nothing():
    apps = [AppRef("Google Chrome", "test.chrome")]
    r = run(FakeDesktop(screen(), apps=apps), finish(), request="Open Google. Chrome.")
    assert r.sent == [] and len(r.model.prompts) == 1
    desktop = page()
    agent = Agent(desktop, FakeModel(), on_event=lambda _: None, confirm=lambda _: True, dry_run=True)
    assert agent.run("scroll down").message.startswith("Dry run") and desktop.sent == []


def test_read_failure_after_a_move_does_not_send_the_request_to_the_planner():
    desktop = page()

    def lost(*args):
        raise DesktopError("the page is gone")

    desktop.during = lambda: setattr(desktop, "position", lost)
    r = instantly("Scroll down", desktop)
    assert r.outcome.status == "unverified" and r.outcome.instant
    assert len(r.sent) == 1 and not r.model.prompts


@pytest.mark.parametrize("limits", [{"max_actions": 0}, {"max_seconds": -1}])
def test_limits_still_apply_to_instant_actions(limits):
    r = instantly("Scroll down", **limits)
    assert r.outcome.status == "unverified" and not r.model.prompts and not r.sent


def test_planner_evaluations_do_not_skip_the_scripted_step():
    desktop, model = page(), FakeModel(finish())
    agent = Agent(desktop, model, on_event=lambda _: None, confirm=lambda _: True)
    outcome = agent.run("Scroll down.", instant_actions=False)
    assert not outcome.instant and not desktop.sent and len(model.prompts) == 1

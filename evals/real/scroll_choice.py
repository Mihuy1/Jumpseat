"""Which tool the model picks for a scrolling request, and with what, on a made-up page in the background test browser. One
question per request, nothing is done: the screen is read as the agent reads it, with the line on where the main part is.

    JUMPSEAT_CONFIG=... uv run python -m evals.real.scroll_choice           # the model of the settings
    uv run python -m evals.real.scroll_choice --only 1,2 --times 2

A cloud model gets what the app gives it: the text out of view, drawing, and `existing` in type.
"""
from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace

from jumpseat import listing
from jumpseat.agent import scrolling
from jumpseat.agent.prompt import messages, observation, schema
from jumpseat.desktop.grouping import main_text
from jumpseat.types import Observation

from . import service
from .mac import TestMac
from .scrolling import DOWN, dialog, feed, hours, jobs


@dataclass
class Ask:
    request: str
    right: Callable[[dict, Observation], bool]
    begin: str = ""
    page: Callable[[], str] = jobs
    turns: tuple[tuple[str, str], ...] = ()  # what the model did before in this request, and what came of it


def to(low: float, high: float, part: Callable[[int, Observation], bool] | None = None) -> Callable[[dict, Observation], bool]:
    def right(call: dict, obs: Observation) -> bool:
        return (call.get("tool_name") in ("scroll_to", "scroll_to_percent") and low <= call.get("percent", -1) <= high
                and (part(call.get("id", 0), obs) if part else call.get("id") == 0))
    return right


def by(way: str, low: float, high: float, part: Callable[[int, Observation], bool] | None = None,
       ) -> Callable[[dict, Observation], bool]:
    def right(call: dict, obs: Observation) -> bool:
        return (call.get("tool_name") == "scroll" and call.get("direction") == way and low <= call.get("screens", -1) <= high
                and (part(call.get("id", 0), obs) if part else call.get("id") == 0))
    return right


def named(start: str) -> Callable[[int, Observation], bool]:
    """A thing whose name begins so."""
    def right(id: int, obs: Observation) -> bool:
        found = obs.by_id(id)
        return found is not None and found.name.startswith(start)
    return right


def in_dialog(id: int, obs: Observation) -> bool:
    """0, which is the dialog in front, or anything in it."""
    area = next((a for a in obs.areas if a.name == "dialog"), None)
    return id == 0 or area is not None and id in area.entries


def in_list(id: int, obs: Observation) -> bool:
    """A thing in the list of jobs on the left."""
    found = obs.by_id(id)
    return found is not None and found.rect.x < 450


def tool(name: str, words: str = "") -> Callable[[dict, Observation], bool]:
    return lambda call, obs: call.get("tool_name") == name and words in json.dumps(call)


MIDDLE = DOWN % 800
ASKS = [
    Ask("scroll down half way", to(45, 55)),
    Ask("scroll all the way to the bottom", to(100, 100)),
    Ask("go back up to the top", to(0, 0), MIDDLE),
    # From the top with 3 screens below, 2 screens down is two thirds too.
    Ask("scroll down two thirds of the page", lambda call, obs: to(60, 70)(call, obs) or by("down", 1.8, 2.2)(call, obs)),
    Ask("scroll down a tiny bit", by("down", 0.05, 0.5)),
    Ask("scroll down", by("down", 0.5, 1.5)),
    Ask("scroll up a little", by("up", 0.05, 0.6), MIDDLE),
    Ask("save the job", tool("click", "Save")),
    Ask("what do they say about old ovens?", tool("answer", "oven")),
    Ask("scroll the list of jobs on the left to the end", to(100, 100, in_list)),
    Ask("scroll down three screens", by("down", 2.8, 3.2)),
    Ask("scroll the list of jobs on the left down a bit", by("down", 0.05, 0.6, in_list)),
    Ask("scroll the opening hours down", by("down", 0.3, 1.5, named("Day ")), "scrollTo(0, 0)", hours),
    Ask("scroll down in the dialog a little", by("down", 0.05, 0.6, in_dialog), page=dialog),
    Ask("scroll down in the list of opening hours", by("down", 0.3, 1.5, named("Day ")), "scrollTo(0, 0)", hours),
    # After going to the bottom of a feed that kept loading more, as the agent tells it: not again.
    Ask("scroll all the way to the bottom", lambda call, obs: call.get("tool_name") in ("finish", "answer"),
        "scrollTo(0, document.scrollingElement.scrollHeight)", lambda: feed(0.2, -1),
        ((json.dumps({"thought": "I will scroll to the bottom of the page.", "tool_call": {"tool_name": "scroll_to",
                                                                                         "percent": 100, "id": 0},
                      "request_complete": False}),
          ("Scrolled to the bottom of the main part 5 times, and each time more loaded. It keeps loading more as it is "
          "scrolled, so it has no end to get to. Result: changed on screen: “Post 61”, “Post 62”, “Post 63”, “Post 64”")),)),
]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--only", default="", help="numbers from 1, such as 1,4")
    p.add_argument("--times", type=int, default=1)
    p.add_argument("--list", action="store_true", help="print the start of what the model reads")
    p.add_argument("--port", type=int, default=9347, help="of the test browser, so that several can run at once")
    service.arguments(p)
    args = p.parse_args()
    chosen = [(i, a) for i, a in enumerate(ASKS, 1) if not args.only or str(i) in args.only.split(",")]
    mac, right, asked = TestMac(port=args.port), 0, 0
    try:
        mac.reset(("about:blank",), "Safari")
        with service.chosen(SimpleNamespace(url=args.url, model=args.model), frozenset({"Safari"})) as model:
            cloud = bool(model.host)
            for _ in range(args.times):
                for i, ask in chosen:
                    if model.over:
                        break
                    mac.page.goto("about:blank")  # a new window object for each page and its script
                    mac.page.set_content(ask.page())
                    time.sleep(0.3)
                    mac.page.evaluate(ask.begin or "0")
                    time.sleep(1.0 if ask.turns else 0.5)
                    obs = mac.observe()
                    obs.column = mac.column(main_text(obs)) if cloud else None
                    obs.position = scrolling.where(mac, obs) if cloud else None
                    shown = listing.describe(obs, more=listing.MORE if cloud else 0)
                    seen = observation(obs, shown.text, where=scrolling.line(obs.position))
                    if args.list:
                        print(seen[:900])
                    sliders = frozenset(e.id for e in obs.elements if e.role == "slider" and e.id in shown.ids)
                    try:
                        answer = json.loads(model.complete(messages(ask.request, list(ask.turns), seen, "", cloud, cloud),
                                                           schema(shown.ids, False, sliders, cloud, cloud), stop=mac.stop))
                    except service.ModelError as error:
                        print(f"FAIL {i:2} {ask.request!r}: {error}", flush=True)
                        continue
                    call = {k: v for k, v in answer["tool_call"].items() if k != "marks" or v}
                    ok = ask.right(call, obs)
                    right, asked = right + ok, asked + 1
                    target = obs.by_id(call.get("id") or 0)
                    print(f"{'OK  ' if ok else 'MISS'} {i:2} {ask.request!r}: {json.dumps(call, ensure_ascii=False)[:160]} "
                          f"complete={answer['request_complete']}"
                          + (f" [id is {target.role} {target.name[:25]!r} at x={target.rect.x:.0f}]" if target else ""),
                          flush=True)
    finally:
        mac.shut()
        print(f"== {right}/{asked}")


if __name__ == "__main__":
    main()

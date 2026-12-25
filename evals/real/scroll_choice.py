"""Which tool the model picks for a scrolling request, and with what, on a made-up page in the background test browser. One
question per request, nothing is done: the screen is read as the agent reads it, with the line on where the main part is.

    OPENSKYDIVE_CONFIG=... uv run python -m evals.real.scroll_choice           # the model of the settings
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

from openskydive import listing
from openskydive.agent import scrolling
from openskydive.agent.prompt import messages, observation, schema
from openskydive.desktop.grouping import main_text
from openskydive.types import Observation

from . import service
from .mac import TestMac
from .scrolling import DOWN, jobs


@dataclass
class Ask:
    request: str
    right: Callable[[dict, Observation], bool]
    begin: str = ""


def to(low: float, high: float, part: Callable[[int, Observation], bool] | None = None) -> Callable[[dict, Observation], bool]:
    def right(call: dict, obs: Observation) -> bool:
        return (call.get("tool_name") == "scroll_to" and low <= call.get("percent", -1) <= high
                and (part(call.get("id", 0), obs) if part else call.get("id") == 0))
    return right


def by(way: str, low: float, high: float) -> Callable[[dict, Observation], bool]:
    def right(call: dict, obs: Observation) -> bool:
        return (call.get("tool_name") == "scroll" and call.get("direction") == way and low <= call.get("screens", -1) <= high
                and call.get("id") == 0)
    return right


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
]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--only", default="", help="numbers from 1, such as 1,4")
    p.add_argument("--times", type=int, default=1)
    p.add_argument("--list", action="store_true", help="print the start of what the model reads")
    service.arguments(p)
    args = p.parse_args()
    chosen = [(i, a) for i, a in enumerate(ASKS, 1) if not args.only or str(i) in args.only.split(",")]
    mac, right, asked = TestMac(port=9347), 0, 0
    try:
        mac.reset(("about:blank",), "Safari")
        with service.chosen(SimpleNamespace(url=args.url, model=args.model), frozenset({"Safari"})) as model:
            cloud = bool(model.host)
            for _ in range(args.times):
                for i, ask in chosen:
                    if model.over:
                        break
                    mac.page.set_content(jobs())
                    mac.page.evaluate(ask.begin or "0")
                    time.sleep(0.5)
                    obs = mac.observe()
                    obs.column = mac.column(main_text(obs)) if cloud else None
                    obs.position = scrolling.where(mac, obs)
                    shown = listing.describe(obs, more=listing.MORE if cloud else 0)
                    seen = observation(obs, shown.text, where=scrolling.line(obs.position))
                    if args.list:
                        print(seen[:900])
                    sliders = frozenset(e.id for e in obs.elements if e.role == "slider" and e.id in shown.ids)
                    try:
                        answer = json.loads(model.complete(messages(ask.request, [], seen, "", cloud, cloud),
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

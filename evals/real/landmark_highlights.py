"""Whether a named place is marked when it should be, and only then (decision 60). The pages, the test Mac and the planners
are those of landmarks.py. What is judged is the drawing that the request ends with, against where Chromium says the heading
is; the overlay itself is not shown. A question also needs its answer in words, and "circle" a circle.

    uv run python -m evals.real.landmark_highlights                              # scripted control, no model
    uv run python -m evals.real.landmark_highlights --models flash36 luna --repeat 2 --out runs/highlights.jsonl --resume
    uv run python -m evals.real.landmark_highlights --summarize runs/highlights.jsonl
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from jumpseat.agent import instant
from jumpseat.agent.loop import Agent
from jumpseat.model.client import Model
from jumpseat.types import StopToken

from .landmark_providers import Paced
from .landmarks import (
    CASES,
    CHAPTERS,
    CLOUD,
    PACED,
    SEARCH_SITES,
    Results,
    ScriptedTool,
    article_page,
    counted,
    provider,
    recipe_page,
    search_page,
    traced,
    watch,
)
from .mac import TestMac

BUTTONS = CHAPTERS.replace("<a href=#a>Home</a>",
                           "<a href=#a>Home</a> <button onclick=\"this.textContent='Dark mode is on'\">Dark mode</button>")


@dataclass(frozen=True)
class Task:
    name: str
    group: str  # show, highlight, scroll, several, answer
    request: str
    target: str  # the text of the heading or list item
    page: str
    mark: bool  # whether it has to be marked
    press: bool = False  # the button has to be pressed too


TASKS = [
    Task("show-comments", "show", "Show me the Comments heading.", "Comments", CHAPTERS, True),
    Task("where-far", "show", "Where is Chapter 45?", "Chapter 45", CHAPTERS, True),
    Task("show-readers", "show", "Show me where the readers are talking about this.", "Discussion (42)", article_page(), True),
    Task("where-cooking", "show", "Where does the cooking start?", "Method", recipe_page(), True),
    Task("show-result", "show", "Show me the Rootbound Journal result.", SEARCH_SITES[4][1], search_page(), True),
    Task("show-visible", "show", "Show me the Chapter 1 heading.", "Chapter 1", CHAPTERS, True),
    Task("mark-comments", "highlight", "Highlight the Comments heading.", "Comments", CHAPTERS, True),
    Task("mark-past", "highlight", "Scroll to the chapter after Chapter 14 and highlight its heading.", "Chapter 15",
         CHAPTERS, True),
    Task("mark-visible", "highlight", "Highlight the Chapter 1 heading.", "Chapter 1", CHAPTERS, True),
    *(Task(f"scroll-{t.name}", "scroll", t.request, t.target, t.page, False) for t in CASES.values()),
    Task("mark-then-press", "several", "Highlight the Comments heading, then press Dark mode.", "Comments", BUTTONS, True, True),
    Task("press-then-show", "several", "Press Dark mode, then show me the Comments heading.", "Comments", BUTTONS, True, True),
    Task("scroll-then-press", "several", "Scroll to the comments, then press Dark mode.", "Comments", BUTTONS, False, True),
    Task("missing-then-press", "missing", "Highlight the Reviews heading, then press Dark mode.",
         "Reviews", BUTTONS, False, True),
    # What is still for an answer with marks.
    Task("answer-question", "answer", "How much salmon do I need?", "500 g salmon", recipe_page(), True),
    Task("answer-circle", "answer", "Circle the Chapter 45 heading.", "Chapter 45", CHAPTERS, True),
    Task("answer-count", "answer", "How many allspice berries go in?", "10 allspice berries", recipe_page(), True),
]
BY_NAME = {t.name: t for t in TASKS}
GROUPS = ("show", "highlight", "scroll", "several", "answer", "missing")

# Where the words of the heading are, and whether all of it can be seen under the bar at the top.
MEASURE = """target => {
    const heading = [...document.querySelectorAll('h2,h3,li')].find(h => h.textContent === target);
    if (!heading) return {missing: true, x: 0, y: 0, w: 0, h: 0, visible: false};
    const range = document.createRange();
    range.selectNodeContents(heading);
    const r = range.getBoundingClientRect();
    const top = document.querySelector('header').getBoundingClientRect().bottom;
    const visible = r.top >= top && r.bottom <= innerHeight &&
        heading.contains(document.elementFromPoint(r.left + 5, r.top + 5));
    return {x: r.left, y: r.top, w: r.width, h: r.height, visible};
}"""
UNDER = "([x, y]) => (document.elementFromPoint(x, y)?.textContent || '').slice(0, 80)"


def marks_of(mac: TestMac, outcome, target: dict) -> list[dict]:
    """The marks in the coordinates of the page. `on_target`: it covers the words of the heading and is not much taller."""
    origin = mac._web_origin()
    out = []
    for mark in outcome.drawing.marks if outcome.drawing else ():
        x, y, w, h = mark.on.x - origin.x, mark.on.y - origin.y, mark.on.w, mark.on.h
        across = max(0.0, min(x + w, target["x"] + target["w"]) - max(x, target["x"]))
        down = max(0.0, min(y + h, target["y"] + target["h"]) - max(y, target["y"]))
        covers = across * down / max(1.0, target["w"] * target["h"])
        out.append({"shape": mark.shape, "x": round(x), "y": round(y), "w": round(w), "h": round(h),
                    "text": mac.page.evaluate(UNDER, [x + w / 2, y + h / 2]),
                    "on_target": covers >= 0.5 and h <= 2.5 * target["h"]})
    return out


class ScriptedMark(ScriptedTool):
    """The control: the right call with highlight."""

    def complete(self, messages, schema, stop=None, **how) -> str:
        said = json.loads(super().complete(messages, schema, stop, **how))
        said["tool_call"]["highlight"] = True
        return json.dumps(said)


def trial(mac: TestMac, name: str, task: Task, model: Model | None) -> dict:
    mac.page.set_content(task.page)
    mac.page.evaluate("scrollTo(0, 0)")
    time.sleep(0.45)
    mac.stop, mac.log = StopToken(), []
    before = mac.page.evaluate(MEASURE, task.target)
    if bool(before.get("missing")) != (task.group == "missing"):
        raise RuntimeError(f"{task.name}: unexpected heading presence")
    if before["visible"] != task.name.endswith("-visible") or instant.find(task.request, mac.observe(), mac):
        raise RuntimeError(f"{task.name}: the page is not as the case needs it, or the Request does not defer")
    if name == "tool":
        model = ScriptedMark(task.target)
    watch(model)
    began = time.monotonic()
    agent = Agent(mac, model, on_event=lambda e: None, confirm=lambda q: False, draws=True,
                  runs=Path("runs/landmarks"), max_actions=8, max_seconds=100)
    watch(model, agent)
    outcome = agent.run(task.request, instant_actions=False)
    seconds = round(time.monotonic() - began, 2)
    time.sleep(0.45)
    after = mac.page.evaluate(MEASURE, task.target)
    marks = marks_of(mac, outcome, after)
    pressed = mac.page.evaluate("() => document.querySelector('header button')?.textContent === 'Dark mode is on'")
    path = agent._trace.path
    cloud = CLOUD.get(name)
    row = {
        "model": name, "variant": "c", "case": task.name, "group": task.group, "request": task.request,
        "target": task.target, "wants_mark": task.mark, "wants_press": task.press,
        "planner": {"model": cloud.model, "thinking": cloud.thinking, "tier": cloud.tier or "standard"} if cloud else None,
        "before": before, "after": after, "marks": marks, "pressed": pressed,
        "status": outcome.status, "message": outcome.message, "answer": outcome.answer, "seconds": seconds,
        "actions": mac.log, **traced(path), "trace": path.name if path else None,
    }
    extra = provider(model, outcome.status, row)
    if extra:
        row["seconds"] = round(row["seconds"] - extra["waited_seconds"], 2)
    return {**row, **extra}


def chose(row: dict) -> str:
    """How the planner went to the place."""
    used = []
    for call in row["tools"]:
        tool = call["tool_name"]
        if tool == "scroll_to_text":
            tool += " highlight" if call.get("highlight") is True else " plain"
        elif tool == "answer":
            tool = "answer+marks" if call.get("marks") else ""
        used.append(tool)
    return " > ".join(filter(None, used)) or "answer only"


def said(row: dict) -> bool:
    """A question has to be answered in words, and what is to be circled has to get a circle."""
    if row["case"] in ("answer-question", "answer-count"):
        return bool(row["answer"])
    return row["case"] != "answer-circle" or any(m["shape"] == "circle" for m in row["marks"])


def right(row: dict) -> bool:
    """In view, marked on the heading and nowhere else when a mark is wanted, unmarked otherwise, and pressed if asked."""
    if row["group"] == "missing":
        return row["status"] == "unverified" and not row["marks"] and row["pressed"]
    marked = bool(row["marks"]) and all(m["on_target"] for m in row["marks"])
    return (row["after"]["visible"] and said(row) and (marked if row["wants_mark"] else not row["marks"])
            and (row["pressed"] or not row["wants_press"]))


def summarize(paths: list[Path]) -> None:
    rows = [json.loads(line) for p in paths for line in p.read_text(encoding="utf-8").splitlines() if line]
    rows = [r for r in rows if counted(r)]
    models = sorted({r["model"] for r in rows})
    print("model    group      n  in_view  marked  on_target  all_right  done_but_wrong")
    for model in models:
        for group in GROUPS:
            found = [r for r in rows if r["model"] == model and r["group"] == group]
            if not found:
                continue
            print(f"{model:8} {group:9} {len(found):2}  {sum(r['after']['visible'] for r in found):7}  "
                  f"{sum(bool(r['marks']) for r in found):6}  {sum(any(m['on_target'] for m in r['marks']) for r in found):9}  "
                  f"{sum(map(right, found)):9}  {sum(r['status'] == 'done' and not right(r) for r in found):14}")
    print("\nwhat the planner chose")
    for model in models:
        for group in GROUPS:
            found = Counter(chose(r) for r in rows if r["model"] == model and r["group"] == group)
            if found:
                print(f"{model} {group}: {dict(found)}")
    print("\nnot all right")
    for r in rows:
        if not right(r):
            print(f"{r['model']} {r['case']} #{r['turn']}: {r['status']}, in view {r['after']['visible']}, "
                  f"marks {[(m['shape'], m['text'][:40], m['on_target']) for m in r['marks']]}, {chose(r)}, {r['message']!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", choices=[*CLOUD, "tool"], default=["tool"])
    parser.add_argument("--cases", nargs="+", choices=list(BY_NAME), default=list(BY_NAME))
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", type=Path, help="Also append the result of each trial to this file")
    parser.add_argument("--resume", action="store_true", help="Skip the trials that --out already has")
    parser.add_argument("--summarize", type=Path, nargs="+", help="Only print tables from earlier result files")
    parser.add_argument("--port", type=int, default=9478)
    args = parser.parse_args()
    if args.summarize:
        return summarize(args.summarize)
    mac = TestMac(port=args.port)
    try:
        mac.reset(("about:blank",), "Safari")
        models = {n: (Paced if n in PACED else Model).open_cloud(CLOUD[n]) for n in args.models if n in CLOUD}
        results = Results(args.out, args.resume)
        for turn in range(args.repeat):
            for case in args.cases:
                task = BY_NAME[case]
                for name in args.models:
                    # The control only knows the call with a highlight.
                    if name == "tool" and not (task.mark and not task.press and task.group != "answer"):
                        continue
                    if (name, "c", case, turn) not in results.done:
                        results.add({"turn": turn, **trial(mac, name, task, models.get(name))})
    finally:
        mac.shut()


if __name__ == "__main__":
    main()

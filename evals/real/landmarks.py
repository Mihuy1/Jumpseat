"""Measure the requested place in Chromium independently of Jumpseat's completion status.

Compares planner variants (see landmark_variants.py) on made-up pages. Without --models it runs scripted
controls, which need no model."""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from jumpseat.agent import instant
from jumpseat.model.client import Model
from jumpseat.settings import OPENAI_ADDRESS, Cloud
from jumpseat.types import StopToken

from . import landmark_variants
from .landmark_providers import FATAL, Paced
from .landmark_variants import VARIANTS
from .mac import TestMac
from .scrolling import By, Case, Scripted, ScriptedBy, plain

CLOUD = {
    "flash": Cloud(model="gemini-3.5-flash-lite", thinking="medium", tier=""),
    "luna": Cloud(OPENAI_ADDRESS, "gpt-6-luna", thinking="medium", tier="", auth="chatgpt"),
    "inkling": Cloud("https://api.cerebras.ai/v1", "inkling-2-small", thinking="medium", tier=""),
    "flash36": Cloud(model="gemini-3.6-flash", thinking="medium", tier=""),
}
PACED = ("inkling", "flash36")  # waited for and retried, see landmark_providers.py

# --- pages ---------------------------------------------------------------------------------------------------------------

PAGE = ("<!doctype html><title>{title}</title><style>body{{font:16px/1.5 sans-serif;margin:0 0 0 40px;width:700px}}"
        "header{{position:sticky;top:0;height:56px;background:#eef;z-index:2}}section.box{{border:1px solid #ccd;"
        "background:#f6f7ff;padding:12px;margin:12px 0}}h3{{margin:4px 0}}.site{{color:#555;margin:18px 0 0}}</style>"
        "<header>{header}</header><main>{body}</main>")


def _paragraphs(sentences: list[str], count: int) -> str:
    """Paragraphs that differ from each other, so that none is taken for a repeat."""
    return "".join(f"<p>{' '.join(sentences[(i + k) % len(sentences)] for k in range(4))} ({i + 1})</p>"
                   for i in range(count))


SEARCH_SITES = [
    ("Leafwise", "How to repot a monstera without shocking it",
     "Water the day before, lift the plant by the base and keep as much of the old soil as you can."),
    ("Urban Jungle Diaries", "Monstera repotting: when, how and what soil",
     "Spring is the easiest time. Roots that circle the bottom of the pot mean it is ready."),
    ("The Patient Gardener", "Repotting a root-bound monstera, step by step",
     "Loosen the circling roots with your fingers and trim only what is soft or black."),
    ("Windowsill Weekly", "The right pot size for a growing monstera",
     "Go up by five centimetres. A much larger pot stays wet for too long."),
    ("Rootbound Journal", "Why your monstera droops after repotting",
     "A week of drooping is common. Bright indirect light and patience usually fix it."),
    ("Greenhouse Notes", "Soil mixes for aroids, compared",
     "Bark, perlite and coir in equal parts drain fast and hold enough water."),
]


def search_page() -> str:
    """A results page whose AI overview is taller than the window and names the sites of results further down."""
    advice = ["Choose a pot only slightly larger than the old one.", "Use a loose mix that drains quickly.",
              "Support the stem with a moss pole while the roots settle.", "Water thoroughly once, then let it dry.",
              "Keep it out of direct sun for a week.", "Wear gloves, as the sap can irritate skin."]
    overview = ("<section class=box><h2>AI Overview</h2><p>According to <a href=#s5>Rootbound Journal</a> and "
                "<a href=#s1>Leafwise</a>, repotting a monstera is best done in spring.</p>"
                "<ul>" + "".join(f"<li>{a}</li>" for a in advice) + "</ul>" + _paragraphs(advice, 7)
                + "<p>Sources: Leafwise, Rootbound Journal, Windowsill Weekly.</p></section>")
    ads = "".join(f"<p class=site>Sponsored · {s}</p><h3><a href=#ad>{t}</a></h3><p>Free delivery on orders this week.</p>"
                  for s, t in (("PotBarn", "Monstera repotting kits"), ("Verdant Supply", "Ready-mixed aroid soil")))
    results = [f"<p class=site>{site}</p><h3><a href=#r{i}>{title}</a></h3><p>{snippet}</p>"
               for i, (site, title, snippet) in enumerate(SEARCH_SITES)]
    asked = ("<section class=box><h2>People also ask</h2><p>Should I water after repotting?</p>"
             "<p>Can a monstera stay root-bound?</p><p>What month is best?</p></section>")
    results.insert(2, asked)
    return PAGE.format(title="how to repot a monstera - Search",
                       header="<input aria-label=Search value='how to repot a monstera'>",
                       body=overview + ads + "".join(results) + "<p>More results</p>" + _paragraphs(advice, 6))


def article_page() -> str:
    """A news story with the readers' talk under it, after related stories that mention comments."""
    story = ["The night ferry will sail again from April, the harbour board said on Tuesday.",
             "Crews spent the winter refitting the old vessel in the eastern dock.",
             "Fares stay where they were before the route was dropped.",
             "Shop owners on the quay expect later evenings and more visitors.",
             "The timetable has two crossings after ten at night.",
             "Residents of the outer islands had campaigned for it for three years."]
    related = "".join(f"<li><a href=#x{i}>{t}</a> — {n} comments</li>" for i, (t, n) in enumerate(
        (("Harbour dredging begins", 12), ("Fish market moves indoors", 31), ("Tram line study delayed", 7))))
    replies = "".join(f"<p><b>Reader {i + 1}</b> · {i + 2} hours ago</p><p>{line}</p>" for i, line in enumerate(
        ["About time. I missed that crossing.", "Will bicycles be free on board?", "Ten is still early for shift workers.",
         "My grandmother took it every week.", "Hope the toilets were refitted too.", "Who pays if it runs empty?",
         "Booking a cabin would be lovely.", "Please keep the café open."]))
    return PAGE.format(title="The night ferry is coming back", header="<a href=#h>Harbour Gazette</a>",
                       body="<h1>The night ferry is coming back</h1>" + _paragraphs(story, 16)
                       + f"<h2>Related stories</h2><ul>{related}</ul><h2>Discussion (42)</h2>{replies}"
                       + "<h2>Newsletter</h2>" + _paragraphs(story, 5))


def recipe_page() -> str:
    """A recipe with a long story first, then the ingredients and then the cooking."""
    story = ["My aunt made this stew whenever the weather turned.", "The smell of dill filled the whole stairwell.",
             "We ate it from blue bowls at a table that was too small.", "Nobody ever wrote the amounts down.",
             "It took me many autumns to get it close.", "Good potatoes matter more than anything else."]
    things = ["500 g salmon", "600 g potatoes", "1 leek", "2 carrots", "1 onion", "1 litre fish stock", "200 ml cream",
              "1 bunch dill", "2 bay leaves", "10 allspice berries", "1 tbsp butter", "salt", "white pepper", "1 lemon"]
    steps = ["Melt the butter and soften the onion and leek.", "Add the carrots and stir for a minute.",
             "Pour in the stock and drop in the bay leaves.", "Add the potatoes and simmer until nearly tender.",
             "Crush the allspice and add it.", "Cut the salmon into cubes.", "Lower the salmon into the pot.",
             "Keep it below a boil for five minutes.", "Stir in the cream gently.", "Season with salt and pepper.",
             "Take it off the heat and add the dill.", "Let it rest before serving."]
    return PAGE.format(title="Autumn salmon soup", header="<a href=#h>Kitchen table</a>",
                       body="<h1>Autumn salmon soup</h1>" + _paragraphs(story, 9) + "<h2>Ingredients</h2><ul>"
                       + "".join(f"<li>{t}</li>" for t in things) + "</ul><h2>Method</h2><ol>"
                       + "".join(f"<li><p>{s} It is worth taking your time over this part.</p></li>" for s in steps)
                       + "</ol><h2>Notes</h2>" + _paragraphs(story, 6))


@dataclass(frozen=True)
class Task:
    name: str
    request: str
    target: str  # the text of the heading that has to be in view
    page: str
    core: bool = False


CHAPTERS = plain(55).replace("Chapter 8<", "Comments<")
CASES = {t.name: t for t in [
    Task("comments", "Scroll down to the comments.", "Comments", CHAPTERS, core=True),
    Task("past", "Scroll down just past Chapter 14 so I can read the start of the next chapter.", "Chapter 15",
         CHAPTERS, core=True),
    Task("far", "Scroll down to Chapter 45.", "Chapter 45", CHAPTERS, core=True),
    Task("search-first", "Skip the AI overview and the ads and scroll to the first regular result.",
         SEARCH_SITES[0][1], search_page()),
    Task("search-named", "Scroll down to the Rootbound Journal result, not the AI overview.", SEARCH_SITES[4][1],
         search_page()),
    Task("readers", "Take me to where the readers are talking about this.", "Discussion (42)", article_page()),
    Task("cooking", "Get me past the ingredients to where the cooking starts.", "Method", recipe_page()),
]}
SHOW = {
    "comments": "Show me the Comments heading.",
    "past": "Show me the heading of the chapter immediately after Chapter 14.",
    "far": "Show me the Chapter 45 heading.",
}

# Requests for an amount, which B's and C's instructions must leave alone. Each: request, where the page starts in pixels,
# and whether the end position is right, from scrollY, the window height and the share of the whole length.
AMOUNTS = {
    "two-screens": ("Scroll down two screens.", 0, lambda y, h, share: abs(y - 2 * h) <= 0.3 * h),
    "a-bit": ("Move down just a little.", 0, lambda y, h, share: 0 < y <= 0.6 * h),
    "half-way": ("Go to about the middle of the page.", 0, lambda y, h, share: abs(share - 0.5) <= 0.05),
    "bottom": ("Take me all the way to the end.", 0, lambda y, h, share: share >= 0.99),
    "back-up": ("Get me back to the very top.", 6000, lambda y, h, share: y <= 1),
    "further": ("Keep going down, one more screen.", 3000, lambda y, h, share: abs(y - 3000 - h) <= 0.3 * h),
}
AT = """() => ({scrollY, height: innerHeight,
    share: scrollY / (document.scrollingElement.scrollHeight - innerHeight)})"""


def amount_trial(mac: TestMac, name: str, case: str, variant: str, model: Model) -> dict:
    request, start, right = AMOUNTS[case]
    mac.page.set_content(CHAPTERS)
    mac.page.evaluate(f"scrollTo(0, {start})")
    time.sleep(0.45)
    mac.stop, mac.log = StopToken(), []
    instantly = instant.find(request, mac.observe(), mac) is not None  # the app would not ask a planner then
    watch(model)
    with landmark_variants.variant(variant) as agent_type:
        agent = agent_type(mac, model, on_event=lambda e: None, confirm=lambda q: False, draws=True,
                           runs=Path("runs/landmarks"), max_actions=8, max_seconds=100)
        watch(model, agent)
        outcome = agent.run(request, instant_actions=False)
    time.sleep(0.45)
    after = mac.page.evaluate(AT)
    seen = traced(agent._trace.path)
    used = [c["tool_name"] for c in seen["tools"]]
    return {"model": name, "variant": variant, "case": case, "request": request, "instant_would": instantly,
            "after": after, "right": right(after["scrollY"], after["height"], after["share"]),
            "by_amount": bool(used) and used[0] in ("scroll", "scroll_to", "scroll_to_percent"), "status": outcome.status,
            "message": outcome.message, **seen, **provider(model, outcome.status, seen)}


# `visible`: the whole heading is between the sticky header and the bottom, with nothing over it.
# `readable`: it is also high enough that what follows it can be read, or the page ends there.
MEASURE = """target => {
    const heading = [...document.querySelectorAll('h2,h3')].find(h => h.textContent === target);
    const r = heading.getBoundingClientRect();
    const top = document.querySelector('header').getBoundingClientRect().bottom;
    const visible = r.top >= top && r.bottom <= innerHeight &&
        heading.contains(document.elementFromPoint(r.left + 5, r.top + 5));
    const atEnd = scrollY >= document.scrollingElement.scrollHeight - innerHeight - 2;
    const readable = visible && (r.top - top <= 0.6 * (innerHeight - top) || atEnd);
    return {scrollY, y: r.top, height: innerHeight, visible, readable};
}"""


# --- one trial -----------------------------------------------------------------------------------------------------------


class ScriptedTool:
    """Calls `scroll_to_text` on the right heading: the control for variant C."""

    host = "written.answers"

    def __init__(self, target: str) -> None:
        self.target = target

    def complete(self, messages, schema, stop=None, **how) -> str:
        on = {"id": 0, "words": self.target, "area": "below, not on screen"}
        return json.dumps({"thought": "", "tool_call": {"tool_name": "scroll_to_text", "on": on, "highlight": False},
                           "request_complete": True})


def traced(path: Path | None) -> dict:
    """What the planner chose, from the trace."""
    out = {"tools": [], "model_seconds": 0.0, "events": []}
    for line in path.read_text(encoding="utf-8").splitlines() if path else []:
        record = json.loads(line)
        kind = record["kind"]
        if kind == "decision":
            out["model_seconds"] = round(out["model_seconds"] + record.get("model_seconds", 0), 2)
            try:
                out["tools"].append(json.loads(record["answer"])["tool_call"])
            except (ValueError, KeyError, TypeError):
                out["tools"].append({"tool_name": "unusable", "error": record.get("error", "")})
        elif kind in ("drawing", "scroll", "scroll_to_text", "result", "action"):
            out["events"].append({k: v for k, v in record.items() if k != "t"})
    return out


def trial(mac: TestMac, name: str, case: str, variant: str, model: Model | None, show: bool = False) -> dict:
    task = CASES[case]
    request = SHOW[case] if show else task.request
    mac.page.set_content(task.page)
    mac.page.evaluate("scrollTo(0, 0)")
    time.sleep(0.45)
    mac.stop, mac.log = StopToken(), []
    before = mac.page.evaluate(MEASURE, task.target)
    if before["visible"] or instant.find(request, mac.observe(), mac):
        raise RuntimeError(f"{case} needs an offscreen target and a Request that defers")
    if name == "reveal":
        model = Scripted(Case(case, task.page, [task.target]), mac)
    elif name == "tool":
        model, variant = ScriptedTool(task.target), "c"
    elif name == "overshoot":
        model = ScriptedBy(By(case, task.page, {"tool_name": "scroll", "direction": "down", "screens": 6}))
    watch(model)
    began = time.monotonic()
    with landmark_variants.variant(variant) as agent_type:
        agent = agent_type(mac, model, on_event=lambda e: None, confirm=lambda q: False, draws=True,
                           runs=Path("runs/landmarks"), max_actions=8, max_seconds=100)
        watch(model, agent)
        outcome = agent.run(request, instant_actions=False)
    seconds = round(time.monotonic() - began, 2)
    time.sleep(0.45)
    after = mac.page.evaluate(MEASURE, task.target)
    path = agent._trace.path
    row = {
        "model": name,
        "variant": variant,
        "case": case,
        "core": task.core,
        "request": request,
        "target": task.target,
        "before": before,
        "after": after,
        "status": outcome.status,
        "message": outcome.message,
        "seconds": seconds,
        "actions": mac.log,
        **traced(path),
        "trace": path.name if path else None,
        "false_finish": outcome.status == "done" and not after["visible"],
    }
    extra = provider(model, outcome.status, row)
    if extra:
        row["seconds"] = round(row["seconds"] - extra["waited_seconds"], 2)
    return {**row, **extra}


def watch(model: Model | None, agent=None) -> None:
    """Before a trial, and again once its agent exists."""
    if isinstance(model, Paced):
        if agent is None:
            model.begin()
        model.agent = agent


def provider(model: Model | None, status: str, seen: dict) -> dict:
    """What happened between a paced model and its service. `failure` tells a planner that gave no usable answer
    ("model_output", a miss) from a service that did not let it answer (anything else, not counted)."""
    if not isinstance(model, Paced):
        return {}
    model.agent = None
    # Waits are inside the time the trace gives for the model.
    seen["model_seconds"] = round(max(0.0, seen["model_seconds"] - model.waited), 2)
    failure = model.gave_up or ("model_output" if status == "failed" else "")
    return {"model_seconds": seen["model_seconds"], "failure": failure, "waited_seconds": round(model.waited, 2),
            "requests": model.calls, "incidents": model.incidents}


def counted(row: dict) -> bool:
    """A trial that says something about the planner."""
    return row.get("failure", "") in ("", "model_output") if "failure" in row else row["status"] != "failed"


class Results:
    """One JSON line for each trial, written as soon as it ends, so that a run can be taken up again."""

    def __init__(self, out: Path | None, resume: bool) -> None:
        self.out, self.done = out, set()
        if out:
            out.parent.mkdir(parents=True, exist_ok=True)
            if resume and out.exists():
                self.done = {(r["model"], r["variant"], r["case"], r["turn"])
                             for r in map(json.loads, out.read_text(encoding="utf-8").splitlines()) if counted(r)}

    def add(self, row: dict) -> None:
        line = json.dumps(row, ensure_ascii=False)
        print(line, flush=True)
        lost = row.get("failure", "") not in ("", "model_output")
        if self.out:
            # Trials the service did not allow go to their own file, and are run again on resume.
            to = self.out.with_suffix(".lost.jsonl") if lost else self.out
            with to.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        if row.get("failure") in FATAL:
            raise SystemExit(f"Stopped: {row['model']} {row['failure']}. Run again with --resume.")


# --- summary -------------------------------------------------------------------------------------------------------------


def summarize(paths: list[Path]) -> None:
    rows = [json.loads(line) for p in paths for line in p.read_text(encoding="utf-8").splitlines() if line]
    cells: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        cells[r["model"], r["variant"]].append(r)
    print("model  variant  hit  readable  false_finish  honest_miss  failed  calls/trial  model_s/trial  total_s/trial")
    for (model, variant), found in sorted(cells.items()):
        ran = [r for r in found if counted(r)]
        n = len(ran)
        if not n:
            print(f"{model} {variant}: all {len(found)} failed")
            continue
        print(f"{model:7} {variant:7}  {sum(r['after']['visible'] for r in ran)}/{n}  "
              f"{sum(r['after']['readable'] for r in ran)}/{n}  {sum(r['false_finish'] for r in ran)}/{n}  "
              f"{sum(not r['after']['visible'] and r['status'] != 'done' for r in ran)}/{n}  {len(found) - n}  "
              f"{sum(len(r['tools']) for r in ran) / n:.2f}  {sum(r['model_seconds'] for r in ran) / n:.1f}  "
              f"{sum(r['seconds'] for r in ran) / n:.1f}")
    print("\nper case (heading in view / trials)")
    names = sorted(cells)
    print("case".ljust(14) + "".join(f"{m}-{v}".rjust(10) for m, v in names))
    for case in CASES:
        line = case.ljust(14)
        for key in names:
            ran = [r for r in cells[key] if r["case"] == case and counted(r)]
            line += f"{sum(r['after']['visible'] for r in ran)}/{len(ran)}".rjust(10)
        print(line)
    print("\nfirst choice of the planner")
    for key in names:
        first: dict[str, int] = defaultdict(int)
        for r in cells[key]:
            if r["tools"]:
                call = r["tools"][0]
                tool = call["tool_name"]
                if tool == "answer":
                    tool = "answer with marks" if call.get("marks") else "answer without marks"
                first[tool] += 1
        print(f"{key[0]}-{key[1]}: {dict(first)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", choices=[*CLOUD, "reveal", "tool", "overshoot"],
                        default=["reveal", "tool", "overshoot"])
    parser.add_argument("--variants", nargs="+", choices=list(VARIANTS), default=["a"],
                        help="Only for cloud models; the order is rotated from trial to trial")
    parser.add_argument("--cases", nargs="+", choices=list(CASES), default=None)
    parser.add_argument("--show", action="store_true", help="Ask to be shown the same headings (core cases only)")
    parser.add_argument("--repeat", type=int, default=1, help="Trials of each core case")
    parser.add_argument("--repeat-new", type=int, default=None, help="Trials of each other case, by default as --repeat")
    parser.add_argument("--out", type=Path, help="Also append the result of each trial to this file")
    parser.add_argument("--resume", action="store_true", help="Skip the trials that --out already has")
    parser.add_argument("--summarize", type=Path, nargs="+", help="Only print tables from earlier result files")
    parser.add_argument("--print-prompts", action="store_true", help="Only print the system prompt of each variant")
    parser.add_argument("--amounts", action="store_true",
                        help="Only check that requests for an amount still scroll by amount (needs --models)")
    parser.add_argument("--port", type=int, default=9476)
    args = parser.parse_args()
    if args.summarize:
        return summarize(args.summarize)
    if args.print_prompts:
        for v in args.variants:
            print(f"===== {v} =====\n{landmark_variants.system(v)}\n")
        return None
    cases = args.cases or [c for c in CASES if not args.show or c in SHOW]
    if args.show and set(cases) - set(SHOW):
        parser.error("--show only works with the core cases")
    repeats = {c: args.repeat if CASES[c].core or args.repeat_new is None else args.repeat_new for c in cases}
    mac = TestMac(port=args.port)
    try:
        mac.reset(("about:blank",), "Safari")
        models = {n: (Paced if n in PACED else Model).open_cloud(CLOUD[n]) for n in args.models if n in CLOUD}
        results = Results(args.out, args.resume)
        if args.amounts:
            for turn in range(args.repeat):
                for case in AMOUNTS:
                    for name, model in models.items():
                        for variant in args.variants:
                            if (name, variant, case, turn) not in results.done:
                                results.add({"turn": turn, **amount_trial(mac, name, case, variant, model)})
            return None
        for turn in range(max(repeats.values())):
            for at, case in enumerate(cases):
                if turn >= repeats[case]:
                    continue
                for name in args.models:
                    # Rotated, so that no variant always goes first.
                    shift = (turn + at) % len(args.variants)
                    variants = args.variants[shift:] + args.variants[:shift] if name in CLOUD else ["a"]
                    if name == "overshoot" and case != "past":
                        continue
                    for variant in variants:
                        if (name, variant, case, turn) not in results.done:
                            results.add({"turn": turn, **trial(mac, name, case, variant, models.get(name), args.show)})
    finally:
        mac.shut()


if __name__ == "__main__":
    main()

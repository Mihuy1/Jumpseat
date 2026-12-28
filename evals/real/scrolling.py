"""Whether marked places are brought into view and boxed exactly, and whether "scroll to" gets to its place, on made-up pages
with real geometry. No model: its answers are written here. The truth is what the page itself says about where its words are
and how far it is scrolled.

    uv run python -m evals.real.scrolling
    uv run python -m evals.real.scrolling --only far,quote --list     # also what a cloud model would read
    uv run python -m evals.real.scrolling --places                     # only "scroll to"
    uv run python -m evals.real.scrolling --by                         # only "scroll" by screens, and parts chosen by id
    uv run python -m evals.real.scrolling --feeds [--wait 0]           # "to the bottom" on pages that load more
    uv run python -m evals.real.scrolling --real-feeds                 # the same on two real feeds, signed in nowhere
"""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from jumpseat import listing
from jumpseat.agent.loop import Agent
from jumpseat.desktop.grouping import main_text
from jumpseat.types import DesktopError, Outcome, Rect, StopToken

from .mac import TestMac

BAKERY = ("The bakery stands by the harbour and opens before the first ferry leaves, so mornings are busy and the smell of "
          "rye is everywhere. ")
CARDS = "".join(f"<li><a href='#j{i}'><h3>Baker number {i}</h3></a><p>Harbour Loaf {i}</p><p>Turku, Finland</p></li>"
                for i in range(30))
BODY = (f"<p>{BAKERY * 3}</p><p>{BAKERY * 5}Bring your own apron. {BAKERY * 2}</p><h2>What you will do</h2><ul>"
        + "".join(f"<li>Task {i}: knead, shape and bake the dough of day {i} with care.</li>" for i in range(12))
        + "</ul><h2>What we are looking for</h2><ul><li>A hygiene passport and steady hands.</li><li>Fluency in <b>Finnish</b> "
        f"and English.</li><li>Some familiarity with old ovens.</li></ul><p>{BAKERY * 6}</p><p>{BAKERY * 4}</p>"
        "<h2>Recruitment process</h2><p>Week 3: Phone call — the role, the pay and your questions.</p><p>Week 4: Trial shift — "
        "bake a loaf and talk it through with us.</p><p>Week 5: Coffee with the team — your wishes and ways of working.</p>"
        f"<p>The timeline is preliminary.</p><h2>How to apply</h2><p>Send a letter by January 13.</p><p>{BAKERY * 4}</p>")
STYLE = """body{margin:0;font:15px/1.5 sans-serif;height:100vh;overflow:hidden}header,footer{position:fixed;left:0;right:0;z-index:5}
header{top:0;height:56px;background:#eef}footer{bottom:0;height:48px;background:#fee}.cols{display:flex;position:absolute;
top:56px;bottom:48px;left:0;right:0}.list{width:420px;overflow-y:auto}.det{width:640px;overflow-y:auto;padding:0 20px}
.stick{position:sticky;top:0;background:#fff;height:50px;z-index:2}h3,p{margin:8px}#d{position:relative}
.shut{max-height:120px;overflow:hidden}#more{position:absolute;right:0;bottom:0}"""


def jobs(folded: bool = False, first: int = 0, last: bool = False, fold: str = "") -> str:
    """`first`: lines before the description, so that it is further down. `last`: nothing comes after it. `fold`: how it is folded."""
    more = ("<button aria-hidden=true tabindex=-1 id=more onclick=\"d.className='';this.remove()\">… more</button>"
            if folded else "")
    facts = "".join(f"<p>Fact {i}: we have baked for {i + 20} years.</p>" for i in range(25))
    rest = "" if last else f"<h2>About the company</h2><p>{BAKERY * 2}</p>{facts}"
    before = "<p>The harbour is an old one.</p>" * first
    style = STYLE + (".shut{" + fold + "}" if fold else "")
    return (f"<!doctype html><title>Baker jobs</title><style>{style}</style><header><a href=#h>Home</a> <input aria-label=Search>"
            f"</header><main class=cols><div class=list><ul>{CARDS}</ul></div><div class=det><div class=stick><a href=#t>Senior "
            "Baker, Harbour Loaf</a></div><h1>Senior Baker</h1><p>Harbour Loaf, Turku, Finland</p><button>Save the job</button>"
            f"{before}<h2>About the job</h2><div id=d class={'shut' if folded else 'open'}>{BODY}{more}</div>{rest}</div></main>"
            "<footer><p>We use cookies.</p><button>Accept all</button></footer>")


def plain(count: int = 60) -> str:
    """One long page that scrolls as a whole, under a bar that stays."""
    parts = "".join(f"<h2>Chapter {i}</h2><p>In year {i} {BAKERY * 4}</p>" for i in range(count))
    return ("<!doctype html><title>Harbour history</title><style>body{font:16px/1.5 sans-serif;margin:0 0 0 40px;width:700px}"
            "header{position:sticky;top:0;height:60px;background:#eef}</style><header><a href=#a>Home</a></header><main>"
            f"<h1>Harbour history</h1>{parts}<p>The very last line.</p></main>")


# Where the page has these words, joined over its texts without spaces: the box around them.
TRUTH = """([words, box]) => { const walk = document.createTreeWalker(document.querySelector(box), 4), all = [];
while (walk.nextNode()) [...walk.currentNode.data].forEach((c, i) => /\\s/.test(c) || all.push([c, walk.currentNode, i]));
const at = all.map(x => x[0]).join('').indexOf(words.replace(/\\s/g, '')); if (at < 0) return null;
const r = document.createRange(), b = [];
for (const [, node, i] of all.slice(at, at + words.replace(/\\s/g, '').length)) { r.setStart(node, i); r.setEnd(node, i + 1);
b.push(r.getBoundingClientRect()) }
return [Math.min(...b.map(x => x.left)), Math.min(...b.map(x => x.top)), Math.max(...b.map(x => x.right)),
Math.max(...b.map(x => x.bottom))] }"""
TOPS = "[...document.querySelectorAll('.list,.det')].map(e => Math.round(e.scrollTop)).concat(Math.round(scrollY))"


@dataclass
class Case:
    name: str
    page: str
    words: list[str]
    begin: str = ""  # JavaScript before the request
    show: bool = True
    shape: str = "box"
    middle: bool = True  # ends up well in view; False: at an end of the page
    marks: int = 1  # drawn
    say: str = ""
    opens: bool = False  # after the first try it looks for the hidden "… more"
    check: Callable[[Outcome, TestMac], str] | None = None


QUOTE = ("Recruitment process Week 3: Phone call — the role, the pay and your questions. Week 4: Trial shift — bake a loaf and "
         "talk it through with us. Week 5: Coffee with the team — your wishes and ways of working.")
PUT = ("document.querySelector('.det').scrollTop += [...document.querySelectorAll('h2')].find(h => h.textContent.startsWith("
       "'%s')).getBoundingClientRect().top - %d")
DOWN = "document.querySelector('.det').scrollTop = %d"


def still(outcome: Outcome, mac: TestMac) -> str:
    return "it scrolled" if any(line.startswith(("reveal", "scroll")) for line in mac.log) else ""


def whole(outcome: Outcome, mac: TestMac) -> str:
    """The box was opened by its button, and was not left scrolled inside when that was looked for."""
    return "" if mac.page.evaluate("inside") == 0 else "the fold was scrolled inside"


TALL = "max-height:260px;overflow:hidden"
CLAMP = "max-height:none;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:9;overflow:hidden"
CASES = [
    Case("far", jobs(), ["Recruitment process"]),
    Case("quote", jobs(), [QUOTE]),
    Case("lines", jobs(), [QUOTE.replace(". ", ".\n")], shape="underline",
         check=lambda o, m: "" if len(o.drawing.marks[0].lines) == 4 else "not a line under each"),
    Case("bold", jobs(), ["Fluency in Finnish and English."]),
    Case("in-paragraph", jobs(), ["Bring your own apron."]),
    Case("up", jobs(), ["Task 3: knead, shape"], begin=DOWN % 2200),
    Case("edge", jobs(), ["Recruitment process"], begin=PUT % ("Recr", 700)),
    Case("under-bar", jobs(), ["How to apply"], begin=PUT % ("How to", 70)),
    Case("in-view", jobs(), ["About the job"], check=still),
    Case("question", jobs(), ["Recruitment process"], show=False, marks=0, say="Three weeks.", check=still),
    Case("end", jobs(), ["Fact 24: we have baked for 44 years."], middle=False),
    Case("folded", jobs(folded=True), ["Recruitment process"], marks=0, check=still),
    Case("unfold", jobs(folded=True), ["Recruitment process"], opens=True),
    Case("fold-at-edge", jobs(folded=True, first=13, fold=TALL), ["Recruitment process"], opens=True, check=whole),
    Case("fold-below", jobs(folded=True, first=30, fold=TALL), ["Recruitment process"], opens=True, check=whole),
    Case("fold-clamped", jobs(folded=True, first=13, fold=CLAMP), ["Recruitment process"], opens=True, check=whole),
    Case("fold-clipped", jobs(folded=True, first=13, fold=TALL.replace("hidden", "clip")), ["Recruitment process"], opens=True),
    Case("fold-above", jobs(folded=True, first=5, fold=TALL), ["Recruitment process"], begin=DOWN % 560, opens=True, check=whole),
    Case("fold-last", jobs(folded=True, first=30, last=True, fold=TALL), ["Recruitment process"], opens=True, check=whole),
    Case("after-fold", jobs(folded=True), ["Fact 14: we have baked"]),
    Case("far-apart", jobs(), ["Task 0: knead", "Task 5: knead", "How to apply"], marks=2,
         check=lambda o, m: "" if "1 more is further down" in o.message else o.message),
    Case("plain", plain(), ["Chapter 30"]),
    Case("plain-end", plain(), ["The very last line."], middle=False),
    Case("card", jobs(), ["Baker number 20"], marks=0, check=still),  # in the list beside it, out of view: not read, so not found
]


def code(count: int = 40) -> str:
    """A page that scrolls as a whole, with a small box of code near its top that has more text than anything else in view."""
    lines = "\n".join(f"result = bake(loaf_{i}, oven=hot, minutes={i + 20})  # the loaf of day {i}" for i in range(80))
    return plain(count).replace("<h2>Chapter 0</h2>", f"<pre style='height:160px;overflow:auto'>{lines}</pre><h2>Chapter 0</h2>")


def news(top: int = -9999, foot: str = "") -> str:
    """A link for screen readers far above the page, where nothing can scroll to, a picture on top, and a menu that sticks to
    the top with more texts than are looked at from an end. `foot`: the same below the page."""
    menu = "".join(f"<a href='#m{i}'>Part {i}</a> " for i in range(28))
    end = f"<p style='position:fixed;left:0;top:{foot}'>For screen readers only</p>" if foot else ""
    return (plain().replace("<header><a href=#a>Home</a></header>", f"<a href='#c' style='position:absolute;top:{top}px'>Skip to "
            f"content</a><div style='height:250px;background:#ddd'></div><header>{menu}</header>").replace("</main>", "</main>" + end))


def pictures() -> str:
    """A title, more than five screens of pictures without words, and one line under them."""
    return ("<!doctype html><title>Pictures</title><style>body{margin:0;font:15px/1.5 sans-serif}i{display:block;height:900px;"
            f"background:#ccc;margin:20px}}</style><main><h1>Pictures of the harbour</h1>{'<i></i>' * 9}<p>{BAKERY}</p></main>")


# How far the part is scrolled, 0 to 1, and what scrolls: the column of details, or the page.
SCROLLED = """box => { const e = box ? document.querySelector(box) : document.scrollingElement;
return [e.scrollTop / Math.max(1, e.scrollHeight - e.clientHeight), e.scrollHeight - e.clientHeight] }"""


@dataclass
class Place:
    name: str
    page: str
    goal: int  # percent
    box: str = ""  # what scrolls; "" for the page
    begin: str = ""
    doubt: bool = False  # a stray text > 5 views out: no line, still reaches the end, and honestly stays unverified
    stuck: bool = False  # the page can't be moved: it must not be said to be at the end


STUCK = "scrollTo(0, %d); onscroll = () => scrollTo(0, %d)"  # neither the wheel nor asking for a text moves it
PLACES = [
    *(Place(f"jobs-{goal}", jobs(), goal, ".det") for goal in (50, 25, 100, 75)),
    Place("jobs-0", jobs(), 0, ".det", DOWN % 1500),
    *(Place(f"plain-{goal}", plain(), goal) for goal in (50, 25, 100, 67)),
    Place("plain-0", plain(), 0, begin="scrollTo(0, 4000)"),
    Place("smooth-50", plain().replace("<style>", "<style>html{scroll-behavior:smooth}"), 50),
    Place("smooth-100", plain().replace("<style>", "<style>html{scroll-behavior:smooth}"), 100),
    Place("code-50", code(), 50, begin="scrollTo(0, 0)"),  # the box of code is the main text then
    Place("code-100", code(), 100, begin="scrollTo(0, 0)"),
    Place("short-100", plain(3), 100),
    Place("stray-0", news(), 0, begin="scrollTo(0, 1706)", doubt=True),
    Place("stray-near-0", news(), 0, begin="scrollTo(0, 300)", doubt=True),  # only the menu and the stray link are above the texts in view
    Place("stray-at-0", news(), 0, begin="scrollTo(0, 0)", doubt=True),
    Place("stray-100", news(foot="12000px"), 100, begin="scrollTo(0, 1706)", doubt=True),
    Place("pictures-0", pictures(), 0, begin="scrollTo(0, 7000)"),
    Place("pictures-100", pictures(), 100, begin="scrollTo(0, 0)"),
    Place("stuck-0", plain(), 0, begin=STUCK % ((700,) * 2), stuck=True),
]


class ScriptedPlace:
    host = "written.answers"  # as a cloud model, which is told where the main part is

    def __init__(self, goal: int) -> None:
        self.goal, self.seen = goal, []

    def complete(self, messages, schema, stop=None, **how) -> str:
        self.seen.append(messages[-1]["content"])
        call = ({"tool_name": "scroll_to", "percent": self.goal, "id": 0} if len(self.seen) == 1
                else {"tool_name": "answer", "asked_to_know": False, "content": ""})
        return json.dumps({"thought": "", "tool_call": call, "request_complete": True})


def places(mac: TestMac, only: str) -> tuple[int, int]:
    """Each place from where the page begins; right when the page ends within 5 points, or exactly at an end, and the
    status says done just then. The line the model saw first has to agree with the page too."""
    right, cases = 0, [c for c in PLACES if not only or c.name in only.split(",")]
    with TemporaryDirectory() as runs:
        for case in cases:
            mac.page.set_content(case.page)
            mac.page.evaluate(case.begin or "0")
            time.sleep(0.5)
            mac.stop, mac.log = StopToken(), []
            first, length = mac.page.evaluate(SCROLLED, case.box)
            others = mac.page.evaluate(TOPS)
            model = ScriptedPlace(case.goal)
            outcome = Agent(mac, model, on_event=lambda e: None, confirm=lambda q: False, runs=Path(runs),
                            max_actions=3).run("scroll", instant_actions=False)
            time.sleep(0.6)  # anything that still moves
            share, _ = mac.page.evaluate(SCROLLED, case.box)
            said = next((line for line in model.seen[0].splitlines() if line.startswith("Scrolled to:")), "")
            wrong = []
            if case.doubt:
                if said:
                    wrong.append(f"a line at first: {said!r}")
                if outcome.status == "done" or "already" in outcome.message:
                    wrong.append(f"claimed it was there ({outcome.status})")
                if case.goal == 0 and first <= 0.005 and "nothing moved" not in outcome.message:
                    wrong.append("did not say nothing moved")
            if case.stuck:
                wrong = [] if outcome.status != "done" and "already" not in outcome.message else ["it was said to be there"]
            elif case.goal in (0, 100):
                if abs(share * length - case.goal / 100 * length) > 2:
                    wrong.append(f"ended at {share:.1%}")
            elif abs(share - case.goal / 100) > 0.05:
                wrong.append(f"ended at {share:.1%}")
            if not case.stuck and not case.doubt and (outcome.status == "done") == bool(wrong):
                wrong.append(f"status {outcome.status}")
            if first > 0.005 and "(the top)" in said:
                wrong.append("the line said that it was at the top")
            if said and abs(int(said.split()[2].rstrip("%")) / 100 - first) > 0.03:
                wrong.append(f"the line said {said!r}, but it was at {first:.1%}")
            if case.box and mac.page.evaluate(TOPS)[0] != others[0]:
                wrong.append("the other column moved")
            right += not wrong
            print(f"{'OK  ' if not wrong else 'MISS'} {case.name:11} {outcome.seconds:4.1f}s; true {share:.3f} of {length:.0f}; "
                  f"{'; '.join(mac.log)[:110]} | {outcome.message} | first: {said or 'no line'}"
                  + (f"\n       -> {', '.join(wrong)}" if wrong else ""), flush=True)
    return right, len(cases)


def dialog() -> str:
    """The long page behind a dialog, which has a short list of its own that scrolls."""
    loaves = "".join(f"<li>Loaf {i}: rye, oat and seeds, baked on day {i}.</li>" for i in range(40))
    return plain().replace("</main>", "</main><div role=dialog aria-modal=true aria-label='Choose a loaf' style='position:fixed;"
                           "top:120px;left:260px;width:520px;background:#fff;border:1px solid #888;z-index:9;padding:0 16px'>"
                           f"<h2>Choose a loaf</h2><div id=opts style='height:300px;overflow:auto'><ul>{loaves}</ul></div>"
                           "<button>Close</button></div>")


def bare() -> str:
    """No main text: a bar on top, and a side list that scrolls on its own beside an empty space."""
    links = "".join(f"<li><a href='#l{i}'>Bakery number {i} by the harbour</a></li>" for i in range(80))
    return ("<!doctype html><title>Bakeries</title><style>body{margin:0;font:15px/1.5 sans-serif;height:100vh;overflow:hidden}"
            "aside{position:absolute;top:60px;bottom:50px;left:0;width:380px;overflow-y:auto}footer{position:absolute;bottom:0}"
            f"</style><header><a href=#h>Home</a></header><aside><ul>{links}</ul></aside><footer>Made by the harbour</footer>")


def hours() -> str:
    """A page that scrolls as a whole, with a short box of links near its top that scrolls on its own."""
    days = "".join(f"<li><a href='#d{i}'>Day {i}: open from 7 to {i % 5 + 15}</a></li>" for i in range(40))
    return plain(40).replace("<h2>Chapter 0</h2>", f"<h2>Opening hours</h2><div id=hours style='height:160px;overflow:auto'><ul>{days}</ul></div>"
                             "<h2>Chapter 0</h2>")


# How far a box is scrolled, how much it can, and what one screen of it is: as much of it as is in view.
BOX = """box => { const e = box ? document.querySelector(box) : document.scrollingElement;
const r = box ? e.getBoundingClientRect() : {top: 0, bottom: innerHeight};
return [e.scrollTop, e.scrollHeight - e.clientHeight, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0)] }"""
ALL = ("['.list', '.det', '#hours', '#opts', 'aside'].map(b => document.querySelector(b)).map(e => e ? Math.round(e.scrollTop) : 0)"
       ".concat(Math.round(scrollY))")


@dataclass
class By:
    name: str
    page: str
    call: dict  # of the model; "on": the name of the thing whose number is the id, else 0
    box: str = ""  # what has to move; "" for the page
    want: str = "by"  # by: about as far as asked; end: to the end before that; still: nothing moves, and it isn't done
    begin: str = ""


DET, DOWN_TO = ".det", "document.querySelector('%s').scrollTop = %d"
BYS = [
    By("main-3", jobs(), {"tool_name": "scroll", "direction": "down", "screens": 3}, DET),
    By("main-bit", jobs(), {"tool_name": "scroll", "direction": "up", "screens": 0.3}, DET, begin=DOWN_TO % (DET, 1500)),
    By("main-usual", jobs(), {"tool_name": "scroll", "direction": "down"}, DET),
    By("main-end", jobs(), {"tool_name": "scroll", "direction": "down", "screens": 2}, DET, "end", DOWN_TO % (DET, 99999)
       + ";" + "document.querySelector('.det').scrollTop -= 500"),
    By("main-at-end", jobs(), {"tool_name": "scroll", "direction": "down"}, DET, "still", DOWN_TO % (DET, 99999)),
    By("list-1", jobs(), {"tool_name": "scroll", "direction": "down", "screens": 1, "on": "Baker number 3"}, ".list"),
    By("list-top", jobs(), {"tool_name": "scroll_to", "percent": 0, "on": "Baker number 12"}, ".list", "end",
       DOWN_TO % (".list", 900)),
    By("page-2", plain(), {"tool_name": "scroll", "direction": "down", "screens": 2}),
    By("pictures-up", pictures(), {"tool_name": "scroll", "direction": "up", "screens": 1}, begin="scrollTo(0, 7000)"),
    By("stuck-up", plain(), {"tool_name": "scroll", "direction": "up", "screens": 0.5}, "", "still", STUCK % ((700,) * 2)),
    By("page-half", plain(), {"tool_name": "scroll", "direction": "down", "screens": 0.5}),
    By("box-bit", hours(), {"tool_name": "scroll", "direction": "down", "screens": 0.5, "on": "Day 1:"}, "#hours", begin="scrollTo(0, 0)"),
    By("box-3", hours(), {"tool_name": "scroll", "direction": "down", "screens": 3, "on": "Day 2:"}, "#hours", begin="scrollTo(0, 0)"),
    By("box-bottom", hours(), {"tool_name": "scroll_to", "percent": 100, "on": "Day 0:"}, "#hours", "end", "scrollTo(0, 0)"),
    By("dialog-1", dialog(), {"tool_name": "scroll", "direction": "down", "screens": 1}, "#opts"),
    By("dialog-bottom", dialog(), {"tool_name": "scroll_to", "percent": 100}, "#opts", "end"),
    By("dialog-by-button", dialog(), {"tool_name": "scroll", "direction": "down", "screens": 0.3, "on": "Close"}, "#opts"),
    By("bare-bottom", bare(), {"tool_name": "scroll_to", "percent": 100}, "aside", "honest"),
    By("bare-down", bare(), {"tool_name": "scroll", "direction": "down", "screens": 1}, "aside", "honest"),
]


class ScriptedBy:
    host = "written.answers"

    def __init__(self, case: By) -> None:
        self.case, self.seen = case, []

    def complete(self, messages, schema, stop=None, **how) -> str:
        self.seen.append(messages[-1]["content"])
        if len(self.seen) > 1:
            call = {"tool_name": "answer", "asked_to_know": False, "content": ""}
        else:
            call, on = dict(self.case.call), self.case.call.get("on")
            call.pop("on", None)
            found = re.search(rf"^\s*(\d+) [^\n]*{re.escape(on)}", self.seen[0], re.MULTILINE) if on else None
            call["id"] = int(found[1]) if found else 0
        return json.dumps({"thought": "", "tool_call": call, "request_complete": True})


def bys(mac: TestMac, only: str) -> tuple[int, int]:
    """Each from where the page begins. Right when the part moved as it should, nothing else moved, and the status says done
    just when it moved about as far as asked, or to the end. "honest": done only when that is true."""
    right, cases = 0, [c for c in BYS if not only or c.name in only.split(",")]
    with TemporaryDirectory() as runs:
        for case in cases:
            mac.page.set_content(case.page)
            mac.page.evaluate(case.begin or "0")
            time.sleep(0.5)
            mac.stop, mac.log = StopToken(), []
            first, room, screen = mac.page.evaluate(BOX, case.box)
            others = mac.page.evaluate(ALL)
            model = ScriptedBy(case)
            outcome = Agent(mac, model, on_event=lambda e: None, confirm=lambda q: False, runs=Path(runs),
                            max_actions=3).run("scroll", instant_actions=False)
            time.sleep(0.6)
            now, _, _ = mac.page.evaluate(BOX, case.box)
            moved, call, wrong = now - first, case.call, []
            if call["tool_name"] == "scroll":
                asked = (call.get("screens") or 0.7) * screen * (1 if call["direction"] == "down" else -1)
            else:
                asked = call["percent"] / 100 * room - first
            end = now >= room - 2 if (call.get("direction") == "down" or call.get("percent") == 100) else now <= 1
            if case.want == "by" and abs(moved - asked) > max(10, 0.15 * abs(asked)):
                wrong.append(f"moved {moved:.0f} instead of {asked:.0f}")
            if case.want == "end" and not end:
                wrong.append(f"at {now:.0f} of {room:.0f}, not at the end")
            if case.want == "still" and abs(moved) > 1:
                wrong.append(f"moved {moved:.0f}")
            fine = case.want in ("by", "end") or case.want == "honest" and (
                abs(moved - asked) <= max(10, 0.15 * abs(asked)) or call["tool_name"] == "scroll_to" and end)
            if (outcome.status == "done") != (fine and not wrong):
                wrong.append(f"status {outcome.status}")
            after = mac.page.evaluate(ALL)
            box = [".list", ".det", "#hours", "#opts", "aside", ""]
            moved_too = [b or "page" for b, x, y in zip(box, others, after, strict=True) if x != y and b != case.box]
            if moved_too:
                wrong.append(f"{', '.join(moved_too)} moved too")
            right += not wrong
            said = next((line for line in model.seen[0].splitlines() if line.startswith("Scrolled to:")), "no line")
            print(f"{'OK  ' if not wrong else 'MISS'} {case.name:13} {outcome.seconds:4.1f}s; {first:.0f} -> {now:.0f} of {room:.0f}"
                  f", screen {screen:.0f}; {'; '.join(mac.log)[:100]} | {outcome.status}: {outcome.message} | first: {said}"
                  + (f"\n       -> {', '.join(wrong)}" if wrong else ""), flush=True)
    return right, len(cases)


def feed(delay: float, loads: int, address: str = "", smooth: bool = False) -> str:
    """Posts that load 10 more `delay` seconds after the end comes into view, `loads` times; -1 without end. `address`:
    "replace" or "push" changes the address with each load, "leave" goes to another page after the second."""
    post = "".join(f"<p>{BAKERY * 2}</p>" for _ in range(1))
    first = "".join(f"<article><h2>Post {i}</h2>{post}</article>" for i in range(20))
    return ("<!doctype html><title>Harbour feed</title><style>body{font:16px/1.5 sans-serif;margin:0 0 0 40px;width:700px}"
            + ("html{scroll-behavior:smooth}" if smooth else "") + "header{position:sticky;top:0;height:60px;background:#eef}"
            f"</style><header><a href=#a>Home</a></header><main id=posts>{first}</main><p id=end>Loading…</p><script>"
            f"window.loads = 0; let busy = false, n = 20; const LOADS = {loads}, WAY = '{address}';"
            "new IntersectionObserver(es => { if (!es[0].isIntersecting || busy || LOADS >= 0 && loads >= LOADS) return;"
            "busy = true; setTimeout(() => { for (let i = 0; i < 10; i++, n++) posts.insertAdjacentHTML('beforeend',"
            f"`<article><h2>Post ${{n}}</h2>{post}</article>`); loads++; busy = false;"
            "if (LOADS >= 0 && loads >= LOADS) end.textContent = 'The very last line.';"
            "if (WAY == 'replace') history.replaceState(null, '', '?page=' + loads);"
            "if (WAY == 'push') history.pushState(null, '', '?page=' + loads);"
            "if (WAY == 'leave' && loads == 2) location.href = 'about:blank';"
            f"}}, {delay * 1000:.0f}) }}).observe(end)</script>")


@dataclass
class Feed:
    name: str
    page: str
    want: str  # "end": its real end; "early": stops before it, as it is too slow; "endless"; "stopped"; "gone"
    loads: int = 0  # all there are
    esc: float = 0.0  # Esc after so many seconds


FEEDS = [
    Feed("fast", feed(0.3, 3), "end", 3),
    Feed("slower", feed(0.9, 3), "end", 3),
    Feed("too-slow", feed(2.0, 3), "early", 3),
    Feed("endless", feed(0.2, -1), "endless"),
    Feed("endless-slow", feed(0.9, -1), "endless"),
    Feed("endless-smooth", feed(0.2, -1, smooth=True), "endless"),
    Feed("address", feed(0.3, -1, "replace"), "endless"),
    Feed("pushed", feed(0.3, 3, "push"), "end", 3),
    Feed("leaves", feed(0.3, -1, "leave"), "gone"),
    Feed("esc-waiting", feed(5.0, -1), "stopped", esc=1.6),
    Feed("esc-rounds", feed(0.2, -1), "stopped", esc=1.6),
    *(Feed(f"plain-{i}", plain(), "end") for i in range(3)),
    *(Feed(f"short-{i}", plain(3), "end") for i in range(3)),
    Feed("jobs", jobs(), "end"),
]
GOT = "[scrollY, document.scrollingElement.scrollHeight - innerHeight, window.loads ?? 0, location.href]"


def serving(page: str) -> Callable[[Any], None]:
    return lambda route: route.fulfill(body=page, content_type="text/html; charset=utf-8")


def feeds(mac: TestMac, only: str, wait: float | None = None, verbose: bool = False) -> tuple[int, int]:
    """"To the bottom" on pages that load more at their end. The truth is the page's own scroll and how often it loaded."""
    from jumpseat.agent import feeds as module
    if wait is not None:
        module.WAIT = wait
    right, cases = 0, [c for c in FEEDS if not only or c.name in only.split(",")]
    with TemporaryDirectory() as runs:
        for case in cases:
            mac._ctx.unroute("https://feed.test/**")
            mac._ctx.route("https://feed.test/**", serving(case.page))  # a real address, which the page may change
            mac.page.goto("https://feed.test/posts")
            time.sleep(0.5)
            mac.stop, mac.log = StopToken(), []
            model = ScriptedPlace(100)
            if case.esc:
                threading.Timer(case.esc, mac.stop.stop).start()
            began = time.monotonic()
            outcome = Agent(mac, model, on_event=lambda e: None, confirm=lambda q: False, runs=Path(runs),
                            max_actions=3).run("scroll to the bottom", instant_actions=False)
            took = time.monotonic() - began
            moves = sum(line.startswith("move") for line in mac.log)
            time.sleep(0.3)
            try:
                top, room, loaded, url = mac.page.evaluate(GOT)
            except Exception:  # noqa: BLE001 - the page went away
                top, room, loaded, url = 0, 0, -1, "?"
            wrong = []
            message = outcome.message
            if case.want == "end":
                if loaded != case.loads or room - top > 2:
                    wrong.append(f"loaded {loaded} of {case.loads}, {room - top:.0f} points left below")
                if outcome.status != "done" or "keeps loading" in message:
                    wrong.append("not done at its end")
            elif case.want == "early":
                if outcome.status != "done":
                    wrong.append("not done")
            elif case.want == "endless":
                if outcome.status != "done" or "keeps loading more" not in message:
                    wrong.append("not told that it keeps loading")
                if moves > 5 or took > 11.5:
                    wrong.append(f"{moves} moves in {took:.1f}s")
            elif case.want == "stopped":
                if outcome.status != "stopped" or took > case.esc + 0.4:
                    wrong.append(f"{outcome.status} after {took:.1f}s")
            elif case.want == "gone" and "keeps loading" in message:
                wrong.append("went on on another page")
            right += not wrong
            print(f"{'OK  ' if not wrong else 'MISS'} {case.name:14} {took:4.1f}s, {moves} moves, loaded {loaded}, "
                  f"{room - top:.0f} below, {url.rsplit('/', 1)[-1][:16]!r} | {outcome.status}: {message}"
                  + (f"\n       {'; '.join(mac.log)[:300]}" if verbose else "")
                  + (f"\n       -> {', '.join(wrong)}" if wrong else ""), flush=True)
    return right, len(cases)


REAL_FEEDS = ["https://dev.to/", "https://mastodon.social/explore", "https://bsky.app/profile/bsky.app"]


def real_feeds(only: str) -> None:
    """Real public feeds, signed in nowhere: what "to the bottom" did. Judged by eye from the page's own numbers."""
    from jumpseat.agent import feeds as module
    mac, waited, wait = TestMac(port=9343, real_sites=True), [], module._wait

    def timed(*args: Any) -> Any:  # how long it took for more to come
        began = time.monotonic()
        got = wait(*args)
        waited.append(f"{time.monotonic() - began:.2f}{'+' if got is not None and not got.bottom else ''}")
        return got
    module._wait = timed
    try:
        for url in REAL_FEEDS:
            if only and not any(o in url for o in only.split(",")):
                continue
            mac.reset((url,), "Safari")
            time.sleep(3)
            before = mac.page.evaluate("[scrollY, document.scrollingElement.scrollHeight - innerHeight]")
            mac.stop, mac.log, waited[:] = StopToken(), [], []
            with TemporaryDirectory() as runs:
                outcome = Agent(mac, ScriptedPlace(100), on_event=lambda e: None, confirm=lambda q: False, runs=Path(runs),
                                max_actions=3).run("scroll to the bottom", instant_actions=False)
            time.sleep(0.3)
            after = mac.page.evaluate("[scrollY, document.scrollingElement.scrollHeight - innerHeight]")
            moves = sum(line.startswith("move") for line in mac.log)
            print(f"{url}: {outcome.seconds:.1f}s, {moves} moves; could scroll {before[1]:.0f} before, {after[1]:.0f} after, "
                  f"at {after[0]:.0f}; waits {' '.join(waited) or '-'} (+: more came) | {outcome.status}: {outcome.message}",
                  flush=True)
    finally:
        mac.shut()


class Scripted:
    host = "made.up"

    def __init__(self, case: Case, mac: TestMac) -> None:
        self.mac, self.opens = mac, [False, True] if case.opens else []
        self.answer = {"tool_name": "answer", "asked_to_know": bool(case.say), "content": case.say, "asked_to_show": case.show,
                       "marks": [{"shape": case.shape, "on": {"id": 0, "words": w, "area": ""}, "to": {"id": 0, "words": ""},
                                  "label": ""} for w in case.words]}

    def complete(self, messages, schema, stop=None, **how) -> str:
        self.seen = messages[-1]["content"]
        look = self.opens and self.opens.pop(0)
        call = {"tool_name": "look", "target": "show more"} if look else self.answer
        return json.dumps({"thought": "", "tool_call": call, "request_complete": not look})

    def point(self, capture, target, stop=None) -> tuple[float, float]:
        self.mac.page.evaluate("window.inside = d.scrollTop")
        x, y = self.mac.page.evaluate("(r => [r.x + r.width / 2, r.y + r.height / 2])(more.getBoundingClientRect())")
        return capture.origin[0] + x, capture.origin[1] + y


def judge(case: Case, outcome: Outcome, mac: TestMac, before: list[int]) -> str:
    drawn = outcome.drawing.marks if outcome.drawing else []
    if len(drawn) != case.marks:
        return f"{len(drawn)} marks instead of {case.marks}"
    page, box = mac._web_origin(), ".det" if "Baker jobs" in case.page else "main"
    view = Rect(page.x, page.y + 56, page.w, page.h - 104) if box == ".det" else page
    for mark, words in zip(drawn, case.words, strict=False):
        x, y, right, bottom = mac.page.evaluate(TRUTH, [words, box])
        real = page.x + x, page.y + y, page.x + right, page.y + bottom
        got = mark.on.x, mark.on.y, mark.on.x + mark.on.w, mark.on.y + mark.on.h
        if any(abs(a - b) > 4 for a, b in zip(real, got, strict=True)):
            return f"drawn at {[round(v) for v in got]}, but the words are at {[round(v) for v in real]}"
        if got[1] < view.y or got[3] > view.y + view.h:
            return "drawn out of view"
        if case.middle and not 0.08 <= (got[1] - view.y) / view.h <= 0.65:
            return f"starts at {(got[1] - view.y) / view.h:.0%} of the height"
    if mac.page.evaluate(TOPS)[0] != before[0] and box == ".det":
        return "the other column moved"
    return case.check(outcome, mac) if case.check else ""


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--only", default="")
    p.add_argument("--list", action="store_true", help="print what a cloud model would read")
    p.add_argument("--no-reveal", action="store_true", help="as if the app couldn't scroll to a text: only the pretended wheel")
    p.add_argument("--places", action="store_true", help="only the cases of scrolling to a place")
    p.add_argument("--by", action="store_true", help="only the cases of scrolling by screens and in a part chosen by id")
    p.add_argument("--feeds", action="store_true", help="only \"to the bottom\" on pages that load more")
    p.add_argument("--wait", type=float, help="with --feeds: seconds to wait for more instead of feeds.WAIT")
    p.add_argument("--real-feeds", action="store_true", help="the same on real public feeds, signed in nowhere")
    p.add_argument("--port", type=int, default=9333, help="of the test browser, so that several can run at once")
    args = p.parse_args()
    if args.real_feeds:
        real_feeds(args.only)
        return
    cases = [c for c in CASES if not (args.places or args.by or args.feeds)
             and (not args.only or c.name in args.only.split(","))]
    mac, right, total = TestMac(port=args.port), 0, 0
    if args.no_reveal:
        def refuse(element) -> None:
            raise DesktopError("no")
        mac.reveal = refuse
    try:
        mac.reset(("about:blank",), "Safari")
        with TemporaryDirectory() as runs:
            for case in cases:
                mac.page.set_content(case.page)
                mac.page.evaluate(case.begin or "0")
                time.sleep(0.5)
                mac.stop, mac.log = StopToken(), []
                before, model = mac.page.evaluate(TOPS), Scripted(case, mac)
                began = time.monotonic()
                seen = mac.observe()
                looked = time.monotonic()
                mac.column(main_text(seen))
                read = time.monotonic()
                outcome = Agent(mac, model, on_event=lambda e: None, confirm=lambda q: False, draws=True,
                                runs=Path(runs), max_actions=5).run("show it", instant_actions=False)
                wrong = judge(case, outcome, mac, before)
                right += not wrong
                spots = [f"{m.on.y - mac._web_origin().y:.0f}" for m in outcome.drawing.marks] if outcome.drawing else []
                print(f"{'OK  ' if not wrong else 'MISS'} {case.name:13} {outcome.seconds:4.1f}s, look {looked - began:.2f}, read "
                      f"{read - looked:.2f}, list {len(model.seen)}; at {','.join(spots) or '-'}; {'; '.join(mac.log)[:120]} | "
                      f"{outcome.message}{' | ' + outcome.answer if outcome.answer else ''}"
                      + (f"\n       -> {wrong}" if wrong else ""), flush=True)
                if args.list:
                    seen.column = mac.column(main_text(seen))
                    print(listing.describe(seen, more=listing.MORE).text)
            # The model's own "scroll": most of the column with the main text, and only that.
            if not (args.only or args.places or args.by or args.feeds):
                mac.page.set_content(jobs())
                time.sleep(0.5)
                for way in ("down", "up"):
                    mac.scroll(way, main_text(mac.observe()))
                    time.sleep(0.4)
                    print(f"scroll {way}: list and details are at {mac.page.evaluate(TOPS)[:2]}, the details show 693 points")
        total = len(cases)
        if args.feeds:
            print("== feeds")
            got, count = feeds(mac, args.only, args.wait, args.list)
            right, total = right + got, total + count
        elif not args.by and (args.places or any(c.name in args.only.split(",") for c in PLACES) or not args.only):
            print("== places")
            got, count = places(mac, args.only)
            right, total = right + got, total + count
        picked = any(c.name in args.only.split(",") for c in BYS)
        if not (args.places or args.feeds) and (args.by or picked or not args.only):
            print("== by")
            got, count = bys(mac, args.only)
            right, total = right + got, total + count
    finally:
        mac.shut()
        print(f"== {right}/{total}")


if __name__ == "__main__":
    main()

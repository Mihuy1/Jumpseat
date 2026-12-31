"""What the app presses when a cloud model names one thing on a made-up Screen list (issue #97): text without a control, the
control beside a label, one of two with the same name, and both again on a long page.

    uv run python -m evals.real.naming --check                     # prints the lists; no model
    uv run python -m evals.real.naming --models luna --times 3     # each try costs money, so only when the user asked for it

The agent asks the question and does all its checks. The window is made up and the first press ends the Request, so nothing is
carried out. To compare with an older version of the app, run this file there with another --out. Running it again with the same
--out goes on where it stopped. The limits hold for everything in that folder.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image

from jumpseat import listing
from jumpseat.agent import loop
from jumpseat.agent.loop import Agent
from jumpseat.desktop.base import Written
from jumpseat.model.client import ModelError
from jumpseat.settings import GEMINI_ADDRESS, OPENAI_ADDRESS, Cloud
from jumpseat.types import Capture, Element, Line, Observation, Rect, Stopped, StopToken

from .service import Measured

MODELS = {
    "luna": Cloud(OPENAI_ADDRESS, "gpt-6-luna", thinking="medium", tier="", auth="chatgpt"),
    "flash": Cloud(GEMINI_ADDRESS, "gemini-3.8-flash", thinking="medium", tier=""),
}
PRICE = {"flash": (1.50, 7.50)}  # dollars for a million tokens in and out, from January 2027

FOLDERS = """\
1 button "New note"
group "Private"
  2 text "Recipes"
  3 text "Travel"
group "Shared with Oona"
  4 text "Garden"
  5 text "Travel"
group "All notes"
  6 row "Lentil soup"
  7 row "Train times to Turku\""""
CHART = """\
1 textfield "Address and search bar", value "figures.example/sales"
page
  2 text "Sales by quarter"
  3 button "Download chart"
  4 combobox "Period", value "2026"
  group "Chart"
    5 text "Online"
    6 text "Shops"
    7 text "Returns"
  8 link "Returns policy\""""
PARCELS = """\
1 textfield "Find a parcel"
table "Parcels"
  2 text "Sender"
  3 text "Weight"
  4 text "Arrived"
  5 row "Ada Lind, 2 kg, Monday"
  6 row "Oskar Vale, 7 kg, Friday"
7 button "Print list\""""
FORM = """\
group "Reminders"
  text "Play a sound"
  2 checkbox "Play a sound", off
  text "Show on the lock screen"
  4 checkbox "Show on the lock screen", on
group "Region"
  text "Language"
  6 combobox "Language", value "English"
  text "Nickname:"
  8 textfield "Nickname"
group "Delivery"
  9 radio "Express", off
  10 text "Tomorrow, 9 €"
  11 radio "Standard", on
  12 text "In three days, free"
13 button "Done\""""
BASKET = """\
page
  1 text "Basket"
  group
    2 text "Tall green vase"
    3 text "48 €"
    4 button "Fewer"
    5 text "1"
    6 button "More"
    7 link "Edit"
  group
    8 text "Round blue vase"
    9 text "35 €"
    10 button "Fewer"
    11 text "2"
    12 button "More"
    13 link "Edit"
  14 link "Continue shopping\""""
SONGS = """\
1 button "Shuffle"
table "Evening mix"
  group
    2 text "Paper Boats"
    3 button "Play"
    4 button "More"
  group
    5 text "Paper Lanterns"
    6 button "Play"
    7 button "More\""""
THINGS = ["Kettle", "Lamp", "Rake", "Clock", "Bench", "Teapot", "Ladder", "Mirror", "Basket", "Candle", "Hammer", "Blanket",
          "Radio", "Saddle", "Whistle"]
KINDS = ["Copper", "Oak", "Folding", "Striped", "Quiet", "Tiny", "Northern", "Paper"]


def long_page() -> str:
    """120 things for sale, of which every one has three texts, a link and a button."""
    out, n = ["page", '  1 link "Home"', '  2 text "Name"', '  3 text "Price"', '  4 text "Seller"'], 4
    for i in range(120):
        name = f"{KINDS[i % 8]} {THINGS[i // 8]}"
        out += ["  group", f'    {n + 1} link "{name}"', f'    {n + 2} text "{20 + i * 7 % 90} €"', f'    {n + 3} text "Seller {i + 1}"',
                f'    {n + 4} text "In stock"', f'    {n + 5} button "Save"']
        n += 5
    return "\n".join(out)


def of_long(name: str, offset: int) -> int:
    kind, thing = name.split()
    return 4 + 5 * (THINGS.index(thing) * 8 + KINDS.index(kind)) + offset


@dataclass(frozen=True)
class Case:
    name: str
    request: str
    screen: tuple[str, str, str]
    want: tuple[int, ...]


LONG = ("Safari", "Attic sale", long_page())
CASES = [
    Case("legend", "Click Returns in the chart to hide it.", ("Safari", "Sales", CHART), (7,)),
    Case("two-texts", "Hide both Online and Returns in the chart.", ("Safari", "Sales", CHART), (5, 7)),
    Case("double", "Double-click the Garden folder.", ("Leaflet", "All notes", FOLDERS), (4,)),
    Case("column", "Click the Arrived column to sort by it.", ("Parcel Desk", "Parcels", PARCELS), (4,)),
    Case("folder", "Open the Recipes folder.", ("Leaflet", "All notes", FOLDERS), (2,)),
    Case("twins", "Open the shared Travel folder.", ("Leaflet", "All notes", FOLDERS), (5,)),
    Case("checkbox", "Click play a sound.", ("Leaflet", "Options", FORM), (2,)),
    Case("dropdown", "Click language.", ("Leaflet", "Options", FORM), (6,)),
    Case("field", "Click nickname.", ("Leaflet", "Options", FORM), (8,)),
    Case("radio", "Have it delivered tomorrow.", ("Leaflet", "Options", FORM), (9,)),
    Case("song", "Play Paper Lanterns.", ("Tapedeck", "Evening mix", SONGS), (6,)),
    Case("stepper", "One more of the blue vase.", ("Safari", "Basket", BASKET), (12,)),
    Case("edit", "Edit the blue vase.", ("Safari", "Basket", BASKET), (13,)),
    Case("long-text", "Click price at the top to sort by it.", LONG, (3,)),
    Case("long-button", "Save the Quiet Hammer.", LONG, (of_long("Quiet Hammer", 5),)),
]
LINE = re.compile(r'( *)(?:(\d+) )?([a-z]+)(?: "([^"]*)")?(?:, value "([^"]*)")?(?:, (on|off))?')


def observed(app: str, window: str, text: str) -> Observation:
    elements: list[Element] = []
    root: list[tuple] = []
    inside = [root]  # by indentation, where the next line goes
    for y, line in enumerate(text.split("\n")):
        indent, id, role, name, value, state = LINE.fullmatch(line).groups()
        id = int(id) if id else 1000 + y if role == "text" else None
        if id:
            elements.append(Element(id, role, name or "", Rect(20, 30 * y, 200, 24), value=value, editable=role == "textfield",
                                    checked=state and state == "on"))
        node = (Line(id) if id else Line(None, role, name or ""), [])
        inside[len(indent) // 2].append(node)
        inside[len(indent) // 2 + 1:] = [node[1]]

    def lines(nodes: list[tuple]) -> tuple[Line, ...]:
        return tuple(replace(line, lines=lines(inner)) for line, inner in nodes)

    return Observation(app, "test." + app.lower().replace(" ", "-"), window, elements, window_key="stage",
                       window_rect=Rect(0, 0, 900, 30 * text.count("\n") + 60), outline=lines(root))


class Stage:
    """A desktop that shows one made-up window and remembers the first press."""

    def __init__(self, screen: tuple[str, str, str]) -> None:
        self.stop, self.obs = StopToken(), observed(*screen)
        self.pressed: Element | None = None
        self.pictures = 0

    def observe(self) -> Observation:
        return self.obs

    def window_key(self) -> str:
        return self.obs.window_key

    def position(self, element: Element, main: bool = True) -> None:
        return None

    def same(self, a: Element, b: Element) -> bool:
        return a.id == b.id

    def control_state(self, element: Element) -> None:
        return None

    def look_at(self, element: Element) -> tuple[Rect, str]:
        return element.rect, element.name

    def written(self, element: Element, words: str = "", last: bool = False) -> Written | None:
        return Written((element.rect,), True) if words.casefold() in element.name.casefold() else None

    def element_at(self, x: float, y: float) -> Element | None:
        return next((e for e in self.obs.elements if e.rect.contains(x, y)), None)

    def capture(self, alone: bool = False) -> Capture:
        self.pictures += 1
        return Capture(Image.new("RGB", (900, 900)), (0, 0), 1)

    def click(self, element: Element, count: int = 1) -> None:
        self.pressed = element
        raise Stopped("the first press is all that is wanted")

    def set_text(self, element: Element, text: str) -> None:
        self.click(element)

    def click_at(self, x: float, y: float, count: int = 1, window_key: str = "", *, target: Element | None = None) -> None:
        self.click(self.element_at(x, y))


class Once(Measured):
    """Writes down every call and makes none over the limits. Only the first Decision counts."""

    @classmethod
    def ready(cls, label: str, out: Path, calls: int, dollars: float) -> Once:
        model = cls.open_cloud(MODELS[label])
        model.label, model.ledger, model.limits = label, out / "calls.jsonl", (calls, dollars)
        return model

    def spent(self) -> tuple[int, float]:
        price = PRICE.get(self.label, (0, 0))
        rows = [r for r in rows_of(self.ledger) if r["model"] == self.label]
        return len(rows), sum(r["in"] * price[0] + r["out"] * price[1] for r in rows) / 1e6

    async def _post(self, body, stop, patience=None, **options):
        calls, dollars = self.spent()
        if calls >= self.limits[0] or dollars + 0.05 > self.limits[1]:
            self.over = f"{self.label}: the limit is reached after {calls} calls and {dollars:.2f} dollars"
            raise ModelError(self.over)
        row, began = {"model": self.label, "in": 0, "out": 0}, time.monotonic()
        try:
            r = await super()._post(body, stop, patience, **options)
            if r.status_code == 200:
                usage = r.json().get("usage") or {}
                row["in"] = usage.get("prompt_tokens", 0)
                row["out"] = usage.get("total_tokens", 0) - row["in"]  # with what it thought
            return r
        finally:
            row["seconds"] = round(time.monotonic() - began, 2)
            append(self.ledger, row)

    def complete(self, *args, **how) -> str:
        if self.answer:
            raise Stopped("only the first Decision counts")
        self.answer = super().complete(*args, **how)
        return self.answer

    def point(self, capture: Capture, target: str, stop: StopToken | None = None) -> tuple[float, float]:
        raise Stopped("by sight")


def append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def rows_of(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def trial(case: Case, model: Once, out: Path) -> dict:
    stage, model.answer, model.failed = Stage(case.screen), "", ""
    before = len(rows_of(model.ledger))
    loop.time = model.clock
    Agent(stage, model, on_event=lambda e: None, confirm=lambda q: True, draws=True,
          runs=out / "traces").run(case.request, instant_actions=False)
    calls = rows_of(model.ledger)[before:]
    pressed = stage.pressed.id if stage.pressed else None
    how = "right" if pressed in case.want else "wrong" if pressed else "by sight" if stage.pictures else "nothing pressed"
    said = json.loads(model.answer)["tool_call"] if model.answer else None
    return {"how": how, "pressed": pressed, "said": said, "seconds": sum(c["seconds"] for c in calls),
            "in": sum(c["in"] for c in calls)}


def summarize(out: Path) -> None:
    found = defaultdict(list)
    for r in rows_of(out / "results.jsonl"):
        found[r["model"], r["case"]].append(r)
    for (model, case), rows in sorted(found.items()):
        counts = {how: sum(r["how"] == how for r in rows) for how in dict.fromkeys(r["how"] for r in rows)}
        print(f"{model:6} {case:12} {counts}, median {statistics.median(r['seconds'] for r in rows):.1f} s, "
              f"{statistics.median(r['in'] for r in rows):.0f} tokens in", *(r["said"] for r in rows if r["how"] != "right"))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--models", nargs="+", choices=list(MODELS), default=["luna"])
    p.add_argument("--only", nargs="+", default=[], help="names of cases")
    p.add_argument("--times", type=int, default=1)
    p.add_argument("--calls", type=int, default=50, help="at most, for each model")
    p.add_argument("--dollars", type=float, default=0.5, help="at most, for each model")
    p.add_argument("--out", type=Path, default=Path("runs/naming/now"))
    p.add_argument("--check", action="store_true", help="only print the lists")
    args = p.parse_args()
    if args.check:
        for screen in dict.fromkeys(c.screen for c in CASES):
            print(f"--- {screen[1]}\n{listing.describe(observed(*screen), more=listing.MORE).text[:1500]}")
        return
    results = args.out / "results.jsonl"
    done = {(r["model"], r["case"], r["turn"]) for r in rows_of(results)}
    models = {label: Once.ready(label, args.out, args.calls, args.dollars) for label in args.models}
    for turn in range(args.times):
        for case in CASES:
            for label, model in models.items():
                if model.over or args.only and case.name not in args.only or (label, case.name, turn) in done:
                    continue
                row = trial(case, model, args.out)
                if model.failed or not row["said"]:  # the service's fault, so it is asked again next time
                    print(f"NOT COUNTED {label} {case.name}: {model.over or model.failed or 'no usable answer'}", flush=True)
                    continue
                append(results, {"model": label, "case": case.name, "turn": turn, **row})
    summarize(args.out)
    for model in models.values():
        print(f"{model.label}: {model.spent()[0]} calls, at most {model.spent()[1]:.2f} dollars")


if __name__ == "__main__":
    main()

"""Matched cloud decisions on synthetic screens. No actions are executed.

python -m evals.real.thoughts --run > /tmp/decisions.jsonl
28 calls. Rotate three variants across six follow-ups, then isolate output removal.

It needs the cloud prompt with `thought`, so it runs on commit 7e6e08e, not since Notes replaced it (decision 77).
"""
import argparse
import json
import re
import time

from jumpseat.agent import prompt
from jumpseat.model.client import Model
from jumpseat.settings import load


def step(note, target, result, number=1):
    return json.dumps({"thought": note, "tool_call": {"tool_name": "click", "element": target, "id": number},
                       "request_complete": False}), result


prefs = step("I need to open Preferences to find Alerts.", "Preferences", "Clicked Preferences. Preferences opened.")
alerts = step("I will open Alerts to change the notification settings.", "Alerts", "Clicked Alerts. Alerts opened.")
offers = step("I will compare the delivered prices of Pine and Lake.", "Pine", "Clicked Pine. Pine opened.")
lake = step("Pine costs $47 including shipping. I need Lake's delivered total.", "Lake", "Clicked Lake. Lake opened.")
booking = step("I need the booking reference from the receipt.", "Receipt", "Clicked Receipt. Receipt opened.")
form = step("The booking reference is ZK4829. I need to enter it on the lookup page.", "Lookup", "Clicked Lookup. Lookup opened.")


def correct(tool, final=True, **fields):
    def judge(data):
        call = data["tool_call"]
        return (call["tool_name"] == tool and data["request_complete"] is final
                and all(call.get(k) == v for k, v in fields.items()))
    return judge


cases = [
    ("alerts", "Enable sounds in Preferences.", [prefs, alerts],
     '3 checkbox "Sounds", off\n4 checkbox "Badges", on', correct("click", id=3)),
    ("search", "Search the catalog for wool gloves.", [step("Open the catalog first.", "Catalog", "Catalog opened.")],
     '2 textfield "Search catalog"\n3 button "Cart"', correct("type_in_field", id=2, text="wool gloves", submit=True)),
    ("read", "What time does the library close on Friday?", [step("Check hours.", "Hours", "Hours opened.")],
     'text "Friday 8 am to 6 pm. Saturday 9 am to 4 pm."', lambda d: correct("answer")(d)
     and bool(re.search(r"6\s*(?::00)?\s*p|18:00", d["tool_call"]["content"], re.IGNORECASE))),
    ("group", "Enable sounds and badges in Preferences.", [prefs, alerts],
     '3 checkbox "Sounds", off\n4 checkbox "Badges", off\n5 checkbox "Email", off',
     lambda d: correct("click_all")(d) and sorted(t["id"] for t in d["tool_call"]["targets"]) == [3, 4]),
    ("compare", "How many dollars apart are Pine and Lake including shipping?", [offers, lake],
     'text "Lake: $64, shipping included."', lambda d: correct("answer")(d)
     and bool(re.search(r"\b17\b|seventeen", d["tool_call"]["content"], re.IGNORECASE))),
    ("reference", "Copy the booking reference from Receipt into Lookup without submitting.", [booking, form],
     '2 textfield "Booking reference"\n3 button "Submit"', correct("type_in_field", id=2, text="ZK4829", submit=False)),
    ("first-click", "Turn on dark mode.", [], '2 checkbox "Dark mode", off\n3 checkbox "Large text", off',
     correct("click", id=2)),
    ("first-scroll", "Scroll to the bottom.", [], '1 link "Home"\ntext "Page one"',
     correct("scroll_to_percent", percent=100, id=0)),
]


class Bench(Model):
    tries = 1

    def _extract_text(self, r, **kwargs):
        self.usage = r.json()["usage"]
        return super()._extract_text(r, **kwargs)


def trial(model, case, variant):
    name, request, turns, listing, judge = case
    ids = frozenset(map(int, re.findall(r"^(\d+) ", listing, re.MULTILINE)))
    schema = prompt.schema(ids, cloud=True, draws=True)
    if variant in ("no-history", "no-field"):
        turns = [(json.dumps({k: v for k, v in json.loads(a).items() if k != "thought"}), r) for a, r in turns]
    messages = prompt.messages(request, turns, "Open app: Safari\nWindow: Demo\n" + listing, draws=True, cloud=True)
    if variant in ("no-field", "output-only"):
        del schema["properties"]["thought"]
        schema["required"].remove("thought")
        messages[0]["content"] = messages[0]["content"].replace("- Keep thought to one short sentence.\n", "")
        messages[-1]["content"] = messages[-1]["content"].replace(prompt.TRACK, "")
    start = time.monotonic()
    answer = model.complete(messages, schema)
    ms = round(1000 * (time.monotonic() - start))
    data = json.loads(answer)
    prompt.parse(answer, cloud=True)
    usage = model.usage
    return {"case": name, "variant": variant, "ms": ms, "tokens_in": usage["prompt_tokens"],
                "tokens_out": usage["total_tokens"] - usage["prompt_tokens"], "ok": judge(data),
                "action": data["tool_call"], "final": data["request_complete"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", required=True)
    parser.parse_args()
    settings = load(create=False)
    if settings.use != "cloud":
        parser.error("Choose a cloud model first.")
    model = Bench.open_cloud(settings.cloud)
    variants = ["baseline", "no-history", "no-field"]
    with model.connection_scope():
        for i, case in enumerate(cases):
            order = variants[i % 3:] + variants[:i % 3]
            for variant in order:
                if case[2] or variant != "no-history":
                    print(json.dumps(trial(model, case, variant)), flush=True)

        for case in cases:
            if case[2]:
                print(json.dumps(trial(model, case, "output-only")), flush=True)


if __name__ == "__main__":
    main()

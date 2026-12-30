"""Paired synthetic trajectories, 18 decisions per variant, one retry for invalid JSON actions. No desktop input.

python -m evals.real.optional_memory --run > /tmp/memory.jsonl

It needs the cloud prompt with `thought`, so it runs on commit 7e6e08e, not since Notes replaced it (decision 77).
"""
import argparse
import json
import re
import time

from jumpseat.agent import prompt
from jumpseat.settings import load

from .thoughts import Bench, cases, correct

RULE = ("- Old screens disappear. Use optional memory only for facts needed on later screens. "
        "Omit it otherwise. Do not narrate actions.")


def link(label, text=""):
    listing = (f'text "{text}"\n' if text else "") + f'1 link "{label}"'
    return listing, correct("click", final=False, id=1), f"Clicked {label}. {label} opened."


def tasks():
    paths = {
        "alerts": [link("Preferences"), link("Sounds and Alerts")],
        "search": [link("Catalog")],
        "read": [link("Hours")],
        "group": [link("Preferences"), link("Sounds and Alerts")],
        "compare": [link("Pine"), link("Lake", "Pine: $47, shipping included.")],
        "reference": [link("Receipt"), link("Lookup", "Booking reference: ZK4829")],
    }
    for name, request, _, screen, judge in cases:
        yield name, request, [*paths.get(name, []), (screen, judge, "")]


def run(model, name, request, steps, variant):
    history = []
    with model.connection_scope():
        for i, (listing, judge, result) in enumerate(steps, 1):
            ids = frozenset(map(int, re.findall(r"^(\d+) ", listing, re.MULTILINE)))
            schema = prompt.schema(ids, cloud=True, draws=True)
            messages = prompt.messages(request, history, "Open app: Safari\nWindow: Demo\n" + listing,
                                       draws=True, cloud=True)
            if variant == "memory":
                schema["properties"] = {("memory" if k == "thought" else k): v
                                        for k, v in schema["properties"].items()}
                schema["required"].remove("thought")
                messages[0]["content"] = messages[0]["content"].replace("- Keep thought to one short sentence.", RULE)
                messages[-1]["content"] = messages[-1]["content"].replace(prompt.TRACK, "")
            start = time.monotonic()
            inputs = outputs = 0
            for attempt in (1, 2):
                answer = model.complete(messages, schema)
                inputs += model.usage["prompt_tokens"]
                outputs += model.usage["total_tokens"] - model.usage["prompt_tokens"]
                try:
                    prompt.parse(answer, cloud=True)
                except ValueError:
                    data, ok = {}, False
                    continue
                data = json.loads(answer)
                ok = judge(data)
                break
            ms = round(1000 * (time.monotonic() - start))
            note = data.get(variant) or ""
            print(json.dumps({"case": name, "step": i, "variant": variant, "ms": ms, "ok": ok,
                              "tokens_in": inputs, "tokens_out": outputs, "calls": attempt,
                              "field_present": variant in data, "note_chars": len(note),
                              "fact_saved": any(value in note for value in ("47", "ZK4829")),
                              "action": data.get("tool_call"), "final": data.get("request_complete")}), flush=True)
            if not ok:
                break
            history.append((prompt.not_complete(answer), result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", required=True)
    parser.parse_args()
    settings = load(create=False)
    if settings.use != "cloud" or settings.cloud.host != "generativelanguage.googleapis.com":
        parser.error("This test uses the Google cloud endpoint with optional schema fields.")
    model = Bench.open_cloud(settings.cloud)
    for i, (name, request, steps) in enumerate(tasks()):
        for variant in (("thought", "memory") if i % 2 == 0 else ("memory", "thought")):
            run(model, name, request, steps, variant)


if __name__ == "__main__":
    main()

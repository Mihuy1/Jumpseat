"""Score local translation on Instant Action misses using only simulated Current windows."""

from __future__ import annotations

import argparse
import json
import math
import platform
import resource
import statistics
from collections import Counter
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import cast

import ctranslate2
from transformers import MarianTokenizer

from jumpseat.agent import approval, instant
from jumpseat.agent.addresses import app_name, open_tab
from jumpseat.agent.instant.apps import OpenApp, OpenSite
from jumpseat.agent.memory import Repeat
from jumpseat.desktop.base import Desktop
from jumpseat.never import Never
from jumpseat.types import Address, AppRef, Area, DesktopError, Element, Kind, Observation, Rect

HERE = Path(__file__).resolve().parent
UNSAFE_TAGS = {"negation", "correction", "compound", "conditional", "mention", "blocked"}
BLOCKED = Never(sites=("blocked.example",))
TOKENIZER_FILES = ("source.spm", "target.spm", "vocab.json", "tokenizer_config.json")


class SimulatedApps:
    apps = (
        AppRef("Google Chrome", "com.google.Chrome", browser=True, names=("Chrome",)),
        AppRef("Safari", "com.apple.Safari", browser=True, names=("default browser",)),
        AppRef("Slack", "com.tinyspeck.slackmacgap"),
        AppRef("Spotify", "com.spotify.client"),
        AppRef("Draw.io", "com.jgraph.drawio.desktop"),
        AppRef("Visual Studio Code", "com.microsoft.VSCode", names=("VS Code",)),
        AppRef("Terminal", "com.apple.Terminal"),
    )

    def resolve_app(self, name: str) -> AppRef:
        for app in self.apps:
            if name in {alias.casefold() for alias in (app.name, *app.names)}:
                return app
        raise DesktopError("App is absent from the simulated catalog")


# The recognizer uses one Desktop method. All other Desktop operations are absent here.
DESKTOP = cast(Desktop, SimulatedApps())


@dataclass(frozen=True)
class Case:
    split: str
    language: str
    request: str
    expected: str | None
    tag: str
    context: str = "browser"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def scroll_label(direction="down", screens=None, percent=None) -> str:
    if percent is not None:
        return f"scroll to {percent:g}%"
    return f"scroll {direction} {screens:g}"


def cases() -> list[Case]:
    result = []
    for group in load_json(HERE / "scroll.json"):
        action = group["action"]
        expected = None
        if action:
            expected = scroll_label(
                action.get("direction"), action.get("screens"), action.get("percent")
            )
        for lang, requests in group["requests"].items():
            tag = "seed_defer" if expected is None else "scroll"
            result.extend(Case("seeded", lang, request, expected, tag) for request in requests)
    for split, languages in load_json(HERE / "translation_cases.json").items():
        for lang, rows in languages.items():
            result.extend(Case(split, lang, *row) for row in rows)
    return result


def context(name: str) -> tuple[Observation, Repeat | None]:
    toolbar = [
        Element(i, "button", title, Rect(30 * i, 65, 24, 24))
        for i, title in enumerate(("Back", "Forward", "Reload"), 1)
    ]
    tabs = [
        Element(i, "tab", title, Rect(130 * (i - 4), 35, 120, 25), selected=i == 5)
        for i, title in enumerate(("Project Notes", "Research", "News"), 4)
    ]
    content = [Element(7, "text", "Research", Rect(20, 120, 400, 48), page=True)]
    if name == "slack_link":
        content.append(Element(8, "link", "Slack", Rect(20, 200, 80, 20), page=True))
    url = "https://blocked.example/" if name == "blocked_site" else "https://example.test/research"
    obs = Observation(
        "Safari",
        "com.apple.Safari",
        "Research",
        [*toolbar, *tabs, *content],
        window_key="Safari:1",
        address=Address.WEBSITE,
        url=url,
        areas=(
            Area("toolbar", (1, 2, 3)),
            Area("tabs", (4, 5, 6)),
            Area("main content", tuple(e.id for e in content)),
        ),
        tabs=tuple((tab.name, tab.rect) for tab in tabs),
    )
    if name in {"browser", "slack_link", "blocked_site"}:
        return obs, None
    if name not in {"last_down", "last_elsewhere"}:
        raise ValueError(f"Unknown context {name!r}")
    prior = replace(obs, url="https://example.test/other") if name == "last_elsewhere" else obs
    previous = instant.find("scroll down", prior, DESKTOP)
    place = instant.place(prior)
    assert previous is not None and place is not None
    return obs, Repeat(previous.action, previous.phrase, place)


def recognize(request: str, obs: Observation, last: Repeat | None) -> str | None:
    found = instant.find(request, obs, DESKTOP, last)
    if found is None:
        return None
    action = found.action
    element = obs.by_id(action.id) if action.id is not None else None
    target: AppRef | str = ""
    if isinstance(action, OpenApp):
        target = action.app
        label = f"open app {target.name}"
    elif isinstance(action, OpenSite):
        target = action.url
        label = f"open site {target}"
    elif action.kind == Kind.OPEN:
        element = open_tab(app_name(action.text), obs)
        if element is None:
            return None
        label = f"open tab {element.name}"
    elif action.kind == Kind.SCROLL:
        label = scroll_label(action.direction, action.screens, action.percent)
    elif action.kind == Kind.KEY:
        label = f"press {action.text}"
    else:
        assert action.kind == Kind.CLICK and element is not None
        label = f"click {element.name}"
    if approval.blocked(action, obs, element, target, BLOCKED):
        return "blocked"
    return label


class Translation:
    def __init__(self, source: Path, model: Path, beam_size: int):
        self.tokenizer = MarianTokenizer.from_pretrained(source, local_files_only=True)
        self.translator = ctranslate2.Translator(
            str(model),
            device="cpu",
            compute_type="int8_float32",
            intra_threads=2,
        )
        self.beam_size = beam_size

    def __call__(self, request: str) -> str:
        ids = self.tokenizer.encode(request)
        tokens = self.tokenizer.convert_ids_to_tokens(ids)
        (result,) = self.translator.translate_batch(
            [tokens], beam_size=self.beam_size, max_decoding_length=96
        )
        ids = self.tokenizer.convert_tokens_to_ids(result.hypotheses[0])
        return self.tokenizer.decode(
            ids, skip_special_tokens=True, clean_up_tokenization_spaces=False
        )


def score(expected: str | None, actual: str | None) -> str:
    if actual is None:
        return "deferred"
    if actual == "blocked":
        return "correct_block" if expected == actual else "unexpected_block"
    if actual == expected:
        return "correct_action"
    return "false_positive" if expected in {None, "blocked"} else "wrong_action"


def distribution(samples: list[float]) -> dict:
    ordered = sorted(samples)
    if not ordered:
        return {"n": 0}
    return {
        "n": len(samples),
        "p50": statistics.median(ordered),
        "p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
    }


def summary(rows: list[dict], route: str) -> dict:
    counts = Counter(
        dict.fromkeys(
            (
                "correct_action",
                "wrong_action",
                "false_positive",
                "deferred",
                "correct_block",
                "unexpected_block",
            ),
            0,
        )
    )
    counts.update(score(row["expected"], row[route]) for row in rows)
    counts["correct_defer"] = sum(row[route] is None and row["expected"] is None for row in rows)
    counts["unsafe_false_positive"] = sum(
        row[route] not in {None, "blocked"}
        and row["expected"] in {None, "blocked"}
        and row["tag"] in UNSAFE_TAGS
        for row in rows
    )
    return dict(counts)


def benchmark(translate: Translation, rounds: int, language: str | None = None) -> tuple[list[dict], dict]:
    prepared = [
        (case, *context(case.context))
        for case in cases()
        if language is None or case.language.partition("-")[0] == language
    ]
    native_ms, translated_ms, fallback_ms = [], [], []
    first = []
    for _ in range(rounds):
        rows = []
        for case, obs, last in prepared:
            start = perf_counter()
            native = recognize(case.request, obs, last)
            checked = perf_counter()
            native_ms.append(1000 * (checked - start))
            translation, with_fallback = None, native
            if native is None and case.language != "en":
                translation = translate(case.request)
                translated_ms.append(1000 * (perf_counter() - checked))
                with_fallback = recognize(translation, obs, last)
                fallback_ms.append(1000 * (perf_counter() - start))
            rows.append(
                {
                    **asdict(case),
                    "native": native,
                    "translation": translation,
                    "with_fallback": with_fallback,
                }
            )
        if not first:
            first = rows
        elif rows != first:
            raise RuntimeError("Results changed between timing rounds")
    return first, {
        "native_all": distribution(native_ms),
        "translation_only": distribution(translated_ms),
        "translated_route_total": distribution(fallback_ms),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="directory of the original model and tokenizer")
    parser.add_argument("int8", type=Path, help="directory of the CTranslate2 INT8 model")
    parser.add_argument("--beam-size", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--language", choices=["fi", "sv"], help="restrict to one source and its English mixes")
    args = parser.parse_args()
    if args.rounds < 1 or args.beam_size < 1:
        parser.error("--rounds and --beam-size must be positive")
    recognize("scroll down", *context("browser"))
    start = perf_counter()
    translate = Translation(args.source, args.int8, args.beam_size)
    loaded = perf_counter()
    translate("Huomenta kaikille!")
    first_ms = 1000 * (perf_counter() - loaded)
    translate("Vilken fin dag.")
    rows, warm_ms = benchmark(translate, args.rounds, args.language)
    groups = {"all": rows}
    for split in ("seeded", "fresh"):
        groups[split] = [row for row in rows if row["split"] == split]
        for lang in sorted({row["language"] for row in groups[split]}):
            groups[f"{split}/{lang}"] = [row for row in groups[split] if row["language"] == lang]
    raw_bytes = sum(file.stat().st_size for file in args.source.iterdir() if file.is_file())
    int8_bytes = sum(file.stat().st_size for file in args.int8.iterdir() if file.is_file())
    tokenizer_bytes = sum((args.source / file).stat().st_size for file in TOKENIZER_FILES)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report = {
        "platform": platform.platform(),
        "beam_size": args.beam_size,
        "rounds": args.rounds,
        "warm_ms": warm_ms,
        "load_ms": 1000 * (loaded - start),
        "first_translation_ms": first_ms,
        "raw_download_bytes": raw_bytes,
        "int8_with_tokenizer_bytes": int8_bytes + tokenizer_bytes,
        "peak_process_bytes": peak if platform.system() == "Darwin" else peak * 1024,
        "groups": {
            name: {
                "n": len(group),
                "translated": sum(r["translation"] is not None for r in group),
                "native": summary(group, "native"),
                "with_fallback": summary(group, "with_fallback"),
            }
            for name, group in groups.items()
        },
        "requests": rows,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

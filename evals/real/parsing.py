"""Which way of writing out a window makes a model pick the right thing? Saved windows, one decision each, no input.

    uv run python -m evals.real.parsing capture NAME --host reddit.com --delay 5   # the app's front window, saved to runs/parsing
    uv run python -m evals.real.parsing show NAME --format minimal
    uv run python -m evals.real.parsing run --model gemini-3.6-flash

`current` is the app's own list when the window was saved, `addresses` the same with where links lead, `now` the list
today's code makes of it (without text out of view), `raw` all that was read from macOS and is in view, `minimal` the raw
tree without what is clearly noise. The requests and what is right are in runs/parsing/tasks.json, written before
any model saw them. All formats get the same rules and the same tools.

`run --app-tools` is the comparison closest to the app, for `now` and `minimal`: only the listed numbers may be answered,
the special tools are offered as the app offers them, both get the text out of view that was saved, and `app_ok` is what is
left after the app's own corrections, for both.
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from jumpseat import listing
from jumpseat.agent import approval, loop, scrolling, special
from jumpseat.agent.prompt import messages, observation, parse, schema
from jumpseat.desktop import grouping
from jumpseat.desktop.macos_tree import (
    IGNORED_ROLES,
    TEXT_ROLES,
    Node,
    checked_of,
    clean,
    close_buttons,
    read_tree,
    role_of,
)
from jumpseat.model.client import Garbled, ModelError
from jumpseat.settings import CLOUD_SERVICES, Cloud
from jumpseat.types import Address, Kind, Observation, Rect

from .ax_snapshot import decode, encode
from .service import Measured

FOLDER = Path("runs/parsing")
FORMATS = ("current", "minimal", "raw")
WINDOW_BUTTONS = {"AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"}
TREE = "The window as a tree: what is further in belongs to what it is under.\n"


# --- saving a window --------------------------------------------------------------------------------


def capture(name: str, host: str, app: str, delay: float) -> None:
    from AppKit import NSRunningApplication

    from jumpseat.desktop import macos, macos_read, macos_screen
    from jumpseat.settings import read_existing

    class Reader(macos.MacDesktop):
        def _read(self, front, deadline):
            self.roots, cut = super()._read(front, deadline)
            return self.roots, cut

        def _front(self):  # reading needs no app in front, and a notice of macOS may be over it
            found = NSRunningApplication.runningApplicationsWithBundleIdentifier_(app)
            if not found:
                raise SystemExit(f"{app} is not running. Nothing saved.")
            return macos_read.front(found[0].processIdentifier())

    time.sleep(delay)
    reader, never = Reader(), read_existing().never
    try:
        reader.observe()
        time.sleep(1)  # Chromium builds its tree when first asked
        obs = reader.observe()
        there = urlsplit(obs.url).hostname or ""
        if host and not (there == host or there.endswith("." + host)):
            raise SystemExit(f"Another window is in front ({obs.app}, {there or obs.address.name}). Nothing saved.")
        if obs.secure_input or approval.blocked_place(obs, never):
            raise SystemExit("This window may not be read. Nothing saved.")
        roots = reader.roots
        first = grouping.main_text(obs)
        obs.column = reader.column(first) if first and first.page else None
        obs.position = scrolling.where(reader, obs)
        usable = macos_screen.usable(obs.window_rect)
        shown = listing.describe(obs, more=listing.MORE)
        numbers = itertools.count(1)
        data = {
            "app": obs.app, "app_id": obs.app_id, "window": obs.window, "url": obs.url, "dialog": obs.dialog,
            "address": obs.address.name, "truncated": obs.truncated, "usable": _rect(usable),
            "where": scrolling.line(obs.position, scrolling.in_dialog(obs)), "current": shown.text,
            "roots": [encode(r, numbers) for r in roots],
        }
    finally:
        reader.close()
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = FOLDER / f"{name}.json"
    path.touch(mode=0o600)
    path.write_text(json.dumps(data, ensure_ascii=False))
    screen = Screen(name)
    same = shown.text.startswith(screen.shown.text)
    print(f"{name}: {len(screen.nodes)} nodes, truncated {obs.truncated}, replay same {same}, "
          + ", ".join(f"{f} {len(screen.text(f))}" for f in (*FORMATS, "addresses")))


def _rect(r: Rect | None) -> list[float] | None:
    return [r.x, r.y, r.w, r.h] if r else None


# --- the formats ------------------------------------------------------------------------------------


class Screen:
    def __init__(self, name: str) -> None:
        self.data = data = json.loads((FOLDER / f"{name}.json").read_text())
        self.roots = [decode(r) for r in data["roots"]]
        self.nodes: list[Node] = [n for r in self.roots for n in r.walk()]
        self.number = {id(n): i for i, n in enumerate(self.nodes, 1)}
        self.above: dict[int, Node] = {id(k): n for n in self.nodes for k in n.kids}
        usable = Rect(*data["usable"]) if data["usable"] else None
        elements, shortened, where = read_tree(self.roots, usable)
        address = Address[data["address"]]
        closers = close_buttons(elements, where, browser=address is not Address.NONE)
        self.obs = Observation(data["app"], data["app_id"], data["window"], [*elements, *closers], url=data["url"],
                               address=address, dialog=data["dialog"], shortened=shortened,
                               areas=grouping.group(self.roots, elements, where))
        self.shown = listing.describe(self.obs, more=listing.MORE)
        self.source = {i: n for i, (_, n) in where.items()}
        beyond = re.search(r"\n## (?:above|below|folded), not on screen\n", data["current"])
        self.beyond = data["current"][beyond.start():] if beyond else ""
        # The number in the tree of what each element of the app would click.
        self.controls = {i: self.control(n) for i, n in self.source.items()}
        self.element = {self.control(n): i for i, n in reversed(self.source.items())}
        self.element |= {self.number[id(n)]: i for i, n in self.source.items()}

    def text(self, form: str) -> str:
        if form == "raw":
            return TREE + "\n".join(line for r in self.roots for line in self._raw(r, 0))
        if form == "minimal":
            return TREE + "\n".join(line for r in self.roots for line in self._minimal(r, 0, ()))
        if form == "now":
            return self.shown.text
        text = self.data["current"]
        if form == "addresses":
            for e in self.obs.elements:
                if e.id in self.shown.ids and e.href:
                    text = re.sub(rf'(?m)(^\s*|: |; ){e.id} (\w+)( "[^"]*")?',
                                  lambda m, e=e: f"{m[0]} → {short(e.href)}", text, count=1)
        return text

    def offered(self, form: str) -> tuple[frozenset[int], frozenset[int], dict[Kind, frozenset[int]]]:
        """What may be answered, which of it are sliders, and the special tools, all in the numbers of this format."""
        if form == "now":
            ids = self.shown.ids
            sliders = frozenset(e.id for e in self.obs.elements if e.role == "slider" and e.id in ids)
            return ids, sliders, special.offered(self.obs, ids)
        ids = frozenset(int(i) for i in re.findall(r"(?m)^ *(\d+) ", self.text("minimal"))
                        if (n := self.nodes[int(i) - 1]).enabled and not n.secure)
        sliders = frozenset(i for i in ids if role_of(self.nodes[i - 1], self.above.get(id(self.nodes[i - 1]))) == "slider")
        every = special.offered(self.obs, frozenset(e.id for e in self.obs.elements))
        return ids, sliders, {k: frozenset(self.controls[i] for i in v if i in self.controls) & ids for k, v in every.items()}

    def corrected(self, form: str, action) -> int:
        """What the app would act on for this answer, as a number of the tree; 0 for nothing."""
        ids, _, tools = self.offered(form)
        if action.kind not in (Kind.CLICK, *special.KINDS) or action.id not in ids:
            return 0
        if action.kind in special.KINDS and action.id not in tools.get(action.kind, ()):
            return 0
        tree = form == "minimal"
        target = self.obs.by_id(self.element.get(action.id, 0) if tree else action.id)
        known = frozenset(i for i, n in self.controls.items() if n in ids) if tree else ids
        meant = None
        if action.kind == Kind.CLICK and loop.means_other(action.text, target, self.obs):
            return 0
        if action.kind in (Kind.CLICK, Kind.OPEN_LINK):
            meant = loop.means_named(action.text, target, self.obs, known) or loop.means_item(
                action.text, target, self.obs, known)
        if meant:
            now = self.controls.get(meant.id, 0)
            fits = action.kind == Kind.CLICK or (now if tree else meant.id) in tools[action.kind]
            return now if fits else 0
        return action.id if tree else self.controls.get(action.id, 0)

    def _raw(self, n: Node, depth: int) -> Iterator[str]:
        if not any(k.visible for k in n.walk()):
            return  # out of view: most of a long page, and nothing the other formats let a model click
        r = n.rect
        parts = [n.role] + [f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in (
            ("subrole", n.subrole), ("title", n.title), ("description", n.desc), ("value", n.value),
            ("label", n.label), ("placeholder", n.placeholder), ("help", n.help), ("identifier", n.identifier),
            ("url", n.href), ("min", n.low), ("max", n.high), ("value_description", n.said)) if v not in ("", None)]
        parts += [f"frame=({r.x:.0f},{r.y:.0f},{r.w:.0f},{r.h:.0f})"] if r else []
        parts += [f"enabled={n.enabled} focused={n.focused} selected={n.selected}".lower()]
        parts += [f"expanded={n.expanded}".lower()] if n.expanded is not None else []
        parts += ["actions=[AXPress]"] if n.pressable else []
        yield f"{'  ' * depth}{self.number[id(n)]} {' '.join(parts)}"
        for kid in n.kids:
            yield from self._raw(kid, depth + 1)

    def _minimal(self, n: Node, depth: int, said: tuple[str, ...]) -> Iterator[str]:
        if n.role in IGNORED_ROLES or n.subrole in WINDOW_BUTTONS:
            return
        role = role_of(n, self.above.get(id(n)))
        text = n.role in TEXT_ROLES
        value = n.value if isinstance(n.value, str) else ""
        name = clean((value if text else "") or n.title or n.desc or n.label or n.placeholder or n.help
                     or (n.identifier if role == "button" else ""), 4000)
        what = role or {"AXStaticText": "text", "AXWebArea": "page"}.get(n.role, n.role.removeprefix("AX").lower())
        block = n.subrole == "AXDocumentArticle" or n.subrole.startswith("AXLandmark")
        if block:
            what = f"pressable {what}" if role else ""
            what = f"{what} {n.subrole.removeprefix('AXDocument').removeprefix('AXLandmark').lower()}".strip()
        seen = n.visible is not None and n.visible.w >= 4 and n.visible.h >= 4
        repeats = n.role == "AXStaticText" and any(name.casefold() in s for s in said)
        if seen and (role or block or name) and not repeats:
            if n.secure:
                yield "  " * depth + f'{what} "{listing._plain(name, 160)}", password, not to be touched'
                return
            line = f"{self.number[id(n)]} {what}" if role else what
            line += f' "{listing._plain(name, 4000)}"' if name else ""
            if role and not text and n.value not in (None, "") and n.value != name and checked_of(n, role) is None \
                    and role not in ("tab", "checkbox", "radio"):
                line += f' value "{listing._plain(str(n.value), 200)}"'
            on = checked_of(n, role) if role else None
            words = [("on" if on else "off") if on is not None else "", "selected" if n.selected or (
                role == "tab" and n.value == 1) else "", "focused" if n.focused else "",
                "disabled" if role and not n.enabled else "", "open" if n.expanded else ""]
            line += "".join(f", {w}" for w in words if w)
            line += listing.destination(n.href)
            yield "  " * depth + line
            depth += 1
            if name and (role or n.role == "AXHeading"):
                said = (*said, name.casefold())
        for kid in n.kids:
            yield from self._minimal(kid, depth, said)

    # --- what was picked ----------------------------------------------------------------------------

    def picked(self, form: str, action) -> tuple[Node | None, Node | None]:
        """The node the model named, and for the app's own list the one its checks would turn it into."""
        if action.kind not in (Kind.CLICK, *special.KINDS):
            return None, None
        if form in ("raw", "minimal"):
            node = self.nodes[action.id - 1] if 0 < action.id <= len(self.nodes) else None
            return node, node
        target = self.obs.by_id(action.id) if action.id in self.shown.ids else None
        fixed = target
        if action.kind != Kind.CLICK:
            pass  # the app takes these by their number
        elif loop.means_other(action.text, target, self.obs):
            fixed = None  # the app would go looking on a screenshot
        elif found := loop.means_named(action.text, target, self.obs, self.shown.ids) or loop.means_item(
                action.text, target, self.obs, self.shown.ids):
            fixed = found
        return tuple(self.source.get(t.id) if t else None for t in (target, fixed))

    def control(self, node: Node | None) -> int:
        """The number of the thing a click on this lands on: a text or picture in a link is the link."""
        while node is not None:
            if role_of(node, self.above.get(id(node))):
                return self.number[id(node)]
            node = self.above.get(id(node))
        return 0


def short(url: str) -> str:
    return clean(re.sub(r"^https?://(www\.)?", "", url), 80)


# --- asking ----------------------------------------------------------------------------------------


def open_model(name: str) -> Measured:
    service = next(s for s in CLOUD_SERVICES if s.id == ("openai" if name.startswith("gpt") else "gemini"))
    model = Measured.open_cloud(Cloud(service.address, name, "medium", auth="chatgpt" if service.id == "openai" else ""))
    model.name, model.where, model._timeout = name, service.host, 120
    return model


def run(args: argparse.Namespace) -> None:
    tasks = json.loads((FOLDER / args.tasks).read_text())
    if args.luna:
        tasks = [t for t in tasks if t.get("luna")]
    if args.only:
        tasks = [t for t in tasks if t["screen"] in args.only.split(",")]
    tasks = tasks[args.skip: args.skip + args.most]
    model, out, screens = open_model(args.model), FOLDER / args.out, {}
    formats = args.formats.split(",")
    for turn, task in enumerate(tasks):
        screen = screens.setdefault(task["screen"], Screen(task["screen"]))
        for form in formats[turn % len(formats):] + formats[:turn % len(formats)]:
            obs = replace(screen.obs, window=screen.data["window"])
            seen = observation(obs, screen.text(form) + (screen.beyond if args.app_tools else ""),
                               where=screen.data["where"])
            tools = schema(cloud=True)
            if args.app_tools:
                ids, sliders, extra = screen.offered(form)
                tools = schema(ids, sliders=sliders, cloud=True, specialized=extra)
            before, answer, error, action = len(model.calls), "", "", None
            try:
                answer = model.complete(messages(task["request"], [], seen, cloud=True), tools)
                action = parse(answer, cloud=True)
            except (Garbled, ValueError) as e:
                error = f"unusable answer: {e}"
            except ModelError as e:
                error = f"service: {e}"
            calls = model.calls[before:]
            node, fixed = screen.picked(form, action) if action else (None, None)
            hit, app_hit = (screen.control(n) in task["right"] for n in (node, fixed))
            if args.app_tools:
                app_hit = bool(action) and screen.corrected(form, action) in task["right"]
            row = {"model": args.model, "format": form, "screen": task["screen"], "request": task["request"],
                   "ok": hit, "app_ok": app_hit, "chose": screen.control(node), "error": error, "answer": answer,
                   "seconds": round(sum(c[0] for c in calls), 2), "tokens_in": sum(c[1] for c in calls),
                   "tokens_out": sum(c[2] for c in calls), "round": args.round}
            with out.open("a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            kind = action.kind.value if action else error[:80]
            print(f"{'OK  ' if hit else 'MISS'} {form:9} {task['screen']:10} {task['request']!r} {kind} {row['chose']} "
                  f"{'' if hit == app_hit else f'(app: {app_hit}) '}{row['seconds']}s {row['tokens_in']} in", flush=True)
            if model.over:
                raise SystemExit(f"STOPPED: {model.over}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="command", required=True)
    take = commands.add_parser("capture")
    take.add_argument("name")
    take.add_argument("--host", default="")
    take.add_argument("--app", default="com.google.Chrome", help="its bundle id")
    take.add_argument("--delay", type=float, default=5)
    show = commands.add_parser("show")
    show.add_argument("name")
    show.add_argument("--format", default="minimal", choices=[*FORMATS, "addresses", "now"])
    ask = commands.add_parser("run")
    ask.add_argument("--model", required=True)
    ask.add_argument("--formats", default=",".join(FORMATS))
    ask.add_argument("--luna", action="store_true", help="only the smaller set")
    ask.add_argument("--only", default="", help="screens, separated by commas")
    ask.add_argument("--skip", type=int, default=0)
    ask.add_argument("--most", type=int, default=1000)
    ask.add_argument("--round", type=int, default=1)
    ask.add_argument("--tasks", default="tasks.json")
    ask.add_argument("--out", default="results.jsonl")
    ask.add_argument("--app-tools", action="store_true", help="the app's own tools and corrections")
    args = p.parse_args()
    if getattr(args, "app_tools", False) and not set(args.formats.split(",")) <= {"now", "minimal"}:
        p.error("--app-tools is for --formats now,minimal")
    if args.command == "capture":
        if args.app == "com.google.Chrome" and not args.host:
            p.error("say which site it must be, with --host")
        capture(args.name, args.host, args.app, args.delay)
    elif args.command == "show":
        print(Screen(args.name).text(args.format))
    else:
        run(args)


if __name__ == "__main__":
    main()

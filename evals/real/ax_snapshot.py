"""Capture one macOS web page before element extraction and replay it offline. See docs/evals.md."""
from __future__ import annotations

import argparse
import difflib
import itertools
import json
import os
import sys
import time
from collections.abc import Iterator
from dataclasses import asdict, fields, replace
from pathlib import Path

from jumpseat import listing
from jumpseat.agent import approval
from jumpseat.desktop import grouping
from jumpseat.desktop.macos_tree import Node, read_tree, role_of
from jumpseat.never import Never
from jumpseat.types import Address, DesktopError, Item, Observation, Rect

VERSION = 1


def encode(node: Node, numbers: Iterator[int] | None = None) -> dict:
    """Keep the reader's fields, never live AX handles or typed input."""
    if node.secure:
        raise ValueError("A secure field is present. No capture saved.")
    data = {f.name: getattr(node, f.name) for f in fields(Node) if f.name not in ("kids", "ref")}
    if node.editable or node.role in ("AXTextField", "AXTextArea", "AXComboBox"):
        data["value"] = None
    if numbers is None:
        numbers = itertools.count(1)
    data["node"] = next(numbers)
    data["kids"] = [encode(k, numbers) for k in node.kids]
    return data


def decode(data: dict) -> Node:
    attrs = dict(data)
    attrs.pop("node")
    for key in ("rect", "visible"):
        if attrs.get(key) is not None:
            attrs[key] = Rect(*attrs[key])
    return Node(kids=[decode(k) for k in attrs.pop("kids")], **attrs)


def analyze(page: Node, more: int) -> dict:
    nodes = {node: i for i, node in enumerate(page.walk(), 1)}
    elements, shortened, where = read_tree([page], unnamed=bool(more))
    flat = Observation("Browser", "", "", elements, shortened=shortened)
    areas = grouping.group([page], elements, where)
    grouped = replace(flat, areas=areas)
    before = listing.describe(flat, more=more)
    after = listing.describe(grouped, more=more)
    sources = {i: nodes.get(n) for i, (_, n) in where.items()}
    kept = set(sources.values())
    dropped = [i for n, i in nodes.items() if i not in kept and n.visible
               and n.enabled and role_of(n) not in (None, "", "text")]
    by_id = {e.id: e for e in elements}
    hidden_names = []
    for area in areas:
        for item in area.entries:
            if isinstance(item, Item):
                parts = [by_id[i] for i in item.parts]
                for part in parts:
                    if part.id in after.ids and listing._part_name(part, item.title, parts) in ("", "…"):
                        hidden_names.append(part.id)
    return {
        "node_count": len(nodes), "shortened": shortened,
        "elements": [{"node": sources[e.id], "id": e.id, "role": e.role, "name": e.name, "href": e.href,
                      "context": e.context, "rect": e.rect} for e in elements],
        "areas": [asdict(area) for area in areas],
        "flat": before.text, "grouped": after.text,
        "review": {
            "raw_controls_without_direct_element": dropped,
            "flat_only_ids": sorted(before.ids - after.ids),
            "grouped_only_ids": sorted(after.ids - before.ids),
            "part_ids_with_elided_name": hidden_names,
        },
    }


def snapshot(obs: Observation, page: Node, never: Never, page_url: str) -> dict:
    if (obs.address != Address.WEBSITE or not obs.url or page_url != obs.url
            or obs.secure_input or approval.blocked_place(obs, never) or never.tab(obs.window)):
        raise ValueError("Need one readable, unblocked web page without secure input.")
    raw = encode(page)
    return {"version": VERSION, "truncated": obs.truncated, "page": raw,
            "baseline": analyze(decode(raw), listing.MORE)}


class CaptureRead:
    """Retain the roots from the same observation that provided the URL and protection checks."""

    def _read(self, front, deadline):
        self.roots, cut = super()._read(front, deadline)
        return self.roots, cut


def capture(delay: float) -> dict:
    from jumpseat.desktop import macos, macos_read
    from jumpseat.settings import read_existing

    class Reader(CaptureRead, macos.MacDesktop):
        pass

    print(f"Switch to the browser. Reading the front page in {delay:g} seconds.", flush=True)
    time.sleep(delay)
    reader = Reader()
    try:
        obs = reader.observe()
        pages = [p for root in reader.roots for p in macos_read.pages(root) if not p.tab_list]
        if len(pages) != 1 or reader.window_key() != obs.window_key:
            raise ValueError("Need a single visible page in a stable window.")
        return snapshot(obs, pages[0], read_existing().never, macos._page_address(pages[0].ref))
    finally:
        reader.close()


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    take = commands.add_parser("capture", help="Save a private page snapshot on macOS")
    take.add_argument("path", type=Path)
    take.add_argument("--delay", type=float, default=5)
    replay = commands.add_parser("replay", help="Run current code on a saved tree, without macOS or network")
    replay.add_argument("path", type=Path)
    replay.add_argument("--view", choices=["raw", "elements", "areas", "flat", "grouped", "review", "diff",
                                            "report"], default="diff")
    replay.add_argument("--local", action="store_true", help="Use the local model's listing budget")
    replay.add_argument("--check", action="store_true", help="Exit 1 if the cloud report changed since capture")
    args = parser.parse_args()
    try:
        if args.command == "capture":
            data = capture(args.delay)
            save(args.path, data)
            print(f"Saved {data['baseline']['node_count']} nodes to {args.path}")
        else:
            data = json.loads(args.path.read_text(encoding="utf-8"))
        if data["version"] != VERSION:
            raise ValueError("Unsupported snapshot version")
        if data["truncated"]:
            print("Warning: the original AX walk was incomplete.", file=sys.stderr)
        if args.command == "capture":
            return 0
        if args.local and args.check:
            parser.error("--check compares the cloud baseline only")
        report = analyze(decode(data["page"]), 0 if args.local else listing.MORE)
        if args.view == "diff":
            print("\n".join(difflib.unified_diff(report["flat"].splitlines(), report["grouped"].splitlines(),
                                                 fromfile="flat", tofile="grouped", lineterm="")))
            print(json.dumps(report["review"], indent=2))
        else:
            value = {"report": report, "raw": data["page"], **report}[args.view]
            print(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2))
        if not args.check:
            return 0
        current = json.loads(json.dumps(report))
        if current != data["baseline"]:
            print("\n".join(difflib.unified_diff(data["baseline"]["grouped"].splitlines(),
                                                 report["grouped"].splitlines(), fromfile="captured",
                                                 tofile="current", lineterm="")), file=sys.stderr)
            print("Replay differs from capture. Changed sections: " +
                  ", ".join(k for k, v in current.items() if v != data["baseline"].get(k)),
                  file=sys.stderr)
            return 1
        return 0
    except (DesktopError, OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())

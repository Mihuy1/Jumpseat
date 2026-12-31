"""Check what the Screen list covers of private saved windows using only roles, reasons and counts."""
from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from jumpseat.desktop import plain
from jumpseat.desktop.macos_tree import IGNORED_ROLES, Node
from jumpseat.diagnostics import redacted
from jumpseat.listing import MORE, describe
from jumpseat.types import Line, Observation, Rect

from .ax_snapshot import decode

log = logging.getLogger("evals")


def _controls(node: Node, parent: Node | None = None) -> Iterator[tuple[Node, str]]:
    # Enumerate candidates from the source, independently of what the reader visited.
    if node.secure:
        yield node, plain._role(node, parent) or "textfield"
        return
    if node.role in IGNORED_ROLES:
        yield node, node.role
    elif role := plain._role(node, parent):
        yield node, role
    for kid in node.kids:
        yield from _controls(kid, node)


def _line_ids(lines: tuple[Line, ...]) -> Iterator[int]:
    for line in lines:
        if line.element is not None:
            yield line.element
        yield from _line_ids(line.lines)


def _coverage(data: dict) -> Counter[tuple[str, str]]:
    roots = [decode(root) for root in data["roots"]]
    usable = Rect(*data["usable"]) if data.get("usable") else None
    read = plain.read(roots, usable, browser=data.get("address", "NONE") != "NONE")
    obs = Observation("", "", "", read.elements, outline=read.outline, areas=read.areas)
    shown = describe(obs, more=MORE)
    lines = set(_line_ids(read.outline))
    elements = {e.id: e for e in read.elements}
    sources = {node: elements[i] for i, (_, node) in read.where.items()}
    counts: Counter[tuple[str, str]] = Counter()
    for root in roots:
        for node, role in _controls(root):
            e = sources.get(node)
            if e is not None and e.id in shown.ids:
                reason = "listed"
            elif e is not None and e.id in lines and (e.secure or not e.enabled):
                reason = "password-field" if e.secure else "disabled"
            elif e is not None and e.id in lines and shown.trimmed:
                reason = "over-limit"  # the list was too long
            elif e is not None:
                reason = "unexplained"
            elif node.visible is None:
                reason = "out-of-view"
            elif node.visible.w < 4 or node.visible.h < 4:
                reason = "too-small"
            else:
                reason = read.omitted.get(node, "unexplained")
            counts[role, reason] += 1
    counts["button", "synthetic-tab-close"] += sum(e.unshown and e.id in shown.ids for e in read.elements)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Folder with private saved windows")
    folder = parser.parse_args(argv).folder
    windows = incomplete = errors = 0
    counts: Counter[tuple[str, str]] = Counter()
    try:
        for path in sorted(folder.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or "roots" not in data:
                    continue  # other experiment data, such as tasks.json
                counts.update(_coverage(data))
                windows += 1
                incomplete += bool(data.get("truncated"))
            except Exception as error:  # its message can hold file names or screen content
                log.warning("A saved window could not be read: %s", type(error).__name__, exc_info=redacted(error))
                errors += 1
    except OSError:
        errors += 1
    unexplained = sum(n for (_, reason), n in counts.items() if reason == "unexplained")
    print(f"windows {windows}, incomplete windows {incomplete}, input errors {errors}, unexplained {unexplained}")
    for (role, reason), n in sorted(counts.items()):
        if n:
            print(f"{role} {reason} {n}")
    return int(bool(errors or unexplained or not windows))


if __name__ == "__main__":
    raise SystemExit(main())

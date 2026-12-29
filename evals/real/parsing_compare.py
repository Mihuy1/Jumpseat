"""Compare Grouped and Plain Screen lists on saved windows, offline from the app and without real clicks.

    uv run python -m evals.real.parsing_compare redact --src runs/parsing --out runs/parsing-redacted --private runs/private.json
    uv run python -m evals.real.parsing_compare show runs/parsing-redacted/sample.json --list plain
    uv run python -m evals.real.parsing_compare run --windows runs/parsing-redacted --tasks runs/tasks1.json runs/tasks2.json \\
        --private runs/private.json --out runs/parsing-results.jsonl --models flash38,luna --concurrency 4
    uv run python -m evals.real.parsing_compare summary runs/parsing-results.jsonl

Both lists are built by the app's own code from the same saved tree (Grouped as `MacDesktop.observe` builds it,
Plain through `desktop/plain.py` and `listing.describe` with the cloud settings). The prompt and Actions are the
app's own too. `redact` replaces personal details before anything is sent, and `run` refuses unredacted windows
or any window/Request still containing a private word. Results and redacted windows stay strictly under `runs/`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import statistics
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jumpseat import listing
from jumpseat.agent import loop, prompt, several, special
from jumpseat.desktop import grouping, plain
from jumpseat.desktop.macos_tree import Node, close_buttons, read_tree, role_of
from jumpseat.model.client import Garbled, ModelError
from jumpseat.types import Address, Kind, Observation, Rect

from . import listbench
from .ax_snapshot import decode
from .service import Measured

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "runs"
LISTS = ("grouped", "plain")
REDACTED_VERSION = 2  # earlier whole-field swaps left text in descendants

TOP_TEXT_FIELDS = ("app", "window", "url", "dialog", "where", "current")
NODE_TEXT_FIELDS = ("title", "desc", "value", "label", "placeholder", "help", "identifier", "said", "href")
EDITABLE_ROLES = frozenset({"AXTextField", "AXTextArea", "AXComboBox", "AXStaticText"})
BEYOND_RE = re.compile(r"\n## (?:above|below|folded), not on screen\n")
RATE_LIMIT_RE = re.compile(
    r"(?:429|503|rate[\s_-]?limit|too many requests|quota|usage limit|free limit|plan limit|"
    r"limit.*used up|resource exhausted|busy|overloaded)",
    re.IGNORECASE,
)


class _TrackedModel(Measured):
    """Measured model that remembers the last HTTP limit status and coordinates shared cooldowns."""

    last_status: int | None = None
    on_pause: Callable[[float], None] | None = None

    async def _post(self, body, stop, patience=None, **options):
        r = await super()._post(body, stop, patience, **options)
        if r.status_code in (429, 503):
            self.last_status = r.status_code
        return r

    def _wait(self, seconds, stop):
        if self.on_pause is not None:
            self.on_pause(seconds)
        super()._wait(seconds, stop)


# --- paths ----------------------------------------------------------------------------------------


def _require_under_runs(path: Path, label: str, parser: argparse.ArgumentParser | None = None) -> Path:
    resolved = path.resolve()
    runs_resolved = RUNS.resolve()
    if not resolved.is_relative_to(runs_resolved):
        message = f"{label} must be under {RUNS} (git-ignored): {path}"
        if parser is not None:
            parser.error(message)
        raise SystemExit(message)
    return resolved


# --- private rules & redaction --------------------------------------------------------------------


@dataclass(frozen=True)
class PrivateRules:
    replace: dict[str, str]
    texts: dict[str, dict[int, str | dict[str, str]]]
    sha256: str
    _pattern: re.Pattern[str] | None
    _lower_map: dict[str, str]

    @classmethod
    def load(cls, path: Path) -> PrivateRules:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise TypeError("private file must be a JSON object")
        raw_replace = raw.get("replace", {})
        if not isinstance(raw_replace, dict):
            raise TypeError("private file 'replace' must be an object mapping words to stand-ins")
        replace_map: dict[str, str] = {}
        for k, v in raw_replace.items():
            if not isinstance(k, str) or not k or not isinstance(v, str):
                raise ValueError("each 'replace' entry must map a non-empty string to a string")
            replace_map[k] = v

        # Reject ambiguous case-colliding keys and any stand-in that still holds a private word.
        lower_map: dict[str, str] = {}
        for k, v in replace_map.items():
            lk = k.casefold()
            if lk in lower_map and lower_map[lk] != v:
                raise ValueError("private file has conflicting case-insensitive keys in 'replace'")
            lower_map[lk] = v
        keys_lower = list(lower_map)
        for v in replace_map.values():
            lv = v.casefold()
            for lk in keys_lower:
                if lk in lv:
                    raise ValueError("a stand-in in 'replace' still contains one of the private words")

        raw_texts = raw.get("texts", {})
        if not isinstance(raw_texts, dict):
            raise TypeError("private file 'texts' must be an object mapping window names to node replacements")
        texts: dict[str, dict[int, str | dict[str, str]]] = {}
        for win_name, mapping in raw_texts.items():
            if not isinstance(win_name, str) or not isinstance(mapping, dict):
                raise TypeError("each 'texts' entry must map a window name to an object of tree numbers")
            stem = win_name.removesuffix(".json")
            node_map: dict[int, str | dict[str, str]] = {}
            for num_key, replacement in mapping.items():
                try:
                    num = int(num_key)
                except (TypeError, ValueError) as exc:
                    raise ValueError("tree numbers in 'texts' must be integers") from exc
                if num <= 0:
                    raise ValueError("tree numbers in 'texts' must be positive integers")
                if isinstance(replacement, str):
                    node_map[num] = replacement
                elif isinstance(replacement, dict) and all(
                    isinstance(fk, str) and fk in NODE_TEXT_FIELDS and isinstance(fv, str)
                    for fk, fv in replacement.items()
                ):
                    node_map[num] = dict(replacement)
                else:
                    raise ValueError("each node replacement in 'texts' must be a string or an object of text fields")
            texts[stem] = node_map

        pattern = (
            re.compile("|".join(re.escape(k) for k in sorted(replace_map, key=len, reverse=True)), re.IGNORECASE)
            if replace_map else None
        )
        canonical = json.dumps({"replace": replace_map, "texts": texts}, sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return cls(replace=replace_map, texts=texts, sha256=digest, _pattern=pattern, _lower_map=lower_map)

    def scrub_text(self, text: str) -> tuple[str, int]:
        if not self._pattern or not text:
            return text, 0
        count = 0

        def sub(match: re.Match[str]) -> str:
            nonlocal count
            count += 1
            return self._lower_map[match.group(0).casefold()]

        return self._pattern.sub(sub, text), count

    def find_leak(self, text: str) -> int | None:
        """Return the index of the first private word found (ignoring case), or None. Never returns the word."""
        if not self._replace_list or not text:
            return None
        haystack = text.casefold()
        for idx, needle in enumerate(self._replace_list):
            if needle in haystack:
                return idx
        return None

    @property
    def _replace_list(self) -> tuple[str, ...]:
        return tuple(self._lower_map)


def _tree_shape(node: dict[str, Any]) -> tuple[Any, ...]:
    return (node.get("node"), node.get("role"), node.get("subrole"), tuple(_tree_shape(k) for k in node.get("kids", [])))


def _apply_node_swap(node: dict[str, Any], replacement: str | dict[str, str]) -> list[tuple[str, str]]:
    """Apply a whole-text swap to one node dict in place. Returns list of (old, new) strings swapped."""
    swapped: list[tuple[str, str]] = []
    if isinstance(replacement, dict):
        for field_name, new_val in replacement.items():
            old_val = node.get(field_name)
            if isinstance(old_val, str) and old_val:
                swapped.append((old_val, new_val))
            node[field_name] = new_val
        return swapped

    # String replacement: set editable/text value when applicable, and replace any non-empty descriptive text fields.
    is_text_or_field = bool(node.get("editable")) or node.get("role") in EDITABLE_ROLES
    applied = False
    if isinstance(node.get("value"), str) and node["value"]:
        swapped.append((node["value"], replacement))
        node["value"] = replacement
        applied = True
    elif is_text_or_field:
        if isinstance(node.get("value"), str):
            swapped.append((node["value"], replacement))
        node["value"] = replacement
        applied = True

    for field_name in ("title", "desc", "label", "placeholder", "help", "said"):
        old_val = node.get(field_name)
        if isinstance(old_val, str) and old_val and (not is_text_or_field or field_name != "title"):
            swapped.append((old_val, replacement))
            node[field_name] = replacement
            applied = True
    if not applied:
        node["value"] = replacement
    return swapped


def redact_window(data: dict[str, Any], stem: str, rules: PrivateRules) -> tuple[dict[str, Any], int, int]:
    """Return a redacted deep copy of a saved window, preserving tree numbers and shape."""
    original_shapes = [_tree_shape(r) for r in data["roots"]]
    out: dict[str, Any] = json.loads(json.dumps(data, ensure_ascii=False))
    node_swaps = rules.texts.get(stem, {})
    applied_nodes: set[int] = set()
    current_swaps: list[tuple[str, str]] = []

    def walk_swap(node: dict[str, Any], inside_swap: bool = False) -> None:
        num = node.get("node")
        if inside_swap:
            # Editors may expose each line again, even when the captured field value is blank.
            for key in NODE_TEXT_FIELDS:
                if isinstance(old := node.get(key), str) and old:
                    current_swaps.append((old, ""))
                    node[key] = ""
        if num in node_swaps:
            swap = node_swaps[num]
            current_swaps.extend(_apply_node_swap(node, swap))
            applied_nodes.add(num)
            if isinstance(swap, str) or "value" in swap:
                inside_swap |= node.get("editable", False) or node.get("role") in EDITABLE_ROLES
        for kid in node.get("kids", []):
            walk_swap(kid, inside_swap)

    for root in out["roots"]:
        walk_swap(root)

    missing = sorted(set(node_swaps) - applied_nodes)
    if missing:
        raise ValueError(f"window '{stem}': unknown tree number(s) in 'texts': {missing}")

    # Replace swapped whole texts in saved `current` too, longest first.
    if isinstance(out.get("current"), str) and current_swaps:
        current = out["current"]
        for old, new in sorted(current_swaps, key=lambda pair: len(pair[0]), reverse=True):
            if len(old) >= 4:
                current = re.sub(re.escape(old), lambda _m, rep=new: rep, current, flags=re.IGNORECASE)
        out["current"] = current

    # Single-pass replace across all user/content text fields everywhere in the tree and metadata.
    replace_count = 0
    for field_name in TOP_TEXT_FIELDS:
        if isinstance(out.get(field_name), str):
            out[field_name], n = rules.scrub_text(out[field_name])
            replace_count += n

    def walk_scrub(node: dict[str, Any]) -> None:
        nonlocal replace_count
        for field_name in NODE_TEXT_FIELDS:
            val = node.get(field_name)
            if isinstance(val, str):
                node[field_name], n = rules.scrub_text(val)
                replace_count += n
        for kid in node.get("kids", []):
            walk_scrub(kid)

    for root in out["roots"]:
        walk_scrub(root)

    new_shapes = [_tree_shape(r) for r in out["roots"]]
    if new_shapes != original_shapes:
        raise ValueError(f"window '{stem}': tree numbers or shape changed during redaction")

    out["redacted"] = {
        "version": REDACTED_VERSION,
        "private_sha256": rules.sha256,
        "replace_count": replace_count,
        "text_swaps": len(applied_nodes),
    }

    serialized = json.dumps(out, ensure_ascii=False)
    leak = rules.find_leak(serialized)
    if leak is not None:
        raise ValueError(f"window '{stem}': still contains private word #{leak} after redaction")

    return out, replace_count, len(applied_nodes)


def cmd_redact(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    src = args.src.resolve()
    dst = _require_under_runs(args.out, "--out", parser)
    if src == dst:
        parser.error("--out must be a different folder than --src")
    rules = PrivateRules.load(args.private)
    only = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else set()

    files = sorted(src.glob("*.json"))
    windows: list[tuple[Path, dict[str, Any]]] = []
    for path in files:
        if only and path.stem not in only:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "roots" not in data:
            continue
        windows.append((path, data))

    if not windows:
        print(f"No saved windows found in {src}", file=sys.stderr)
        return 1

    seen_stems = {p.stem for p, _ in windows}
    if not only:
        unknown_wins = sorted(set(rules.texts) - seen_stems)
        if unknown_wins:
            print(f"REFUSED: 'texts' references unknown window(s): {', '.join(unknown_wins)}", file=sys.stderr)
            return 1

    dst.mkdir(parents=True, exist_ok=True, mode=0o700)
    total_replaces = total_swaps = 0
    for path, data in windows:
        redacted, replaces, swaps = redact_window(data, path.stem, rules)
        out_path = dst / path.name
        fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(redacted, f, ensure_ascii=False)
        total_replaces += replaces
        total_swaps += swaps

    print(f"Redacted {len(windows)} window(s): {total_replaces} word replacement(s), {total_swaps} whole-text swap(s).")
    return 0


# --- saved window & both Screen lists -------------------------------------------------------------


def _extract_beyond(current: str) -> str:
    match = BEYOND_RE.search(current or "")
    return current[match.start():] if match else ""


def _number_nodes(roots: list[Node]) -> tuple[list[Node], dict[int, int], dict[int, Node]]:
    nodes = [n for r in roots for n in r.walk()]
    number = {id(n): i for i, n in enumerate(nodes, 1)}
    above = {id(k): n for n in nodes for k in n.kids}
    return nodes, number, above


def _line_for_id(text: str, elem_id: int, form: str) -> str:
    if form == "plain":
        match = re.search(rf"(?m)^ *({elem_id} .*)$", text)
        return match.group(1).strip() if match else ""
    match = re.search(rf"(?m)(?:^ *|; |: )({elem_id} [^;\n]*)", text)
    return match.group(1).strip() if match else ""


@dataclass
class _BuiltList:
    obs: Observation
    shown: listing.Listing
    where: dict[int, tuple[tuple[Node, ...], Node]]
    number: dict[int, int]
    above: dict[int, Node]
    source: dict[int, Node]
    controls: dict[int, int]  # element id -> control tree number
    tree_ids: dict[int, list[int]]  # tree number -> listed element ids

    def control(self, node: Node | None) -> int:
        while node is not None:
            parent = self.above.get(id(node))
            if role_of(node, parent) or plain._role(node, parent):
                return self.number[id(node)]
            node = parent
        return 0

    def tree_for_element(self, elem_id: int) -> int:
        if elem_id in self.controls:
            return self.controls[elem_id]
        return 0

    def line_for_tree(self, tree_num: int, form: str) -> str:
        ids = self.tree_ids.get(tree_num, [])
        if not ids:
            return f"[{tree_num}] (not listed)"
        return " | ".join(
            f"[{tree_num}] {_line_for_id(self.shown.text, eid, form) or f'{eid} (no line found)'}"
            for eid in ids
        )


def _build_view(data: dict[str, Any], form: str) -> _BuiltList:
    roots = [decode(r) for r in data["roots"]]
    usable = Rect(*data["usable"]) if data.get("usable") else None
    address = Address[data.get("address", "NONE")]
    browser = address is not Address.NONE
    if form == "grouped":
        elements, shortened, where = read_tree(roots, usable, unnamed=True)
        areas = grouping.group(roots, elements, where)
        elements = [*elements, *close_buttons(elements, where, browser=browser)]
        outline = ()
    else:
        read = plain.read(roots, usable, browser=browser)
        elements, shortened, where = read.elements, read.shortened, read.where
        areas, outline = read.areas, read.outline
    obs = Observation(
        app=data.get("app", ""),
        app_id=data.get("app_id", ""),
        window=data.get("window", ""),
        elements=elements,
        url=data.get("url", ""),
        address=address,
        dialog=data.get("dialog", ""),
        truncated=bool(data.get("truncated", False)),
        shortened=shortened,
        areas=areas,
        outline=outline,
    )
    shown = listing.describe(obs, more=listing.MORE)
    _, number, above = _number_nodes(roots)
    source = {i: node for i, (_, node) in where.items()}

    def control(node: Node | None) -> int:
        while node is not None:
            parent = above.get(id(node))
            if role_of(node, parent) or plain._role(node, parent):
                return number[id(node)]
            node = parent
        return 0

    controls = {i: control(node) for i, node in source.items()}
    tree_ids: dict[int, list[int]] = defaultdict(list)
    for e in obs.elements:
        if e.id not in shown.ids:
            continue
        tn = controls.get(e.id, 0)
        if tn:
            tree_ids[tn].append(e.id)
        raw_node = source.get(e.id)
        if raw_node is not None:
            raw_tn = number[id(raw_node)]
            if raw_tn and raw_tn != tn:
                tree_ids[raw_tn].append(e.id)
    return _BuiltList(obs, shown, where, number, above, source, controls, dict(tree_ids))


class Screen:
    """One saved window rendered through both the Grouped and Plain Screen list code paths."""

    def __init__(self, data: dict[str, Any], name: str = "") -> None:
        self.name = name
        self.data = data
        self.raw_text = json.dumps(data, ensure_ascii=False)
        self.beyond = _extract_beyond(data.get("current", ""))
        self.views = {form: _build_view(data, form) for form in LISTS}

    @classmethod
    def load(cls, path: Path) -> Screen:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        screen = cls(data, name=path.stem)
        screen.raw_text = text
        return screen

    @property
    def is_redacted(self) -> bool:
        marker = self.data.get("redacted")
        return isinstance(marker, dict) and marker.get("version") == REDACTED_VERSION

    def listing(self, form: str) -> listing.Listing:
        return self.views[form].shown

    def tree_to_ids(self, form: str) -> dict[int, list[int]]:
        return self.views[form].tree_ids

    def observation_text(self, form: str) -> str:
        view = self.views[form]
        text = view.shown.text + self.beyond
        return prompt.observation(view.obs, text, where=self.data.get("where", ""), cloud=True)

    def request_payload(self, form: str, request: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        view = self.views[form]
        seen = self.observation_text(form)
        sliders = frozenset(e.id for e in view.obs.elements if e.role == "slider" and e.id in view.shown.ids)
        specialized = special.offered(view.obs, view.shown.ids)
        targets = special.targets(view.obs, view.shown.ids)
        msgs = prompt.messages(request, [], seen, cloud=True)
        tools = prompt.schema(
            view.shown.ids, sliders=sliders, cloud=True, specialized=specialized, targets=targets,
        )
        return msgs, tools

    def _valid_target(self, form: str, action) -> tuple[int | None, bool]:
        """Return (element_id, valid) before app corrections."""
        view = self.views[form]
        ids = view.shown.ids
        if action.id is None:
            return None, False
        if action.id not in ids:
            return action.id, False
        if action.kind in special.KINDS:
            offered = special.offered(view.obs, ids)
            return action.id, action.id in offered.get(action.kind, ())
        if action.kind == Kind.SLIDE:
            sliders = {e.id for e in view.obs.elements if e.role == "slider" and e.id in ids}
            return action.id, action.id in sliders
        if action.kind == Kind.TYPE:
            targets = special.targets(view.obs, ids)
            return action.id, action.id in targets.get(Kind.TYPE, ids)
        return action.id, True

    def picked_tree(self, form: str, action) -> int:
        """Tree number the model picked directly (0 for none / not listed / non-element action). A listed thing counts also
        with an `open_link` or other special tool that was not offered: the app then says to use click, see `corrected_tree`."""
        elem_id, valid = self._valid_target(form, action)
        valid = valid or action.kind in special.KINDS and elem_id in self.views[form].shown.ids
        if not valid or elem_id is None:
            return 0
        return self.views[form].tree_for_element(elem_id)

    def corrected_tree(self, form: str, action) -> int:
        """Tree number the app would act on after `agent/loop.py`'s own corrections."""
        view = self.views[form]
        ids = view.shown.ids
        elem_id, valid = self._valid_target(form, action)
        if not valid or elem_id is None:
            return 0
        obs = view.obs
        target = obs.by_id(elem_id)
        specialized = special.offered(obs, ids)
        numbered = (
            action.kind == Kind.CLICK
            or (action.kind == Kind.DOUBLE_CLICK and action.id is not None)
            or (action.kind == Kind.OPEN_LINK and action.id in specialized.get(Kind.OPEN_LINK, ()))
        )
        if action.kind == Kind.CLICK and target is not None and target.closes:
            if named := several.meant(action.text, target, obs, ids):
                target = named
        elif numbered and action.kind != Kind.DOUBLE_CLICK and (
            loop.means_further(action.text, obs)
            or (action.kind == Kind.CLICK and loop.means_other(action.text, target, obs))
        ):
            return 0
        elif numbered and (
            meant := loop.means_named(action.text, target, obs, ids)
            or loop.means_item(action.text, target, obs, ids)
        ):
            if action.kind in special.KINDS and meant.id not in specialized.get(action.kind, ()):
                return 0
            target = meant
        if target is None or target.id not in ids:
            return 0
        return view.tree_for_element(target.id)

    def describe_choice(self, form: str, tree_num: int, action) -> str:
        if tree_num:
            return self.views[form].line_for_tree(tree_num, form)
        if action is None:
            return ""
        extra = f' "{action.text}"' if action.text else ""
        return f"[0] {action.kind.value}{extra}"

    def describe_expected(self, form: str, right: Sequence[int]) -> list[str]:
        return [self.views[form].line_for_tree(tn, form) for tn in right]


# --- tasks & judging ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Task:
    screen: str
    request: str
    kind: str  # "action" or "question"
    right: tuple[int, ...] = ()
    answer: tuple[str, ...] = ()
    luna: bool = False
    source: str = ""


def _norm(text: str) -> str:
    return " ".join(str(text).casefold().split())


def load_tasks(paths: Sequence[Path], *, luna_only: bool = False, windows_dir: Path | None = None) -> list[Task]:
    tasks: list[Task] = []
    seen: set[tuple[str, str]] = set()
    for raw_path in paths:
        path = raw_path
        if not path.exists() and windows_dir is not None and not raw_path.is_absolute():
            candidate = windows_dir / raw_path
            if candidate.exists():
                path = candidate
        items = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise TypeError(f"{path}: task file must be a JSON array")
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise TypeError(f"{path}[{idx}]: task must be an object")
            screen = item.get("screen")
            request = item.get("request")
            if not isinstance(screen, str) or not screen.strip():
                raise ValueError(f"{path}[{idx}]: missing 'screen'")
            if not isinstance(request, str) or not request.strip():
                raise ValueError(f"{path}[{idx}]: missing 'request'")
            has_right = "right" in item
            has_answer = "answer" in item
            if has_right and has_answer:
                raise ValueError(f"{path}[{idx}]: task cannot have both 'right' and 'answer'")
            if not has_right and not has_answer:
                raise ValueError(f"{path}[{idx}]: task must have either 'right' or 'answer'")
            key = (screen, request)
            if key in seen:
                raise ValueError(f"{path}[{idx}]: duplicate task for screen '{screen}'")
            seen.add(key)
            luna = bool(item.get("luna", False))
            if has_right:
                right = item["right"]
                if not isinstance(right, list) or not right or not all(type(n) is int and n > 0 for n in right):
                    raise ValueError(f"{path}[{idx}]: 'right' must be a non-empty list of positive integers")
                task = Task(screen=screen, request=request, kind="action", right=tuple(right), luna=luna, source=path.name)
            else:
                words = item["answer"]
                if not isinstance(words, list) or not words or not all(isinstance(w, str) and w.strip() for w in words):
                    raise ValueError(f"{path}[{idx}]: 'answer' must be a non-empty list of non-empty strings")
                task = Task(screen=screen, request=request, kind="question", answer=tuple(words), luna=luna, source=path.name)
            if not luna_only or task.luna:
                tasks.append(task)
    return tasks


def judge_question(task: Task, answer_text: str) -> tuple[bool, list[str]]:
    normed = _norm(answer_text)
    missing = [word for word in task.answer if _norm(word) not in normed]
    return not missing, missing


# --- model running --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Job:
    model_key: str
    form: str
    task: Task
    round_num: int

    @property
    def id(self) -> tuple[str, str, str, str, int]:
        return (self.model_key, self.form, self.task.screen, self.task.request, self.round_num)


def open_model(model_key: str) -> Measured:
    cloud = listbench.MODELS[model_key]
    model = _TrackedModel.open_cloud(cloud)
    model.name, model.where, model._timeout = cloud.model, cloud.host, 120
    return model


def _is_rate_limit(error: ModelError, model: Measured) -> bool:
    if isinstance(model, _TrackedModel) and model.last_status in (429, 503):
        return True
    if model.over and RATE_LIMIT_RE.search(model.over):
        return True
    return bool(RATE_LIMIT_RE.search(str(error)))


def _load_done(out_path: Path) -> set[tuple[str, str, str, str, int]]:
    if not out_path.exists():
        return set()
    done: set[tuple[str, str, str, str, int]] = set()
    for line in out_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("counts", True):
            done.add((row["model"], row["list"], row["screen"], row["request"], row.get("round", 1)))
    return done


def _append_jsonl(path: Path, row: dict[str, Any], lock: threading.Lock) -> None:
    line = json.dumps(row, ensure_ascii=False) + "\n"
    with lock, path.open("a", encoding="utf-8") as f:
        f.write(line)
        f.flush()


def _verify_before_run(
    screens: dict[str, Screen],
    tasks: Sequence[Task],
    rules: PrivateRules,
) -> str | None:
    """Return an error message (without private words) if any window or task fails checks."""
    for name, screen in sorted(screens.items()):
        if not screen.is_redacted:
            return f"REFUSED: screen '{name}' needs current redaction. Redact it again."
        if screen.data["redacted"].get("private_sha256") != rules.sha256:
            return f"REFUSED: private rules changed for screen '{name}'. Redact it again."
        if (idx := rules.find_leak(screen.raw_text)) is not None:
            return f"REFUSED: screen '{name}' still contains private word #{idx}."
    for task in tasks:
        if (idx := rules.find_leak(task.request)) is not None:
            return f"REFUSED: request for screen '{task.screen}' contains private word #{idx}."
        for word in task.answer:
            if (idx := rules.find_leak(word)) is not None:
                return f"REFUSED: expected answer for screen '{task.screen}' contains private word #{idx}."
    return None


def _run_one(
    job: Job,
    screen: Screen,
    rules: PrivateRules,
    model_factory: Callable[[str], Measured],
    pause_until: dict[str, float],
    stopped: dict[str, str],
    state_lock: threading.Lock,
) -> tuple[str, dict[str, Any], str]:
    """Execute one single-decision job. Returns (bucket, row, fatal_reason)."""
    with state_lock:
        if job.model_key in stopped:
            return "skip", {}, stopped[job.model_key]
        wait_for = pause_until.get(job.model_key, 0.0) - time.monotonic()
    if wait_for > 0:
        time.sleep(wait_for)
    with state_lock:
        if job.model_key in stopped:
            return "skip", {}, stopped[job.model_key]

    seen_text = screen.observation_text(job.form)
    if (idx := rules.find_leak(seen_text)) is not None:
        return "fatal", {}, f"REFUSED: rendered observation for '{screen.name}' contains private word #{idx}."

    msgs, tools = screen.request_payload(job.form, job.task.request)
    model = model_factory(job.model_key)
    if isinstance(model, _TrackedModel):
        def notify_pause(seconds: float) -> None:
            with state_lock:
                pause_until[job.model_key] = max(pause_until.get(job.model_key, 0.0), time.monotonic() + max(seconds, 0.0))

        model.on_pause = notify_pause
    answer = error = ""
    action = None
    rate_limited = False
    service_err = False
    before = len(model.calls)
    began = time.monotonic()
    try:
        answer = model.complete(msgs, tools)
        action = prompt.parse(answer, cloud=True)
    except (Garbled, ValueError) as exc:
        error = f"unusable answer: {exc}"
    except ModelError as exc:
        error = f"service: {exc}"
        service_err = True
        rate_limited = _is_rate_limit(exc, model)
    took = round(time.monotonic() - began, 2)
    calls = model.calls[before:]
    seconds = round(sum(c[0] for c in calls), 2) if calls else took
    tokens_in = sum(c[1] for c in calls)
    tokens_out = sum(c[2] for c in calls)

    base = {
        "model": job.model_key,
        "model_id": listbench.MODELS[job.model_key].model,
        "list": job.form,
        "screen": job.task.screen,
        "request": job.task.request,
        "kind": job.task.kind,
        "round": job.round_num,
        "seconds": seconds,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "error": error,
        "answer": answer,
    }

    if service_err:
        reason = "rate_limit" if rate_limited else "service_error"
        fatal = model.over or (error if rate_limited else "")
        if fatal:
            with state_lock:
                stopped.setdefault(job.model_key, fatal)
        elif model.clock.waited > 0:
            with state_lock:
                pause_until[job.model_key] = max(pause_until.get(job.model_key, 0.0), time.monotonic() + 5.0)
        return "lost", {**base, "counts": False, "reason": reason, "ok": None, "app_ok": None}, fatal

    if job.task.kind == "question":
        answer_text = action.text if action and action.kind == Kind.DONE else ""
        ok, missing = judge_question(job.task, answer_text) if action and action.kind == Kind.DONE else (False, list(job.task.answer))
        row = {
            **base,
            "counts": True,
            "ok": ok,
            "app_ok": ok,
            "expected": list(job.task.answer),
            "chose": 0,
            "app_chose": 0,
            "chosen_line": "",
            "expected_lines": [],
            "action": action.kind.value if action else "",
            "answer_text": answer_text,
            "missing_words": missing,
        }
        return "done", row, ""

    chose = screen.picked_tree(job.form, action) if action else 0
    app_chose = screen.corrected_tree(job.form, action) if action else 0
    ok = bool(action) and chose in job.task.right
    app_ok = bool(action) and app_chose in job.task.right
    row = {
        **base,
        "counts": True,
        "ok": ok,
        "app_ok": app_ok,
        "expected": list(job.task.right),
        "chose": chose,
        "app_chose": app_chose,
        "chosen_line": screen.describe_choice(job.form, chose, action),
        "expected_lines": screen.describe_expected(job.form, job.task.right),
        "action": action.kind.value if action else "",
        "answer_text": "",
        "missing_words": [],
    }
    return "done", row, ""


def cmd_run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    win_dir = _require_under_runs(args.windows, "--windows", parser)
    out_path = _require_under_runs(args.out, "--out", parser)
    models = tuple(m.strip() for m in args.models.split(",") if m.strip())
    unknown_models = sorted(set(models) - set(listbench.MODELS))
    if unknown_models:
        parser.error(f"unknown model(s): {', '.join(unknown_models)} (choose from {', '.join(listbench.MODELS)})")
    lists = tuple(f.strip() for f in args.lists.split(",") if f.strip())
    unknown_lists = sorted(set(lists) - set(LISTS))
    if unknown_lists:
        parser.error(f"unknown list(s): {', '.join(unknown_lists)} (choose from {', '.join(LISTS)})")
    if args.concurrency < 1:
        parser.error("--concurrency must be at least 1")

    rules = PrivateRules.load(args.private)
    tasks = load_tasks(args.tasks, luna_only=args.luna, windows_dir=win_dir)
    if args.only:
        only = {s.strip() for s in args.only.split(",") if s.strip()}
        tasks = [t for t in tasks if t.screen in only]
    if not tasks:
        print("No tasks selected.", file=sys.stderr)
        return 1

    screens: dict[str, Screen] = {}
    for screen_name in sorted({t.screen for t in tasks}):
        screen_path = win_dir / f"{screen_name}.json"
        if not screen_path.exists():
            print(f"REFUSED: missing window file '{screen_name}.json' in {win_dir}.", file=sys.stderr)
            return 1
        screens[screen_name] = Screen.load(screen_path)

    if refusal := _verify_before_run(screens, tasks, rules):
        print(refusal, file=sys.stderr)
        return 1

    out_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lost_path = out_path.with_suffix(".lost.jsonl")
    already = _load_done(out_path)
    jobs: list[Job] = []
    for turn, task in enumerate(tasks):
        order = lists[turn % len(lists):] + lists[:turn % len(lists)]
        for model_key in models:
            for form in order:
                job = Job(model_key, form, task, args.round)
                if job.id not in already:
                    jobs.append(job)

    if not jobs:
        print(f"All requested jobs are already finished in {out_path}.")
        return 0

    write_lock = threading.Lock()
    state_lock = threading.Lock()
    pause_until: dict[str, float] = {}
    stopped: dict[str, str] = {}
    completed = lost = 0
    aborted_reason = ""

    def print_row(bucket: str, row: dict[str, Any]) -> None:
        if bucket == "done":
            tag = "OK  " if row["ok"] else "MISS"
            detail = f"chose {row['chose']}" if row["kind"] == "action" else f"missing {row['missing_words']}"
            extra = "" if row["ok"] == row["app_ok"] else f" (app: {row['app_ok']})"
            print(
                f"{tag} {row['model']:7} {row['list']:7} {row['screen']:14} "
                f"{row['action'] or 'error':14} {detail}{extra} {row['seconds']:.2f}s {row['tokens_in']} in",
                flush=True,
            )
        else:
            print(
                f"SKIP {row['model']:7} {row['list']:7} {row['screen']:14} {row['reason']} (not counted)",
                flush=True,
            )

    try:
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            pending: dict[Future[tuple[str, dict[str, Any], str]], Job] = {}
            job_iter = iter(jobs)

            def submit_more() -> None:
                while len(pending) < args.concurrency:
                    try:
                        job = next(job_iter)
                    except StopIteration:
                        return
                    with state_lock:
                        if job.model_key in stopped:
                            continue
                    fut = pool.submit(
                        _run_one, job, screens[job.task.screen], rules, open_model, pause_until, stopped, state_lock,
                    )
                    pending[fut] = job

            submit_more()
            while pending:
                finished, _ = wait(pending, return_when=FIRST_COMPLETED)
                for fut in finished:
                    pending.pop(fut)
                    bucket, row, fatal = fut.result()
                    if bucket == "fatal":
                        aborted_reason = fatal
                        with state_lock:
                            for m in models:
                                stopped.setdefault(m, fatal)
                        break
                    if bucket == "done":
                        _append_jsonl(out_path, row, write_lock)
                        completed += 1
                        print_row(bucket, row)
                    elif bucket == "lost":
                        _append_jsonl(lost_path, row, write_lock)
                        lost += 1
                        print_row(bucket, row)
                if aborted_reason:
                    break
                submit_more()
    except KeyboardInterrupt:
        print(f"\nInterrupted cleanly. Saved {completed} finished answer(s); rerun the same command to resume.", file=sys.stderr)
        return 130

    if aborted_reason:
        print(aborted_reason, file=sys.stderr)
        return 1

    print(f"Finished {completed} answer(s), {lost} uncounted (paused/rate-limited/service error).")
    for model_key, why in stopped.items():
        print(f"Stopped {model_key}: {why} (rerun later to resume).")
    return 0


# --- summary --------------------------------------------------------------------------------------


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def format_summary(rows: list[dict[str, Any]], lost_rows: list[dict[str, Any]] | None = None) -> str:
    judged = [r for r in rows if r.get("counts", True)]
    uncounted = [r for r in rows if not r.get("counts", True)] + list(lost_rows or [])
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in judged:
        groups[(r["model"], r["list"])].append(r)

    lines = [
        f"{'model':9} {'list':8} {'right':8} {'app_ok':8} {'actions':8} {'questions':10} {'tokens_in':16} {'seconds':16}",
    ]
    for (model_key, form), items in sorted(groups.items()):
        total = len(items)
        ok_n = sum(bool(r.get("ok")) for r in items)
        app_ok_n = sum(bool(r.get("app_ok")) for r in items)
        actions = [r for r in items if r.get("kind", "action") == "action"]
        questions = [r for r in items if r.get("kind") == "question"]
        act_str = f"{sum(bool(r.get('ok')) for r in actions)}/{len(actions)}" if actions else "-"
        q_str = f"{sum(bool(r.get('ok')) for r in questions)}/{len(questions)}" if questions else "-"
        tokens_vals = [int(r.get("tokens_in", 0)) for r in items]
        secs_vals = [float(r.get("seconds", 0.0)) for r in items]
        tok_mean = round(statistics.mean(tokens_vals))
        tok_total = sum(tokens_vals)
        sec_mean = statistics.mean(secs_vals)
        sec_med = statistics.median(secs_vals)
        lines.append(
            f"{model_key:9} {form:8} {f'{ok_n}/{total}':8} {f'{app_ok_n}/{total}':8} "
            f"{act_str:8} {q_str:10} {f'{tok_mean:,} ({tok_total:,})':16} {f'{sec_mean:.2f} (med {sec_med:.2f})':16}"
        )

    if uncounted:
        by_reason: dict[str, int] = defaultdict(int)
        for r in uncounted:
            by_reason[r.get("reason", "service_error")] += 1
        detail = ", ".join(f"{reason}: {count}" for reason, count in sorted(by_reason.items()))
        lines.append(f"\nNot counted (rate limit / service error): {len(uncounted)} ({detail})")

    misses = [r for r in judged if r.get("list") == "plain" and not r.get("ok")]
    lines.append(f"\nPlain list misses ({len(misses)}):")
    for idx, r in enumerate(misses, 1):
        lines.append(f"\n{idx}. {r['model']} | {r['screen']} | {r['request']!r}")
        if r.get("kind") == "question":
            lines.append(f"   expected words: {r.get('expected', [])} (missing: {r.get('missing_words', [])})")
            lines.append(f"   answer: {r.get('answer_text', '')!r}")
        else:
            exp_lines = r.get("expected_lines") or [f"[{n}]" for n in r.get("expected", [])]
            lines.append(f"   expected: {'; '.join(exp_lines)}")
            chosen_line = r.get("chosen_line") or f"[{r.get('chose', 0)}]"
            lines.append(f"   chosen:   {chosen_line}")
        if r.get("error"):
            lines.append(f"   error:    {r['error']}")
        lines.append("   explanation:")
    return "\n".join(lines)


def cmd_summary(args: argparse.Namespace) -> int:
    rows = _read_jsonl(args.results)
    lost_path = args.results.with_suffix(".lost.jsonl")
    lost_rows = _read_jsonl(lost_path) if lost_path != args.results else []
    print(format_summary(rows, lost_rows))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    screen = Screen.load(args.window)
    print(screen.listing(args.list).text + screen.beyond)
    return 0


# --- CLI ------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    red = sub.add_parser("redact", help="Replace personal details before sending windows to any model")
    red.add_argument("--src", type=Path, required=True, help="Folder of saved windows")
    red.add_argument("--out", type=Path, required=True, help="Destination folder under runs/")
    red.add_argument("--private", type=Path, required=True, help="Private JSON file with replacements")
    red.add_argument("--only", default="", help="Window names (stems), separated by commas")

    show = sub.add_parser("show", help="Print the Grouped or Plain list for one saved window")
    show.add_argument("window", type=Path)
    show.add_argument("--list", choices=LISTS, default="plain")

    run = sub.add_parser("run", help="Run Gemini 3.8 Flash and/or GPT-6 Luna on redacted windows")
    run.add_argument("--windows", type=Path, required=True, help="Folder of redacted windows under runs/")
    run.add_argument("--tasks", type=Path, nargs="+", required=True, help="One or more task JSON files")
    run.add_argument("--private", type=Path, required=True, help="Private JSON file used to verify no leaks")
    run.add_argument("--out", type=Path, required=True, help="Results JSONL file under runs/")
    run.add_argument("--models", default=",".join(listbench.MODELS), help="flash38,luna")
    run.add_argument("--lists", default=",".join(LISTS), help="grouped,plain")
    run.add_argument("--concurrency", type=int, default=4)
    run.add_argument("--luna", action="store_true", help="Only tasks marked luna: true")
    run.add_argument("--only", default="", help="Window names (stems), separated by commas")
    run.add_argument("--round", type=int, default=1)

    summ = sub.add_parser("summary", help="Print results table and Plain list misses")
    summ.add_argument("results", type=Path, help="Results JSONL file")

    args = p.parse_args(argv)
    if args.command == "redact":
        try:
            return cmd_redact(args, p)
        except (OSError, TypeError, ValueError) as exc:
            p.error(str(exc))
    if args.command == "show":
        return cmd_show(args)
    if args.command == "run":
        try:
            return cmd_run(args, p)
        except (OSError, TypeError, ValueError) as exc:
            p.error(str(exc))
    return cmd_summary(args)


if __name__ == "__main__":
    raise SystemExit(main())
